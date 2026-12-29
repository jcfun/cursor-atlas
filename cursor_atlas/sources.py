"""Read-only folder and ZIP discovery; archives are never extracted."""

from __future__ import annotations

import os
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Iterator

from .inf_parser import parse_install_inf
from .models import (
    InfParseError,
    Notice,
    ROLE_ORDER,
    ROLE_SET,
    SchemeVariant,
    SourceReadError,
    SourceRef,
)
from .win_cursors import same_path


CURSOR_EXTENSIONS = (".cur", ".ani")


@dataclass(frozen=True)
class ArchiveEntry:
    name: str
    file_size: int
    compress_size: int
    crc: int
    is_dir: bool


@dataclass
class DiscoveryResult:
    variants: list[SchemeVariant] = field(default_factory=list)
    notices: list[Notice] = field(default_factory=list)
    zips_seen: int = 0
    zips_inspected: int = 0
    zips_without_scheme: int = 0
    folders_with_inf: int = 0


class ArchiveReader:
    def __init__(self, path: str | os.PathLike[str]):
        self.path = str(path)

    def list_entries(self) -> list[ArchiveEntry]:
        try:
            with zipfile.ZipFile(self.path, "r") as archive:
                return [
                    ArchiveEntry(info.filename, info.file_size, info.compress_size, info.CRC, info.is_dir())
                    for info in archive.infolist()
                ]
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            raise SourceReadError(f"无法列出压缩包：{exc}") from exc

    def read_entry(self, name: str) -> bytes:
        try:
            with zipfile.ZipFile(self.path, "r") as archive:
                return archive.read(name)
        except (OSError, KeyError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
            raise SourceReadError(f"无法读取压缩包条目 {name!r}：{exc}") from exc


def _is_junk(name: str) -> bool:
    return "__MACOSX" in name.replace("\\", "/").split("/") or name.endswith("/")


def _build_variant(
    scheme_name: str,
    source: SourceRef,
    declared: dict[str, str],
    lookup: dict[str, tuple[str, int]],
    entry_count: int,
    inf_warnings: list[str],
) -> SchemeVariant:
    roles: dict[str, str] = {}
    missing: list[str] = []
    notes = list(inf_warnings)
    total = 0
    for role in ROLE_ORDER:
        rel = declared.get(role)
        if not rel:
            missing.append(role)
            continue
        hit = lookup.get(rel.casefold())
        if hit is None:
            missing.append(role)
            notes.append(f"{role}: INF 声明了 {rel}，但包内未找到该文件")
            continue
        actual, size = hit
        roles[role] = actual
        total += size
    return SchemeVariant(
        scheme_name=scheme_name,
        source=source,
        roles=roles,
        missing_roles=missing,
        total_bytes=total,
        entry_count=entry_count,
        notes=notes,
    )


def _scan_folder(
    folder: str,
    inf_path: str,
    discovery: DiscoveryResult,
    active_dir: str,
) -> SchemeVariant | None:
    try:
        raw_inf = Path(inf_path).read_bytes()
    except OSError as exc:
        discovery.notices.append(Notice("skip", f"跳过目录 {folder}：无法读取 Install.inf（{exc}）"))
        return None
    try:
        parsed = parse_install_inf(raw_inf)
    except InfParseError as exc:
        discovery.notices.append(Notice("skip", f"跳过目录 {Path(folder).name}：{exc}"))
        return None

    discovery.folders_with_inf += 1
    lookup: dict[str, tuple[str, int]] = {}
    file_count = 0
    try:
        for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
            dirnames[:] = [d for d in dirnames if d.casefold() != "__macosx"]
            for filename in filenames:
                full = os.path.join(dirpath, filename)
                rel = os.path.relpath(full, folder).replace("\\", "/")
                try:
                    size = os.path.getsize(full)
                except OSError:
                    continue
                lookup[rel.casefold()] = (rel, size)
                file_count += 1
    except OSError as exc:
        discovery.notices.append(Notice("skip", f"跳过目录 {Path(folder).name}：读取目录失败（{exc}）"))
        return None

    source = SourceRef("folder", os.path.abspath(folder), "", Path(folder).name)
    variant = _build_variant(parsed.name, source, parsed.roles, lookup, file_count, parsed.warnings)
    if not variant.roles:
        discovery.notices.append(
            Notice("skip", f"跳过目录 {Path(folder).name}：INF 声明的光标文件均不存在")
        )
        return None
    return variant


def _scan_zip(path: str, discovery: DiscoveryResult) -> list[SchemeVariant]:
    variants: list[SchemeVariant] = []
    try:
        with zipfile.ZipFile(path, "r") as archive:
            infos = archive.infolist()
            discovery.zips_inspected += 1
            entries = [i for i in infos if not i.is_dir() and not _is_junk(i.filename)]
            infos_with_inf = [
                i for i in entries
                if i.filename.replace("\\", "/").rsplit("/", 1)[-1].casefold() == "install.inf"
            ]
            if not infos_with_inf:
                discovery.zips_without_scheme += 1
                discovery.notices.append(
                    Notice("skip", f"跳过压缩包 {Path(path).name}：包内未找到 Install.inf，未按文件名猜角色")
                )
                return variants

            lookup_all: dict[str, tuple[str, int]] = {}
            for info in entries:
                lookup_all[info.filename.replace("\\", "/").casefold()] = (info.filename, info.file_size)

            for inf in infos_with_inf:
                inf_name = inf.filename.replace("\\", "/")
                prefix = inf_name[: len(inf_name) - len("Install.inf")]
                try:
                    raw_inf = archive.read(inf)
                except (OSError, RuntimeError, NotImplementedError, zipfile.BadZipFile) as exc:
                    discovery.notices.append(
                        Notice("skip", f"跳过 {Path(path).name} › {prefix}：无法读取 Install.inf（{exc}）")
                    )
                    continue
                try:
                    parsed = parse_install_inf(raw_inf)
                except InfParseError as exc:
                    discovery.notices.append(
                        Notice("skip", f"跳过 {Path(path).name} › {prefix or '根目录'}：{exc}")
                    )
                    continue

                prefix_cf = prefix.casefold()
                lookup: dict[str, tuple[str, int]] = {}
                prefix_count = 0
                for info in entries:
                    name = info.filename.replace("\\", "/")
                    if not name.casefold().startswith(prefix_cf):
                        continue
                    prefix_count += 1
                    rel = name[len(prefix):]
                    lookup[rel.casefold()] = (name, info.file_size)

                scheme_folder = prefix.rstrip("/").rsplit("/", 1)[-1] if prefix else Path(path).stem
                source = SourceRef("zip", os.path.abspath(path), prefix, scheme_folder)
                variant = _build_variant(
                    parsed.name, source, parsed.roles, lookup, prefix_count, parsed.warnings
                )
                if not variant.roles:
                    discovery.notices.append(
                        Notice("skip", f"跳过 {Path(path).name} › {scheme_folder}：INF 声明的光标文件均不存在")
                    )
                    continue
                variants.append(variant)
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        discovery.notices.append(Notice("skip", f"跳过压缩包 {Path(path).name}：无法以 ZIP 读取（{exc}）"))
    return variants


def discover_variants(root: str | os.PathLike[str], active_dir: str = "") -> DiscoveryResult:
    discovery = DiscoveryResult()
    root_path = Path(root)
    if not root_path.is_dir():
        raise SourceReadError(f"扫描目录不存在或不是文件夹：{root_path}")

    for dirpath, dirnames, filenames in os.walk(root_path, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d.casefold() != "__macosx")
        lower_names = {name.casefold(): name for name in filenames}
        has_inf = "install.inf" in lower_names
        cursor_files = [n for n in filenames if n.casefold().endswith(CURSOR_EXTENSIONS)]

        if has_inf:
            inf_path = os.path.join(dirpath, lower_names["install.inf"])
            variant = _scan_folder(dirpath, inf_path, discovery, active_dir)
            if variant is not None:
                discovery.variants.append(variant)
        elif cursor_files:
            discovery.notices.append(
                Notice(
                    "skip",
                    f"跳过目录 {Path(dirpath).name}：含 {len(cursor_files)} 个光标文件，"
                    "但未找到 Install.inf；不从文件名猜角色",
                )
            )

        for name in sorted(filenames):
            if name.casefold().endswith(".zip"):
                discovery.zips_seen += 1
                discovery.variants.extend(_scan_zip(os.path.join(dirpath, name), discovery))
    return discovery


@contextmanager
def open_variant_entry(variant: SchemeVariant, role: str) -> Iterator[BinaryIO]:
    locator = variant.roles.get(role)
    if not locator:
        raise SourceReadError(f"{variant.scheme_name} 未声明角色 {role}")
    try:
        if variant.source.kind == "zip":
            with zipfile.ZipFile(variant.source.location, "r") as archive:
                with archive.open(locator, "r") as handle:
                    yield handle
        else:
            path = locator if variant.source.kind == "registry" else os.path.join(
                variant.source.location, *locator.replace("\\", "/").split("/")
            )
            with open(path, "rb") as handle:
                yield handle
    except (OSError, KeyError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise SourceReadError(f"无法读取 {variant.scheme_name} / {role}：{exc}") from exc


def read_variant_bytes(variant: SchemeVariant, role: str) -> bytes:
    with open_variant_entry(variant, role) as handle:
        return handle.read()
