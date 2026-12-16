[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$Client = '',
    [ValidateSet('unit', 'lot')]
    [string]$Tracking = 'unit',
    [string]$OutputPath,
    [Alias('h')]
    [switch]$Help
)

function Show-Help {
    @'
Usage: .\build-windows-client-zip.ps1 <Client>
       [-Tracking unit|lot] [-OutputPath FILE] [-Help]

Build a Windows service ZIP for one client. Client is required:
  dt-client | rt-client | erp-sim | equipment-sim | wip-client | inv-client

The script checks Node.js, runs npm ci if Vite is missing, builds the selected
client, and packages its assets with Nginx, configuration, NSSM, and the
PowerShell service manager.

  -Tracking   WIP default tracking mode (default: unit).
  -OutputPath ZIP destination (default: clients\dist\installer\mes-ai-client-CLIENT-VERSION-x64.zip).
  -Help, -h   Display this help without building.

nginx.exe and the official NSSM x64 2.24-101 executable must be on PATH.
Supported Node.js: 20.19.x or 22.12 and newer. The output ZIP is unsigned;
existing ZIP files are never overwritten.
'@ | Write-Host
}

if ($Help -or -not $Client) {
    Show-Help
    return
}

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$clientMap = @{
    'dt-client' = @{ Directory = 'design_time'; Port = 4173; Label = 'Design-Time Client'; ServiceName = 'MesAI-DesignTimeClient' }
    'rt-client' = @{ Directory = 'run_time'; Port = 4176; Label = 'Run-Time Client'; ServiceName = 'MesAI-RunTimeClient' }
    'erp-sim' = @{ Directory = 'erp_simulator'; Port = 4174; Label = 'ERP Simulator'; ServiceName = 'MesAI-ErpSimulator' }
    'equipment-sim' = @{ Directory = 'equipment_simulator'; Port = 4175; Label = 'Equipment Simulator'; ServiceName = 'MesAI-EquipmentSimulator' }
    'wip-client' = @{ Directory = 'wip_client'; Port = 4177; Label = 'WIP Client'; ServiceName = 'MesAI-WipClient' }
    'inv-client' = @{ Directory = 'inv_client'; Port = 4178; Label = 'Inventory Client'; ServiceName = 'MesAI-InventoryClient' }
}
$clientKey = $Client.ToLowerInvariant()
if (-not $clientMap.ContainsKey($clientKey)) {
    throw "Unknown client '$Client'. Valid values: $($clientMap.Keys -join ', ')."
}
$clientInfo = $clientMap[$clientKey]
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

function Find-Node {
    $found = Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue
    if ($found) { return $found.Source }
    foreach ($candidate in @(
        "$env:ProgramFiles\nodejs\node.exe",
        "${env:ProgramFiles(x86)}\nodejs\node.exe",
        "$env:APPDATA\nvm\v*\node.exe"
    )) {
        $resolved = Resolve-Path -Path $candidate -ErrorAction SilentlyContinue
        if ($resolved) { return $resolved.Path }
    }
    return $null
}

function New-NginxConfig {
    $webSocketLocation = ''
    if ($clientKey -eq 'rt-client') {
        $webSocketLocation = @'
        location = /api/v1/events/ws {
            proxy_pass http://127.0.0.1:8082;
            proxy_http_version 1.1;
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
            proxy_set_header Upgrade $http_upgrade;
            proxy_set_header Connection "upgrade";
            proxy_read_timeout 120s;
        }

'@
    }
    return @"
worker_processes 1;
error_log logs/error.log warn;
pid logs/nginx.pid;

events {
    worker_connections 1024;
}

http {
    include mime.types;
    default_type application/octet-stream;
    sendfile on;
    keepalive_timeout 65;
    client_body_temp_path temp/client_body;
    proxy_temp_path temp/proxy;
    access_log logs/access.log;

    server {
        listen $($clientInfo.Port);
        server_name _;
        root html/$($clientInfo.Directory);
        index index.html;
        add_header X-Frame-Options SAMEORIGIN;
        add_header X-Content-Type-Options nosniff;
        add_header Referrer-Policy strict-origin-when-cross-origin;

$webSocketLocation        location /api/ {
            proxy_pass http://127.0.0.1:8082;
            proxy_set_header Host `$host;
            proxy_set_header X-Real-IP `$remote_addr;
            proxy_set_header X-Forwarded-For `$proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto `$scheme;
        }

        location = /health {
            proxy_pass http://127.0.0.1:8082/health;
            proxy_set_header Host `$host;
            proxy_set_header X-Real-IP `$remote_addr;
            proxy_set_header X-Forwarded-For `$proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto `$scheme;
        }

        location / {
            try_files `$uri `$uri/ /index.html;
        }
    }
}
"@
}

$nodeExe = Find-Node
if (-not $nodeExe) {
    throw 'Node.js was not found. Install Node.js 20.19.x or 22.12+ from https://nodejs.org, then rerun this script.'
}
$nodeOutput = & $nodeExe --version 2>&1
if ($LASTEXITCODE -ne 0 -or $nodeOutput -notmatch '^v?(\d+)\.(\d+)\.(\d+)') {
    throw "Could not determine the installed Node.js version: $nodeOutput"
}
$nodeMajor = [int]$Matches[1]
$nodeMinor = [int]$Matches[2]
if (($nodeMajor -eq 20 -and $nodeMinor -lt 19) -or
    ($nodeMajor -lt 20) -or
    ($nodeMajor -eq 21) -or
    ($nodeMajor -eq 22 -and $nodeMinor -lt 12)) {
    throw "Node.js $nodeOutput is unsupported. Install Node.js 20.19.x or 22.12+."
}
$npm = Get-Command npm.cmd -CommandType Application -ErrorAction SilentlyContinue
if (-not $npm) {
    throw 'npm.cmd was not found. Install Node.js with npm and verify that its directory is on PATH.'
}

$nginxCommand = Get-Command nginx.exe -CommandType Application -ErrorAction SilentlyContinue
if (-not $nginxCommand) {
    throw 'nginx.exe was not found on PATH. Add the extracted Windows Nginx directory to PATH, then rerun the script.'
}
$nginxSource = Split-Path -Parent $nginxCommand.Source
if (-not (Test-Path -LiteralPath (Join-Path $nginxSource 'nginx.exe') -PathType Leaf) -or
    -not (Test-Path -LiteralPath (Join-Path $nginxSource 'conf\mime.types') -PathType Leaf)) {
    throw "The Nginx directory on PATH must contain conf\mime.types: $nginxSource"
}
Assert-NoReparseTree $nginxSource

$nssmCommand = Get-Command nssm.exe -CommandType Application -ErrorAction SilentlyContinue
if (-not $nssmCommand) {
    throw 'nssm.exe was not found on PATH. Add the official NSSM x64 2.24-101 directory to PATH, then rerun the script.'
}
$nssmSource = $nssmCommand.Source
if ((Get-FileHash -LiteralPath $nssmSource -Algorithm SHA256).Hash -ne $nssmHash) {
    throw 'NSSM must be the official x64 2.24-101-g897c7ad build with the expected SHA-256 hash.'
}

$clientDir = Join-Path $PSScriptRoot "clients\$($clientInfo.Directory)"
$packageJsonPath = Join-Path $clientDir 'package.json'
$lockFilePath = Join-Path $clientDir 'package-lock.json'
if (-not (Test-Path -LiteralPath $packageJsonPath -PathType Leaf) -or
    -not (Test-Path -LiteralPath $lockFilePath -PathType Leaf)) {
    throw "Client sources or package-lock.json are missing: $clientDir"
}
$viteBin = Join-Path $clientDir 'node_modules\vite\bin\vite.js'
if (-not (Test-Path -LiteralPath $viteBin -PathType Leaf)) {
    Write-Host "Installing locked npm dependencies for $clientKey..."
    Push-Location $clientDir
    try {
        & $npm.Source ci
        if ($LASTEXITCODE -ne 0) { throw "npm ci failed for $clientKey (exit code $LASTEXITCODE)." }
    } finally {
        Pop-Location
    }
}
if (-not (Test-Path -LiteralPath $viteBin -PathType Leaf)) {
    throw "Vite was not installed for $clientKey. Check npm ci output in $clientDir."
}

$config = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'clients\mes.config.json') -Raw | ConvertFrom-Json
$version = [string]$config.mesVersion
if ($version -notmatch '^\d+\.\d+(\.\d+){0,2}$') { throw "Invalid package version: $version" }

if (-not $OutputPath) {
    $outputDir = Join-Path $PSScriptRoot 'clients\dist\installer'
    if (-not (Test-Path -LiteralPath $outputDir -PathType Container)) {
        New-Item -ItemType Directory -Path $outputDir -Force | Out-Null
    }
    $OutputPath = Join-Path $outputDir "mes-ai-client-$clientKey-$version-x64.zip"
}
$output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
if ([IO.Path]::GetExtension($output) -ine '.zip') { throw 'OutputPath must end in .zip.' }
if (Test-Path -LiteralPath $output) { throw "Output already exists: $output" }
if (-not (Test-Path -LiteralPath (Split-Path -Parent $output) -PathType Container)) {
    throw "Output directory does not exist: $(Split-Path -Parent $output)"
}

$stage = Join-Path ([IO.Path]::GetTempPath()) ('mes-client-package-' + [guid]::NewGuid())
$previousTracking = $env:WIP_TRACKING
try {
    New-Item -ItemType Directory -Path $stage | Out-Null
    $assetOutput = Join-Path $stage 'built-assets'
    New-Item -ItemType Directory -Path $assetOutput | Out-Null
    $env:WIP_TRACKING = $Tracking
    Write-Host "Building $clientKey assets with Node.js $nodeOutput..."
    Push-Location $clientDir
    try {
        & $npm.Source run build -- --outDir $assetOutput --emptyOutDir
        if ($LASTEXITCODE -ne 0) { throw "Build failed for $clientKey (exit code $LASTEXITCODE)." }
    } finally {
        Pop-Location
    }
    if (-not (Test-Path -LiteralPath (Join-Path $assetOutput 'index.html') -PathType Leaf)) {
        throw "The $clientKey build did not produce index.html."
    }
    Assert-NoReparseTree $assetOutput

    $nginxStage = Join-Path $stage 'nginx'
    Copy-DirectoryContents $nginxSource $nginxStage
    $html = Join-Path $nginxStage 'html'
    if (Test-Path -LiteralPath $html) { Remove-Item -LiteralPath $html -Recurse -Force }
    Copy-DirectoryContents $assetOutput (Join-Path $html $clientInfo.Directory)
    Remove-Item -LiteralPath $assetOutput -Recurse -Force

    $nginxConfig = New-NginxConfig
    [IO.File]::WriteAllText(
        (Join-Path $nginxStage 'conf\nginx.conf'),
        $nginxConfig,
        [Text.UTF8Encoding]::new($false)
    )
    foreach ($directory in @(
        (Join-Path $nginxStage 'logs'),
        (Join-Path $nginxStage 'temp')
    )) {
        if (Test-Path -LiteralPath $directory) {
            Remove-Item -LiteralPath $directory -Recurse -Force
        }
    }
    foreach ($directory in @(
        (Join-Path $nginxStage 'logs'),
        (Join-Path $nginxStage 'temp\client_body'),
        (Join-Path $nginxStage 'temp\proxy')
    )) {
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
        if (Test-Path -LiteralPath $logFile -PathType Leaf) { Remove-Item -LiteralPath $logFile -Force }
    }

    [IO.File]::WriteAllText(
        (Join-Path $stage 'client.json'),
        (@{ Client = $clientKey } | ConvertTo-Json),
        [Text.UTF8Encoding]::new($false)
    )
    Copy-Item -LiteralPath $nssmSource -Destination (Join-Path $stage 'nssm.exe')
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'clients\installer\manage-clients.ps1') -Destination $stage
    [IO.File]::WriteAllText((Join-Path $stage 'version.txt'), $version, [Text.Encoding]::ASCII)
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
    if ($null -eq $previousTracking) {
        Remove-Item Env:WIP_TRACKING -ErrorAction SilentlyContinue
    } else {
        $env:WIP_TRACKING = $previousTracking
    }
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
}
