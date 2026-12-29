"""Read-only RIFF/ACON and PNG-backed cursor-frame reader."""

from __future__ import annotations

import io
import struct
from dataclasses import dataclass
from typing import Any

from PIL import Image

from .models import CursorFormatError


_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True)
class IcoEntry:
    width: int
    height: int
    bits_per_pixel: int
    size: int
    offset: int


@dataclass
class ParsedCursor:
    kind: str
    frames: list[bytes]
    steps: int = 1
    declared_frames: int = 1
    rates: tuple[int, ...] = ()
    header_rate: int = 0
    embedded_sizes: tuple[int, ...] = ()
    warnings: list[str] | None = None

    @property
    def frame_count(self) -> int:
        return len(self.frames)

    @property
    def animated(self) -> bool:
        return self.kind == "ANI" and len(self.frames) > 1

    @property
    def duration_ms(self) -> float:
        if self.kind != "ANI":
            return 0.0
        if self.rates:
            jiffies = sum(self.rates[: self.steps] or self.rates)
        else:
            jiffies = max(self.header_rate, 1) * max(self.steps, 1)
        return jiffies * 1000.0 / 60.0

    @property
    def frame_delay_ms(self) -> float:
        if self.kind != "ANI":
            return 0.0
        if self.rates:
            return (sum(self.rates[: self.steps] or self.rates) / max(len(self.rates[: self.steps] or self.rates), 1)) * 1000.0 / 60.0
        return max(self.header_rate, 1) * 1000.0 / 60.0

    def entries(self, frame_index: int = 0) -> list[IcoEntry]:
        return _ico_entries(self.frames[frame_index])

    def render(self, frame_index: int, target_width: int = 256) -> tuple[Image.Image, int]:
        if not self.frames:
            raise CursorFormatError("光标不包含任何帧")
        frame = self.frames[frame_index % len(self.frames)]
        entries = _ico_entries(frame)
        png_entries = [e for e in entries if frame[e.offset:e.offset + 8] == _PNG_SIGNATURE]
        chosen_width = entries[0].width
        try:
            if png_entries:
                chosen = min(png_entries, key=lambda e: (abs(e.width - target_width), e.width))
                chosen_width = chosen.width
                with Image.open(io.BytesIO(frame[chosen.offset:chosen.offset + chosen.size])) as im:
                    image = im.convert("RGBA")
            else:
                with Image.open(io.BytesIO(frame)) as im:
                    chosen_width = im.width
                    image = im.convert("RGBA")
        except Exception as exc:
            raise CursorFormatError(f"无法解码光标帧：{exc}") from exc
        if image.width <= 0 or image.height <= 0:
            raise CursorFormatError("解出的帧尺寸无效")
        if image.width != target_width:
            ratio = target_width / float(image.width)
            new_size = (target_width, max(1, round(image.height * ratio)))
            image = image.resize(new_size, Image.Resampling.LANCZOS)
        return image, chosen_width


def _ico_entries(container: bytes) -> list[IcoEntry]:
    if len(container) < 6:
        raise CursorFormatError("光标帧目录过短")
    reserved, kind, count = struct.unpack_from("<HHH", container, 0)
    if reserved != 0 or kind not in (1, 2) or count <= 0 or count > 512:
        raise CursorFormatError("不是有效的 ICO/CUR 帧目录")
    if len(container) < 6 + 16 * count:
        raise CursorFormatError("ICO/CUR 目录被截断")
    entries: list[IcoEntry] = []
    for index in range(count):
        width, height, _colors, _reserved, _planes, bits, size, offset = struct.unpack_from(
            "<BBBBHHII", container, 6 + 16 * index
        )
        width = width or 256
        height = height or 256
        if size <= 0 or offset + size > len(container):
            continue
        entries.append(IcoEntry(width, height, bits, size, offset))
    if not entries:
        raise CursorFormatError("ICO/CUR 帧没有可用的图像条目")
    return entries


def _parse_ani(data: bytes) -> ParsedCursor:
    if len(data) < 12 or data[0:4] != b"RIFF" or data[8:12] != b"ACON":
        raise CursorFormatError("不是 RIFF/ACON 动画光标")
    pos = 12
    header: tuple[int, ...] | None = None
    rates: list[int] = []
    frames: list[bytes] = []
    warnings: list[str] = []
    end = len(data)
    while pos + 8 <= end:
        chunk_id = data[pos:pos + 4]
        size = struct.unpack_from("<I", data, pos + 4)[0]
        start = pos + 8
        finish = start + size
        if finish > end:
            raise CursorFormatError("ANI 数据块超出文件长度")
        payload = data[start:finish]
        if chunk_id == b"anih":
            if size < 36:
                raise CursorFormatError("ANI anih 头长度不足")
            header = struct.unpack_from("<9I", payload, 0)
        elif chunk_id == b"rate":
            rates = list(struct.unpack_from("<" + "I" * (size // 4), payload, 0))
        elif chunk_id == b"LIST" and len(payload) >= 4 and payload[:4] == b"fram":
            p = 4
            while p + 8 <= len(payload):
                sub_id = payload[p:p + 4]
                sub_size = struct.unpack_from("<I", payload, p + 4)[0]
                sub_start = p + 8
                sub_end = sub_start + sub_size
                if sub_end > len(payload):
                    raise CursorFormatError("ANI fram 子块被截断")
                if sub_id in (b"icon", b"cur "):
                    frames.append(payload[sub_start:sub_end])
                p = sub_end + (sub_size & 1)
        pos = finish + (size & 1)
    if header is None:
        raise CursorFormatError("ANI 缺少 anih 头")
    _cb, declared_frames, steps, _cx, _cy, _bits, _planes, header_rate, _flags = header
    if not frames:
        raise CursorFormatError("ANI 未包含 icon/cur 帧")
    if declared_frames and declared_frames != len(frames):
        warnings.append(f"anih 声明 {declared_frames} 帧，实际读出 {len(frames)} 帧；按实际帧预览")
    sizes = tuple(sorted({e.width for e in _ico_entries(frames[0])}))
    return ParsedCursor(
        kind="ANI",
        frames=frames,
        steps=steps or len(frames),
        declared_frames=declared_frames,
        rates=tuple(rates),
        header_rate=header_rate,
        embedded_sizes=sizes,
        warnings=warnings,
    )


def parse_cursor(data: bytes) -> ParsedCursor:
    if data[0:4] == b"RIFF":
        return _parse_ani(data)
    if len(data) >= 6 and data[0:2] == b"\x00\x00" and data[2:4] in (b"\x01\x00", b"\x02\x00"):
        kind = "ICO" if data[2:4] == b"\x01\x00" else "CUR"
        entries = _ico_entries(data)
        return ParsedCursor(
            kind=kind,
            frames=[data],
            embedded_sizes=tuple(sorted({e.width for e in entries})),
        )
    raise CursorFormatError("不支持的光标格式；仅识别 RIFF/ACON .ani 与 PNG 编码的 CUR/ICO")


def load_cover(data: bytes, target_width: int = 256) -> tuple[Any, ParsedCursor, int]:
    parsed = parse_cursor(data)
    image, chosen_width = parsed.render(0, target_width)
    return image, parsed, chosen_width


def load_animation(data: bytes, target_width: int = 256) -> tuple[list[Image.Image], ParsedCursor]:
    parsed = parse_cursor(data)
    frames: list[Image.Image] = []
    for index in range(parsed.frame_count):
        image, _ = parsed.render(index, target_width)
        frames.append(image)
    return frames, parsed
