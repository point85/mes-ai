param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('PortFree', 'Healthy', 'ConfigSecure')]
    [string]$Check,
    [int]$Port = 8082,
    [int]$TimeoutSeconds = 60,
    [string]$ConfigDir
)

if ($PSVersionTable.PSVersion.Major -eq 5) {
    Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Management\Microsoft.PowerShell.Management.psd1" -ErrorAction Stop
    Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Security\Microsoft.PowerShell.Security.psd1" -ErrorAction Stop
}
$ErrorActionPreference = 'Stop'

if ($Check -eq 'ConfigSecure') {
    if (-not $ConfigDir) { throw 'ConfigDir is required.' }
    $paths = @(
        $ConfigDir,
        (Join-Path $ConfigDir '.env'),
        (Join-Path $ConfigDir 'logs'),
        (Join-Path $ConfigDir 'plugins'),
        (Join-Path $ConfigDir 'plugins\user')
    )
    foreach ($path in $paths) {
        $item = Get-Item -LiteralPath $path -Force
        if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            throw "A protected configuration path is a reparse point: $path"
        }
    }

    $admins = 'S-1-5-32-544'
    $system = 'S-1-5-18'
    $service = 'S-1-5-19'
    $readRights = [long]([System.Security.AccessControl.FileSystemRights]::ReadAndExecute -bor
        [System.Security.AccessControl.FileSystemRights]::Synchronize)
    foreach ($path in @($ConfigDir, (Join-Path $ConfigDir '.env'))) {
        $acl = Get-Acl -LiteralPath $path
        $owner = ([System.Security.Principal.NTAccount]::new($acl.Owner)).Translate(
            [System.Security.Principal.SecurityIdentifier]).Value
        if ($owner -notin @($admins, $system)) {
            throw "A protected configuration path has an untrusted owner: $path"
        }
        $serviceRead = $false
        foreach ($rule in $acl.Access) {
            $sid = $rule.IdentityReference.Translate(
                [System.Security.Principal.SecurityIdentifier]).Value
            if ($rule.AccessControlType -eq [System.Security.AccessControl.AccessControlType]::Deny) {
                if ($sid -in @($admins, $system, $service)) {
                    throw "A required account is denied access to $path"
                }
                continue
            }
            if ($sid -in @($admins, $system)) { continue }
            if ($sid -ne $service -or (([long]$rule.FileSystemRights -band (-bnot $readRights)) -ne 0)) {
                throw "A protected configuration path grants unexpected access: $path"
            }
            if (($rule.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::Read) -eq
                [System.Security.AccessControl.FileSystemRights]::Read) {
                $serviceRead = $true
            }
        }
        if (-not $serviceRead) { throw "Local Service cannot read $path" }
    }
    exit 0
}

if ($Check -eq 'PortFree') {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Any, $Port)
    $listener.ExclusiveAddressUse = $true
    try {
        $listener.Start()
    }
    catch [System.Net.Sockets.SocketException] {
        Write-Error "Port $Port is not available: $($_.Exception.Message)"
        exit 1
    }
    finally {
        $listener.Stop()
    }
    exit 0
}

$deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
$lastError = 'No response received.'
do {
    try {
        $request = [System.Net.WebRequest]::Create("http://127.0.0.1:$Port/health")
        $request.Proxy = $null
        $request.Timeout = 2000
        $request.ReadWriteTimeout = 2000
        $response = $request.GetResponse()
        try {
            $reader = [System.IO.StreamReader]::new($response.GetResponseStream())
            try {
                $health = $reader.ReadToEnd() | ConvertFrom-Json
            }
            finally {
                $reader.Dispose()
            }
        }
        finally {
            $response.Dispose()
        }
        if ($health.status -eq 'ok') { exit 0 }
        $lastError = 'The health endpoint did not report status ok.'
    }
    catch [System.Net.WebException] {
        $lastError = $_.Exception.Message
    }
    Start-Sleep -Seconds 1
} while ([DateTime]::UtcNow -lt $deadline)

Write-Error "Server health check failed: $lastError"
exit 1
