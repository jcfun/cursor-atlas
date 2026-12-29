"""Author-material catalog: recognition, footprint de-duplication and card grouping."""

from __future__ import annotations

import hashlib
import os
import re
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .fingerprint import fingerprint_variant
from .models import (
    CatalogReport,
    CopyLink,
    CursorFormatError,
    Notice,
    ROLE_ORDER,
    SchemeRecord,
    SchemeVariant,
    SkinCard,
    SourceReadError,
)
from .scanner import _attach_cover, default_scan_root, scan_library
from .sources import discover_variants
from .visual import StyleFeatures, compare_style, extract_style_features


EDITION_LABELS = {"animated": "动态", "static": "静态", "pointer_only": "纯指针", "unknown": "未标注"}
TIER_LABELS = {letter: f"{letter} 档" for letter in "ABCDE"}
EDITION_ORDER = {"animated": 0, "static": 1, "pointer_only": 2, "unknown": 3}
RATIO_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4, "": 9}


@dataclass(frozen=True)
class VariantName:
    base_key: str
    base_display: str
    edition: str
    ratio: str
    modifier: str = ""


@dataclass
class CatalogStats:
    zips_seen: int = 0
    zips_inspected: int = 0
    cursor_archives: int = 0
    ignored_non_cursor_zips: int = 0
    skipped_items: int = 0
    copies_collapsed: int = 0
    schemes_recognized: int = 0
    cards: int = 0
    multi_tier_cards: int = 0
    elapsed_ms: float = 0.0


def _key(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def parse_variant_name(name: str) -> VariantName:
    raw = name.strip()
    if re.search(r"[\u4e00-\u9fff]", raw):
        edition = "unknown"
        if "纯指针" in raw:
            edition = "pointer_only"
        elif "静态" in raw:
            edition = "static"
        elif "动态" in raw:
            edition = "animated"
        base = re.split(r"[·|｜]", raw, maxsplit=1)[0]
        base = re.sub(r"(动态版|静态版|动态皮肤|静态皮肤|纯指针皮肤|动态|静态|纯指针|皮肤)", "", base).strip(" _-")
        ratio = ""
        modifier = ""
        if "加载" in raw:
            modifier = "加载版"
        return VariantName(_key(base) or _key(raw), base or raw, edition, ratio, modifier)

    work = re.sub(r"[_-]+", " ", raw)
    ratio = ""
    match = re.search(r"\bratio\s*([abc])\b", work, flags=re.IGNORECASE)
    if match:
        ratio = match.group(1).upper()
        work = work[:match.start()] + " " + work[match.end():]

    edition = "unknown"
    for pattern, value in (
        (r"\bpointer[\s_-]*only\b", "pointer_only"),
        (r"\bpointers?\b", "pointer_only"),
        (r"\banimated\b", "animated"),
        (r"\bdynamic\b", "animated"),
        (r"\bstatic\b", "static"),
    ):
        found = re.search(pattern, work, flags=re.IGNORECASE)
        if found:
            edition = value
            work = work[:found.start()] + " " + work[found.end():]
            break

    all_tokens = re.findall(r"[A-Za-z0-9]+", work)
    modifiers: list[str] = []
    tokens: list[str] = []
    for token in all_tokens:
        if token.casefold() in ("loading", "version") or re.fullmatch(r"[rv]\d+|\d+", token, flags=re.IGNORECASE):
            modifiers.append(token)
        else:
            tokens.append(token)
    if not ratio and len(tokens) > 1 and tokens[-1].casefold() in ("a", "b", "c", "d", "e"):
        ratio = tokens.pop().upper()
    base_tokens = tokens or [raw]
    display = " ".join(base_tokens)
    return VariantName(_key("".join(base_tokens)), display, edition, ratio, " ".join(modifiers))


def _archive_label(archive_name: str) -> str:
    stem = Path(archive_name).stem
    stem = re.sub(r"^[A-E]_", "", stem)
    for prefix in ("动态皮肤_", "静态皮肤_", "纯指针皮肤_"):
        if stem.startswith(prefix):
            stem = stem[len(prefix):]
            break
    if stem in ("动态皮肤", "静态皮肤", "纯指针皮肤"):
        return ""
    return stem


def _top_folder(root: Path, variant: SchemeVariant) -> str:
    try:
        rel = Path(variant.source.location).resolve().relative_to(root.resolve())
        return rel.parts[0] if len(rel.parts) > 1 else ""
    except (ValueError, OSError):
        return ""


def _quick_key(variant: SchemeVariant) -> str:
    digest = hashlib.sha256()
    if variant.source.kind == "zip":
        with zipfile.ZipFile(variant.source.location, "r") as archive:
            for role in ROLE_ORDER:
                info = archive.getinfo(variant.roles[role].replace("\\", "/"))
                digest.update(f"{role}:{info.file_size}:{info.CRC}\n".encode("ascii"))
    else:
        for role in ROLE_ORDER:
            path = Path(variant.source.location) / Path(variant.roles[role])
            stat = path.stat()
            digest.update(f"{role}:{stat.st_size}:{int(stat.st_mtime)}\n".encode("ascii"))
    return digest.hexdigest()


def discover_roots(active_dir: str = "") -> list[str]:
    home = Path(os.environ.get("USERPROFILE") or str(Path.home()))
    found: list[str] = []
    legacy = default_scan_root(active_dir)
    if legacy and Path(legacy).is_dir():
        found.append(str(Path(legacy).resolve()))
    subscription = home / "Desktop" / "鼠标指针皮肤（订阅）"
    if subscription.is_dir():
        resolved = str(subscription.resolve())
        if os.path.normcase(resolved) not in {os.path.normcase(p) for p in found}:
            found.append(resolved)
    return found


def _scan_author_root(
    root: Path,
    reference: StyleFeatures | None,
    notices: list[Notice],
    stats: CatalogStats,
) -> list[SchemeRecord]:
    discovery = discover_variants(root)
    stats.zips_seen += discovery.zips_seen
    stats.zips_inspected += discovery.zips_inspected
    for notice in discovery.notices:
        if "包内未找到 Install.inf" in notice.message:
            stats.ignored_non_cursor_zips += 1
        else:
            notices.append(notice)
            stats.skipped_items += 1
    records: list[SchemeRecord] = []
    seen: dict[str, SchemeRecord] = {}
    for variant in discovery.variants:
        try:
            key = _quick_key(variant)
        except (OSError, KeyError, zipfile.BadZipFile, RuntimeError) as exc:
            notices.append(Notice("skip", f"跳过 {Path(variant.source.location).name}：无法校验角色内容（{exc}）"))
            stats.skipped_items += 1
            continue
        variant.digest = key
        variant.content_key = key
        existing = seen.get(key)
        if existing is not None:
            existing.copies.append(CopyLink(variant, f"归档 CRC/大小清单完全一致；来源 {variant.source.describe()}"))
            stats.copies_collapsed += 1
            continue
        info = parse_variant_name(variant.scheme_name)
        record = SchemeRecord(
            scheme_name=variant.scheme_name,
            primary=variant,
            origin="author",
            character_name=_top_folder(root, variant),
            edition=info.edition,
            ratio=info.ratio,
            variant_label=_archive_label(variant.source.archive_name),
            family_key=info.base_key,
            primary_label=EDITION_LABELS.get(info.edition, "作者方案"),
            reasons=[
                f"作者素材目录：{_top_folder(root, variant) or root.name}",
                f"Install.inf 声明的方案名：{variant.scheme_name}；{EDITION_LABELS.get(info.edition, '未标注')}版本"
                + (f"，{info.ratio} 档图标" if info.ratio else ""),
                f"角色结构：{variant.roles_found}/17，声明文件全部可读；未按文件名猜角色",
            ],
        )
        try:
            _attach_cover(record)
            if reference is not None and record.cover is not None:
                candidate = extract_style_features(record.cover.image)
                record.visual = compare_style(reference, candidate)
                record.hue_family = record.visual.hue_family
                record.reasons.append(
                    f"Arrow 首帧预览：内嵌 {record.cover.embedded_width}px，{record.cover.frame_count} 帧；"
                    f"视觉比较配色 {record.visual.palette * 100:.0f}% / 轮廓 {record.visual.silhouette * 100:.0f}% / "
                    f"构图 {record.visual.composition * 100:.0f}% → 综合 {record.visual.total * 100:.0f}%"
                )
        except (SourceReadError, CursorFormatError) as exc:
            record.preview_error = str(exc)
            notices.append(Notice("warning", f"{record.scheme_name} 未能生成默认预览：{exc}"))
            record.reasons.append(f"预览不可用：{exc}")
        records.append(record)
        seen[key] = record
        stats.cursor_archives += 1
    return records


def _primary_sort(record: SchemeRecord) -> tuple[int, int, int, int, str]:
    return (
        0 if record.complete else 1,
        0 if ("推荐" in record.variant_label or "默认" in record.variant_label) else 1,
        EDITION_ORDER.get(record.edition, 3),
        RATIO_ORDER.get(record.ratio, 3),
        record.scheme_name.casefold(),
    )


def _member_sort(record: SchemeRecord) -> tuple[int, int, str]:
    return (
        RATIO_ORDER.get(record.ratio, 3),
        EDITION_ORDER.get(record.edition, 3),
        record.scheme_name.casefold(),
    )


def scan_catalog(roots: list[str] | None = None) -> CatalogReport:
    started = time.perf_counter()
    notices: list[Notice] = []
    stats = CatalogStats()
    legacy_root = default_scan_root()
    base = scan_library(legacy_root)
    notices.extend(base.notices)
    stats.zips_seen += base.stats.zips_seen
    stats.zips_inspected += base.stats.zips_inspected
    stats.copies_collapsed += base.stats.copies_collapsed
    stats.cursor_archives += base.stats.zips_inspected
    active = base.active
    records: list[SchemeRecord] = [active, *base.recommendations]
    scanned = [base.scanned_root]
    requested = [str(Path(r).expanduser().resolve()) for r in roots] if roots is not None else discover_roots(active.primary.source.location)
    reference: StyleFeatures | None = None
    if active.cover is not None:
        try:
            reference = extract_style_features(active.cover.image)
            active.hue_family = reference.hue_family
        except CursorFormatError:
            reference = None

    normalized_legacy = os.path.normcase(base.scanned_root)
    extras: list[SchemeRecord] = []
    for root_text in requested:
        root = Path(root_text)
        if not root.is_dir():
            notices.append(Notice("skip", f"扫描目录不存在：{root}"))
            stats.skipped_items += 1
            continue
        resolved = str(root.resolve())
        if os.path.normcase(resolved) in {os.path.normcase(p) for p in scanned}:
            continue
        if os.path.normcase(resolved) == normalized_legacy:
            continue
        scanned.append(resolved)
        extras.extend(_scan_author_root(root, reference, notices, stats))

    legacy_by_name: dict[str, SchemeRecord] = {}
    for record in records:
        legacy_by_name.setdefault(record.scheme_name.casefold(), record)
    deduped_extras: list[SchemeRecord] = []
    for record in extras:
        existing = legacy_by_name.get(record.scheme_name.casefold())
        if existing is not None:
            try:
                fingerprint_variant(record.primary)
            except SourceReadError as exc:
                notices.append(Notice("skip", f"跳过 {record.scheme_name}：无法核对旧目录同款（{exc}）"))
                stats.skipped_items += 1
                continue
            if existing.primary.digest and record.primary.digest == existing.primary.digest:
                existing.copies.append(CopyLink(record.primary, f"与旧目录方案的 17 角色 SHA-256 完全一致；来源 {record.primary.source.describe()}"))
                stats.copies_collapsed += 1
                stats.cursor_archives -= 1
                continue
        deduped_extras.append(record)
    extras = deduped_extras

    matched_active: SchemeRecord | None = None
    if active.primary.source.kind == "registry":
        for record in extras:
            if record.scheme_name.casefold() == active.scheme_name.casefold():
                matched_active = record
                break
    if matched_active is not None:
        records.remove(active)
        for record in records:
            record.is_active = False
        matched_active.is_active = True
        active = matched_active
    records.extend(extras)

    for index, record in enumerate(records):
        info = parse_variant_name(record.scheme_name)
        record.edition = record.edition or info.edition
        record.ratio = record.ratio or info.ratio
        record.family_key = info.base_key
        if not record.character_name:
            record.character_name = info.base_display
        record.uid = f"r{index:04d}"

    groups: dict[str, list[SchemeRecord]] = {}
    for record in records:
        groups.setdefault(record.family_key or record.uid, []).append(record)
    cards: list[SkinCard] = []
    for index, (family_key, members) in enumerate(groups.items()):
        ordered = sorted(members, key=_member_sort)
        primary = min(members, key=_primary_sort)
        ratios = {m.ratio for m in members if m.ratio in TIER_LABELS}
        editions_present = []
        for m in ordered:
            label = EDITION_LABELS.get(m.edition, EDITION_LABELS["unknown"])
            if m.edition != "unknown" and label not in editions_present:
                editions_present.append(label)
        title = next((m.character_name for m in members if m.origin == "author" and m.character_name), "")
        title = title or primary.character_name or primary.scheme_name
        tiers = tuple(t for t in "ABCDE" if t in ratios)
        has_tiers = len(tiers) >= 3
        subtitle = f"{len(members)} 个方案"
        if editions_present:
            subtitle += " · " + " / ".join(editions_present)
        cards.append(
            SkinCard(
                uid=f"c{index:04d}", title=title, subtitle=subtitle, family_key=family_key,
                primary=primary, members=ordered, has_size_tiers=has_tiers, tiers=tiers,
                editions=tuple(editions_present),
                author="作者订阅" if any(m.origin == "author" for m in members) else "本地素材",
                series=title.split("-", 1)[0].strip() if "-" in title else title,
            )
        )

    active_card = next((card for card in cards if any(m.is_active for m in card.members)), None)
    from collections import Counter, defaultdict
    title_groups: dict[str, list[SkinCard]] = defaultdict(list)
    for card in cards:
        title_groups[card.title].append(card)
    for title, group in title_groups.items():
        if len(group) == 1:
            continue
        keeper = max(group, key=lambda c: (c.has_size_tiers, len(c.members), c.primary.complete))
        for card in group:
            if card is keeper:
                continue
            name = card.primary.scheme_name.casefold()
            if "pointer" in name or card.primary.edition == "pointer_only":
                card.title = f"{title} · 纯指针"
            else:
                card.title = f"{title} · {card.primary.scheme_name}"
    cards.sort(key=lambda card: (0 if card is active_card else 1, 0 if card.has_size_tiers else 1, card.title.casefold()))
    for i, card in enumerate(cards):
        card.uid = f"c{i:04d}"
    stats.schemes_recognized = len(records)
    stats.cards = len(cards)
    stats.multi_tier_cards = sum(1 for card in cards if card.has_size_tiers)
    stats.elapsed_ms = (time.perf_counter() - started) * 1000.0
    return CatalogReport(scanned_roots=scanned, active=active, cards=cards, notices=notices, stats=stats)
