from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


ROLE_ORDER: tuple[str, ...] = (
    "Arrow", "Help", "AppStarting", "Wait", "Crosshair", "IBeam", "NWPen", "No",
    "SizeNS", "SizeWE", "SizeNWSE", "SizeNESW", "SizeAll", "UpArrow", "Hand", "Pin", "Person",
)

ROLE_SET = frozenset(ROLE_ORDER)

ROLE_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("常用指向", ("Arrow", "UpArrow", "Hand", "Help")),
    ("文本与绘制", ("IBeam", "NWPen", "Crosshair")),
    ("忙碌与禁用", ("Wait", "AppStarting", "No")),
    ("调整与移动", ("SizeNS", "SizeWE", "SizeNWSE", "SizeNESW", "SizeAll")),
    ("位置与人物", ("Pin", "Person")),
)

ROLE_LABELS_ZH: dict[str, str] = {
    "Arrow": "正常选择",
    "Help": "帮助选择",
    "AppStarting": "后台运行",
    "Wait": "忙碌",
    "Crosshair": "精确选择",
    "IBeam": "文本选择",
    "NWPen": "手写",
    "No": "不可用",
    "SizeNS": "垂直调整",
    "SizeWE": "水平调整",
    "SizeNWSE": "对角调整 1",
    "SizeNESW": "对角调整 2",
    "SizeAll": "移动",
    "UpArrow": "候选选择",
    "Hand": "链接选择",
    "Pin": "位置选择",
    "Person": "人物选择",
}


class CursorAtlasError(Exception):
    pass


class RegistryReadError(CursorAtlasError):
    pass


class InfParseError(CursorAtlasError):
    pass


class CursorFormatError(CursorAtlasError):
    pass


class SourceReadError(CursorAtlasError):
    pass


class ApplyError(CursorAtlasError):
    pass


@dataclass(frozen=True)
class SourceRef:
    kind: str
    location: str
    member_prefix: str = ""
    display_name: str = ""

    @property
    def archive_name(self) -> str:
        return Path(self.location).name if self.kind == "zip" else ""

    @property
    def member_folder(self) -> str:
        return self.member_prefix.rstrip("/").rsplit("/", 1)[-1]

    def describe(self) -> str:
        if self.kind == "zip":
            return f"{self.archive_name} › {self.member_folder or '（根目录）'}"
        if self.kind == "folder":
            return str(self.location)
        return f"注册表当前配置 · {self.location}"


@dataclass
class InfScheme:
    name: str
    roles: dict[str, str]
    warnings: list[str] = field(default_factory=list)


@dataclass
class SchemeVariant:
    scheme_name: str
    source: SourceRef
    roles: dict[str, str]
    missing_roles: list[str]
    total_bytes: int = 0
    entry_count: int = 0
    file_hashes: dict[str, str] = field(default_factory=dict)
    digest: str = ""
    notes: list[str] = field(default_factory=list)
    content_key: str = ""

    @property
    def complete(self) -> bool:
        return not self.missing_roles and len(self.roles) == len(ROLE_ORDER)

    @property
    def roles_found(self) -> int:
        return len(self.roles)


@dataclass
class CopyLink:
    variant: SchemeVariant
    reason: str


@dataclass
class VisualComparison:
    total: float
    palette: float
    silhouette: float
    composition: float
    label: str
    dominant_colors: tuple[str, ...] = ()
    hue_family: str = ""

    def summary(self) -> str:
        return (
            f"配色 {self.palette * 100:.1f}% · 轮廓 {self.silhouette * 100:.1f}% · "
            f"构图 {self.composition * 100:.1f}% → 综合 {self.total * 100:.0f}%"
        )


@dataclass
class CoverPreview:
    image: Any
    source_role: str = "Arrow"
    source_file: str = ""
    embedded_width: int = 0
    frame_count: int = 1
    duration_ms: float = 0.0
    embedded_sizes: tuple[int, ...] = ()

    @property
    def animated(self) -> bool:
        return self.frame_count > 1


@dataclass
class SchemeRecord:
    scheme_name: str
    primary: SchemeVariant
    is_active: bool = False
    copies: list[CopyLink] = field(default_factory=list)
    scan_same_location: bool = False
    variant_token: str = ""
    family_key: str = ""
    directory_family_key: str = ""
    same_series: bool = False
    primary_label: str = ""
    tags: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    priority: int = 999
    visual: VisualComparison | None = None
    cover: CoverPreview | None = None
    preview_error: str = ""
    hue_family: str = ""
    uid: str = ""
    origin: str = ""
    character_name: str = ""
    edition: str = ""
    ratio: str = ""
    variant_label: str = ""

    @property
    def complete(self) -> bool:
        return self.primary.complete


@dataclass
class Notice:
    kind: str
    message: str


@dataclass
class ScanStatistics:
    representations_seen: int = 0
    same_location_hits: int = 0
    copies_collapsed: int = 0
    skipped: int = 0
    zips_seen: int = 0
    zips_inspected: int = 0
    zips_without_scheme: int = 0
    folders_with_inf: int = 0
    elapsed_ms: float = 0.0


@dataclass
class ScanReport:
    scanned_root: str
    active: SchemeRecord
    recommendations: list[SchemeRecord]
    notices: list[Notice]
    stats: ScanStatistics

    @property
    def all_records(self) -> list[SchemeRecord]:
        return [self.active, *self.recommendations]


@dataclass
class SkinCard:
    uid: str
    title: str
    subtitle: str
    family_key: str
    primary: SchemeRecord
    members: list[SchemeRecord] = field(default_factory=list)
    has_size_tiers: bool = False
    tiers: tuple[str, ...] = ()
    editions: tuple[str, ...] = ()
    author: str = ""
    series: str = ""

    def active_member(self) -> SchemeRecord | None:
        return next((member for member in self.members if member.is_active), None)


@dataclass
class CatalogReport:
    scanned_roots: list[str]
    active: SchemeRecord
    cards: list[SkinCard]
    notices: list[Notice]
    stats: Any

    def all_records(self) -> list[SchemeRecord]:
        return [member for card in self.cards for member in card.members]
