"""Download, verify and hand a Cursor Atlas release to the standalone updater helper."""

from __future__ import annotations

import ctypes
import filecmp
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import __version__


ZIP_NAME = "CursorAtlas-{version}-win64.zip"
PORTABLE_NAME = "CursorAtlas-{version}-win64-portable.exe"
CHECKSUM_NAME = "SHA256SUMS.txt"
DEFAULT_MIRRORS = ("https://ghproxy.net/", "https://gh-proxy.org/")


class UpdateInstallError(Exception):
    pass


@dataclass
class DownloadedUpdate:
    path: Path
    asset_name: str
    sha256: str
    source_url: str
    channel: str


def update_root() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "CursorAtlas" / "Updates"


def runtime_channel() -> str:
    if not getattr(sys, "frozen", False):
        return "source"
    exe_dir = os.path.normcase(os.path.abspath(os.path.dirname(sys.executable)))
    bundle = os.path.normcase(os.path.abspath(str(getattr(sys, "_MEIPASS", ""))))
    # PyInstaller 6 onedir uses "<exe_dir>/_internal" as _MEIPASS. A onefile
    # build uses a temporary "_MEIxxxxx" directory, which can coincidentally
    # live below the exe directory in portable test layouts, so compare names.
    return "onedir" if bundle == exe_dir or os.path.basename(bundle) == "_internal" else "portable"


def asset_name_for(version: str, channel: str) -> str:
    if channel == "onedir":
        return ZIP_NAME.format(version=version)
    return PORTABLE_NAME.format(version=version)


def _mirror_prefixes() -> list[str]:
    override = os.environ.get("CURSOR_ATLAS_UPDATE_MIRRORS", "")
    values = override.split(",") if override else list(DEFAULT_MIRRORS)
    result: list[str] = []
    for raw in values:
        prefix = raw.strip()
        if prefix.startswith(("https://", "http://")) and prefix not in result:
            result.append(prefix if prefix.endswith("/") else prefix + "/")
    return result


def candidate_urls(asset: Any, mirrors: list[str] | None = None) -> list[str]:
    urls: list[str] = []
    api_url = str(getattr(asset, "api_url", "") or "")
    page_url = str(getattr(asset, "url", "") or "")
    if api_url.startswith("https://api.github.com/"):
        urls.append(api_url)  # official API/asset CDN, resilient to github.com DNS issues
    if page_url.startswith(("https://", "http://")):
        urls.append(page_url)
        for prefix in (mirrors if mirrors is not None else _mirror_prefixes()):
            urls.append(prefix + page_url)
    return list(dict.fromkeys(urls))


def _download_once(url: str, part: Path, expected_size: int, expected_sha: str, progress: Callable[[int, int], None] | None, timeout: float) -> tuple[str, int]:
    request = urllib.request.Request(url, headers={"User-Agent": f"CursorAtlasUpdater/{__version__}", "Accept": "application/octet-stream"})
    digest = hashlib.sha256()
    received = 0
    with urllib.request.urlopen(request, timeout=timeout) as response, part.open("wb") as target:
        length = int(response.headers.get("Content-Length") or 0) or expected_size
        while True:
            chunk = response.read(256 * 1024)
            if not chunk:
                break
            target.write(chunk)
            digest.update(chunk)
            received += len(chunk)
            if progress is not None:
                progress(received, length)
    if expected_size and received != expected_size:
        raise UpdateInstallError(f"下载大小不符：预期 {expected_size}，实际 {received}")
    actual = digest.hexdigest()
    if expected_sha and actual.casefold() != expected_sha.casefold():
        raise UpdateInstallError("更新包 SHA-256 校验失败，已拒绝安装")
    return actual, received


def download_update(result: Any, channel: str, *, progress: Callable[[int, int], None] | None = None, timeout: float = 12.0, mirrors: list[str] | None = None, directory: Path | None = None) -> DownloadedUpdate:
    name = asset_name_for(result.latest_version, channel)
    asset = next((item for item in getattr(result, "assets", ()) if item.name.casefold() == name.casefold()), None)
    if asset is None:
        raise UpdateInstallError(f"上游 Release 没有提供适用于当前安装方式的更新包：{name}")
    expected_sha = str(asset.digest or "").strip().casefold()
    if expected_sha.startswith("sha256:"):
        expected_sha = expected_sha[7:]
    if len(expected_sha) != 64:
        raise UpdateInstallError("上游 Release 缺少更新包 SHA-256 摘要，已拒绝不安全更新")
    urls = candidate_urls(asset, mirrors)
    if not urls:
        raise UpdateInstallError("上游没有可用的下载地址")
    target_dir = directory or (update_root() / result.latest_version)
    target_dir.mkdir(parents=True, exist_ok=True)
    part = target_dir / (name + ".part")
    errors: list[str] = []
    for url in urls:
        try:
            part.unlink(missing_ok=True)
            actual, _size = _download_once(url, part, int(asset.size or 0), expected_sha, progress, timeout)
            final = target_dir / name
            os.replace(part, final)
            return DownloadedUpdate(final, name, actual, url, channel)
        except Exception as exc:
            errors.append(f"{url.split('/')[2]}：{exc}")
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
    raise UpdateInstallError("所有更新下载源均失败，请检查网络后重试。" + "；".join(errors[:3]))


def bundled_helper_path() -> Path:
    candidates = [
        Path(str(getattr(sys, "_MEIPASS", ""))) / "CursorAtlasUpdater.exe",
        Path(__file__).resolve().parents[1] / "dist" / "helpers" / "CursorAtlasUpdater.exe",
        Path(__file__).resolve().parents[1] / "native" / "context_menu" / "build" / "bin" / "CursorAtlasUpdater.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise UpdateInstallError("找不到独立更新程序 CursorAtlasUpdater.exe，请重新下载完整安装包")


def _launch_helper(helper: Path, arguments: list[str], workdir: Path, elevate: bool) -> None:
    params = subprocess.list2cmdline(arguments)
    if elevate:
        shell32 = ctypes.windll.shell32
        shell32.ShellExecuteW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
        shell32.ShellExecuteW.restype = ctypes.c_void_p
        result = shell32.ShellExecuteW(None, "runas", str(helper), params, str(workdir), 1)
        if int(result or 0) <= 32:
            raise UpdateInstallError("未获得管理员授权，无法覆盖安装到 Program Files")
        return
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([str(helper), *arguments], cwd=str(workdir), creationflags=flags, close_fds=True)


def _safe_extract(archive: Path, destination: Path) -> None:
    if destination.exists():
        shutil.rmtree(destination)
    root = destination.resolve()
    with zipfile.ZipFile(archive, "r") as bundle:
        for info in bundle.infolist():
            target = (destination / info.filename).resolve()
            if root != target and root not in target.parents:
                raise UpdateInstallError("更新压缩包包含不安全路径")
        bundle.extractall(destination)


def stage_update(downloaded: DownloadedUpdate, result: Any, *, parent_pid: int | None = None, helper: Path | None = None, current_exe: str | None = None, updates_root: Path | None = None, elevate: bool | None = None) -> Path:
    """Prepare staging and start the detached helper; caller should close the GUI promptly."""

    versions_dir = (updates_root or update_root()) / result.latest_version
    helper_source = helper or bundled_helper_path()
    helper_dest = versions_dir / "CursorAtlasUpdater.exe"
    versions_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(helper_source, helper_dest)
    exe = Path(current_exe or sys.executable)
    pid = int(parent_pid or os.getpid())
    log_path = versions_dir / "update.log"
    if downloaded.channel == "portable":
        arguments = [str(pid), "portable", str(downloaded.path), str(exe), str(log_path)]
        need_admin = False
    elif downloaded.channel == "onedir":
        extracted = versions_dir / "extracted"
        _safe_extract(downloaded.path, extracted)
        matches = [path for path in extracted.rglob("CursorAtlas.exe") if path.is_file()]
        if not matches:
            raise UpdateInstallError("更新压缩包内未找到 CursorAtlas.exe")
        staged = matches[0].parent
        target_dir = exe.parent
        arguments = [str(pid), "onedir", str(staged), str(target_dir), str(log_path)]
        need_admin = elevate if elevate is not None else target_dir == Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "CursorAtlas"
    else:
        raise UpdateInstallError("当前为源码开发模式，不覆盖开发目录。更新包已下载并校验：" + str(downloaded.path))
    _launch_helper(helper_dest, arguments, versions_dir, need_admin)
    return log_path


# ------------------------- detached helper process -------------------------

def _helper_log(plan: dict[str, Any], message: str) -> None:
    try:
        with open(plan["log"], "a", encoding="utf-8") as handle:
            handle.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")
    except OSError:
        pass


def _wait_parent(pid: int, timeout: float = 45.0) -> None:
    if sys.platform != "win32" or pid <= 0:
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [ctypes.c_uint, ctypes.c_bool, ctypes.c_uint]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    handle = kernel32.OpenProcess(0x00100000 | 0x00001000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
    if handle:
        try:
            kernel32.WaitForSingleObject(handle, int(timeout * 1000))
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))


def _replace_with_retries(source: Path, target: Path, log: Callable[[str], None]) -> None:
    last: Exception | None = None
    for attempt in range(90):
        try:
            temp = target.with_name(target.name + ".update-new")
            shutil.copy2(source, temp)
            os.replace(temp, target)
            return
        except PermissionError as exc:
            last = exc
            time.sleep(0.5)
        except OSError as exc:
            last = exc
            time.sleep(0.5)
    raise UpdateInstallError(f"无法覆盖正在使用的文件：{target}（{last}）")


def _install_portable(plan: dict[str, Any], log: Callable[[str], None]) -> None:
    source, target = Path(plan["source"]), Path(plan["target"])
    if not source.is_file():
        raise UpdateInstallError("已下载的更新文件不存在")
    if target.is_file() and plan.get("log"):
        backup = Path(plan["log"]).parent / "backup" / target.name
        backup.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(target, backup)
        except OSError:
            pass
    _replace_with_retries(source, target, log)
    try:
        source.unlink(missing_ok=True)
    except OSError:
        pass
    log(f"portable replaced: {target}")


def _install_onedir(plan: dict[str, Any], log: Callable[[str], None]) -> None:
    source, target = Path(plan["source"]), Path(plan["target_dir"])
    if not (source / "CursorAtlas.exe").is_file():
        raise UpdateInstallError("暂存更新目录无效")
    backup = Path(plan["log"]).parent / "backup"
    changed: list[tuple[Path, Path]] = []
    try:
        for item in source.rglob("*"):
            if not item.is_file():
                continue
            relative = item.relative_to(source)
            dest = target / relative
            if dest.is_file() and filecmp.cmp(item, dest, shallow=False):
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.is_file():
                saved = backup / relative
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, saved)
            if dest.exists():
                os.replace(dest, dest.with_suffix(dest.suffix + ".old-update"))
            os.replace(item, dest)
            changed.append((dest, backup / relative))
            log(f"updated {relative}")
    except Exception as exc:
        for dest, saved in reversed(changed):
            try:
                if saved.is_file():
                    os.replace(saved, dest)
            except OSError:
                pass
        raise UpdateInstallError(f"覆盖安装失败，已尝试回滚：{exc}") from exc
    # Remove the temporary .old-update copies only after every file succeeded.
    for leftover in target.rglob("*.old-update"):
        try:
            leftover.unlink()
        except OSError:
            pass


def helper_main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        return 2
    plan_file = Path(args[0])
    plan = json.loads(plan_file.read_text(encoding="utf-8"))
    log = lambda text: _helper_log(plan, text)
    try:
        log(f"helper start pid={os.getpid()} version={plan.get('version')}")
        _wait_parent(int(plan.get("parent_pid", 0)))
        mode = plan.get("mode")
        if mode == "portable":
            _install_portable(plan, log)
            launch = plan["target"]
        elif mode == "onedir":
            _install_onedir(plan, log)
            launch = plan.get("launch", str(Path(plan["target_dir"]) / "CursorAtlas.exe"))
        else:
            raise UpdateInstallError("未知的更新模式")
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([launch], cwd=str(Path(launch).parent), creationflags=flags, close_fds=True)
        log("success; relaunched " + launch)
        return 0
    except Exception as exc:
        log("FAILED: " + repr(exc))
        return 1
