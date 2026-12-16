[CmdletBinding()]
param(
    [string]$AssetsDir = (Join-Path $PSScriptRoot 'clients\dist'),
    [string]$NginxDir,
    [string]$NssmPath,
    [string]$Version,
    [string]$OutputPath,
    [Alias('h')]
    [switch]$Help
)

if ($Help) {
    @'
Usage: .\build-windows-client-installer.ps1 -NginxDir PATH [-AssetsDir PATH]
       [-NssmPath PATH] [-Version VERSION] [-OutputPath FILE] [-Help]

Package the six prebuilt client SPAs with Windows Nginx, configuration, and
the PowerShell service manager.

  -AssetsDir   Client build output (default: clients\dist).
  -NginxDir    Extracted Windows Nginx distribution containing nginx.exe and
               conf\mime.types.
  -NssmPath    Official NSSM x64 2.24-101 executable (default: nssm.exe on PATH).
  -Version     Package version (default: clients\mes.config.json mesVersion).
  -OutputPath  ZIP path (default: clients\dist\installer\mes-ai-clients-VERSION-x64.zip).
  -Help, -h    Show this help.

Build the assets first with .\build-client-assets.ps1. The output ZIP is unsigned;
existing ZIP files are never overwritten.
'@ | Write-Host
    return
}

if (-not $NginxDir) {
    throw 'NginxDir is required. Run .\build-windows-client-installer.ps1 -Help for usage.'
}

if ($PSVersionTable.PSVersion.Major -eq 5) {
    Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Management\Microsoft.PowerShell.Management.psd1" -ErrorAction Stop
    Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1" -ErrorAction Stop
}
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$clientNames = @(
    'design_time',
    'run_time',
    'erp_simulator',
    'equipment_simulator',
    'wip_client',
    'inv_client'
)
$nssmHash = 'EEE9C44C29C2BE011F1F1E43BB8C3FCA888CB81053022EC5A0060035DE16D848'

function Assert-NoReparseTree([string]$Path) {
    $items = @(Get-Item -LiteralPath $Path -Force) + @(Get-ChildItem -LiteralPath $Path -Recurse -Force)
    if ($items | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }) {
        throw "Reparse points are not allowed in package inputs: $Path"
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

$assets = (Resolve-Path -LiteralPath $AssetsDir -ErrorAction Stop).ProviderPath
$nginxSource = (Resolve-Path -LiteralPath $NginxDir -ErrorAction Stop).ProviderPath
if (-not (Test-Path -LiteralPath (Join-Path $nginxSource 'nginx.exe') -PathType Leaf) -or
    -not (Test-Path -LiteralPath (Join-Path $nginxSource 'conf\mime.types') -PathType Leaf)) {
    throw 'NginxDir must be an extracted Windows Nginx distribution containing nginx.exe and conf\mime.types.'
}
foreach ($client in $clientNames) {
    if (-not (Test-Path -LiteralPath (Join-Path $assets "$client\index.html") -PathType Leaf)) {
        throw "Built assets are missing $client\index.html. Build all clients with .\build-client-assets.ps1."
    }
}
Assert-NoReparseTree $assets
Assert-NoReparseTree $nginxSource

if (-not $NssmPath) {
    $nssm = Get-Command nssm.exe -CommandType Application -ErrorAction SilentlyContinue
    if (-not $nssm) {
        throw 'NSSM was not found on PATH. Specify -NssmPath for the official x64 2.24-101 executable.'
    }
    $NssmPath = $nssm.Source
}
$nssmSource = (Resolve-Path -LiteralPath $NssmPath -ErrorAction Stop).ProviderPath
if ((Get-FileHash -LiteralPath $nssmSource -Algorithm SHA256).Hash -ne $nssmHash) {
    throw 'NSSM must be the official x64 2.24-101-g897c7ad build with the expected SHA-256 hash.'
}

if (-not $Version) {
    $config = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'clients\mes.config.json') -Raw | ConvertFrom-Json
    $Version = [string]$config.mesVersion
}
if ($Version -notmatch '^\d+\.\d+(\.\d+){0,2}$') {
    throw "Invalid package version: $Version"
}
try {
    $null = [version]$Version
} catch [System.Management.Automation.RuntimeException] {
    throw "Invalid package version: $Version"
}

if (-not $OutputPath) {
    $outputDir = Join-Path $PSScriptRoot 'clients\dist\installer'
    if (-not (Test-Path -LiteralPath $outputDir -PathType Container)) {
        New-Item -ItemType Directory -Path $outputDir -Force | Out-Null
    }
    $OutputPath = Join-Path $outputDir "mes-ai-clients-$Version-x64.zip"
}
$output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
if ([IO.Path]::GetExtension($output) -ine '.zip') { throw 'OutputPath must end in .zip.' }
if (Test-Path -LiteralPath $output) { throw "Output already exists: $output" }
if (-not (Test-Path -LiteralPath (Split-Path -Parent $output) -PathType Container)) {
    throw "Output directory does not exist: $(Split-Path -Parent $output)"
}

$stage = Join-Path ([IO.Path]::GetTempPath()) ('mes-clients-package-' + [guid]::NewGuid())
try {
    $nginxStage = Join-Path $stage 'nginx'
    Copy-DirectoryContents $nginxSource $nginxStage

    $html = Join-Path $nginxStage 'html'
    if (Test-Path -LiteralPath $html) {
        Remove-Item -LiteralPath $html -Recurse -Force
    }
    New-Item -ItemType Directory -Path $html | Out-Null
    foreach ($client in $clientNames) {
        Copy-DirectoryContents (Join-Path $assets $client) (Join-Path $html $client)
    }

    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'clients\nginx-windows.conf') `
        -Destination (Join-Path $nginxStage 'conf\nginx.conf') -Force
    foreach ($directory in @(
        (Join-Path $nginxStage 'logs'),
        (Join-Path $nginxStage 'temp')
    )) {
        if (Test-Path -LiteralPath $directory) {
            Remove-Item -LiteralPath $directory -Recurse -Force
        }
    }
    $runtimeDirs = @(
        (Join-Path $nginxStage 'logs'),
        (Join-Path $nginxStage 'temp\client_body'),
        (Join-Path $nginxStage 'temp\proxy')
    )
    foreach ($directory in $runtimeDirs) {
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
        [IO.File]::WriteAllText((Join-Path $directory '.package-placeholder'), '')
    }

    $prefix = ($nginxStage.TrimEnd('\') + '\').Replace('\', '/')
    $nginxOutput = & (Join-Path $nginxStage 'nginx.exe') -p $prefix -c conf/nginx.conf -t 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "Nginx configuration validation failed:`r`n$($nginxOutput -join [Environment]::NewLine)"
    }
    foreach ($file in @('error.log', 'access.log')) {
        $logFile = Join-Path (Join-Path $nginxStage 'logs') $file
        if (Test-Path -LiteralPath $logFile -PathType Leaf) {
            Remove-Item -LiteralPath $logFile -Force
        }
    }

    Copy-Item -LiteralPath $nssmSource -Destination (Join-Path $stage 'nssm.exe')
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'clients\installer\manage-clients.ps1') -Destination $stage
    [IO.File]::WriteAllText((Join-Path $stage 'version.txt'), $Version, [Text.Encoding]::ASCII)
    $files = @(Get-ChildItem -LiteralPath $stage -File -Recurse | Sort-Object FullName)
    $manifest = foreach ($file in $files) {
        $relative = $file.FullName.Substring($stage.TrimEnd('\').Length + 1)
        if ($relative -match '[\r\n]') { throw "Unsupported package path: $relative" }
        "$((Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash) $relative"
    }
    [IO.File]::WriteAllLines((Join-Path $stage 'manifest.txt'), [string[]]$manifest, [Text.Encoding]::UTF8)

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::CreateFromDirectory(
        $stage, $output, [IO.Compression.CompressionLevel]::Optimal, $false
    )
    Write-Host "Package created: $output"
} finally {
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
}
