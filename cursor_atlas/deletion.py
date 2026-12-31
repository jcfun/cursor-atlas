"""Deletion planning for the skin library.

Two deliberately different operations live here:

* ``remove_recent_history`` only edits the in-memory history list.  The caller
  persists it to preferences; no file on disk is touched.
* ``build_delete_plan`` / ``execute_delete_plan`` handle a real card deletion.
  A card is backed by one or more source ZIPs (and sometimes an unpacked
  scheme folder).  The plan resolves the app's hard-linked ``Library`` mirror
  back to the user's original files, so deleting a card removes the real
  sources rather than only its catalogue entry.

Only files referenced by the selected card are eligible.  Built-in/registry
paths outside the configured source roots are never treated as original
files.  Originals are moved to the Windows Recycle Bin by default; the app's
own hard links, index cache and staged copies are removed separately.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from .models import CatalogReport, SchemeRecord, SchemeVariant, SkinCard


class DeleteError(Exception):
    """Raised when a real deletion cannot be planned or started safely."""


@dataclass(frozen=True)
class DeletePlan:
    card_uid: str
    title: str
    scheme_names: tuple[str, ...]
    originals: tuple[str, ...]
    managed_links: tuple[str, ...]
    derived_dirs: tuple[str, ...]
    affected_titles: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    cleanup_roots: tuple[str, ...] = ()
    original_bytes: int = 0

    @property
    def is_empty(self) -> bool:
        return not (self.originals or self.managed_links or self.derived_dirs)

    @property
    def original_count(self) -> int:
        return len(self.originals)


@dataclass
class DeleteOutcome:
    plan: DeletePlan
    deleted_originals: list[str] = field(default_factory=list)
    already_missing: list[str] = field(default_factory=list)
    removed_links: list[str] = field(default_factory=list)
    removed_derived_dirs: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)

    @property
    def success(self) -> bool:
        return not self.failed and bool(self.deleted_originals or self.removed_links or self.removed_derived_dirs)

    @property
    def deleted_files(self) -> bool:
        return bool(self.deleted_originals)


def remove_recent_history(recent: Iterable[str], scheme_name: str) -> list[str]:
    """Return a copy of *recent* without ``scheme_name``; never touches disk."""

    return [name for name in recent if name != scheme_name]


def _absolute(value: str | os.PathLike[str]) -> str:
    return os.path.abspath(os.path.expandvars(os.path.expanduser(str(value))))


def _key(value: str | os.PathLike[str]) -> str:
    return os.path.normcase(_absolute(value))


def _within(path: str | os.PathLike[str], root: str | os.PathLike[str]) -> bool:
    try:
        return os.path.commonpath([_key(path), _key(root)]) == _key(root)
    except (ValueError, OSError):
        return False


def _workspace_from_env() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "CursorAtlas"


def _variants_for(record: SchemeRecord) -> list[SchemeVariant]:
    return [record.primary, *[link.variant for link in record.copies]]


def _card_references(card: SkinCard) -> tuple[set[str], set[str]]:
    """Return absolute ZIP paths and folder paths referenced by *card*."""

    archives: set[str] = set()
    folders: set[str] = set()
    for member in card.members:
        for variant in _variants_for(member):
            source = variant.source
            if source.kind == "zip" and source.location:
                archives.add(_absolute(source.location))
            elif source.kind == "folder" and source.location:
                folders.add(_absolute(source.location))
    return archives, folders


def _identity(path: str | os.PathLike[str]) -> tuple[int, int] | None:
    try:
        stat = os.stat(path, follow_symlinks=False)
    except OSError:
        return None
    if not stat.st_ino:
        return None
    return int(stat.st_dev), int(stat.st_ino)


def _walk_files(root: str | os.PathLike[str], suffixes: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    root_text = _absolute(root)
    if not os.path.isdir(root_text):
        return found
    for dirpath, dirnames, filenames in os.walk(root_text, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if name.casefold() != "__macosx")
        for name in sorted(filenames):
            if name.casefold().endswith(suffixes):
                found.append(_absolute(os.path.join(dirpath, name)))
    return found


def _library_alias_matches(path: str, workspace: Path, roots: list[str]) -> str | None:
    """Map Library/<alias>/<relative> back to a real source root (copy fallback)."""

    library = workspace / "Library"
    if not _within(path, library):
        return None
    try:
        relative = os.path.relpath(path, library)
    except ValueError:
        return None
    parts = Path(relative).parts
    if len(parts) < 2:
        return None
    alias, tail = parts[0], Path(*parts[1:])
    for root in roots:
        base = Path(root).name
        if alias.casefold() == base.casefold() or alias.casefold().startswith(base.casefold() + "-"):
            candidate = os.path.join(root, str(tail))
            if os.path.isfile(candidate):
                try:
                    source_stat, copied_stat = os.stat(candidate), os.stat(path)
                except OSError:
                    continue
                # sync_library falls back to copy2 when hard-linking fails.
                if source_stat.st_size == copied_stat.st_size and source_stat.st_mtime_ns == copied_stat.st_mtime_ns:
                    return _absolute(candidate)
    return None


def _scheme_dirs_for(report: CatalogReport, target: SkinCard, workspace: Path) -> tuple[str, ...]:
    override = os.environ.get("CURSOR_ATLAS_DATA_DIR")
    root = Path(override) if override else workspace / "Schemes"
    try:
        root_key = _key(root)
    except OSError:
        return ()
    target_members = {id(member) for member in target.members}
    other_digests = {
        variant.digest[:24].casefold()
        for card in report.cards
        if card is not target
        for member in card.members
        if id(member) not in target_members
        for variant in _variants_for(member)
        if variant.digest
    }
    result: set[str] = set()
    for member in target.members:
        for variant in _variants_for(member):
            digest = (variant.digest or "")[:24]
            if len(digest) != 24 or digest.casefold() in other_digests:
                continue
            candidate = _absolute(root / digest)
            if _key(os.path.dirname(candidate)) == root_key and os.path.isdir(candidate):
                result.add(candidate)
    return tuple(sorted(result, key=str.casefold))


def build_delete_plan(
    report: CatalogReport,
    card_uid: str,
    source_roots: Iterable[str | os.PathLike[str]],
    *,
    workspace: str | os.PathLike[str] | None = None,
) -> DeletePlan:
    """Resolve every real source backing *card_uid* without modifying anything."""

    card = next((candidate for candidate in report.cards if candidate.uid == card_uid), None)
    if card is None:
        raise DeleteError("要删除的皮肤卡片已不存在")
    workspace_path = Path(_absolute(workspace)) if workspace is not None else _workspace_from_env()
    library = workspace_path / "Library"
    roots: list[str] = []
    for text in source_roots:
        candidate = _absolute(text)
        if os.path.isdir(candidate) and _key(candidate) not in {_key(root) for root in roots}:
            roots.append(candidate)

    ref_archives, ref_folders = _card_references(card)
    if not ref_archives and not ref_folders:
        raise DeleteError("这张卡片没有可追溯的原始皮肤文件")

    # Read-only snapshots of the app mirror and the configured user sources.
    managed_files = _walk_files(library, (".zip",))
    external_files = [path for root in roots for path in _walk_files(root, (".zip",))]
    external_by_identity: dict[tuple[int, int], list[str]] = {}
    managed_by_identity: dict[tuple[int, int], list[str]] = {}
    for path in external_files:
        identity = _identity(path)
        if identity is not None:
            external_by_identity.setdefault(identity, []).append(path)
    for path in managed_files:
        identity = _identity(path)
        if identity is not None:
            managed_by_identity.setdefault(identity, []).append(path)

    originals: set[str] = set()
    managed_links: set[str] = set()
    missing: set[str] = set()

    for path in sorted(ref_archives, key=str.casefold):
        exists = os.path.isfile(path)
        if not exists:
            missing.add(path)
        identity = _identity(path) if exists else None
        if _within(path, library):
            managed_links.add(path)
            if identity is not None:
                peers = external_by_identity.get(identity, [])
                originals.update(peer for peer in peers if not _within(peer, workspace_path))
                managed_links.update(
                    peer for peer in managed_by_identity.get(identity, []) if _within(peer, library)
                )
            if not any(peer for peer in external_by_identity.get(identity, ()) if not _within(peer, workspace_path)):
                fallback = _library_alias_matches(path, workspace_path, roots)
                if fallback is not None:
                    originals.add(fallback)
        else:
            # Source ZIPs are normally outside the app workspace.  A path only
            # counts as an original if it really lives below a supplied source
            # root; registry paths, URLs and arbitrary paths are never removed.
            if any(_within(path, root) for root in roots):
                if exists:
                    originals.add(path)
                if identity is not None:
                    originals.update(
                        peer for peer in external_by_identity.get(identity, []) if not _within(peer, workspace_path)
                    )
                    managed_links.update(
                        peer for peer in managed_by_identity.get(identity, []) if _within(peer, library)
                    )
            elif exists:
                raise DeleteError(f"源文件不在已配置的素材目录中，拒绝删除：{path}")

    # Unpacked source folders (including a legacy registry scheme installed
    # below a user source root) are real sources too.  The app's own staging
    # directory is never included here.
    for folder in sorted(ref_folders, key=str.casefold):
        if _within(folder, workspace_path / "Schemes"):
            continue
        if os.path.isdir(folder):
            if any(_within(folder, root) for root in roots):
                originals.add(folder)
            else:
                raise DeleteError(f"源文件夹不在已配置的素材目录中，拒绝删除：{folder}")
        else:
            missing.add(folder)
    for member in card.members:
        primary = member.primary
        if primary.source.kind == "registry" and primary.source.location:
            folder = _absolute(primary.source.location)
            if any(_within(folder, root) for root in roots):
                if os.path.isdir(folder):
                    originals.add(folder)
                elif os.path.exists(folder):
                    originals.add(folder)
                # Registry paths under Windows or the app's Schemes staging
                # directory are intentionally ignored.

    # Refuse to treat the roots themselves as disposable files.
    originals = {path for path in originals if not any(_key(path) == _key(root) for root in roots)}
    managed_links = {path for path in managed_links if _within(path, library)}

    # If another catalogue card points at the same real archive/folder, report
    # it so the confirmation can say that those cards disappear as well.
    affected: set[str] = {card.title}
    if originals:
        original_ids = {_identity(path) for path in originals if _identity(path) is not None}
        original_keys = {_key(path) for path in originals}
        for other in report.cards:
            if other is card:
                continue
            other_archives, other_folders = _card_references(other)
            hit = bool({_key(p) for p in other_archives | other_folders} & (original_keys | {_key(p) for p in ref_archives | ref_folders if _within(p, library)}))
            if not hit and original_ids:
                hit = any(_identity(p) in original_ids for p in other_archives | other_folders if os.path.exists(p))
            if hit:
                affected.add(other.title)

    original_bytes = 0
    for path in originals:
        try:
            if os.path.isdir(path):
                for dirpath, _dirs, files in os.walk(path):
                    original_bytes += sum(os.stat(os.path.join(dirpath, name)).st_size for name in files)
            else:
                original_bytes += os.stat(path).st_size
        except OSError:
            pass

    cleanup_roots = tuple(dict.fromkeys([*roots, str(library)]))
    return DeletePlan(
        card_uid=card.uid,
        title=card.title,
        scheme_names=tuple(member.scheme_name for member in card.members),
        originals=tuple(sorted(originals, key=str.casefold)),
        managed_links=tuple(sorted(managed_links, key=str.casefold)),
        derived_dirs=_scheme_dirs_for(report, card, workspace_path),
        affected_titles=tuple(sorted(affected, key=str.casefold)),
        missing=tuple(sorted(missing, key=str.casefold)),
        cleanup_roots=cleanup_roots,
        original_bytes=original_bytes,
    )


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("wFunc", ctypes.c_uint),
        ("pFrom", ctypes.c_void_p),
        ("pTo", ctypes.c_void_p),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", ctypes.c_int),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_void_p),
    ]


FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400


def recycle_path(path: str | os.PathLike[str]) -> None:
    """Move one file or directory to the Windows Recycle Bin."""

    if sys.platform != "win32":
        raise OSError("回收到站仅支持 Windows")
    target = _absolute(path)
    if not os.path.lexists(target):
        raise FileNotFoundError(target)
    buffer = ctypes.create_unicode_buffer(target + "\0")
    operation = _SHFILEOPSTRUCTW()
    operation.hwnd = None
    operation.wFunc = FO_DELETE
    operation.pFrom = ctypes.cast(buffer, ctypes.c_void_p)
    operation.pTo = None
    operation.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    ole32 = ctypes.windll.ole32
    shell32 = ctypes.windll.shell32
    initialized = False
    try:
        hr = ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
        initialized = hr in (0, 1)
    except Exception:
        pass
    try:
        shell32.SHFileOperationW.argtypes = [ctypes.POINTER(_SHFILEOPSTRUCTW)]
        shell32.SHFileOperationW.restype = ctypes.c_int
        result = shell32.SHFileOperationW(ctypes.byref(operation))
    finally:
        if initialized:
            ole32.CoUninitialize()
    if result != 0:
        raise OSError(f"移入回收站失败（错误码 {result}）")
    if operation.fAnyOperationsAborted:
        raise OSError("移入回收站被中止")
    if os.path.lexists(target):
        raise OSError("系统未移除该文件，可能仍被其他程序占用")


def _prune_empty_parents(path: str, roots: Iterable[str]) -> None:
    parent = os.path.dirname(path)
    while parent and any(_within(parent, root) and _key(parent) != _key(root) for root in roots):
        try:
            os.rmdir(parent)
        except OSError:
            break
        next_parent = os.path.dirname(parent)
        if next_parent == parent:
            break
        parent = next_parent


def execute_delete_plan(
    plan: DeletePlan,
    *,
    trash: Callable[[Path], None] | None = None,
) -> DeleteOutcome:
    """Move originals to trash and remove the app's own mirrors/staging copies."""

    move_to_trash = trash or recycle_path
    outcome = DeleteOutcome(plan=plan)

    for text in plan.originals:
        path = Path(text)
        if not os.path.lexists(text):
            outcome.already_missing.append(text)
            continue
        try:
            move_to_trash(path)
        except Exception as exc:
            outcome.failed.append((text, str(exc)))
        else:
            if os.path.lexists(text):
                outcome.failed.append((text, "操作已返回，但原文件仍然存在"))
            else:
                outcome.deleted_originals.append(text)

    # Keep the mirror intact when an original could not be removed.  Otherwise
    # unlinking only the mirror would hide the failure while the real file
    # would still occupy disk space.
    if not outcome.failed:
        library = next((root for root in plan.cleanup_roots if os.path.basename(root.rstrip("\\/")).casefold() == "library"), None)
        for text in plan.managed_links:
            if library is not None and not _within(text, library):
                continue
            if not os.path.lexists(text):
                continue
            try:
                os.unlink(text)
            except OSError as exc:
                outcome.failed.append((text, f"清理应用镜像失败：{exc}"))
            else:
                outcome.removed_links.append(text)
        for text in plan.derived_dirs:
            if not os.path.isdir(text):
                continue
            try:
                shutil.rmtree(text)
            except OSError as exc:
                outcome.failed.append((text, f"清理应用暂存副本失败：{exc}"))
            else:
                outcome.removed_derived_dirs.append(text)
        for text in [*plan.originals, *plan.managed_links]:
            _prune_empty_parents(text, plan.cleanup_roots)

    return outcome


def format_size(size: int) -> str:
    value = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} GB"
