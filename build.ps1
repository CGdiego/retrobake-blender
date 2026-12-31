param(
    [switch]$Install
)

$ErrorActionPreference = "Stop"
$src = Join-Path $PSScriptRoot "retrobake_blender"
$manifest = Join-Path $src "blender_manifest.toml"
$extDir = Join-Path $env:APPDATA "Blender Foundation\Blender\5.3\extensions\user_default\retrobake_blender"

if (-not (Test-Path $manifest)) {
    throw "blender_manifest.toml not found in $src"
}

$match = Select-String -Path $manifest -Pattern '^\s*version\s*=\s*"([^"]+)"' | Select-Object -First 1
if (-not $match) {
    throw "Could not read version from $manifest"
}

$version = $match.Matches[0].Groups[1].Value
$zip = Join-Path $PSScriptRoot "retrobake_blender-$version.zip"

if (Test-Path $zip) {
    Remove-Item $zip -Force
}

$items = Get-ChildItem -Path $src | Where-Object { $_.Name -ne "__pycache__" -and $_.Extension -ne ".pyc" }
Compress-Archive -Path $items.FullName -DestinationPath $zip -Force
Write-Host "Built ZIP: $zip" -ForegroundColor Green

if ($Install) {
    if (Test-Path $extDir) {
        Remove-Item -Path $extDir -Recurse -Force
    }
    New-Item -ItemType Directory -Path $extDir -Force | Out-Null
    Copy-Item -Path $items.FullName -Destination $extDir -Recurse -Force
    Write-Host "Installed to: $extDir" -ForegroundColor Green
    Write-Host "Open Blender to load the updated files." -ForegroundColor Yellow
}