[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$BundleDir,
    [Parameter(Mandatory = $true)]
    [string]$NssmPath,
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^\d+\.\d+(\.\d+){0,2}$')]
    [string]$Version,
    [Parameter(Mandatory = $true)]
    [string]$OutputPath
)

if ($PSVersionTable.PSVersion.Major -eq 5) {
    Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Management\Microsoft.PowerShell.Management.psd1" -ErrorAction Stop
    Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1" -ErrorAction Stop
}
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$bundle = (Resolve-Path -LiteralPath $BundleDir).ProviderPath
$nssm = (Resolve-Path -LiteralPath $NssmPath).ProviderPath
$output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
if ([IO.Path]::GetExtension($output) -ine '.zip') { throw 'OutputPath must end in .zip.' }
if (Test-Path -LiteralPath $output) { throw "Output already exists: $output" }
if (-not (Test-Path -LiteralPath (Split-Path -Parent $output) -PathType Container)) {
    throw "Output directory does not exist: $(Split-Path -Parent $output)"
}
foreach ($required in @('mes-server.exe', '_internal\alembic.ini', '_internal\alembic\env.pyc', '_internal\alembic\versions', '_internal\plugins\system')) {
    if (-not (Test-Path -LiteralPath (Join-Path $bundle $required))) {
        throw "Bundle is missing $required"
    }
    if (Test-Path -LiteralPath (Join-Path $bundle 'nssm.exe')) {
        throw 'The server bundle must not contain nssm.exe; it is packaged separately.'
    }
}
if ((Get-FileHash -LiteralPath $nssm -Algorithm SHA256).Hash -ne
    'EEE9C44C29C2BE011F1F1E43BB8C3FCA888CB81053022EC5A0060035DE16D848') {
    throw 'NSSM must be the official x64 2.24-101-g897c7ad build with the expected SHA-256 hash.'
}
$items = @(Get-Item -LiteralPath $bundle -Force) + @(Get-ChildItem -LiteralPath $bundle -Recurse -Force)
if ($items | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }) {
    throw 'The server bundle must not contain reparse points.'
}

$stage = Join-Path ([IO.Path]::GetTempPath()) ('mes-cli-package-' + [guid]::NewGuid())
try {
    New-Item -ItemType Directory -Path $stage -ErrorAction Stop | Out-Null
    Copy-Item -LiteralPath $bundle -Destination (Join-Path $stage 'bundle') -Recurse -Force
    Copy-Item -LiteralPath $nssm -Destination (Join-Path $stage 'nssm.exe')
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'manage-server.ps1') -Destination $stage
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'check-server.ps1') -Destination $stage
    [IO.File]::WriteAllText((Join-Path $stage 'version.txt'), $Version, [Text.Encoding]::ASCII)
    $files = @(Get-ChildItem -LiteralPath $stage -File -Recurse | Sort-Object FullName)
    $manifest = foreach ($file in $files) {
        $relative = $file.FullName.Substring($stage.TrimEnd('\').Length + 1)
        if ($relative -match '[\r\n]') { throw "Unsupported package path: $relative" }
        "$((Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash) $relative"
    }
    [IO.File]::WriteAllLines((Join-Path $stage 'manifest.txt'), [string[]]$manifest, [Text.Encoding]::UTF8)
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::CreateFromDirectory($stage, $output, [IO.Compression.CompressionLevel]::Optimal, $false)
    Write-Host "Package created: $output"
} finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
}
