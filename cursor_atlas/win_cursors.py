"""Read-only access to the active Windows cursor configuration."""

from __future__ import annotations

import os
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .models import ROLE_ORDER, RegistryReadError


@dataclass
class ActiveCursors:
    scheme_name: str
    roles_all: dict[str, str]
    roles_existing: dict[str, str]
    missing_roles: list[str] = field(default_factory=list)
    cursor_base_size: int | None = None
    scheme_source: int | None = None
    active_dir: str = ""
    top_level_values: dict[str, str] = field(default_factory=dict)


def read_active_cursors() -> ActiveCursors:
    if sys.platform != "win32":
        raise RegistryReadError("当前原型的注册表读取仅支持 Windows。")
    import winreg

    roles_all: dict[str, str] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Cursors", 0, winreg.KEY_READ) as key:
            try:
                raw_name, _ = winreg.QueryValueEx(key, "")
                scheme_name = str(raw_name).strip()
            except FileNotFoundError:
                scheme_name = ""
            for role in ROLE_ORDER:
                try:
                    raw, _kind = winreg.QueryValueEx(key, role)
                except FileNotFoundError:
                    continue
                value = os.path.expandvars(str(raw)).strip()
                if value:
                    roles_all[role] = value
            extras: dict[str, str] = {}
            for name in ("CursorBaseSize", "Scheme Source"):
                try:
                    value, _kind = winreg.QueryValueEx(key, name)
                    extras[name] = str(value)
                except FileNotFoundError:
                    pass
    except OSError as exc:
        raise RegistryReadError(f"无法读取 HKCU\\Control Panel\\Cursors：{exc}") from exc

    def optional_int(key: str) -> int | None:
        try:
            return int(extras[key])
        except (KeyError, ValueError):
            return None

    roles_existing: dict[str, str] = {}
    missing: list[str] = []
    for role in ROLE_ORDER:
        path = roles_all.get(role)
        if path and os.path.isfile(path):
            roles_existing[role] = path
        else:
            missing.append(role)

    parents = [os.path.dirname(path) for path in roles_existing.values()]
    active_dir = Counter(os.path.normcase(p) for p in parents).most_common(1)[0][0] if parents else ""
    if active_dir:
        active_dir = next((p for p in parents if os.path.normcase(p) == active_dir), active_dir)

    return ActiveCursors(
        scheme_name=scheme_name,
        roles_all=roles_all,
        roles_existing=roles_existing,
        missing_roles=missing,
        cursor_base_size=optional_int("CursorBaseSize"),
        scheme_source=optional_int("Scheme Source"),
        active_dir=active_dir,
        top_level_values=extras,
    )


def same_path(a: str | os.PathLike[str], b: str | os.PathLike[str]) -> bool:
    if not a or not b:
        return False
    return os.path.normcase(os.path.realpath(os.fspath(a))) == os.path.normcase(os.path.realpath(os.fspath(b)))
