[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('Install', 'Upgrade', 'Uninstall', 'Validate')]
    [string]$Action,
    [string]$EnvFile,
    [Alias('h')]
    [switch]$Help
)

if ($Help -or $PSBoundParameters.Count -eq 0) {
    @'
Usage: .\manage-server.ps1 ACTION [-EnvFile PATH]
       .\manage-server.ps1 -Help

Actions:
  Validate   Check the extracted package without installing.
  Install    Install the server. Supply -EnvFile for a first installation;
             on reinstall, supply it to replace retained configuration or
             omit it to reuse the retained configuration.
  Upgrade    Upgrade a CLI-managed installation.
  Uninstall  Remove the service and application files, retaining configuration,
             logs, database, and upgrade backups.

Options:
  -EnvFile PATH  Existing configuration file containing MES_DATABASE_URL.
                 Valid only with Install.
  -Help, -h      Display this help without making changes.

Examples:
  .\manage-server.ps1 Validate
  .\manage-server.ps1 Install -EnvFile "C:\path\to\.env"
  .\manage-server.ps1 Upgrade
  .\manage-server.ps1 Uninstall

Run installation, upgrade, and uninstall in elevated 64-bit PowerShell 7 or
Windows PowerShell 5.1. Back up the database and configuration first.
'@
    return
}
if (-not $Action) {
    throw 'An action is required. Run .\manage-server.ps1 -Help for usage.'
}

if ($PSVersionTable.PSVersion.Major -eq 5) {
    Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Management\Microsoft.PowerShell.Management.psd1" -ErrorAction Stop
    Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1" -ErrorAction Stop
    Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Security\Microsoft.PowerShell.Security.psd1" -ErrorAction Stop
    Import-Module "$PSHOME\Modules\CimCmdlets\CimCmdlets.psd1" -ErrorAction Stop
}
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$package = $PSScriptRoot
$app = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'MES AI Server'
$data = Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'MES AI Server'
$serviceName = 'MesAI'
$registry = 'HKLM:\SOFTWARE\Point85\MES AI CLI'
$nssmHash = 'EEE9C44C29C2BE011F1F1E43BB8C3FCA888CB81053022EC5A0060035DE16D848'
$logPath = $null
$mutex = $null
$locked = $false
$serviceCreated = $false

function Write-Step([string]$Message) {
    $line = "$(Get-Date -Format o) $Message"
    Write-Host $line
    if ($script:logPath) {
        [IO.File]::AppendAllText($script:logPath, $line + [Environment]::NewLine)
    }
}

function Assert-NoReparse([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Reparse points are not allowed: $Path"
    }
}

function Test-Package {
    Assert-NoReparse $package
    $manifestPath = Join-Path $package 'manifest.txt'
    Assert-NoReparse $manifestPath
    $expected = @{}
    foreach ($line in [IO.File]::ReadAllLines($manifestPath)) {
        if ($line -notmatch '^([0-9A-Fa-f]{64}) ([^\r\n]+)$') {
            throw 'Invalid package manifest.'
        }
        $hash = $Matches[1]
        $relative = $Matches[2]
        if ([IO.Path]::IsPathRooted($relative) -or $relative -match '(^|[\\/])\.\.?([\\/]|$)' -or
            $relative.Contains(':') -or $expected.ContainsKey($relative)) {
            throw "Invalid package path: $relative"
        }
        $expected[$relative] = $hash
    }
    foreach ($name in @('manage-server.ps1', 'check-server.ps1', 'version.txt', 'nssm.exe', 'bundle\mes-server.exe')) {
        if (-not $expected.ContainsKey($name)) { throw "Package manifest is missing $name" }
    }
    if ($expected.ContainsKey('bundle\nssm.exe')) { throw 'The server bundle contains the reserved nssm.exe path.' }
    $items = @(Get-ChildItem -LiteralPath $package -Recurse -Force)
    foreach ($item in $items) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "Package contains a reparse point: $($item.FullName)"
        }
        if ($item.PSIsContainer) { continue }
        $relative = $item.FullName.Substring($package.TrimEnd('\').Length + 1)
        if ($relative -eq 'manifest.txt') { continue }
        if (-not $expected.ContainsKey($relative)) { throw "Unexpected package file: $relative" }
        if ((Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash -ine $expected[$relative]) {
            throw "Package hash mismatch: $relative"
        }
        $expected.Remove($relative)
    }
    if ($expected.Count -ne 0) { throw "Package is missing files: $($expected.Keys -join ', ')" }
    if ((Get-FileHash -LiteralPath (Join-Path $package 'nssm.exe') -Algorithm SHA256).Hash -ne $nssmHash) {
        throw 'NSSM does not match the supported official build.'
    }
    $text = [IO.File]::ReadAllText((Join-Path $package 'version.txt')).Trim()
    if ($text -notmatch '^\d+\.\d+(\.\d+){0,2}$') { throw 'Invalid package version.' }
    try { return [version]$text } catch [System.Management.Automation.RuntimeException] {
        throw "Invalid package version: $text"
    }
}

function Assert-CopiedBundle([string]$Destination) {
    $files = @{}
    foreach ($line in [IO.File]::ReadAllLines((Join-Path $package 'manifest.txt'))) {
        if ($line -match '^([0-9A-Fa-f]{64}) bundle\\(.+)$') {
            $files[$Matches[2]] = $Matches[1]
        } elseif ($line -match '^([0-9A-Fa-f]{64}) nssm\.exe$') {
            $files['nssm.exe'] = $Matches[1]
        }
    }
    Assert-NoReparse $Destination
    foreach ($item in @(Get-ChildItem -LiteralPath $Destination -Recurse -Force)) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "Copied bundle contains a reparse point: $($item.FullName)"
        }
        if ($item.PSIsContainer) { continue }
        $relative = $item.FullName.Substring($Destination.TrimEnd('\').Length + 1)
        if (-not $files.ContainsKey($relative) -or
            (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash -ine $files[$relative]) {
            throw "Copied bundle does not match the package: $relative"
        }
        $files.Remove($relative)
    }
    if ($files.Count -ne 0) { throw "Copied bundle is missing files: $($files.Keys -join ', ')" }
}

function Invoke-Checked([string]$Executable, [string[]]$Arguments, [string]$Operation, [string]$OutputFile = '') {
    Write-Step $Operation
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $Executable
    $info.Arguments = ($Arguments | ForEach-Object { '"' + $_.Replace('"', '\"') + '"' }) -join ' '
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $process = [Diagnostics.Process]::Start($info)
    try {
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        $process.WaitForExit()
        $text = $stdout.Result + $stderr.Result
        if ($OutputFile) { [IO.File]::AppendAllText($OutputFile, $text) }
        if ($process.ExitCode -ne 0) {
            if ($OutputFile) { throw "$Operation failed with exit code $($process.ExitCode). See $OutputFile" }
            throw "$Operation failed with exit code $($process.ExitCode): $text"
        }
    } finally { $process.Dispose() }
}

function Invoke-Check([string]$Check) {
    $executable = if ($PSVersionTable.PSVersion.Major -ge 7) { 'pwsh.exe' } else { 'powershell.exe' }
    Invoke-Checked (Join-Path $PSHOME $executable) @(
        '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
        '-File', (Join-Path $package 'check-server.ps1'), '-Check', $Check, '-ConfigDir', $data
    ) "Checking $Check"
}

function Get-ServiceInfo {
    return Get-CimInstance Win32_Service -Filter "Name='$serviceName'"
}

function Get-InstallReuse([string]$SelectedEnvFile) {
    $reuse = $false
    $conflicts = [Collections.Generic.List[string]]::new()
    if (Test-Path -LiteralPath $registry) {
        $retained = Get-ItemProperty -LiteralPath $registry
        if (-not $retained.PSObject.Properties['App'] -or
            -not $retained.PSObject.Properties['Data'] -or
            -not $retained.PSObject.Properties['Status'] -or
            $retained.App -ine $app -or $retained.Data -ine $data -or $retained.Status -ne 'Retained') {
            $conflicts.Add("CLI registration: $registry (not retained configuration ready for reinstall)")
        } else {
            $reuse = $true
        }
    }
    if (Get-ServiceInfo) {
        $conflicts.Add("Service: $serviceName")
    }
    foreach ($entry in @(@('Installation', $app), @('Configuration', $data))) {
        if ($entry[0] -eq 'Configuration' -and $reuse) { continue }
        if (Test-Path -LiteralPath $entry[1]) {
            $item = Get-Item -LiteralPath $entry[1] -Force
            $kind = if ($item.PSIsContainer) { 'directory' } else { 'file' }
            $conflicts.Add("$($entry[0]) ${kind}: $($entry[1])")
            if ($entry[0] -eq 'Configuration' -and $item.PSIsContainer) {
                $existingEnv = Join-Path $entry[1] '.env'
                if (Test-Path -LiteralPath $existingEnv -PathType Leaf) {
                    $conflicts.Add("Existing configuration file: $existingEnv")
                }
            }
        }
    }
    if ($conflicts.Count -gt 0) {
        throw ("Installation conflicts detected:`r`n - " + ($conflicts -join "`r`n - ") +
            "`r`nNothing was changed.")
    }
    if ((-not $reuse -and -not $SelectedEnvFile) -or
        ($SelectedEnvFile -and -not (Test-Path -LiteralPath $SelectedEnvFile -PathType Leaf))) {
        throw 'Install requires -EnvFile pointing to an existing configuration file.'
    }
    return $reuse
}

function Assert-Managed {
    if (-not (Test-Path -LiteralPath $registry)) { throw 'No CLI-managed installation is registered.' }
    $state = Get-ItemProperty -LiteralPath $registry
    if ($state.App -ine $app -or $state.Data -ine $data) { throw 'Installed paths do not match the CLI registration.' }
    if ($state.Status -ne 'Installed') { throw 'The CLI installation is not in the installed state.' }
    Assert-NoReparse $app
    Assert-NoReparse $data
    $info = Get-ServiceInfo
    if (-not $info) { throw 'The registered service is missing.' }
    $wrapper = Join-Path $app 'nssm.exe'
    Assert-NoReparse $wrapper
    if ($info.PathName.Trim('"') -ine $wrapper -or
        (Get-FileHash -LiteralPath $wrapper -Algorithm SHA256).Hash -ne $nssmHash) {
        throw 'The MesAI service does not use the expected NSSM executable.'
    }
    if ($info.StartName -ine 'NT AUTHORITY\LocalService') {
        throw 'The MesAI service account does not match the managed configuration.'
    }
    $parameters = Get-ItemProperty -LiteralPath "HKLM:\SYSTEM\CurrentControlSet\Services\$serviceName\Parameters"
    if ($parameters.Application -ine (Join-Path $app 'mes-server.exe') -or
        $parameters.AppDirectory -ine $data -or
        $parameters.AppParameters -cne "--config-dir `"$data`" serve --host 0.0.0.0 --port 8082") {
        throw 'The MesAI service parameters do not match the managed configuration.'
    }
    return $info
}

function Set-Startup([string]$Mode) {
    Set-Service -Name $serviceName -StartupType $Mode
}

function Stop-ManagedService {
    $service = Get-Service -Name $serviceName
    if ($service.Status -ne 'Stopped') {
        Stop-Service -Name $serviceName
        $service.WaitForStatus([ServiceProcess.ServiceControllerStatus]::Stopped, [TimeSpan]::FromSeconds(60))
    }
}

function Assert-ProtectedDirectory([string]$Path, [Security.AccessControl.FileSystemRights]$ServiceRights) {
    Assert-NoReparse $Path
    $actual = Get-Acl -LiteralPath $Path
    $owner = ([Security.Principal.NTAccount]::new($actual.Owner)).Translate(
        [Security.Principal.SecurityIdentifier]).Value
    if ($owner -ne 'S-1-5-32-544' -or -not $actual.AreAccessRulesProtected) {
        throw "Directory ownership or inheritance is not protected: $Path"
    }
    foreach ($rule in $actual.Access) {
        $sid = $rule.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value
        if ($rule.AccessControlType -ne [Security.AccessControl.AccessControlType]::Allow -or
            $sid -notin @('S-1-5-18', 'S-1-5-32-544', 'S-1-5-19') -or
            ($sid -eq 'S-1-5-19' -and
             (([long]$rule.FileSystemRights -band (-bnot [long]($ServiceRights -bor [Security.AccessControl.FileSystemRights]::Synchronize))) -ne 0))) {
            throw "Directory grants unexpected access: $Path"
        }
    }
}

function New-DirectoryWithSecurity([string]$Path, [Security.AccessControl.DirectorySecurity]$Acl) {
    if ($PSVersionTable.PSVersion.Major -ge 7) {
        [IO.FileSystemAclExtensions]::CreateDirectory($Acl, $Path) | Out-Null
    } else {
        [IO.Directory]::CreateDirectory($Path, $Acl) | Out-Null
    }
}

function New-ProtectedDirectory([string]$Path, [Security.AccessControl.FileSystemRights]$ServiceRights) {
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetAccessRuleProtection($true, $false)
    $acl.SetOwner([Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))
    $inherit = [Security.AccessControl.InheritanceFlags]::ContainerInherit -bor
        [Security.AccessControl.InheritanceFlags]::ObjectInherit
    foreach ($entry in @(
        @('S-1-5-18', [Security.AccessControl.FileSystemRights]::FullControl),
        @('S-1-5-32-544', [Security.AccessControl.FileSystemRights]::FullControl),
        @('S-1-5-19', $ServiceRights)
    )) {
        $rule = [Security.AccessControl.FileSystemAccessRule]::new(
            [Security.Principal.SecurityIdentifier]::new($entry[0]), $entry[1], $inherit,
            [Security.AccessControl.PropagationFlags]::None, [Security.AccessControl.AccessControlType]::Allow)
        $acl.AddAccessRule($rule)
    }
    if (Test-Path -LiteralPath $Path) { throw "Directory already exists: $Path" }
    New-DirectoryWithSecurity $Path $acl
    Assert-ProtectedDirectory $Path $ServiceRights
}

function New-FileWithSecurity([string]$Path, [Security.AccessControl.FileSecurity]$Acl, [IO.FileShare]$Share) {
    if ($PSVersionTable.PSVersion.Major -ge 7) {
        return [IO.FileSystemAclExtensions]::Create([IO.FileInfo]::new($Path),
            [IO.FileMode]::CreateNew, [Security.AccessControl.FileSystemRights]::Write,
            $Share, 4096, [IO.FileOptions]::None, $Acl)
    }
    return [IO.FileStream]::new($Path, [IO.FileMode]::CreateNew,
        [Security.AccessControl.FileSystemRights]::Write, $Share, 4096, [IO.FileOptions]::None, $Acl)
}

function New-ConfigurationStage([string]$Path, [string]$Existing) {
    $acl = Get-Acl -LiteralPath $Existing
    $acl.SetAccessRuleProtection($true, $true)
    $acl.SetOwner([Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))
    return New-FileWithSecurity $Path $acl ([IO.FileShare]::None)
}

function Set-RetainedConfiguration([string]$Source) {
    Invoke-Check 'ConfigSecure'
    if (-not $Source) { return }

    $target = Join-Path $data '.env'
    $sourcePath = (Resolve-Path -LiteralPath $Source).ProviderPath
    if ($sourcePath -ieq [IO.Path]::GetFullPath($target)) {
        Write-Step 'Selected configuration is already the retained configuration.'
        return
    }
    $stage = Join-Path $data ('.env.stage-' + [guid]::NewGuid())
    $backup = Join-Path $data ('.env.backup-' + [guid]::NewGuid())
    $stageCreated = $false
    try {
        $inputStream = [IO.File]::OpenRead($sourcePath)
        try {
            $outputStream = New-ConfigurationStage $stage $target
            $stageCreated = $true
            try { $inputStream.CopyTo($outputStream) } finally { $outputStream.Dispose() }
        } finally { $inputStream.Dispose() }
        try {
            [IO.File]::Replace($stage, $target, $backup)
        } catch {
            throw "Could not replace retained configuration: $($_.Exception.Message) Check the original and backup paths: $target, $backup"
        }
        try {
            Invoke-Check 'ConfigSecure'
        } catch {
            $failure = $_
            $rejected = Join-Path $data ('.env.rejected-' + [guid]::NewGuid())
            try {
                [IO.File]::Replace($backup, $target, $rejected)
            } catch {
                throw "Replacement configuration failed security validation: $($failure.Exception.Message) Restoration failed: $($_.Exception.Message) Recover the previous configuration from $backup."
            }
            throw "Replacement configuration failed security validation: $($failure.Exception.Message) The previous configuration was restored. Rejected configuration: $rejected"
        }
        Write-Step "Replaced retained configuration. Previous configuration retained at $backup."
    } finally {
        if ($stageCreated -and (Test-Path -LiteralPath $stage)) {
            Remove-Item -LiteralPath $stage -Force
        }
    }
}

function Use-DataLog {
    $dir = Join-Path $data 'installer-logs'
    Assert-ProtectedDirectory $dir ([Security.AccessControl.FileSystemRights]::ReadAndExecute)
    $target = Join-Path $dir 'installer.log'
    if (Test-Path -LiteralPath $target) { Assert-NoReparse $target }
    [IO.File]::AppendAllText($target, [IO.File]::ReadAllText($script:logPath))
    $script:logPath = $target
    Write-Step "Continuing installer log: $target"
}

function Invoke-Migration {
    $log = Join-Path $data 'installer-logs\migration.log'
    Assert-ProtectedDirectory (Split-Path -Parent $log) ([Security.AccessControl.FileSystemRights]::ReadAndExecute)
    if (Test-Path -LiteralPath $log) { Assert-NoReparse $log }
    Invoke-Checked (Join-Path $app 'mes-server.exe') @('--config-dir', $data, 'migrate') `
        'Database migration' $log
}

function Start-HealthyService {
    Start-Service -Name $serviceName
    Invoke-Check 'Healthy'
}

function Register-ManagedService([string]$Nssm, [version]$Version) {
    Invoke-Checked $Nssm @('install', $serviceName, (Join-Path $app 'mes-server.exe')) 'Registering service'
    $script:serviceCreated = $true
    foreach ($setting in @(
        @('Start', 'SERVICE_DEMAND_START'),
        @('ObjectName', 'NT AUTHORITY\LocalService'),
        @('AppParameters', "--config-dir `"$data`" serve --host 0.0.0.0 --port 8082"),
        @('AppDirectory', $data),
        @('DisplayName', 'MES AI Server'),
        @('Description', 'MES AI server for Vite runtime clients.'),
        @('AppStdout', (Join-Path $data 'logs\service-stdout.log')),
        @('AppStderr', (Join-Path $data 'logs\service-stderr.log')),
        @('AppRotateFiles', '1'), @('AppRotateOnline', '1'),
        @('AppRotateBytes', '10485760'), @('AppRestartDelay', '5000')
    )) {
        Invoke-Checked $Nssm @('set', $serviceName, $setting[0], $setting[1]) "Setting service $($setting[0])"
    }
    New-Item -Path $registry -Force | Out-Null
    New-ItemProperty -LiteralPath $registry -Name App -Value $app -PropertyType String -Force | Out-Null
    New-ItemProperty -LiteralPath $registry -Name Data -Value $data -PropertyType String -Force | Out-Null
    New-ItemProperty -LiteralPath $registry -Name Version -Value $Version.ToString() -PropertyType String -Force | Out-Null
    New-ItemProperty -LiteralPath $registry -Name Status -Value 'Installed' -PropertyType String -Force | Out-Null
    Start-HealthyService
}

function New-ProtectedLog {
    $path = Join-Path ([IO.Path]::GetTempPath()) ('mes-ai-setup-' + [guid]::NewGuid() + '.log')
    $acl = [Security.AccessControl.FileSecurity]::new()
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($sid in @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18', 'S-1-5-32-544')) {
        $rule = [Security.AccessControl.FileSystemAccessRule]::new(
            [Security.Principal.SecurityIdentifier]::new($sid),
            [Security.AccessControl.FileSystemRights]::FullControl,
            [Security.AccessControl.AccessControlType]::Allow)
        $acl.AddAccessRule($rule)
    }
    $stream = New-FileWithSecurity $path $acl ([IO.FileShare]::Read)
    $stream.Dispose()
    return $path
}

if ($MyInvocation.InvocationName -eq '.') { return }

try {
    if ($Action -eq 'Validate') {
        $version = Test-Package
        Write-Host "Package validation passed: version $version"
        exit 0
    }
    if ($PSVersionTable.PSVersion.Major -ne 5 -and $PSVersionTable.PSVersion.Major -lt 7) {
        throw 'Run this command with PowerShell 7 or Windows PowerShell 5.1.'
    }
    if (-not [Environment]::Is64BitOperatingSystem -or -not [Environment]::Is64BitProcess -or
        -not ([Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())).IsInRole(
            [Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this command from an elevated administrator PowerShell on 64-bit Windows.'
    }
    $logPath = New-ProtectedLog
    Write-Step "Installer log: $logPath"
    $version = Test-Package
    $mutex = [Threading.Mutex]::new($false, 'Global\MESAI-Server-Installer-1DD5E74F-F187-45C8-99D8-D4A3C5DD3CA4')
    $locked = $mutex.WaitOne(0)
    if (-not $locked) { throw 'Another MES AI installation or uninstall is running.' }
    if ($Action -ne 'Uninstall' -and
        ($env:MES_DATABASE_URL -or [Environment]::GetEnvironmentVariable('MES_DATABASE_URL', 'Machine'))) {
        throw 'Remove MES_DATABASE_URL from the process and machine environments before proceeding.'
    }
    if ($Action -ne 'Install' -and $EnvFile) { throw '-EnvFile is only valid for Install.' }
    $nssm = Join-Path $app 'nssm.exe'
    if ($Action -eq 'Install') {
        $reuse = Get-InstallReuse $EnvFile
        Invoke-Check 'PortFree'
        if (-not $reuse) {
            Write-Step 'Creating protected configuration directories.'
            New-ProtectedDirectory $data ([Security.AccessControl.FileSystemRights]::ReadAndExecute)
            New-ProtectedDirectory (Join-Path $data 'logs') ([Security.AccessControl.FileSystemRights]::Modify)
            New-ProtectedDirectory (Join-Path $data 'installer-logs') ([Security.AccessControl.FileSystemRights]::ReadAndExecute)
            New-ProtectedDirectory (Join-Path $data 'plugins') ([Security.AccessControl.FileSystemRights]::ReadAndExecute)
            New-ProtectedDirectory (Join-Path $data 'plugins\user') ([Security.AccessControl.FileSystemRights]::Modify)
            Copy-Item -LiteralPath $EnvFile -Destination (Join-Path $data '.env')
            Invoke-Checked (Join-Path $env:SystemRoot 'System32\icacls.exe') @(
                (Join-Path $data '.env'), '/setowner', '*S-1-5-32-544'
            ) 'Setting configuration owner'
            Invoke-Check 'ConfigSecure'
        } else {
            Set-RetainedConfiguration $EnvFile
        }
        Use-DataLog
        Write-Step 'Copying the server bundle.'
        Copy-Item -LiteralPath (Join-Path $package 'bundle') -Destination $app -Recurse -Force
        Copy-Item -LiteralPath (Join-Path $package 'nssm.exe') -Destination $nssm
        Assert-CopiedBundle $app
        Invoke-Migration
        Register-ManagedService $nssm $version
    } elseif ($Action -eq 'Upgrade') {
        $info = Assert-Managed
        $state = Get-ItemProperty -LiteralPath $registry
        if ($state.PSObject.Properties['UpgradePending'] -and $state.UpgradePending) {
            throw 'A previous upgrade requires recovery before proceeding.'
        }
        if ([version]$state.Version -gt $version) { throw 'Downgrades are not supported.' }
        Invoke-Check 'ConfigSecure'
        Use-DataLog
        $startMode = switch ($info.StartMode) {
            'Auto' { 'Automatic' }
            'Manual' { 'Manual' }
            'Disabled' { 'Disabled' }
            default { throw "Unsupported service startup mode: $($info.StartMode)" }
        }
        $wasRunning = $info.State -eq 'Running'
        if ($info.State -notin @('Running', 'Stopped')) { throw 'The service is transitioning; try again later.' }
        $backup = "$app.backup-$([guid]::NewGuid())"
        $stage = "$app.stage-$([guid]::NewGuid())"
        Write-Step 'Staging the new server bundle.'
        Copy-Item -LiteralPath (Join-Path $package 'bundle') -Destination $stage -Recurse -Force
        Copy-Item -LiteralPath (Join-Path $package 'nssm.exe') -Destination (Join-Path $stage 'nssm.exe')
        Assert-CopiedBundle $stage
        New-ItemProperty -LiteralPath $registry -Name UpgradeOriginalStart -Value $startMode -PropertyType String -Force | Out-Null
        New-ItemProperty -LiteralPath $registry -Name UpgradeWasRunning -Value ([int]$wasRunning) -PropertyType DWord -Force | Out-Null
        New-ItemProperty -LiteralPath $registry -Name UpgradeBackup -Value $backup -PropertyType String -Force | Out-Null
        New-ItemProperty -LiteralPath $registry -Name UpgradePending -Value 1 -PropertyType DWord -Force | Out-Null
        try {
            Set-Startup 'Disabled'
            Stop-ManagedService
            if ($wasRunning) { Invoke-Check 'PortFree' }
            Move-Item -LiteralPath $app -Destination $backup
            Move-Item -LiteralPath $stage -Destination $app
            Invoke-Migration
            if ($wasRunning) {
                Set-Startup 'Manual'
                Start-HealthyService
            }
            Set-Startup $startMode
            Set-ItemProperty -LiteralPath $registry -Name Version -Value $version.ToString()
            Remove-ItemProperty -LiteralPath $registry -Name UpgradePending
            Write-Step "Upgrade completed. Previous bundle retained at $backup."
        } catch {
            $original = $_
            try { Set-Startup 'Disabled'; Stop-ManagedService } catch {
                Write-Step "Could not disable or stop the service: $($_.Exception.Message)"
            }
            throw "Upgrade failed: $($original.Exception.Message) Recover the application and database before starting the service. Backup: $backup"
        }
    } else {
        $null = Assert-Managed
        $state = Get-ItemProperty -LiteralPath $registry
        if ($state.PSObject.Properties['UpgradePending'] -and $state.UpgradePending) {
            throw 'A previous upgrade requires recovery before uninstalling.'
        }
        Invoke-Check 'ConfigSecure'
        Use-DataLog
        Set-ItemProperty -LiteralPath $registry -Name Status -Value 'RemovalPending'
        Set-Startup 'Disabled'
        Stop-ManagedService
        Invoke-Checked $nssm @('remove', $serviceName, 'confirm') 'Removing service'
        Remove-Item -LiteralPath $app -Recurse -Force
        Set-ItemProperty -LiteralPath $registry -Name Status -Value 'Retained'
        Write-Step "Configuration, logs, database, and upgrade backups were retained. Data: $data"
    }
    Write-Step "$Action completed."
} catch {
    $failure = $_
    if ($serviceCreated) {
        try {
            Set-Startup 'Disabled'
            Stop-ManagedService
            Invoke-Checked $nssm @('remove', $serviceName, 'confirm') 'Removing incomplete service'
        } catch {
            Write-Warning "Could not remove the incomplete service: $($_.Exception.Message)"
            if ($logPath) { Write-Step "Could not remove the incomplete service: $($_.Exception.Message)" }
        }
    }
    Write-Error -ErrorAction Continue $failure
    if ($logPath) {
        try { Write-Step "ERROR: $($failure.Exception.Message)" } catch {
            Write-Warning "Could not write installer log: $($_.Exception.Message)"
        }
    }
    exit 1
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
