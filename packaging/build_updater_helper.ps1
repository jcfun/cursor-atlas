$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "native/context_menu/build.ps1")
if ($LASTEXITCODE -ne 0) { throw "Native updater helper build failed" }
$native = Join-Path $root "native/context_menu/build/bin/CursorAtlasUpdater.exe"
if (-not (Test-Path -LiteralPath $native -PathType Leaf)) { throw "Native updater helper output missing" }
$out = Join-Path $root "dist/helpers"
New-Item -ItemType Directory -Path $out -Force | Out-Null
Copy-Item -LiteralPath $native -Destination (Join-Path $out "CursorAtlasUpdater.exe") -Force
Write-Host "Built native updater helper: $(Join-Path $out 'CursorAtlasUpdater.exe')"
