"""Persistent cursor style/size lock and Windows logon guard."""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path


LOCK_SCHEMA = 1
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "CursorAtlasLockGuard"


@dataclass
class CursorLock:
    locked: bool = False
    scheme_name: str = ""
    cursor_size: int = 48
    roles: dict[str, str] = field(default_factory=dict)
    locked_at: str = ""
    error: str = ""


def app_data_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "CursorAtlas"


def lock_path() -> Path:
    return app_data_dir() / "cursor-lock.json"


def read_lock() -> CursorLock:
    path = lock_path()
    if not path.is_file():
        return CursorLock()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema") != LOCK_SCHEMA:
            raise ValueError("不支持的锁定文件版本")
        if not data.get("locked"):
            return CursorLock()
        roles = data.get("roles", {})
        if not isinstance(roles, dict) or not roles:
            raise ValueError("锁定记录缺少角色路径")
        return CursorLock(True, str(data.get("scheme_name", "")), int(data.get("cursor_size", 0)), {str(k): str(v) for k, v in roles.items()}, str(data.get("locked_at", "")))
    except (OSError, ValueError, TypeError) as exc:
        return CursorLock(error=f"锁定记录无法读取：{exc}")


def save_lock(scheme_name: str, cursor_size: int, roles: dict[str, str]) -> CursorLock:
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    payload = {"schema": LOCK_SCHEMA, "locked": True, "scheme_name": scheme_name, "cursor_size": int(cursor_size), "roles": roles, "locked_at": now}
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)
    return CursorLock(True, scheme_name, int(cursor_size), dict(roles), now)


def clear_lock() -> None:
    try:
        lock_path().unlink(missing_ok=True)
    except OSError:
        pass


def guard_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --lock-guard'
    script = Path(__file__).resolve().parent.parent / "run.py"
    return f'"{sys.executable}" "{script}" --lock-guard'


def register_startup_guard() -> None:
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, guard_command())


def remove_startup_guard() -> None:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, RUN_NAME)
    except (FileNotFoundError, OSError):
        pass


def startup_guard_command() -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, RUN_NAME)
            return str(value)
    except (FileNotFoundError, OSError):
        return ""


def locked_cursor_intact(lock: CursorLock) -> bool:
    if not lock.locked:
        return True
    try:
        import winreg
        from .models import ROLE_ORDER
        for role in ROLE_ORDER:
            if not lock.roles.get(role) or not os.path.isfile(lock.roles[role]):
                return False
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Cursors", 0, winreg.KEY_READ) as key:
            name, _ = winreg.QueryValueEx(key, "")
            size, _ = winreg.QueryValueEx(key, "CursorBaseSize")
            if name != lock.scheme_name or int(size) != int(lock.cursor_size):
                return False
            for role in ROLE_ORDER:
                value, _ = winreg.QueryValueEx(key, role)
                if os.path.normcase(value) != os.path.normcase(lock.roles[role]):
                    return False
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Cursors\Schemes", 0, winreg.KEY_READ) as key:
            registered, _ = winreg.QueryValueEx(key, lock.scheme_name)
            return bool(registered)
    except (OSError, ValueError, TypeError, ImportError):
        return False


def enforce_if_locked(lock: CursorLock | None = None) -> bool:
    state = read_lock() if lock is None else lock
    if not state.locked:
        return False
    if locked_cursor_intact(state):
        return False
    from .applier import enforce_locked_cursor
    enforce_locked_cursor(state.scheme_name, state.cursor_size, state.roles)
    return True


def guard_forever(poll_seconds: float = 1.0) -> int:
    last_error = ""
    while True:
        state = read_lock()
        if not state.locked:
            return 0
        try:
            enforce_if_locked(state)
            last_error = ""
        except Exception as exc:
            message = str(exc)
            if message != last_error and sys.stderr is not None:
                print(f"Cursor Atlas lock guard: {message}", file=sys.stderr)
            last_error = message
        time.sleep(max(0.2, poll_seconds))

