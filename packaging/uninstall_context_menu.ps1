param([string]$InstallDir = "", [switch]$Elevated)
$ErrorActionPreference = "Stop"
if (-not $InstallDir) { $InstallDir = Join-Path $env:ProgramFiles "CursorAtlas" }
$packageName = "LyYuyanyun.CursorAtlas.DesktopMenu.Unsigned"
$publisher = "CN=Luoyuyanyun Cursor Atlas, OID.2.25.311729368913984317654407730594956997722=1"
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin -and -not $Elevated) {
    $arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -InstallDir `"$InstallDir`" -Elevated"
    $child = Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList $arguments -Wait -PassThru
    exit $child.ExitCode
}
if (-not $isAdmin) { throw "Uninstalling the desktop menu requires elevation." }
$resolvedInstall = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
$marker = Join-Path $resolvedInstall ".cursor-atlas-install"
$packages = @(Get-AppxPackage -Name $packageName | Where-Object { $_.Publisher -eq $publisher })
foreach ($package in $packages) {
    $family = $package.PackageFamilyName
    if ($family -like ($packageName + "_*")) {
        $pref = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\ContextMenu\Preferences\extensions\$family"
        if (Test-Path -LiteralPath $pref) { Remove-Item -LiteralPath $pref -Recurse -ErrorAction SilentlyContinue }
    }
    Remove-AppxPackage -Package $package.PackageFullName -ErrorAction Stop
}
if ((Test-Path -LiteralPath $marker -PathType Leaf) -and (Test-Path -LiteralPath $resolvedInstall -PathType Container)) {
    # DLLs may remain loaded by Explorer until its next restart. Rename such
    # files and let Windows finish removal on reboot instead of failing.
    foreach ($item in Get-ChildItem -LiteralPath $resolvedInstall -Recurse -File -Force) {
        try { Remove-Item -LiteralPath $item.FullName -Force -ErrorAction Stop }
        catch {
            $pending = $item.FullName + ".pending-delete"
            try { Move-Item -LiteralPath $item.FullName -Destination $pending -Force -ErrorAction Stop } catch { Write-Warning "Could not remove $($item.FullName): $_" }
        }
    }
    try { Remove-Item -LiteralPath $resolvedInstall -Recurse -Force -ErrorAction Stop } catch { Write-Warning "Some installed files remain in $resolvedInstall; sign out and remove them manually." }
}
Write-Host "Cursor Atlas desktop menu package removed for this user."
