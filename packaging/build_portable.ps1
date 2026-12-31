$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONDONTWRITEBYTECODE = "1"
python -B packaging/make_icon.py
if ($LASTEXITCODE -ne 0) { throw "Icon generation failed" }
$icon = Join-Path $root "packaging/cursor_atlas.ico"
$version = Join-Path $root "packaging/version_info.txt"
$entry = Join-Path $root "run.py"
$out = Join-Path $root "dist/portable"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File packaging/build_updater_helper.ps1
if ($LASTEXITCODE -ne 0) { throw "Updater helper build failed" }
$updater = Join-Path $root "dist/helpers/CursorAtlasUpdater.exe"
python -B -m PyInstaller --noconfirm --clean --onefile --windowed `
  --name CursorAtlas `
  --icon $icon `
  --version-file $version `
  --add-binary "$updater;." `
  --distpath $out `
  --workpath build/pyinstaller-portable `
  --specpath build/pyinstaller-portable `
  --exclude-module matplotlib --exclude-module scipy --exclude-module pandas `
  $entry
if ($LASTEXITCODE -ne 0) { throw "PyInstaller one-file build failed" }
$target = Join-Path $out "CursorAtlas-Portable.exe"
Copy-Item -LiteralPath (Join-Path $out "CursorAtlas.exe") -Destination $target -Force
Write-Host "Built portable executable: $target"
