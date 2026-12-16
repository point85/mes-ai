[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('Validate', 'Install', 'Uninstall', 'Start', 'Stop', 'Restart', 'Status')]
    [string]$Action,
    [Alias('h')]
    [switch]$Help
)

if ($Help -or (-not $Action -and $PSBoundParameters.Count -eq 0)) {
    @'
Usage: .\manage-clients.ps1 ACTION
       .\manage-clients.ps1 -Help

Actions:
  Validate   Verify package contents and hashes.
  Install    Install and start the MES AI Clients Windows service.
  Uninstall  Remove the service and application files, retaining configuration
             and logs under %ProgramData%\MES AI Clients.
  Start      Start the service.
  Stop       Stop the service.
  Restart    Restart the service.
  Status     Show the service status.

Run Install, Uninstall, Start, Stop, and Restart from an elevated PowerShell
session. Install refuses to overwrite an existing service or application folder.
'@ | Write-Host
    return
}
if (-not $Action) {
    throw 'An action is required. Run .\manage-clients.ps1 -Help for usage.'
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
$clientMap = @{
    'dt-client' = @{ Directory = 'design_time'; Port = 4173; Label = 'Design-Time Client'; ServiceName = 'MesAI-DesignTimeClient' }
    'rt-client' = @{ Directory = 'run_time'; Port = 4176; Label = 'Run-Time Client'; ServiceName = 'MesAI-RunTimeClient' }
    'erp-sim' = @{ Directory = 'erp_simulator'; Port = 4174; Label = 'ERP Simulator'; ServiceName = 'MesAI-ErpSimulator' }
    'equipment-sim' = @{ Directory = 'equipment_simulator'; Port = 4175; Label = 'Equipment Simulator'; ServiceName = 'MesAI-EquipmentSimulator' }
    'wip-client' = @{ Directory = 'wip_client'; Port = 4177; Label = 'WIP Client'; ServiceName = 'MesAI-WipClient' }
    'inv-client' = @{ Directory = 'inv_client'; Port = 4178; Label = 'Inventory Client'; ServiceName = 'MesAI-InventoryClient' }
}
$clientOrder = @('dt-client', 'erp-sim', 'equipment-sim', 'rt-client', 'wip-client', 'inv-client')
$clientMetadataPath = Join-Path $package 'client.json'
$packageClientKey = ''
if (Test-Path -LiteralPath $clientMetadataPath) {
    $metadataItem = Get-Item -LiteralPath $clientMetadataPath -Force
    if ($metadataItem.PSIsContainer -or ($metadataItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Invalid client package metadata file: $clientMetadataPath"
    }
    $packageClientKey = [string](Get-Content -LiteralPath $clientMetadataPath -Raw | ConvertFrom-Json).Client
    if (-not $clientMap.ContainsKey($packageClientKey)) {
        throw "Unknown client in package metadata: $packageClientKey"
    }
}
$packageClients = @()
if ($packageClientKey) {
    $packageClients = @($clientMap[$packageClientKey])
} else {
    foreach ($clientKey in $clientOrder) {
        $packageClients += $clientMap[$clientKey]
    }
}
$appRoot = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'MES AI Clients'
$dataRoot = Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'MES AI Clients'
$app = if ($packageClientKey) { Join-Path $appRoot $clientMap[$packageClientKey].Directory } else { $appRoot }
$nginxRoot = Join-Path $app 'nginx'
$nginxExe = Join-Path $nginxRoot 'nginx.exe'
$nssmPath = Join-Path $app 'nssm.exe'
$data = if ($packageClientKey) { Join-Path $dataRoot $clientMap[$packageClientKey].Directory } else { $dataRoot }
$configPath = Join-Path $data 'nginx.conf'
$mimeTypesPath = Join-Path $data 'mime.types'
$logs = Join-Path $data 'logs'
$serviceName = if ($packageClientKey) { $clientMap[$packageClientKey].ServiceName } else { 'MesAIClients' }
$displayName = if ($packageClientKey) { "MES AI $($clientMap[$packageClientKey].Label)" } else { 'MES AI Clients' }
$nssmHash = 'EEE9C44C29C2BE011F1F1E43BB8C3FCA888CB81053022EC5A0060035DE16D848'
$icaclsPath = Join-Path $env:SystemRoot 'System32\icacls.exe'

function Assert-NoReparse([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Reparse points are not allowed: $Path"
    }
}

function Assert-NoReparseTree([string]$Path) {
    Assert-NoReparse $Path
    foreach ($item in Get-ChildItem -LiteralPath $Path -Recurse -Force) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "Reparse points are not allowed: $($item.FullName)"
        }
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
        $relative = $Matches[2]
        if ([IO.Path]::IsPathRooted($relative) -or
            $relative -match '(^|[\\/])\.\.?([\\/]|$)' -or
            $relative.Contains(':') -or $expected.ContainsKey($relative)) {
            throw "Invalid package path: $relative"
        }
        $expected[$relative] = $Matches[1]
    }
    $requiredFiles = @(
        'manage-clients.ps1', 'version.txt', 'nssm.exe',
        'nginx\nginx.exe', 'nginx\conf\nginx.conf', 'nginx\conf\mime.types'
    )
    foreach ($client in $packageClients) {
        $requiredFiles += "nginx\html\$($client.Directory)\index.html"
    }
    if ($packageClientKey) { $requiredFiles += 'client.json' }
    foreach ($required in $requiredFiles) {
        if (-not $expected.ContainsKey($required)) {
            throw "Package manifest is missing $required"
        }
    }
    foreach ($item in Get-ChildItem -LiteralPath $package -Recurse -Force) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "Package contains a reparse point: $($item.FullName)"
        }
        if ($item.PSIsContainer) { continue }
        $relative = $item.FullName.Substring($package.TrimEnd('\').Length + 1)
        if ($relative -eq 'manifest.txt') { continue }
        if (-not $expected.ContainsKey($relative) -or
            (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash -ine $expected[$relative]) {
            throw "Package hash mismatch or unexpected file: $relative"
        }
        $expected.Remove($relative)
    }
    if ($expected.Count -ne 0) {
        throw "Package is missing files: $($expected.Keys -join ', ')"
    }
    if ((Get-FileHash -LiteralPath (Join-Path $package 'nssm.exe') -Algorithm SHA256).Hash -ne $nssmHash) {
        throw 'NSSM does not match the supported official build.'
    }
    $version = [IO.File]::ReadAllText((Join-Path $package 'version.txt')).Trim()
    if ($version -notmatch '^\d+\.\d+(\.\d+){0,2}$') {
        throw 'Invalid package version.'
    }
}

function Assert-Admin {
    $principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'This action requires Administrator privileges. Re-run from an elevated PowerShell session.'
    }
}

function Invoke-Nssm([string[]]$Arguments) {
    & $script:nssmPath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "NSSM command failed with exit code ${LASTEXITCODE}: $($Arguments -join ' ')"
    }
}

function Get-ServiceInfo {
    Get-CimInstance Win32_Service -Filter "Name='$serviceName'"
}

function Start-ManagedService {
    $service = Get-Service -Name $serviceName -ErrorAction Stop
    $service.Start()
    $deadline = (Get-Date).AddSeconds(30)
    do {
        Start-Sleep -Seconds 1
        $service = Get-Service -Name $serviceName -ErrorAction Stop
        if ($service.Status -eq 'Running') { return }
    } while ((Get-Date) -lt $deadline)
    throw "Service '$serviceName' did not reach Running within 30 seconds (status: $($service.Status)). Review $logs\nginx-stderr.log and nginx\logs\error.log."
}

function Assert-ManagedService {
    $service = Get-ServiceInfo
    if (-not $service) { throw "Service '$serviceName' is not installed." }
    if (-not (Test-Path -LiteralPath $nssmPath -PathType Leaf) -or
        $service.PathName.Trim('"') -ine $nssmPath -or
        (Get-FileHash -LiteralPath $nssmPath -Algorithm SHA256).Hash -ne $nssmHash) {
        throw "Service '$serviceName' does not use this package's NSSM executable."
    }
    Assert-NoReparseTree $app
    return $service
}

function Set-LocalServiceAccess([string]$Path, [string]$Rights) {
    & $icaclsPath $Path /grant "*S-1-5-19:(OI)(CI)$Rights" /T /C | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Could not set Local Service permissions on $Path (icacls exit code $LASTEXITCODE)."
    }
}

function Copy-DirectoryContents([string]$Source, [string]$Destination) {
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    foreach ($item in Get-ChildItem -LiteralPath $Source -Force) {
        $target = Join-Path $Destination $item.Name
        if ($item.PSIsContainer) {
            Copy-DirectoryContents $item.FullName $target
        } else {
            Copy-Item -LiteralPath $item.FullName -Destination $target
        }
    }
}

switch ($Action) {
    'Validate' {
        Test-Package
        Write-Host 'Package contents and hashes are valid.'
        return
    }
    'Status' {
        $service = Get-Service -Name $serviceName -ErrorAction SilentlyContinue
        if (-not $service) {
            Write-Host "Service: $serviceName (not installed)"
        } else {
            Write-Host "Service: $serviceName ($($service.Status))"
        }
        return
    }
    'Install' {
        Assert-Admin
        Test-Package
        if (Get-ServiceInfo) { throw "Service '$serviceName' already exists; refusing to replace it." }
        if (Test-Path -LiteralPath $app) { throw "Application directory already exists: $app" }

        New-Item -ItemType Directory -Path $app -ErrorAction Stop | Out-Null
        $appCreated = $true
        $serviceCreated = $false
        try {
            Copy-DirectoryContents (Join-Path $package 'nginx') $nginxRoot
            Copy-Item -LiteralPath (Join-Path $package 'nssm.exe') -Destination $nssmPath
            if (Test-Path -LiteralPath $data) {
                Assert-NoReparse $data
                if (-not (Get-Item -LiteralPath $data -Force).PSIsContainer) {
                    throw "Configuration directory path is not a directory: $data"
                }
            } else {
                New-Item -ItemType Directory -Path $data | Out-Null
            }
            if (Test-Path -LiteralPath $logs) {
                Assert-NoReparse $logs
                if (-not (Get-Item -LiteralPath $logs -Force).PSIsContainer) {
                    throw "Log directory path is not a directory: $logs"
                }
            } else {
                New-Item -ItemType Directory -Path $logs | Out-Null
            }
            foreach ($path in @(
                (Join-Path $nginxRoot 'logs'),
                (Join-Path $nginxRoot 'temp'),
                (Join-Path $nginxRoot 'temp\client_body'),
                (Join-Path $nginxRoot 'temp\proxy')
            )) {
                New-Item -ItemType Directory -Path $path -Force | Out-Null
            }
            $configItem = Get-Item -LiteralPath $configPath -Force -ErrorAction SilentlyContinue
            if ($configItem -and ($configItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw "Reparse points are not allowed: $configPath"
            }
            if (-not $configItem) {
                Copy-Item -LiteralPath (Join-Path $package 'nginx\conf\nginx.conf') -Destination $configPath
            } elseif ($configItem.PSIsContainer) {
                throw "Configuration path is not a file: $configPath"
            }
            $mimeTypesItem = Get-Item -LiteralPath $mimeTypesPath -Force -ErrorAction SilentlyContinue
            if ($mimeTypesItem -and ($mimeTypesItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw "Reparse points are not allowed: $mimeTypesPath"
            }
            if (-not $mimeTypesItem) {
                Copy-Item -LiteralPath (Join-Path $package 'nginx\conf\mime.types') -Destination $mimeTypesPath
            } elseif ($mimeTypesItem.PSIsContainer) {
                throw "MIME types path is not a file: $mimeTypesPath"
            }

            Set-LocalServiceAccess $app 'RX'
            Set-LocalServiceAccess $data 'RX'
            Set-LocalServiceAccess $logs 'M'
            Set-LocalServiceAccess (Join-Path $nginxRoot 'logs') 'M'
            Set-LocalServiceAccess (Join-Path $nginxRoot 'temp') 'M'
            & $icaclsPath $configPath /grant '*S-1-5-19:R' | Out-Null
            if ($LASTEXITCODE -ne 0) { throw "Could not grant Local Service read access to $configPath." }

            $prefix = ($nginxRoot.TrimEnd('\') + '\').Replace('\', '/')
            $configArg = $configPath.Replace('\', '/')
            $nginxOutput = & $nginxExe -p $prefix -c $configArg -t 2>&1
            if ($LASTEXITCODE -ne 0) {
                throw "Nginx configuration validation failed:`r`n$($nginxOutput -join [Environment]::NewLine)"
            }

            $script:nssmPath = $nssmPath
            Invoke-Nssm @('install', $serviceName, $nginxExe)
            $serviceCreated = $true
            Invoke-Nssm @('set', $serviceName, 'AppDirectory', $nginxRoot)
            Invoke-Nssm @('set', $serviceName, 'AppParameters', "-p `"$prefix`" -c `"$configArg`"")
            Invoke-Nssm @('set', $serviceName, 'DisplayName', $displayName)
            Invoke-Nssm @('set', $serviceName, 'Description', "$displayName served by Nginx")
            Invoke-Nssm @('set', $serviceName, 'ObjectName', 'NT AUTHORITY\LocalService')
            Invoke-Nssm @('set', $serviceName, 'Start', 'SERVICE_AUTO_START')
            Invoke-Nssm @('set', $serviceName, 'AppExit', 'Default', 'Restart')
            Invoke-Nssm @('set', $serviceName, 'AppRestartDelay', '5000')
            Invoke-Nssm @('set', $serviceName, 'AppStdout', (Join-Path $logs 'nginx-stdout.log'))
            Invoke-Nssm @('set', $serviceName, 'AppStderr', (Join-Path $logs 'nginx-stderr.log'))
            Invoke-Nssm @('set', $serviceName, 'AppRotateFiles', '1')
            Invoke-Nssm @('set', $serviceName, 'AppRotateOnline', '1')
            Invoke-Nssm @('set', $serviceName, 'AppRotateSeconds', '86400')
            Invoke-Nssm @('set', $serviceName, 'AppRotateBytes', '10485760')
            Start-ManagedService
            Write-Host "$displayName installed and running."
            foreach ($client in $packageClients) {
                Write-Host "$($client.Label): http://localhost:$($client.Port)"
            }
            Write-Host "Configuration: $configPath"
            Write-Host "Logs: $logs"
        } catch {
            $failure = $_
            $cleanupErrors = [Collections.Generic.List[string]]::new()
            if ($serviceCreated) {
                try {
                    $currentService = Get-Service -Name $serviceName -ErrorAction SilentlyContinue
                    if ($currentService -and $currentService.Status -eq 'Running') {
                        Invoke-Nssm @('stop', $serviceName, 'confirm')
                    }
                } catch {
                    $cleanupErrors.Add($_.Exception.Message)
                }
                try {
                    $script:nssmPath = $nssmPath
                    Invoke-Nssm @('remove', $serviceName, 'confirm')
                } catch {
                    $cleanupErrors.Add($_.Exception.Message)
                }
            }
            if ($appCreated -and -not (Get-ServiceInfo) -and (Test-Path -LiteralPath $app)) {
                try {
                    Assert-NoReparseTree $app
                    Remove-Item -LiteralPath $app -Recurse -Force
                } catch {
                    $cleanupErrors.Add($_.Exception.Message)
                }
            }
            if ($cleanupErrors.Count -gt 0) {
                throw "Install failed: $failure Cleanup also failed: $($cleanupErrors -join '; ')"
            }
            throw "Install failed: $failure"
        }
        return
    }
    'Uninstall' {
        Assert-Admin
        $service = Assert-ManagedService
        $script:nssmPath = $nssmPath
        if ($service.State -eq 'Running') {
            Invoke-Nssm @('stop', $serviceName, 'confirm')
        }
        Invoke-Nssm @('remove', $serviceName, 'confirm')
        $deadline = (Get-Date).AddSeconds(30)
        do {
            Start-Sleep -Seconds 1
            $service = Get-ServiceInfo
            if (-not $service) { break }
        } while ((Get-Date) -lt $deadline)
        if ($service) { throw "Service '$serviceName' is still registered; application files were retained." }
        Assert-NoReparseTree $app
        $archiveId = [guid]::NewGuid().ToString('N')
        foreach ($logFile in Get-ChildItem -LiteralPath (Join-Path $nginxRoot 'logs') -File -Filter '*.log' -Force) {
            Copy-Item -LiteralPath $logFile.FullName `
                -Destination (Join-Path $logs "nginx-$archiveId-$($logFile.Name)")
        }
        Remove-Item -LiteralPath $app -Recurse -Force
        Write-Host "$displayName service and application files removed."
        Write-Host "Configuration and logs retained at $data"
        return
    }
    { $_ -in @('Start', 'Stop', 'Restart') } {
        Assert-Admin
        $service = Assert-ManagedService
        $script:nssmPath = $nssmPath
        $verb = $Action.ToLowerInvariant()
        if ($Action -eq 'Start') {
            Start-ManagedService
        } else {
            Invoke-Nssm @($verb, $serviceName)
        }
        Write-Host "MES AI Clients service $verb command completed."
        return
    }
}
