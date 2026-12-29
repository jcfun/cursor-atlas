"""Transactional per-user cursor application. Writes only on explicit Apply."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from .models import ApplyError, ROLE_ORDER, SchemeRecord, SchemeVariant


CURSORS_KEY = r"Control Panel\Cursors"
SCHEMES_KEY = r"Control Panel\Cursors\Schemes"
SPI_SETCURSORS = 0x0057
SPI_SETCURSORSIZE = 0x2029
SPIF_UPDATEINIFILE = 0x0001
SPIF_SENDCHANGE = 0x0002
CURSOR_SIZE_MIN = 32
CURSOR_SIZE_MAX = 96
CURSOR_SIZE_STEP = 8


@dataclass
class RegistrySnapshot:
    scheme_name: str
    values: dict[str, tuple[Any, int]] = field(default_factory=dict)
    registrations: dict[str, tuple[bool, Any, int | None]] = field(default_factory=dict)


@dataclass
class ApplyResult:
    success: bool
    message: str
    applied: SchemeRecord | None = None
    previous: RegistrySnapshot | None = None
    target_dir: str = ""
    already_active: bool = False


def data_root() -> Path:
    override = os.environ.get("CURSOR_ATLAS_DATA_DIR")
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "CursorAtlas" / "Schemes"


def default_backup_path() -> Path:
    return data_root().parent / "original_cursor_backup.json"


def _winreg() -> Any:
    if sys.platform != "win32":
        raise ApplyError("应用光标方案仅支持 Windows。")
    import winreg
    return winreg


def _refresh_system() -> None:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    function = user32.SystemParametersInfoW
    function.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
    function.restype = ctypes.c_int
    ctypes.set_last_error(0)
    ok = function(SPI_SETCURSORS, 0, None, SPIF_SENDCHANGE)
    if not ok:
        raise OSError(ctypes.get_last_error(), "SystemParametersInfoW(SPI_SETCURSORS) 调用失败")


def current_cursor_size() -> int:
    winreg = _winreg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CURSORS_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, "CursorBaseSize")
            return int(value)
    except (OSError, ValueError, TypeError):
        return 32


def _apply_cursor_size(size: int) -> None:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    function = user32.SystemParametersInfoW
    function.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
    function.restype = ctypes.c_int
    ctypes.set_last_error(0)
    ok = function(SPI_SETCURSORSIZE, 0, ctypes.c_void_p(int(size)), SPIF_UPDATEINIFILE | SPIF_SENDCHANGE)
    if not ok:
        raise OSError(ctypes.get_last_error(), f"Windows 拒绝将鼠标指针大小设置为 {size}px")


def _capture_registry(scheme_name: str) -> RegistrySnapshot:
    winreg = _winreg()
    values: dict[str, tuple[Any, int]] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CURSORS_KEY, 0, winreg.KEY_READ) as key:
            for name in ("", "CursorBaseSize", *ROLE_ORDER):
                try:
                    values[name] = winreg.QueryValueEx(key, name)
                except FileNotFoundError:
                    pass
    except OSError as exc:
        raise ApplyError(f"无法读取当前光标配置作为回滚点：{exc}") from exc
    return RegistrySnapshot(scheme_name=scheme_name, values=values)


def _registration_state(name: str) -> tuple[bool, Any, int | None]:
    winreg = _winreg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SCHEMES_KEY, 0, winreg.KEY_READ) as key:
            value, kind = winreg.QueryValueEx(key, name)
            return True, value, kind
    except FileNotFoundError:
        return False, None, None


def _save_default_backup(snapshot: RegistrySnapshot) -> None:
    path = default_backup_path()
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            if "CursorBaseSize" in existing.get("values", {}) or "CursorBaseSize" not in snapshot.values:
                return
            existing["values"]["CursorBaseSize"] = [snapshot.values["CursorBaseSize"][0], snapshot.values["CursorBaseSize"][1]]
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(existing, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, path)
            return
        except (OSError, ValueError, TypeError, KeyError):
            pass
    winreg = _winreg()
    schemes: dict[str, list[Any]] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SCHEMES_KEY, 0, winreg.KEY_READ) as key:
            for index in range(winreg.QueryInfoKey(key)[1]):
                name, value, kind = winreg.EnumValue(key, index)
                schemes[name] = [value, kind]
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"values": {name: [value, kind] for name, (value, kind) in snapshot.values.items()}, "schemes": schemes}
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        pass


def has_default_backup() -> bool:
    return default_backup_path().is_file()


def restore_default_backup() -> str:
    path = default_backup_path()
    if not path.is_file():
        raise ApplyError("尚未保存默认光标备份；请先应用一次皮肤，或在 Windows 鼠标属性中恢复。")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        values = {name: (value, int(kind)) for name, (value, kind) in payload["values"].items()}
        saved = payload["schemes"]
        winreg = _winreg()
        current: set[str] = set()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SCHEMES_KEY, 0, winreg.KEY_READ) as key:
            current = {winreg.EnumValue(key, i)[0] for i in range(winreg.QueryInfoKey(key)[1])}
        snapshot = RegistrySnapshot(scheme_name=str(values.get("", ("", 0))[0]), values=values)
        for name in current - set(saved):
            snapshot.registrations[name] = (False, None, None)
        for name, (value, kind) in saved.items():
            snapshot.registrations[name] = (True, value, int(kind))
        restore_snapshot(snapshot)
        return snapshot.scheme_name
    except ApplyError:
        raise
    except Exception as exc:
        raise ApplyError(f"默认光标备份损坏或无法恢复：{exc}") from exc


def _validate_targets(record: SchemeRecord, targets: dict[str, str]) -> None:
    missing_roles = [role for role in ROLE_ORDER if role not in targets]
    if missing_roles:
        raise ApplyError(f"{record.scheme_name} 缺少角色：{'、'.join(missing_roles)}，未写入注册表")
    missing = [targets[role] for role in ROLE_ORDER if not os.path.isfile(targets[role])]
    if missing:
        raise ApplyError(f"光标文件缺失，无法应用：{missing[0]}")


def _source_details(variant: SchemeVariant, role: str) -> tuple[str, int]:
    locator = variant.roles[role].replace("\\", "/")
    filename = locator.rsplit("/", 1)[-1]
    if not filename or filename in (".", "..") or "/" in filename or "\\" in filename:
        raise ApplyError(f"{variant.scheme_name} 的 {role} 声明文件名无效：{locator}")
    if variant.source.kind == "zip":
        try:
            with zipfile.ZipFile(variant.source.location, "r") as archive:
                return filename, archive.getinfo(locator).file_size
        except (OSError, KeyError, zipfile.BadZipFile) as exc:
            raise ApplyError(f"无法读取压缩包中的 {role} 文件：{exc}") from exc
    source = Path(variant.source.location) / Path(locator)
    try:
        return filename, source.stat().st_size
    except OSError as exc:
        raise ApplyError(f"无法读取文件 {source}：{exc}") from exc


def _materialize(record: SchemeRecord) -> tuple[SchemeVariant, Path | None, dict[str, str]]:
    variant = record.primary
    if variant.source.kind == "registry":
        paths = {role: variant.roles.get(role, "") for role in ROLE_ORDER}
        if all(path and os.path.isfile(path) for path in paths.values()):
            return variant, None, paths
        if not record.copies:
            missing = next((paths[r] for r in ROLE_ORDER if not paths[r] or not os.path.isfile(paths[r])), "")
            raise ApplyError(f"当前登记的文件已不存在：{missing}")
        variant = record.copies[0].variant
    if not variant.digest:
        variant.digest = hashlib.sha256(variant.scheme_name.encode("utf-8", errors="replace")).hexdigest()
    target_dir = data_root() / variant.digest[:24]
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ApplyError(f"无法创建应用数据目录 {target_dir}：{exc}") from exc
    targets: dict[str, str] = {}
    for role in ROLE_ORDER:
        if role not in variant.roles:
            raise ApplyError(f"{variant.scheme_name} 缺少角色 {role}")
        filename, expected_size = _source_details(variant, role)
        target = target_dir / filename
        try:
            if target.is_file() and target.stat().st_size == expected_size:
                targets[role] = str(target)
                continue
            temp = target_dir / f".{filename}.{os.getpid()}.tmp"
            if variant.source.kind == "zip":
                locator = variant.roles[role].replace("\\", "/")
                with zipfile.ZipFile(variant.source.location, "r") as archive:
                    with archive.open(locator, "r") as source, open(temp, "wb") as dest:
                        shutil.copyfileobj(source, dest, 1024 * 1024)
            else:
                source_path = Path(variant.source.location) / Path(variant.roles[role])
                shutil.copyfile(source_path, temp)
            if temp.stat().st_size != expected_size:
                raise ApplyError(f"{role} 复制后大小不符：预期 {expected_size}，实际 {temp.stat().st_size}")
            os.replace(temp, target)
        except ApplyError:
            try:
                temp.unlink(missing_ok=True)
            except (OSError, UnboundLocalError):
                pass
            raise
        except (OSError, KeyError, zipfile.BadZipFile, RuntimeError) as exc:
            try:
                temp.unlink(missing_ok=True)
            except (OSError, UnboundLocalError):
                pass
            raise ApplyError(f"准备 {role} 文件失败：{exc}") from exc
        targets[role] = str(target)
    return variant, target_dir, targets


def _write_registry(record: SchemeRecord, targets: dict[str, str], cursor_size: int) -> None:
    winreg = _winreg()
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, CURSORS_KEY, 0, winreg.KEY_SET_VALUE) as key:
            for role in ROLE_ORDER:
                winreg.SetValueEx(key, role, 0, winreg.REG_EXPAND_SZ, targets[role])
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, record.scheme_name)
            winreg.SetValueEx(key, "CursorBaseSize", 0, winreg.REG_DWORD, int(cursor_size))
        ordered = ",".join(targets[role] for role in ROLE_ORDER)
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, SCHEMES_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, record.scheme_name, 0, winreg.REG_EXPAND_SZ, ordered)
    except (PermissionError, OSError) as exc:
        raise ApplyError(f"写入当前用户光标设置失败（权限不足或注册表被占用）：{exc}") from exc
    _refresh_system()
    _apply_cursor_size(cursor_size)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CURSORS_KEY, 0, winreg.KEY_READ) as key:
            name, _ = winreg.QueryValueEx(key, "")
            if name != record.scheme_name:
                raise ApplyError("注册表回读校验失败：方案名不一致")
            stored_size, _ = winreg.QueryValueEx(key, "CursorBaseSize")
            if int(stored_size) != int(cursor_size):
                raise ApplyError(f"注册表回读校验失败：鼠标大小应为 {cursor_size}px，实际为 {stored_size}px")
            for role in ROLE_ORDER:
                value, _ = winreg.QueryValueEx(key, role)
                if os.path.normcase(value) != os.path.normcase(targets[role]):
                    raise ApplyError(f"注册表回读校验失败：{role} 路径不一致")
    except OSError as exc:
        raise ApplyError(f"注册表回读校验失败：{exc}") from exc


def apply_scheme(record: SchemeRecord, cursor_size: int | None = None) -> ApplyResult:
    target_size = current_cursor_size() if cursor_size is None else int(cursor_size)
    if target_size < CURSOR_SIZE_MIN or target_size > CURSOR_SIZE_MAX or (target_size - CURSOR_SIZE_MIN) % CURSOR_SIZE_STEP:
        raise ApplyError(f"鼠标大小必须为 {CURSOR_SIZE_MIN}–{CURSOR_SIZE_MAX}px、步长 {CURSOR_SIZE_STEP}px；收到 {target_size}px")
    if record.is_active and target_size == current_cursor_size():
        return ApplyResult(True, f"{record.scheme_name} 已在使用中", record, None, already_active=True)
    if not record.complete:
        raise ApplyError(f"{record.scheme_name} 不是完整方案，缺少：{'、'.join(record.primary.missing_roles)}")
    if not record.scheme_name.strip():
        raise ApplyError("方案名称为空，未应用")
    variant, target_dir, targets = _materialize(record)
    previous = _capture_registry("")
    previous.scheme_name = str(previous.values.get("", ("", 0))[0])
    previous.registrations[record.scheme_name] = _registration_state(record.scheme_name)
    _save_default_backup(previous)
    try:
        _validate_targets(record, targets)
        _write_registry(record, targets, target_size)
    except BaseException as exc:
        rollback_error = ""
        try:
            restore_snapshot(previous)
        except BaseException as rollback_exc:
            rollback_error = f"；回滚也失败：{rollback_exc}"
        if isinstance(exc, KeyboardInterrupt):
            raise
        raise ApplyError(f"应用失败：{exc}{rollback_error}") from exc
    return ApplyResult(
        True,
        f"已应用 {record.scheme_name}，鼠标大小已固定为 {target_size}px",
        record,
        previous,
        str(target_dir) if target_dir is not None else "",
    )


def restore_snapshot(snapshot: RegistrySnapshot) -> None:
    winreg = _winreg()
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, CURSORS_KEY, 0, winreg.KEY_SET_VALUE) as key:
            for role in ROLE_ORDER:
                if role in snapshot.values:
                    value, kind = snapshot.values[role]
                    winreg.SetValueEx(key, role, 0, kind, value)
                else:
                    try:
                        winreg.DeleteValue(key, role)
                    except FileNotFoundError:
                        pass
            if "" in snapshot.values:
                value, kind = snapshot.values[""]
                winreg.SetValueEx(key, "", 0, kind, value)
            if "CursorBaseSize" in snapshot.values:
                value, kind = snapshot.values["CursorBaseSize"]
                winreg.SetValueEx(key, "CursorBaseSize", 0, kind, int(value))
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, SCHEMES_KEY, 0, winreg.KEY_SET_VALUE) as key:
            for name, (existed, value, kind) in snapshot.registrations.items():
                if existed:
                    winreg.SetValueEx(key, name, 0, kind, value)
                else:
                    try:
                        winreg.DeleteValue(key, name)
                    except FileNotFoundError:
                        pass
    except OSError as exc:
        raise ApplyError(f"恢复上一方案失败：{exc}") from exc
    _refresh_system()
    if "CursorBaseSize" in snapshot.values:
        _apply_cursor_size(int(snapshot.values["CursorBaseSize"][0]))


def undo_apply(result: ApplyResult) -> None:
    if result.previous is None:
        raise ApplyError("没有可恢复的上一方案")
    restore_snapshot(result.previous)


def enforce_locked_cursor(scheme_name: str, cursor_size: int, roles: dict[str, str]) -> None:
    target_size = int(cursor_size)
    if target_size < CURSOR_SIZE_MIN or target_size > CURSOR_SIZE_MAX or (target_size - CURSOR_SIZE_MIN) % CURSOR_SIZE_STEP:
        raise ApplyError(f"锁定记录中的鼠标大小无效：{target_size}px")
    if not str(scheme_name).strip():
        raise ApplyError("锁定记录缺少方案名称")
    targets = {role: str(roles.get(role, "")) for role in ROLE_ORDER}
    missing = [f"{role}：{path or '未记录'}" for role, path in targets.items() if not path or not os.path.isfile(path)]
    if missing:
        raise ApplyError(f"已锁定的光标文件不存在，无法恢复：{missing[0]}")
    previous = _capture_registry("")
    previous.scheme_name = str(previous.values.get("", ("", 0))[0])
    previous.registrations[scheme_name] = _registration_state(scheme_name)
    try:
        _write_registry(SimpleNamespace(scheme_name=scheme_name), targets, target_size)
    except BaseException as exc:
        rollback_error = ""
        try:
            restore_snapshot(previous)
        except BaseException as rollback_exc:
            rollback_error = f"；回滚也失败：{rollback_exc}"
        if isinstance(exc, KeyboardInterrupt):
            raise
        raise ApplyError(f"恢复锁定光标失败：{exc}{rollback_error}") from exc
