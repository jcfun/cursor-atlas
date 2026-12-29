from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from .ani import load_cover
from .fingerprint import fingerprint_variant
from .models import (
    CopyLink,
    CoverPreview,
    CursorFormatError,
    Notice,
    ROLE_ORDER,
    SchemeRecord,
    SchemeVariant,
    ScanReport,
    ScanStatistics,
    SourceReadError,
    SourceRef,
    VisualComparison,
)
from .sources import discover_variants, read_variant_bytes
from .visual import StyleFeatures, compare_style, extract_style_features
from .win_cursors import read_active_cursors, same_path


_VARIANT_SUFFIX = re.compile(r"^(?P<stem>.+?)[\s_\-]+(?P<variant>[A-Za-z]|\d{1,2})$")


def _family_key(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


@dataclass(frozen=True)
class FamilySignature:
    scheme_stem: str
    scheme_variant: str
    scheme_key: str
    dir_stem: str
    dir_variant: str
    dir_key: str


def family_signature(scheme_name: str, directory_leaf: str) -> FamilySignature:
    def split(label: str) -> tuple[str, str]:
        label = label.strip()
        match = _VARIANT_SUFFIX.match(label)
        if match and len(match.group("stem").strip()) >= 2:
            return match.group("stem").strip(), match.group("variant").upper()
        return label, ""

    scheme_stem, scheme_variant = split(scheme_name)
    dir_stem, dir_variant = split(directory_leaf)
    return FamilySignature(
        scheme_stem=scheme_stem,
        scheme_variant=scheme_variant,
        scheme_key=_family_key(scheme_stem),
        dir_stem=dir_stem,
        dir_variant=dir_variant,
        dir_key=_family_key(dir_stem),
    )


def _directory_leaf(source: SourceRef) -> str:
    if source.kind == "zip":
        return source.member_folder
    if source.kind == "folder":
        return Path(source.location).name
    return Path(source.location).name if source.location else ""


def default_scan_root(active_dir: str = "") -> str:
    home = Path(os.environ.get("USERPROFILE") or str(Path.home()))
    candidates = [home / "Desktop" / "windows鼠标指针"]
    if active_dir:
        active = Path(active_dir)
        candidates.append(active.parent.parent)
    candidates.append(home / "Desktop")
    for candidate in candidates:
        try:
            if candidate.is_dir():
                return str(candidate.resolve())
        except OSError:
            continue
    return str(home)


def _attach_cover(record: SchemeRecord) -> None:
    variant = record.primary
    if "Arrow" not in variant.roles:
        raise CursorFormatError("未声明默认角色 Arrow，无法从默认文件生成封面")
    data = read_variant_bytes(variant, "Arrow")
    image, parsed, chosen_width = load_cover(data, target_width=256)
    locator = variant.roles["Arrow"].replace("\\", "/")
    record.cover = CoverPreview(
        image=image,
        source_role="Arrow",
        source_file=locator.rsplit("/", 1)[-1],
        embedded_width=chosen_width,
        frame_count=parsed.frame_count,
        duration_ms=parsed.duration_ms if parsed.animated else 0.0,
        embedded_sizes=parsed.embedded_sizes,
    )
    for warning in parsed.warnings or []:
        if warning not in variant.notes:
            variant.notes.append(warning)


def _classify(
    record: SchemeRecord,
    active_sig: FamilySignature,
    active_features: StyleFeatures | None,
) -> None:
    sig = family_signature(record.scheme_name, _directory_leaf(record.primary.source))
    record.variant_token = sig.scheme_variant or sig.dir_variant
    record.family_key = sig.scheme_key or sig.dir_key
    record.directory_family_key = sig.dir_key
    scheme_match = bool(active_sig.scheme_key and sig.scheme_key == active_sig.scheme_key)
    dir_match = bool(active_sig.dir_key and sig.dir_key == active_sig.dir_key)
    record.same_series = scheme_match or dir_match

    reasons: list[str] = []
    if record.same_series:
        if scheme_match:
            reasons.append(
                f"方案名同族：「{active_sig.scheme_stem}」↔「{sig.scheme_stem}」"
                f"（变体 {active_sig.scheme_variant or '—'} → {sig.scheme_variant or '—'}）"
            )
        if dir_match:
            reasons.append(f"目录命名同源：{active_sig.dir_stem}* ↔ {sig.dir_stem}*（{_directory_leaf(record.primary.source)}）")
    reasons.append(
        f"角色结构：{record.primary.roles_found}/17，"
        + ("全部声明文件均可读取" if record.complete else "缺少 " + "、".join(record.primary.missing_roles))
    )

    if record.cover is not None and active_features is not None:
        try:
            candidate_features = extract_style_features(record.cover.image)
            comparison: VisualComparison = compare_style(active_features, candidate_features)
            record.visual = comparison
            record.hue_family = comparison.hue_family
            reasons.append(
                f"视觉比较（Arrow 首帧）：配色 {comparison.palette * 100:.1f}% / 轮廓 "
                f"{comparison.silhouette * 100:.1f}% / 构图 {comparison.composition * 100:.1f}% "
                f"→ 综合 {comparison.total * 100:.0f}%，{comparison.label}；主色偏{comparison.hue_family}"
            )
        except CursorFormatError as exc:
            record.preview_error = str(exc)
            reasons.append(f"视觉比较未执行：{exc}")
    elif record.preview_error:
        reasons.append(f"视觉比较未执行：{record.preview_error}")
    else:
        reasons.append("视觉比较未执行：缺少当前方案或候选的可用默认预览")

    for note in record.primary.notes:
        reasons.append(f"提示：{note}")
    record.reasons = reasons

    visual = record.visual
    tags: list[str] = []
    if record.same_series:
        record.primary_label = "同系列 · 完整方案" if record.complete else "同系列 · 不完整方案"
        record.priority = 10 if record.complete else 20
        tags.append(record.primary_label)
        if visual is not None and visual.total >= 0.52:
            tags.append(visual.label)
    elif record.complete and visual is not None and visual.total >= 0.85:
        record.primary_label = "视觉高度相近 · 完整方案"
        record.priority = 30
        tags.append(record.primary_label)
    elif record.complete and visual is not None and visual.total >= 0.70:
        record.primary_label = "视觉风格相近 · 完整方案"
        record.priority = 40
        tags.extend([record.primary_label, visual.label])
    elif record.complete:
        record.primary_label = "完整方案"
        record.priority = 50
        tags.append(record.primary_label)
        if visual is not None and visual.total >= 0.52:
            tags.append(visual.label)
    else:
        record.primary_label = "不完整方案"
        record.priority = 90
        tags.append(record.primary_label)
        if visual is not None and visual.total >= 0.52:
            tags.append(visual.label)
    record.tags = tags


def scan_library(scan_root: str | os.PathLike[str] | None = None) -> ScanReport:
    started = time.perf_counter()
    stats = ScanStatistics()
    notices: list[Notice] = []

    active_info = read_active_cursors()
    active_dir = active_info.active_dir
    root = Path(scan_root).expanduser() if scan_root else Path(default_scan_root(active_dir))
    try:
        resolved_root = str(root.resolve(strict=True))
        if not Path(resolved_root).is_dir():
            raise SourceReadError(f"扫描位置不是文件夹：{resolved_root}")
    except (OSError, SourceReadError) as exc:
        raise SourceReadError(f"扫描目录不可用：{root}（{exc}）") from exc

    if active_info.missing_roles:
        notices.append(
            Notice("warning", "当前注册表缺少或指向不存在文件的角色：" + "、".join(active_info.missing_roles))
        )

    active_variant = SchemeVariant(
        scheme_name=active_info.scheme_name or "（注册表未命名当前方案）",
        source=SourceRef("registry", active_dir, "", "当前生效方案"),
        roles=dict(active_info.roles_existing),
        missing_roles=list(active_info.missing_roles),
        entry_count=len(active_info.roles_existing),
    )
    try:
        for role in active_variant.roles:
            path = active_variant.roles[role]
            try:
                active_variant.total_bytes += os.path.getsize(path)
            except OSError:
                pass
        fingerprint_variant(active_variant)
    except SourceReadError as exc:
        notices.append(Notice("warning", f"当前方案内容指纹未能完整计算：{exc}"))

    active = SchemeRecord(
        scheme_name=active_variant.scheme_name,
        primary=active_variant,
        is_active=True,
        primary_label="使用中",
        tags=["使用中"],
        priority=0,
        reasons=[
            f"HKCU\\Control Panel\\Cursors 的默认方案名为「{active_info.scheme_name or '未命名'}」",
            f"实际映射 {len(active_info.roles_existing)}/17 个角色文件存在；全部为只读查询",
        ],
    )
    active_features: StyleFeatures | None = None
    try:
        _attach_cover(active)
        active_features = extract_style_features(active.cover.image)
        active.hue_family = active_features.hue_family
        active.tags.append("动态" if active.cover.animated else "静态")
        active.reasons.append(
            f"默认预览：Arrow → {active.cover.source_file} 的首帧，内嵌 {active.cover.embedded_width}px，"
            f"{active.cover.frame_count} 帧"
            + (f"，约 {active.cover.duration_ms / 1000.0:.1f} 秒循环" if active.cover.animated else "")
        )
    except (SourceReadError, CursorFormatError) as exc:
        active.preview_error = str(exc)
        notices.append(Notice("warning", f"当前方案未能生成默认预览：{exc}"))

    discovery = discover_variants(resolved_root, active_dir)
    notices.extend(discovery.notices)
    stats.zips_seen = discovery.zips_seen
    stats.zips_inspected = discovery.zips_inspected
    stats.zips_without_scheme = discovery.zips_without_scheme
    stats.folders_with_inf = discovery.folders_with_inf
    stats.representations_seen = len(discovery.variants)
    stats.skipped = sum(1 for notice in notices if notice.kind == "skip")

    recommendations: list[SchemeRecord] = []
    existing_by_digest: dict[str, SchemeRecord] = {}
    if active.primary.digest:
        existing_by_digest[active.primary.digest] = active

    for variant in discovery.variants:
        if variant.source.kind == "folder" and same_path(variant.source.location, active_dir):
            active.scan_same_location = True
            stats.same_location_hits += 1
            continue
        try:
            fingerprint_variant(variant)
        except SourceReadError as exc:
            stats.skipped += 1
            notices.append(Notice("skip", f"跳过候选 {variant.scheme_name}（{variant.source.describe()}）：{exc}"))
            continue

        if active.primary.digest and variant.digest == active.primary.digest:
            active.copies.append(
                CopyLink(variant, f"17 角色内容 SHA-256 清单与当前方案完全一致；来源 {variant.source.describe()}")
            )
            stats.copies_collapsed += 1
            continue

        existing = existing_by_digest.get(variant.digest)
        if existing is not None:
            existing.copies.append(
                CopyLink(variant, f"内容 SHA-256 清单与 {existing.scheme_name} 完全一致；来源 {variant.source.describe()}")
            )
            stats.copies_collapsed += 1
            continue

        record = SchemeRecord(scheme_name=variant.scheme_name, primary=variant)
        try:
            _attach_cover(record)
        except (SourceReadError, CursorFormatError) as exc:
            record.preview_error = str(exc)
            notices.append(
                Notice("warning", f"{variant.scheme_name} 未能生成默认预览：{exc}")
            )
        recommendations.append(record)
        existing_by_digest[variant.digest] = record

    active_sig = family_signature(active.scheme_name, _directory_leaf(active.primary.source))
    for record in recommendations:
        _classify(record, active_sig, active_features)

    recommendations.sort(
        key=lambda r: (
            r.priority,
            -(r.visual.total if r.visual is not None else -1.0),
            r.scheme_name.casefold(),
        )
    )
    for record in recommendations:
        if record.copies:
            names = "、".join(copy.variant.source.describe() for copy in record.copies)
            record.reasons.append(f"已归并 {len(record.copies)} 个同款副本：{names}")
    for copy_link in active.copies:
        active.reasons.append("同款副本：" + copy_link.variant.source.describe() + "（逐角色 SHA-256 一致）")

    stats.elapsed_ms = (time.perf_counter() - started) * 1000.0
    return ScanReport(
        scanned_root=resolved_root,
        active=active,
        recommendations=recommendations,
        notices=notices,
        stats=stats,
    )
