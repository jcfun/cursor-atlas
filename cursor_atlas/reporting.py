"""Text and JSON reports."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from . import __version__
from .models import SchemeRecord, SchemeVariant, ScanReport


def _variant_dict(variant: SchemeVariant) -> dict[str, Any]:
    return {
        "scheme_name": variant.scheme_name,
        "complete": variant.complete,
        "roles_found": variant.roles_found,
        "missing_roles": list(variant.missing_roles),
        "roles": dict(variant.roles),
        "role_hashes_sha256": dict(variant.file_hashes),
        "content_digest_sha256": variant.digest,
        "total_role_bytes": variant.total_bytes,
        "entry_count": variant.entry_count,
        "source": {
            "kind": variant.source.kind,
            "location": variant.source.location,
            "member_prefix": variant.source.member_prefix,
            "display": variant.source.describe(),
        },
    }


def _record_dict(record: SchemeRecord) -> dict[str, Any]:
    cover: dict[str, Any] | None = None
    if record.cover is not None:
        cover = {
            "source_role": record.cover.source_role,
            "source_file": record.cover.source_file,
            "frame_index": 0,
            "embedded_width": record.cover.embedded_width,
            "embedded_sizes": list(record.cover.embedded_sizes),
            "frame_count": record.cover.frame_count,
            "animated": record.cover.animated,
            "duration_ms": record.cover.duration_ms,
            "in_memory_size": list(record.cover.image.size),
        }
    visual: dict[str, Any] | None = None
    if record.visual is not None:
        visual = {
            "total": round(record.visual.total, 6),
            "palette": round(record.visual.palette, 6),
            "silhouette": round(record.visual.silhouette, 6),
            "composition": round(record.visual.composition, 6),
            "label": record.visual.label,
            "hue_family": record.visual.hue_family,
            "dominant_colors": list(record.visual.dominant_colors),
        }
    return {
        "scheme_name": record.scheme_name,
        "active": record.is_active,
        "primary_label": record.primary_label,
        "tags": list(record.tags),
        "priority": record.priority,
        "complete": record.complete,
        "same_series": record.same_series,
        "variant_token": record.variant_token,
        "family_key": record.family_key,
        "source": _variant_dict(record.primary),
        "copies": [
            {"reason": copy.reason, "source": _variant_dict(copy.variant)} for copy in record.copies
        ],
        "cover": cover,
        "preview_error": record.preview_error,
        "visual": visual,
        "reasons": list(record.reasons),
    }


def report_to_dict(report: ScanReport) -> dict[str, Any]:
    return {
        "tool": f"Cursor Atlas {__version__}",
        "mode": "read-only",
        "scope_note": "仅检查 --scan 指定目录及其中的 ZIP；未写注册表、未解压、未移动或删除文件，未全盘搜索。",
        "scanned_root": report.scanned_root,
        "active": _record_dict(report.active),
        "recommendations": [_record_dict(record) for record in report.recommendations],
        "notices": [{"kind": notice.kind, "message": notice.message} for notice in report.notices],
        "statistics": asdict(report.stats),
    }


def format_human(report: ScanReport) -> str:
    lines: list[str] = []
    lines.append(f"光标图鉴 · Cursor Atlas {__version__} | {report.scanned_root}")
    lines.append("模式：只读（未写注册表 / 未解压 / 未移动或删除文件；仅扫描该目录及 ZIP，未全盘搜索）")
    lines.append("")
    a = report.active
    lines.append(f"[使用中] {a.scheme_name}  角色 {a.primary.roles_found}/17")
    lines.append(f"  来源  {a.primary.source.location}")
    lines.append(f"  映射  Arrow → {a.primary.roles.get('Arrow', '（未声明）')}")
    if a.cover is not None:
        lines.append(
            f"  封面  Arrow 首帧 · 内嵌 {a.cover.embedded_width}px · {a.cover.image.width}×{a.cover.image.height} RGBA · "
            f"{'动态 ' + str(a.cover.frame_count) + ' 帧 / ' + format(a.cover.duration_ms / 1000.0, '.1f') + ' 秒' if a.cover.animated else '静态'}"
        )
    if a.primary.digest:
        lines.append(f"  内容指纹  {a.primary.digest}")
    if a.copies:
        for copy in a.copies:
            lines.append(f"  同款副本  {copy.variant.source.describe()}  [{copy.variant.source.kind}] SHA-256 完全一致，已归并")
    else:
        lines.append("  同款副本  未发现")
    lines.append("")
    if report.recommendations:
        lines.append(f"相似方案（优先推荐 {len(report.recommendations)} 个）")
        for index, rec in enumerate(report.recommendations, 1):
            lines.append(f"{index}. [{rec.primary_label}] {rec.scheme_name}   变体 {rec.variant_token or '—'}")
            lines.append(f"   来源  {rec.primary.source.describe()}")
            lines.append(f"   结构  {rec.primary.roles_found}/17 个角色全部声明并可读" if rec.complete else f"   结构  不完整，缺少 {'、'.join(rec.primary.missing_roles)}")
            if rec.cover is not None:
                lines.append(
                    f"   封面  Arrow → {rec.cover.source_file} 首帧 · 内嵌 {rec.cover.embedded_width}px · "
                    f"{rec.cover.frame_count} 帧 / {rec.cover.duration_ms / 1000.0:.1f} 秒 · 内存 {rec.cover.image.width}×{rec.cover.image.height} RGBA"
                )
            else:
                lines.append(f"   封面  不可用：{rec.preview_error}")
            if rec.visual is not None:
                lines.append("   视觉  " + rec.visual.summary())
                lines.append(f"         主色偏{rec.visual.hue_family}；粗调色板样本 {' '.join(rec.visual.dominant_colors)}")
            for tag in rec.tags[1:]:
                lines.append(f"   标签  另见：{tag}")
            lines.append(f"   内容指纹  {rec.primary.digest}")
        lines.append("")
    else:
        lines.append("未发现可优先推荐的其它方案。")
        lines.append("")
    if report.notices:
        lines.append("提示")
        for notice in report.notices:
            lines.append(f"  [{notice.kind}] {notice.message}")
    else:
        lines.append("提示：本次扫描没有需要跳过或无法解析的项目。")
    s = report.stats
    lines.append("")
    lines.append(
        f"统计：候选表示 {s.representations_seen} · 当前目录同位置命中 {s.same_location_hits} · "
        f"归并副本 {s.copies_collapsed} · 推荐 {len(report.recommendations)} · "
        f"ZIP {s.zips_inspected}/{s.zips_seen} · 耗时 {s.elapsed_ms / 1000.0:.2f}s"
    )
    return "\n".join(lines)
