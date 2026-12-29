"""Parse Install.inf declarations as data; never execute them."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .models import InfParseError, InfScheme, ROLE_ORDER, ROLE_SET


_SECTION_RE = re.compile(r"^\[(.+?)\]$")
_STRING_RE = re.compile(r'^([^=]+?)\s*=\s*(?:"([^"]*)"|([^;]*?))\s*$')
_PLACEHOLDER_RE = re.compile(r"%([^%]+)%")
_WREG_RE = re.compile(
    r'^\s*HKCU\s*,\s*"Control Panel\\Cursors"\s*,\s*"?([^",]+?)"?\s*,\s*[^,]+\s*,\s*"([^"]*)"\s*$',
    re.IGNORECASE,
)
_ROLE_BY_CASEFOLD = {role.casefold(): role for role in ROLE_ORDER}


def decode_inf_bytes(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return data.decode("gb18030")
        except UnicodeDecodeError:
            return data.decode("latin-1", errors="replace")


def _sections(text: str) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    current: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        match = _SECTION_RE.match(line)
        if match:
            current = match.group(1).strip().casefold()
            result.setdefault(current, [])
            continue
        if current is not None:
            result[current].append(raw)
    return result


def _expand(value: str, strings: dict[str, str]) -> str:
    for _ in range(12):
        changed = False

        def replace(match: re.Match[str]) -> str:
            nonlocal changed
            key = match.group(1).casefold()
            if key in strings:
                changed = True
                return strings[key]
            return match.group(0)

        value = _PLACEHOLDER_RE.sub(replace, value)
        if not changed:
            break
    return value


def _normalize_relative(value: str) -> str | None:
    value = value.strip().strip('"').strip()
    if not value:
        return None
    parts = [part for part in value.replace("\\", "/").split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        return None
    leaf = parts[-1]
    if not leaf or "%" in leaf or ":" in leaf or leaf in (".", ".."):
        return None
    return leaf


def parse_install_inf(data: bytes) -> InfScheme:
    text = decode_inf_bytes(data)
    sections = _sections(text)

    strings: dict[str, str] = {}
    for raw in sections.get("strings", []):
        match = _STRING_RE.match(raw.strip())
        if not match:
            continue
        key = match.group(1).strip().casefold()
        value = match.group(2) if match.group(2) is not None else (match.group(3) or "")
        strings[key] = value.strip()
    strings = {key: _expand(value, strings) for key, value in strings.items()}

    name = strings.get("scheme_name", "").strip()
    if not name:
        raise InfParseError("Install.inf 未在 [Strings] 中声明 SCHEME_NAME")

    if "wreg" not in sections:
        raise InfParseError("Install.inf 缺少 [Wreg] 角色声明，未按文件名猜角色")

    roles: dict[str, str] = {}
    warnings: list[str] = []
    for raw in sections["wreg"]:
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        match = _WREG_RE.match(line)
        if not match:
            continue
        value_name, raw_path = match.group(1), match.group(2)
        role = _ROLE_BY_CASEFOLD.get(value_name.casefold())
        if role is None:
            continue
        expanded = _expand(raw_path, strings)
        rel = _normalize_relative(expanded)
        if rel is None:
            warnings.append(f"{role}: INF 声明的路径无法作为包内相对路径解析：{raw_path}")
            continue
        roles[role] = rel

    if not roles:
        raise InfParseError("Install.inf 的 [Wreg] 没有可用的 17 角色路径声明")
    return InfScheme(name=name, roles=roles, warnings=warnings)
