$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$repo = Split-Path (Split-Path $root -Parent) -Parent
$build = Join-Path $root "build"
$out = Join-Path $repo "dist\context-menu"

$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
if (-not (Test-Path -LiteralPath $vswhere)) { throw "Visual Studio with MSVC x64, Windows SDK, CMake and Ninja is required." }
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw "MSVC x64 build tools were not found." }
New-Item -ItemType Directory -Path $build -Force | Out-Null
$vcvars = Join-Path $vs "VC\Auxiliary\Build\vcvars64.bat"
$loader = Join-Path $build "load-environment.cmd"
[IO.File]::WriteAllText($loader, "@call `"$vcvars`" >nul`r`n@if errorlevel 1 exit /b 1`r`n@set`r`n", [Text.Encoding]::Default)
$lines = & $env:ComSpec /d /c $loader
if ($LASTEXITCODE -ne 0) { throw "MSVC environment initialization failed." }
foreach ($line in $lines) {
    if ($line -match '^([^=][^=]*)=(.*)$') { [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], 'Process') }
}
$env:VSLANG = "1033"
$cmake = Join-Path $vs "Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe"
if (-not (Test-Path -LiteralPath $cmake)) { $cmake = (Get-Command cmake -ErrorAction Stop).Source }
& $cmake -S $root -B $build -G Ninja -DCMAKE_BUILD_TYPE=Release "-DCMAKE_CL_SHOWINCLUDES_PREFIX=Note: including file:"
if ($LASTEXITCODE -ne 0) { throw "CMake configuration failed." }
& $cmake --build $build --parallel
if ($LASTEXITCODE -ne 0) { throw "Native compilation failed." }

$payload = Join-Path $out "payload"
$stage = Join-Path $build "identity-stage"
New-Item -ItemType Directory -Path (Join-Path $payload "assets"), (Join-Path $stage "assets") -Force | Out-Null
foreach ($name in @("CursorAtlasContextMenu.dll", "CursorAtlasMenuPlacement.exe")) {
    Copy-Item -LiteralPath (Join-Path $build "bin\$name") -Destination (Join-Path $payload $name) -Force
}
python -B (Join-Path $root "make_logo.py") (Join-Path $payload "assets\logo.png")
if ($LASTEXITCODE -ne 0) { throw "Logo generation failed." }
Copy-Item -LiteralPath (Join-Path $payload "assets\logo.png") -Destination (Join-Path $stage "assets\logo.png") -Force
Copy-Item -LiteralPath (Join-Path $root "packaging\AppxManifest.xml") -Destination (Join-Path $stage "AppxManifest.xml") -Force

$sdk = Get-ChildItem -LiteralPath "${env:ProgramFiles(x86)}\Windows Kits\10\bin" -Directory |
    Where-Object { $_.Name -match '^10\.0\.' -and (Test-Path -LiteralPath (Join-Path $_.FullName "x64\makeappx.exe")) } |
    Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1
if (-not $sdk) { throw "Windows SDK MakeAppx was not found." }
$makeappx = Join-Path $sdk.FullName "x64\makeappx.exe"
$msix = Join-Path $out "CursorAtlasMenu.msix"
& $makeappx pack /o /nv /d $stage /p $msix
if ($LASTEXITCODE -ne 0) { throw "MakeAppx failed." }
Write-Host "Built native desktop menu payload: $out"
