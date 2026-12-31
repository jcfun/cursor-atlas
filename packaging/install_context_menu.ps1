param(
    [string]$AppDir = "",
    [string]$NativeDir = "",
    [string]$InstallDir = "",
    [switch]$Elevated
)
$ErrorActionPreference = "Stop"
$repo = Split-Path $PSScriptRoot -Parent
if (-not $AppDir) { $AppDir = Join-Path $repo "dist\CursorAtlas" }
if (-not $NativeDir) { $NativeDir = Join-Path $repo "dist\context-menu" }
if (-not $InstallDir) { $InstallDir = Join-Path $env:ProgramFiles "CursorAtlas" }
$packageName = "LyYuyanyun.CursorAtlas.DesktopMenu.Unsigned"
$publisher = "CN=Luoyuyanyun Cursor Atlas, OID.2.25.311729368913984317654407730594956997722=1"

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin -and -not $Elevated) {
    $arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -AppDir `"$AppDir`" -NativeDir `"$NativeDir`" -InstallDir `"$InstallDir`" -Elevated"
    $child = Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList $arguments -Wait -PassThru
    exit $child.ExitCode
}
if (-not $isAdmin) { throw "Installing the desktop menu requires elevation." }
if (-not [Environment]::Is64BitProcess) { throw "Use 64-bit Windows PowerShell." }
if ([Environment]::OSVersion.Version.Build -lt 22621) { throw "The Windows 11 desktop context menu requires build 22621 or newer." }

$required = @(
    (Join-Path $AppDir "CursorAtlas.exe"),
    (Join-Path $NativeDir "CursorAtlasMenu.msix"),
    (Join-Path $NativeDir "payload\CursorAtlasContextMenu.dll"),
    (Join-Path $NativeDir "payload\CursorAtlasMenuPlacement.exe"),
    (Join-Path $NativeDir "payload\assets\logo.png")
)
foreach ($item in $required) {
    if (-not (Test-Path -LiteralPath $item -PathType Leaf)) { throw "Build output is missing: $item" }
}
$resolvedInstall = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
if (-not $resolvedInstall -or $resolvedInstall -eq [IO.Path]::GetPathRoot($resolvedInstall).TrimEnd('\')) { throw "Invalid installation directory." }
$marker = Join-Path $resolvedInstall ".cursor-atlas-install"
if (Test-Path -LiteralPath $resolvedInstall) {
    if (-not (Test-Path -LiteralPath $resolvedInstall -PathType Container)) { throw "Installation path is occupied by a file: $resolvedInstall" }
    $existingItems = @(Get-ChildItem -LiteralPath $resolvedInstall -Force)
    if ($existingItems.Count -gt 0 -and -not (Test-Path -LiteralPath $marker -PathType Leaf)) {
        throw "Installation directory is not empty and is not a Cursor Atlas installation: $resolvedInstall"
    }
}

# Stop only instances installed below this exact directory so their EXE can be replaced.
Get-CimInstance Win32_Process -Filter "Name='CursorAtlas.exe'" | ForEach-Object {
    $path = [string]$_.ExecutablePath
    if ($path -and $path.StartsWith($resolvedInstall + "\", [StringComparison]::OrdinalIgnoreCase)) {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 350
    }
}

New-Item -ItemType Directory -Path $resolvedInstall -Force | Out-Null
[IO.File]::WriteAllText($marker, "CursorAtlas per-machine installation", [Text.Encoding]::ASCII)
Copy-Item -Path (Join-Path $AppDir "*") -Destination $resolvedInstall -Recurse -Force
$payload = Join-Path $NativeDir "payload"
foreach ($name in @("CursorAtlasContextMenu.dll", "CursorAtlasMenuPlacement.exe")) {
    Copy-Item -LiteralPath (Join-Path $payload $name) -Destination (Join-Path $resolvedInstall $name) -Force
}
$assets = Join-Path $resolvedInstall "assets"
New-Item -ItemType Directory -Path $assets -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $payload "assets\logo.png") -Destination (Join-Path $assets "logo.png") -Force
$msix = Join-Path $NativeDir "CursorAtlasMenu.msix"
Copy-Item -LiteralPath $msix -Destination (Join-Path $resolvedInstall "CursorAtlasMenu.msix") -Force

$old = @(Get-AppxPackage -Name $packageName | Where-Object { $_.Publisher -eq $publisher })
foreach ($package in $old) { Remove-AppxPackage -Package $package.PackageFullName -ErrorAction Stop }
Add-AppxPackage -Path (Join-Path $resolvedInstall "CursorAtlasMenu.msix") -ExternalLocation $resolvedInstall -AllowUnsigned -ErrorAction Stop
$installed = @(Get-AppxPackage -Name $packageName | Where-Object { $_.Publisher -eq $publisher })
if ($installed.Count -ne 1) { throw "Package registration did not become visible for the current user." }
Write-Host ("PACKAGE_FAMILY=" + $installed[0].PackageFamilyName)
Write-Host ("PACKAGE_FULL_NAME=" + $installed[0].PackageFullName)
Write-Host ("INSTALL_DIR=" + $resolvedInstall)

$placement = Join-Path $resolvedInstall "CursorAtlasMenuPlacement.exe"
& $placement initialize
$placementExit = $LASTEXITCODE
Write-Host ("PLACEMENT_EXIT=" + $placementExit)
if ($placementExit -ne 0) {
    Write-Warning "The package is installed, but this Windows build did not expose its primary-menu preference API. Check Settings > Personalization > Context menu > App extensions."
}
exit 0
