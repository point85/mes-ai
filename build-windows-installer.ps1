[CmdletBinding()]
param(
    [string]$BundleDir,
    [string]$NssmPath,
    [string]$Version,
    [string]$OutputPath,
    [Alias('h')]
    [switch]$Help
)

if ($Help) {
    @'
Usage: .\build-windows-installer.ps1 [-BundleDir PATH] [-NssmPath PATH]
                                    [-Version VERSION] [-OutputPath FILE] [-Help]

Package an existing Windows x64 server bundle and NSSM into an installer ZIP.

  -BundleDir   Server bundle directory (default: server\dist\mes-server).
  -NssmPath    Official NSSM x64 2.24-101 executable (default: nssm.exe on PATH).
  -Version     Bundle version (default: server project version).
  -OutputPath  ZIP path (default: server\dist\installer\mes-ai-server-VERSION-x64.zip).
  -Help, -h    Show this help.

The bundle must already be built and its version must match -Version.
The output ZIP is unsigned. Existing ZIP files are never overwritten.
'@
    return
}

if ($PSVersionTable.PSVersion.Major -eq 5) {
    Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Management\Microsoft.PowerShell.Management.psd1" -ErrorAction Stop
    Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1" -ErrorAction Stop
}
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if (-not $BundleDir) {
    $BundleDir = Join-Path $PSScriptRoot 'server\dist\mes-server'
}
if (-not $NssmPath) {
    $nssm = Get-Command nssm.exe -CommandType Application -ErrorAction SilentlyContinue
    if (-not $nssm) {
        throw 'NSSM was not found on PATH. Specify -NssmPath for the official x64 2.24-101 executable.'
    }
    $NssmPath = $nssm.Source
}
if (-not $Version) {
    $project = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'server\pyproject.toml') -Raw
    if ($project -notmatch '(?m)^version\s*=\s*"([^"]+)"\s*$') {
        throw 'Cannot determine the server project version; specify -Version.'
    }
    $Version = $Matches[1]
}
if ($Version -notmatch '^\d+\.\d+(\.\d+){0,2}$') {
    throw "Invalid bundle version: $Version"
}
try {
    $null = [version]$Version
} catch [System.Management.Automation.RuntimeException] {
    throw "Invalid bundle version: $Version"
}

if (-not $OutputPath) {
    $outputDir = Join-Path $PSScriptRoot 'server\dist\installer'
    if (-not (Test-Path -LiteralPath $outputDir -PathType Container)) {
        New-Item -ItemType Directory -Path $outputDir -Force | Out-Null
    }
    $OutputPath = Join-Path $outputDir "mes-ai-server-$Version-x64.zip"
}

Write-Host "Packaging bundle version $Version. Verify it matches the built bundle."
& (Join-Path $PSScriptRoot 'server\installer\build-cli-package.ps1') `
    -BundleDir $BundleDir -NssmPath $NssmPath -Version $Version -OutputPath $OutputPath
