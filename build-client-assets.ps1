[CmdletBinding()]
param(
    [string]$OutputDir = (Join-Path $PSScriptRoot "clients\dist"),
    [ValidateSet("unit", "lot")]
    [string]$Tracking = "unit"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDir)
if (Test-Path -LiteralPath $output) {
    throw "Output path already exists: $output. Choose a new output directory."
}

$clients = @(
    "design_time",
    "run_time",
    "erp_simulator",
    "equipment_simulator",
    "wip_client",
    "inv_client"
)

foreach ($client in $clients) {
    $clientDir = Join-Path $PSScriptRoot "clients\$client"
    if (-not (Test-Path -LiteralPath (Join-Path $clientDir "node_modules") -PathType Container)) {
        throw "Dependencies are missing for $client. Run npm ci in $clientDir."
    }
}

New-Item -ItemType Directory -Path $output | Out-Null
$previousTracking = $env:WIP_TRACKING
try {
    $env:WIP_TRACKING = $Tracking
    foreach ($client in $clients) {
        $clientDir = Join-Path $PSScriptRoot "clients\$client"
        $clientOutput = Join-Path $output $client
        Write-Host "`nBuilding $client -> $clientOutput"
        Push-Location $clientDir
        try {
            & npm.cmd run build -- --outDir $clientOutput --emptyOutDir
            if ($LASTEXITCODE -ne 0) {
                throw "Build failed for $client (exit code $LASTEXITCODE). Partial output remains in $output."
            }
        } finally {
            Pop-Location
        }
    }
} finally {
    if ($null -eq $previousTracking) {
        Remove-Item Env:WIP_TRACKING -ErrorAction SilentlyContinue
    } else {
        $env:WIP_TRACKING = $previousTracking
    }
}

Write-Host "`nProduction client assets built in $output"
