"""Tkinter Canvas UI: responsive cards, themes, detail previews."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import math
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

from PIL import Image, ImageDraw, ImageTk

from . import __version__
from .applier import (
    CURSOR_SIZE_MAX, CURSOR_SIZE_MIN, CURSOR_SIZE_STEP, ApplyResult, apply_scheme,
    current_cursor_size, default_backup_path, has_default_backup, restore_default_backup, undo_apply,
)
from .project_info import (
    DEVELOPER_BILI_URL, DEVELOPER_BILI_UID, DEVELOPER_NAME, DEVELOPER_STATEMENT,
    DEVELOPER_STATEMENT_SIGNATURE, DEVELOPER_STATEMENT_TITLE, SKIN_AUTHOR_BILI_UID,
    SKIN_AUTHOR_BILI_URL, SKIN_AUTHOR_NAME, repository_configured, repository_url,
)
from .lock_state import CursorLock, clear_lock, enforce_if_locked, read_lock, register_startup_guard, remove_startup_guard, save_lock, startup_guard_command, guard_command
from .updater import UpdateResult, api_endpoint, check_for_update, summarize_release_notes
from .self_update import UpdateInstallError, download_update, runtime_channel, stage_update
from .win_cursors import read_active_cursors
from .catalog import EDITION_LABELS, discover_roots, scan_catalog
from .deletion import DeleteError, DeletePlan, build_delete_plan, execute_delete_plan, format_size, remove_recent_history
from .ani import load_animation, parse_cursor
from .models import (
    ApplyError,
    CatalogReport,
    CursorFormatError,
    ROLE_GROUPS,
    ROLE_LABELS_ZH,
    SchemeRecord,
    SkinCard,
    SourceReadError,
)
from .scanner import _attach_cover
from .sources import read_variant_bytes
from .stage import render_scene
from .workspace import library_dir, scan_workspace, workspace_dir


@dataclass(frozen=True)
class Palette:
    name: str
    dark: bool
    bg: str
    panel: str
    panel_hover: str
    panel_soft: str
    border: str
    border_strong: str
    text: str
    dim: str
    faint: str
    accent: str
    accent_dark: str
    accent_text: str
    accent_line: str
    on_accent: str
    green: str
    green_dark: str
    purple: str
    purple_dark: str
    warning: str
    success: str
    tile: str
    tile_ink: str
    logo_ink: str
    float: str


THEMES: dict[str, Palette] = {
    "dark": Palette(
        "dark", True, "#10141c", "#1a2130", "#222c3f", "#0d121b", "#2b374a", "#41516b",
        "#eef3fa", "#a2afc2", "#74839a", "#70b7ff", "#1b3554", "#b5d9ff", "#355c8a", "#071827",
        "#63dfa9", "#123d33", "#c4a5ff", "#2c2444", "#ffd080", "#7dddb8", "#7d8490", "#151b24", "#0a1828", "#252f42",
    ),
    "light": Palette(
        "light", False, "#f1f4f9", "#ffffff", "#f6faff", "#e8eef6", "#dde5ef", "#b5c3d6",
        "#182338", "#53627a", "#7a899d", "#1f65d6", "#ddeBff", "#17509e", "#9dbce8", "#ffffff",
        "#0b7c59", "#d9f5ea", "#6340b8", "#ece4fb", "#9a5800", "#0b7a63", "#8b94a3", "#141b26", "#ffffff", "#ffffff",
    ),
}

FONT_UI = "Microsoft YaHei UI"
FONT_LATIN = "Segoe UI"
FONT_MONO = "Consolas"
CARD_H = 282
CARD_GAP = 24
MIN_CARD_W = 470
MAX_CONTENT_W = 2240
FONT_PRESETS: dict[str, tuple[str, float]] = {
    "small": ("小", 0.90),
    "standard": ("标准", 1.00),
    "large": ("大", 1.15),
    "huge": ("特大", 1.30),
}
_FONT_SCALE = 1.0


def set_font_scale(scale: float) -> None:
    global _FONT_SCALE
    _FONT_SCALE = max(0.75, min(1.5, float(scale)))
    _FONT_CACHE.clear()


def ui_font(size: int, weight: str = "normal", family: str = FONT_UI) -> tuple[str, int, str]:
    return (family, -max(7, int(round(size * _FONT_SCALE))), weight)


_FONT_CACHE: dict[tuple[str, int, str], tkfont.Font] = {}


def font_metrics(font: tuple[str, int, str]) -> tkfont.Font:
    if font not in _FONT_CACHE:
        _FONT_CACHE[font] = tkfont.Font(family=font[0], size=font[1], weight=font[2])
    return _FONT_CACHE[font]


def text_width(text: str, font: tuple[str, int, str]) -> int:
    return font_metrics(font).measure(text)


def clip_text(text: str, font: tuple[str, int, str], max_width: int, middle: bool = False) -> str:
    if max_width <= 0:
        return ""
    if text_width(text, font) <= max_width:
        return text
    if middle:
        keep = max(4, len(text) // 2)
        left, right = text[:keep], text[-keep:]
        while left and right and text_width(left + "…" + right, font) > max_width:
            if len(left) >= len(right):
                left = left[:-1]
            else:
                right = right[1:]
        return left + "…" + right
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if text_width(text[:mid] + "…", font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "…"


def rounded(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, radius: float, **kwargs: Any) -> int:
    r = max(0.0, min(radius, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=24, **kwargs)


def pill(
    canvas: tk.Canvas, x: float, y: float, text: str, font: tuple[str, int, str], fg: str, bg: str,
    *, pad_x: int = 12, pad_y: int = 6, tags: tuple[str, ...] = (),
) -> tuple[float, float]:
    width = text_width(text, font) + pad_x * 2
    height = font_metrics(font).metrics("linespace") + pad_y * 2
    rounded(canvas, x, y, x + width, y + height, height / 2.0, fill=bg, outline="", tags=tags)
    canvas.create_text(x + width / 2.0, y + height / 2.0, text=text, font=font, fill=fg, anchor="center", tags=tags)
    return width, height


def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def danger_colors(palette: Palette) -> tuple[str, str, str]:
    """Return foreground, soft background and outline for destructive controls."""

    if palette.dark:
        return "#ff7b89", "#3a1822", "#ff93a0"
    return "#b4233a", "#fdecef", "#d14960"


def make_tile_photo(image: Image.Image, size: int, palette: Palette, *, radius: int = 22, padding: int = 8) -> ImageTk.PhotoImage:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    tile = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    tile.paste(Image.new("RGBA", (size, size), hex_rgb(palette.tile) + (255,)), (0, 0), mask)
    inner = image.convert("RGBA").copy()
    inner.thumbnail((size - padding * 2, size - padding * 2), Image.Resampling.LANCZOS)
    tile.alpha_composite(inner, ((size - inner.width) // 2, (size - inner.height) // 2))
    return ImageTk.PhotoImage(tile)


def make_panel_photo(image: Image.Image, width: int, height: int, palette: Palette, radius: int = 16, padding: int = 10) -> ImageTk.PhotoImage:
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
    panel = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    top = hex_rgb(palette.tile)
    bottom = tuple(max(0, c - 12) for c in top)
    base = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(base)
    for y in range(height):
        color = tuple(int(top[i] * (1 - y / max(height - 1, 1)) + bottom[i] * y / max(height - 1, 1)) for i in range(3))
        draw.line((0, y, width, y), fill=color + (255,))
    panel.paste(base, (0, 0), mask)
    inner = image.convert("RGBA").copy()
    inner.thumbnail((width - padding * 2, height - padding * 2), Image.Resampling.LANCZOS)
    panel.alpha_composite(inner, ((width - inner.width) // 2, (height - inner.height) // 2))
    return ImageTk.PhotoImage(panel)


def apply_titlebar(window: tk.Misc, dark: bool) -> None:
    if sys.platform != "win32":
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        value = ctypes.c_int(1 if dark else 0)
        for attribute in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            ) == 0:
                break
    except Exception:
        pass


class _Rect(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def work_area(root: tk.Misc) -> tuple[int, int, int, int]:
    if sys.platform == "win32":
        try:
            rect = _Rect()
            if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0):
                return rect.left, rect.top, rect.right, rect.bottom
        except Exception:
            pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def apply_window_mode(root: tk.Tk, mode: str) -> None:
    left, top, right, bottom = work_area(root)
    full_w, full_h = right - left, bottom - top
    width = full_w // 2 if mode == "half" else full_w
    if sys.platform == "win32":
        try:
            root.update_idletasks()
            root.state("normal")
            hwnd = int(root.frame(), 16)
            user32 = ctypes.windll.user32
            user32.SetWindowPos.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, ctypes.c_uint,
            ]
            user32.SetWindowPos(hwnd, None, left, top, width, full_h, 0x0004 | 0x0010)
            root.update_idletasks()
            if abs(root.winfo_width() - (width if mode == "half" else full_w)) < 260:
                return
        except Exception:
            pass
    root.geometry(f"{max(900, width - 16)}x{max(640, full_h - 52)}+{left}+{top}")


class PopupMenu:
    def __init__(self, app: "CursorAtlasApp"):
        self.app = app
        self.theme = app.theme
        self.top = tk.Toplevel(app.root)
        self.top.overrideredirect(True)
        self.top.configure(bg=self.theme.panel)
        try:
            self.top.attributes("-topmost", True)
        except tk.TclError:
            pass
        self.items = app.menu_items()
        self.width = 258
        self.row_h = 36
        self.sep_h = 9
        self.pad = 8
        height = self.pad * 2 + sum(self.sep_h if row[0] == "sep" else self.row_h for row in self.items)
        self.height = height
        right = app.root.winfo_rootx() + app.width - app.margin_right
        top_y = app.root.winfo_rooty() + 76
        x = max(4, right - self.width)
        y = min(top_y, max(4, app.root.winfo_screenheight() - height - 8))
        self.top.geometry(f"{self.width}x{height}+{x}+{y}")
        self.canvas = tk.Canvas(self.top, width=self.width, height=height, bg=self.theme.panel, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self._draw()
        self.top.bind("<Escape>", lambda _e: self.close())
        self.top.bind("<Button-1>", lambda _e: self.close())
        self.canvas.bind("<Button-1>", lambda _e: self.close(), add="+")
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        try:
            self.top.grab_set()
            self.top.focus_force()
        except tk.TclError:
            pass

    def close(self) -> None:
        if getattr(self, "_closed", False):
            return
        self._closed = True
        try:
            self.top.grab_release()
        except tk.TclError:
            pass
        try:
            self.top.destroy()
        except tk.TclError:
            pass
        if self.app._popup is self:
            self.app._popup = None

    def _draw(self) -> None:
        p, c = self.theme, self.canvas
        w, h, pad = self.width, self.height, self.pad
        rounded(c, 0, 0, w - 1, h - 1, 14, fill=p.panel, outline=p.border_strong, width=1)
        y = pad
        for index, item in enumerate(self.items):
            if item[0] == "sep":
                c.create_line(16, y + 4, w - 16, y + 4, fill=p.border, width=1)
                y += self.sep_h
                continue
            _, label, shortcut, callback, checked = item
            tag = f"menu_row_{index}"
            shape = rounded(c, 6, y + 1, w - 6, y + self.row_h - 2, 8, fill=p.panel, outline="", tags=(tag,))
            row_font = ui_font(11, "bold" if checked else "normal")
            if checked:
                c.create_text(24, y + self.row_h / 2, text="●", font=ui_font(9, "bold"), fill=p.accent, tags=(tag,))
            c.create_text(42 if checked else 24, y + self.row_h / 2, text=label, font=row_font, fill=p.accent if checked else p.text, anchor="w", tags=(tag,))
            if shortcut:
                c.create_text(w - 22, y + self.row_h / 2, text=shortcut, font=ui_font(10), fill=p.faint, anchor="e", tags=(tag,))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.accent_dark), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, on=checked: c.itemconfigure(s, fill=p.accent_dark if on else p.panel))
            c.tag_bind(tag, "<Button-1>", lambda _e, fn=callback: self._invoke(fn))
            y += self.row_h

    def _invoke(self, callback: Any) -> None:
        self.close()
        self.app.root.after_idle(callback)


class ActionMenu:
    """Small anchored popup for contextual actions (including red/danger rows)."""

    def __init__(self, app: "CursorAtlasApp", items: list[tuple[Any, ...]], x: int, y: int, width: int = 320):
        self.app = app
        self.theme = app.theme
        self.items = items
        self._closed = False
        self._outside_job: str | None = None
        self._delete_rects: list[tuple[int, int, int, int]] = []
        self._buttons_down = (False, False, False)
        self.width = width
        self.pad = 8
        self.row_h = 40
        self.header_h = 57
        self.sep_h = 9
        height = self.pad * 2
        for item in items:
            if item[0] == "sep":
                height += self.sep_h
            elif item[0] == "header":
                height += self.header_h
            else:
                height += self.row_h
        self.height = height
        screen_w, screen_h = app.root.winfo_screenwidth(), app.root.winfo_screenheight()
        px = max(6, min(int(x), screen_w - self.width - 6))
        py = max(6, min(int(y), screen_h - self.height - 10))
        self._screen_x, self._screen_y = px, py
        self.top = tk.Toplevel(app.root)
        self.top.overrideredirect(True)
        self.top.configure(bg=self.theme.panel)
        try:
            self.top.attributes("-topmost", True)
        except tk.TclError:
            pass
        self.top.geometry(f"{self.width}x{self.height}+{px}+{py}")
        self.canvas = tk.Canvas(self.top, width=self.width, height=self.height, bg=self.theme.panel, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self._draw()
        self.top.bind("<Escape>", lambda _e: self.close())
        self.canvas.bind("<Button-1>", lambda _e: self.top.after_idle(self.close), add="+")
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        try:
            self.top.focus_force()
        except tk.TclError:
            pass
        if sys.platform == "win32":
            # Do not hold a Tk grab: a click outside should dismiss the menu
            # (and may still reach the control underneath). Global button
            # polling also catches clicks on the desktop or in other apps.
            self._buttons_down = self._pointer_buttons_down()
            self._schedule_outside_poll()

    @staticmethod
    def _pointer_buttons_down() -> tuple[bool, bool, bool]:
        try:
            user32 = ctypes.windll.user32
            user32.GetAsyncKeyState.restype = ctypes.c_short
            return tuple(bool(user32.GetAsyncKeyState(vk) & 0x8000) for vk in (0x01, 0x02, 0x04))  # type: ignore[return-value]
        except Exception:
            return False, False, False

    @staticmethod
    def _pointer_position() -> tuple[int, int]:
        point = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
        return int(point.x), int(point.y)

    def _schedule_outside_poll(self) -> None:
        if not self._closed:
            self._outside_job = self.app.root.after(18, self._poll_outside)

    def _inside_delete(self, position: tuple[int, int]) -> bool:
        x, y = position
        return any(left <= x <= right and top <= y <= bottom for left, top, right, bottom in self._delete_rects)

    def _poll_outside(self) -> None:
        self._outside_job = None
        if self._closed:
            return
        current = self._pointer_buttons_down()
        pressed = any(now and not before for now, before in zip(current, self._buttons_down))
        if pressed and not self._inside_delete(self._pointer_position()):
            self.close()
            return
        self._buttons_down = current
        self._schedule_outside_poll()

    def close(self) -> None:
        if getattr(self, "_closed", False):
            return
        self._closed = True
        if self._outside_job is not None:
            try:
                self.app.root.after_cancel(self._outside_job)
            except (tk.TclError, ValueError):
                pass
            self._outside_job = None
        try:
            self.top.grab_release()
        except tk.TclError:
            pass
        try:
            self.top.destroy()
        except tk.TclError:
            pass
        if self.app._popup is self:
            self.app._popup = None

    def _draw(self) -> None:
        p, c = self.theme, self.canvas
        w, h, pad = self.width, self.height, self.pad
        danger, danger_bg, danger_line = danger_colors(p)
        rounded(c, 0, 0, w - 1, h - 1, 14, fill=p.panel, outline=p.border_strong, width=1)
        y = pad
        for index, item in enumerate(self.items):
            if item[0] == "sep":
                c.create_line(16, y + 4, w - 16, y + 4, fill=p.border, width=1)
                y += self.sep_h
                continue
            if item[0] == "header":
                title, subtitle = str(item[1]), str(item[2])
                c.create_text(18, y + 15, text=clip_text(title, ui_font(11, "bold"), w - 36), font=ui_font(11, "bold"), fill=p.text, anchor="w")
                c.create_text(18, y + 37, text=clip_text(subtitle, ui_font(9), w - 36), font=ui_font(9), fill=p.dim, anchor="w")
                y += self.header_h
                continue
            label, callback, is_danger = item[1], item[2], bool(item[3]) if len(item) > 3 else False
            tag = f"action_row_{index}"
            fg, hover_bg, outline = (danger, danger_bg, danger_line) if is_danger else (p.text, p.accent_dark, p.accent_line)
            shape = rounded(c, 6, y + 1, w - 6, y + self.row_h - 2, 9, fill=p.panel, outline=p.border, width=1, tags=(tag,))
            if is_danger:
                self._delete_rects.append((self._screen_x + 6, self._screen_y + y + 1, self._screen_x + w - 6, self._screen_y + y + self.row_h - 2))
                c.create_text(23, y + self.row_h / 2, text="●", font=ui_font(8, "bold"), fill=fg, tags=(tag,))
                c.create_text(41, y + self.row_h / 2, text=label, font=ui_font(11, "bold"), fill=fg, anchor="w", tags=(tag,))
            else:
                c.create_text(24, y + self.row_h / 2, text=label, font=ui_font(11), fill=fg, anchor="w", tags=(tag,))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape, bg=hover_bg, ol=outline: (c.itemconfigure(s, fill=bg, outline=ol), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel, outline=p.border), c.configure(cursor="")))
            c.tag_bind(tag, "<Button-1>", lambda _e, fn=callback: self._invoke(fn))
            y += self.row_h

    def _invoke(self, callback: Any) -> None:
        self.close()
        self.app.root.after_idle(callback)


class AboutDialog:
    def __init__(self, app: "CursorAtlasApp"):
        self.top = tk.Toplevel(app.root)
        p = app.theme
        self.top.withdraw()
        self.top.title("关于光标图鉴")
        self.top.configure(bg=p.bg)
        self.top.resizable(False, False)
        self.top.transient(app.root)
        w, h = 590, 404
        x = app.root.winfo_rootx() + max(0, (app.width - w) // 2)
        y = app.root.winfo_rooty() + max(0, (app.height - h) // 2)
        self.top.geometry(f"{w}x{h}+{x}+{y}")
        c = tk.Canvas(self.top, width=w, height=h, bg=p.bg, highlightthickness=0)
        c.pack(fill="both", expand=True)
        rounded(c, 26, 26, 70, 70, 13, fill=p.accent, outline="")
        c.create_polygon(40, 38, 59, 56, 49, 56, 55, 67, 49, 69, 44, 58, 39, 63, fill=p.on_accent, outline="")
        c.create_text(86, 42, text="光标图鉴", font=ui_font(23, "bold"), fill=p.text, anchor="w")
        c.create_text(87, 72, text=f"CURSOR ATLAS   ·   v{__version__}", font=ui_font(10, "bold", FONT_LATIN), fill=p.dim, anchor="w")
        c.create_text(30, 112, text="本地 Windows 鼠标指针皮肤识别与一键应用工具", font=ui_font(15, "bold"), fill=p.text, anchor="w")
        lines = [
            "识别当前方案与作者素材，把同系列大中小档位归入主图标卡片。",
            "扫描只读：不解压到磁盘、不写被扫描目录，预览与特征都在内存。",
            "仅点击“应用”后，才把所选方案复制到应用数据目录并写入当前用户光标设置。",
        ]
        for i, line in enumerate(lines):
            c.create_text(30, 158 + i * 27, text=line, font=ui_font(11), fill=p.dim, anchor="nw")
        x0 = 30
        for label, fg, bg in [("只读扫描", p.green, p.green_dark), ("一键应用", p.accent_text, p.accent_dark), ("免安装 Python", p.purple, p.purple_dark)]:
            width, _ = pill(c, x0, 262, label, ui_font(10, "bold"), fg, bg, pad_x=12, pad_y=6)
            x0 += width + 10
        c.create_text(30, 312, text="界面：Tkinter Canvas  ·  图像：Pillow  ·  特征：NumPy", font=ui_font(10), fill=p.faint, anchor="w")
        rounded(c, w - 142, h - 62, w - 30, h - 26, 18, fill=p.accent, outline="", tags=("about_ok",))
        c.create_text(w - 86, h - 44, text="知道了", font=ui_font(11, "bold"), fill=p.on_accent, tags=("about_ok",))
        c.tag_bind("about_ok", "<Button-1>", lambda _e: self.top.destroy())
        c.tag_bind("about_ok", "<Enter>", lambda _e: c.configure(cursor="hand2"))
        c.tag_bind("about_ok", "<Leave>", lambda _e: c.configure(cursor=""))
        self.top.protocol("WM_DELETE_WINDOW", self.top.destroy)
        self.top.bind("<Escape>", lambda _e: self.top.destroy())
        self.top.deiconify()
        self.top.lift()
        apply_titlebar(self.top, p.dark)


class DeveloperNoticeDialog:
    def __init__(self, app: "CursorAtlasApp"):
        self.app = app
        p = app.theme
        self._closed = False
        self.top = tk.Toplevel(app.root)
        self.top.withdraw()
        self.top.title(f"{DEVELOPER_STATEMENT_TITLE} · 光标图鉴")
        self.top.configure(bg=p.bg)
        self.top.resizable(False, False)
        self.top.transient(app.root)
        self.w = 780 if app.width >= 900 else 680
        self.h = 690
        x = app.root.winfo_rootx() + max(0, (app.width - self.w) // 2)
        y = app.root.winfo_rooty() + max(0, (app.height - self.h) // 2)
        self.top.geometry(f"{self.w}x{self.h}+{x}+{y}")
        self.canvas = tk.Canvas(self.top, width=self.w, height=self.h, bg=p.bg, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.note_id: int | None = None
        self._draw()
        self.top.protocol("WM_DELETE_WINDOW", self.close_without_ack)
        self.top.bind("<Escape>", lambda _e: self.close_without_ack())
        self.top.deiconify()
        self.top.lift()
        apply_titlebar(self.top, p.dark)
        try:
            self.top.grab_set()
            self.top.focus_force()
        except tk.TclError:
            pass

    def _draw(self) -> None:
        c, p, w, h = self.canvas, self.app.theme, self.w, self.h
        c.configure(bg=p.bg)
        c.delete("all")
        c.create_rectangle(0, 0, w, 8, fill=p.accent, outline="")
        rounded(c, 44, 42, 100, 98, 16, fill=p.accent, outline="")
        c.create_polygon(59, 58, 86, 82, 72, 82, 80, 96, 72, 99, 65, 86, 58, 92, fill=p.logo_ink, outline="")
        c.create_text(120, 54, text=DEVELOPER_STATEMENT_TITLE, font=ui_font(26, "bold"), fill=p.text, anchor="w")
        c.create_text(121, 88, text=f"光标图鉴  ·  {DEVELOPER_NAME} 出品的鼠标启动器", font=ui_font(11), fill=p.dim, anchor="w")
        c.create_line(44, 122, w - 44, 122, fill=p.border, width=1)
        y = 150.0
        for index, paragraph in enumerate(DEVELOPER_STATEMENT):
            font = ui_font(14, "bold") if index == 0 else ui_font(13)
            item = c.create_text(48, y, text=paragraph, font=font, fill=p.text if index in (0, 1) else p.dim, anchor="nw", width=w - 96)
            box = c.bbox(item)
            y = (box[3] if box else y + 24) + 16
        c.create_text(w - 52, y + 4, text=DEVELOPER_STATEMENT_SIGNATURE, font=ui_font(12, "bold"), fill=p.accent_text, anchor="ne")
        c.create_line(48, h - 146, w - 48, h - 146, fill=p.border, width=1)
        repo_ok = repository_configured()
        note = "将在浏览器打开开源仓库，登录后点击 Star 即可支持项目。" if repo_ok else "仓库 URL 待补充：配置 project_info.py 后即可跳转并点 Star。"
        self.note_id = c.create_text(48, h - 128, text=note, font=ui_font(10), fill=p.dim if repo_ok else p.warning, anchor="w")
        by1, by2 = h - 92, h - 42
        star_tag, ok_tag = "notice_star", "notice_ack"
        self.star_shape = rounded(c, 44, by1, 350, by2, 25, fill=p.accent_dark, outline=p.accent_line, width=1, tags=(star_tag,))
        c.create_text(197, (by1 + by2) / 2, text="★  为开源仓库点个 Star", font=ui_font(12, "bold"), fill=p.accent_text, tags=(star_tag,))
        c.tag_bind(star_tag, "<Button-1>", lambda _e: self._click_star())
        c.tag_bind(star_tag, "<Enter>", lambda _e: (c.itemconfigure(self.star_shape, fill=p.accent, outline=p.accent), c.configure(cursor="hand2")))
        c.tag_bind(star_tag, "<Leave>", lambda _e: (c.itemconfigure(self.star_shape, fill=p.accent_dark, outline=p.accent_line), c.configure(cursor="")))
        self.ok_shape = rounded(c, w - 204, by1, w - 44, by2, 25, fill=p.accent, outline=p.accent, width=1, tags=(ok_tag,))
        c.create_text(w - 124, (by1 + by2) / 2, text="我已知晓", font=ui_font(12, "bold"), fill=p.on_accent, tags=(ok_tag,))
        c.tag_bind(ok_tag, "<Button-1>", lambda _e: self.acknowledge())
        c.tag_bind(ok_tag, "<Enter>", lambda _e: (c.itemconfigure(self.ok_shape, fill=p.accent_text, outline=p.text), c.configure(cursor="hand2")))
        c.tag_bind(ok_tag, "<Leave>", lambda _e: (c.itemconfigure(self.ok_shape, fill=p.accent, outline=p.accent), c.configure(cursor="")))

    def _click_star(self) -> None:
        if not repository_configured():
            self.canvas.itemconfigure(self.note_id, text="仓库 URL 待补充：请先配置 project_info.REPOSITORY_URL 或环境变量。", fill=self.app.theme.warning)
            return
        opened = self.app._launch_url(repository_url())
        if self.note_id is not None and self.canvas.winfo_exists():
            self.canvas.itemconfigure(self.note_id, text="已打开开源仓库，欢迎点亮 Star ★" if opened else "无法调用默认浏览器，请手动访问仓库地址。", fill=self.app.theme.green if opened else self.app.theme.warning)

    def acknowledge(self) -> None:
        self.app._acknowledge_developer_notice()
        self._close()

    def close_without_ack(self) -> None:
        self._close()

    def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.top.grab_release()
        except tk.TclError:
            pass
        try:
            self.top.destroy()
        except tk.TclError:
            pass
        if self.app._notice_dialog is self:
            self.app._notice_dialog = None


class UpdateNoticeDialog:
    """One-time release announcement. Acknowledgement is keyed by version."""

    def __init__(self, app: "CursorAtlasApp", result: UpdateResult):
        self.app = app
        self.result = result
        self.theme = app.theme
        self._closed = False
        self._downloading = False
        self._done = False
        self._poll_job: str | None = None
        self._messages: queue.Queue[tuple[Any, ...]] = queue.Queue()
        p = self.theme
        self.items = summarize_release_notes(result.notes, max_items=5, max_chars=110)
        if not self.items:
            self.items = ["上游已发布新版本，包含体验改进与问题修复。"]
        self.w = 720
        self.h = max(470, 176 + len(self.items) * 42 + 132)
        self.top = tk.Toplevel(app.root)
        self.top.withdraw()
        self.top.title(f"发现新版本 v{result.latest_version} · 光标图鉴")
        self.top.configure(bg=p.bg)
        self.top.resizable(False, False)
        self.top.transient(app.root)
        x = app.root.winfo_rootx() + max(0, (app.width - self.w) // 2)
        y = app.root.winfo_rooty() + max(0, (app.height - self.h) // 2)
        self.top.geometry(f"{self.w}x{self.h}+{x}+{y}")
        self.canvas = tk.Canvas(self.top, width=self.w, height=self.h, bg=p.bg, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.note_id: int | None = None
        self._draw()
        self.top.protocol("WM_DELETE_WINDOW", self.acknowledge)
        self.top.bind("<Escape>", lambda _e: self.acknowledge())
        self.top.deiconify()
        self.top.lift()
        apply_titlebar(self.top, p.dark)
        try:
            self.top.grab_set()
            self.top.focus_force()
        except tk.TclError:
            pass

    def _draw(self) -> None:
        c, p, w, h = self.canvas, self.theme, self.w, self.h
        c.create_rectangle(0, 0, w, 8, fill=p.accent, outline="")
        rounded(c, 44, 38, 102, 96, 17, fill=p.accent_dark, outline=p.accent_line, width=1)
        c.create_text(73, 65, text="↑", font=ui_font(24, "bold", FONT_LATIN), fill=p.accent, anchor="center")
        c.create_text(122, 52, text=f"发现新版本 v{self.result.latest_version}", font=ui_font(24, "bold"), fill=p.text, anchor="w")
        c.create_text(123, 86, text=f"当前 v{self.result.current_version}  ·  上游开源仓库已发布更新", font=ui_font(10), fill=p.dim, anchor="w")
        c.create_line(46, 120, w - 46, 120, fill=p.border, width=1)
        c.create_text(48, 145, text="本次更新", font=ui_font(13, "bold"), fill=p.accent_text, anchor="w")
        y = 181.0
        item_font = ui_font(12)
        for text in self.items:
            c.create_oval(52, y + 7, 59, y + 14, fill=p.accent, outline="")
            c.create_text(72, y, text=clip_text(text, item_font, w - 122), font=item_font, fill=p.text, anchor="nw")
            y += 42
        note_y = y + 8
        self.note_id = c.create_text(48, note_y, text="点击“立即更新”将自动下载、校验并覆盖安装，完成后自动重启新版。", font=ui_font(10), fill=p.dim, anchor="nw", width=w - 96)
        by1, by2 = h - 78, h - 32
        close_tag, go_tag = "update_ack", "update_go"
        close_shape = rounded(c, 44, by1, 206, by2, 23, fill=p.panel, outline=p.border_strong, width=1, tags=(close_tag,))
        c.create_text(125, (by1 + by2) / 2, text="知道了", font=ui_font(11, "bold"), fill=p.dim, tags=(close_tag,))
        c.tag_bind(close_tag, "<Button-1>", lambda _e: self.acknowledge())
        c.tag_bind(close_tag, "<Enter>", lambda _e: (c.itemconfigure(close_shape, fill=p.panel_hover, outline=p.accent_line), c.configure(cursor="hand2")))
        c.tag_bind(close_tag, "<Leave>", lambda _e: (c.itemconfigure(close_shape, fill=p.panel, outline=p.border_strong), c.configure(cursor="")))
        go_shape = rounded(c, w - 230, by1, w - 44, by2, 23, fill=p.accent, outline=p.accent, width=1, tags=(go_tag,))
        self.go_text_id = c.create_text(w - 137, (by1 + by2) / 2, text="立即更新", font=ui_font(12, "bold"), fill=p.on_accent, tags=(go_tag,))
        c.tag_bind(go_tag, "<Button-1>", lambda _e: self.start_update())
        c.tag_bind(go_tag, "<Enter>", lambda _e: (c.itemconfigure(go_shape, fill=p.accent_text, outline=p.text), c.configure(cursor="hand2")))
        c.tag_bind(go_tag, "<Leave>", lambda _e: (c.itemconfigure(go_shape, fill=p.accent, outline=p.accent), c.configure(cursor="")))

    def start_update(self) -> None:
        if self._closed or self._downloading or self._done:
            return
        self._downloading = True
        p = self.theme
        try:
            self.canvas.itemconfigure(self.note_id, text="正在连接上游更新源并测速下载…", fill=p.accent_text)
            self.canvas.itemconfigure(self.go_text_id, text="正在下载…", fill=p.faint)
        except tk.TclError:
            pass
        channel = runtime_channel()

        def worker() -> None:
            try:
                downloaded = download_update(self.result, channel, progress=lambda got, total: self._messages.put(("progress", got, total)))
                self._messages.put(("staging", downloaded.path.name))
                if channel == "source":
                    self._messages.put(("source", str(downloaded.path)))
                    return
                stage_update(downloaded, self.result)
            except Exception as exc:
                self._messages.put(("error", str(exc)))
            else:
                self._messages.put(("ready",))

        threading.Thread(target=worker, name="cursor-atlas-download-update", daemon=True).start()
        self._poll_update()

    def _poll_update(self) -> None:
        self._poll_job = None
        if self._closed:
            return
        p = self.theme
        try:
            while True:
                message = self._messages.get_nowait()
                kind = message[0]
                if kind == "progress":
                    got, total = int(message[1]), int(message[2])
                    if total > 0:
                        percent = min(100, int(got * 100 / total))
                        text = f"正在下载更新包 {percent}% · {got / 1048576:.1f} / {total / 1048576:.1f} MB"
                    else:
                        text = f"正在下载更新包 · 已接收 {got / 1048576:.1f} MB"
                    self.canvas.itemconfigure(self.note_id, text=text, fill=p.accent_text)
                elif kind == "staging":
                    self.canvas.itemconfigure(self.note_id, text="下载完成并通过 SHA-256 校验，正在准备覆盖安装…", fill=p.accent_text)
                elif kind == "ready":
                    self._done = True
                    self._downloading = False
                    self.app._acknowledge_update(self.result.latest_version)
                    self.canvas.itemconfigure(self.note_id, text="更新已准备就绪，正在关闭旧版、覆盖安装并自动重启…", fill=p.green)
                    self.canvas.itemconfigure(self.go_text_id, text="正在安装…", fill=p.green)
                    self.top.after(350, self._finish_restart)
                    return
                elif kind == "source":
                    self._downloading = False
                    self._done = True
                    self.app._acknowledge_update(self.result.latest_version)
                    self.canvas.itemconfigure(self.note_id, text="更新包已下载并通过校验（源码运行不覆盖开发目录）：" + clip_text(str(message[1]), ui_font(9), self.w - 100, middle=True), fill=p.green)
                    return
                elif kind == "error":
                    self._downloading = False
                    self.canvas.itemconfigure(self.note_id, text="更新失败：" + clip_text(str(message[1]), ui_font(10), self.w - 100), fill=p.warning)
                    self.canvas.itemconfigure(self.go_text_id, text="重试更新", fill=p.on_accent)
        except queue.Empty:
            pass
        if not self._done:
            self._poll_job = self.top.after(70, self._poll_update)

    def _finish_restart(self) -> None:
        if self._closed:
            return
        self.app._acknowledge_update(self.result.latest_version)
        self.app._on_close()

    def acknowledge(self) -> None:
        if self._closed or self._downloading or self._done:
            return
        self.app._acknowledge_update(self.result.latest_version)
        self._close()

    def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._poll_job is not None:
            try:
                self.top.after_cancel(self._poll_job)
            except (tk.TclError, ValueError):
                pass
            self._poll_job = None
        try:
            self.top.grab_release()
        except tk.TclError:
            pass
        try:
            self.top.destroy()
        except tk.TclError:
            pass
        if self.app._update_dialog is self:
            self.app._update_dialog = None


class CursorAtlasApp:
    TOPBAR_H = 86
    STATUS_H = 32
    GAP = 18
    SEARCH_HINT = "搜索名称、系列或作者…"

    def __init__(self, root: tk.Tk, initial_scan: str | list[str] | None = None, theme_name: str = "dark", view_mode: str = "half", initial_action: str = ""):
        self.root = root
        self.initial_scan = initial_scan
        self._initial_action = initial_action
        self._after_scan_toast: tuple[str, str, int] | None = None
        self.theme_name = theme_name if theme_name in THEMES else "dark"
        self.theme = THEMES[self.theme_name]
        self.view_mode = view_mode if view_mode in ("half", "full") else "half"
        self.report: CatalogReport | None = None
        self._last_error: BaseException | None = None
        self._scan_time = ""
        self._generation = 0
        self._results: queue.Queue[tuple[int, CatalogReport | None, BaseException | None]] = queue.Queue()
        self._apply_results: queue.Queue[tuple[str, Any, BaseException | None]] = queue.Queue()
        self._instance_actions: queue.Queue[str] = queue.Queue()
        self._instance_server: Any = None
        self._photos: list[ImageTk.PhotoImage] = []
        self._detail: DetailWindow | None = None
        self._popup: PopupMenu | None = None
        self._search_window_id: int | None = None
        self._notice_dialog: DeveloperNoticeDialog | None = None
        self._update_results: queue.Queue[tuple[UpdateResult | None, BaseException | None]] = queue.Queue()
        self._update_checking = False
        self._update_check_manual = False
        self._update_result: UpdateResult | None = None
        self._update_dialog: UpdateNoticeDialog | None = None
        self._update_notice_ack_version = ""
        self._auto_update_job: str | None = None
        self._developer_notice_ack = False
        self._lock = CursorLock()
        self._lock_error = ""
        self._lock_watchdog_job: str | None = None
        self._lock_after_apply: tuple[str, int] | None = None
        self._resize_job: str | None = None
        self._poll_job: str | None = None
        self._loading_target = ""
        self._scan_roots: list[str] | None = None
        self._nav = "all"
        self._filter = "all"
        self._sort = "recent"
        self._search_text = ""
        self._search_placeholder = True
        self._selected_card_uid: str | None = None
        self._selected_record_uid: str | None = None
        self._selected_variant: dict[str, str] = {}
        self._tech_open = False
        self._scene = "desktop"
        self._grid_scroll = 0
        self._grid_max_scroll = 0
        self._grid_content_h = 0
        self._grid_viewport_h = 0
        self._grid_cols = 2
        self._scroll_thumb_id: int | None = None
        self._applying = False
        self._apply_target = ""
        self._last_apply: ApplyResult | None = None
        self._toast: tuple[str, str] | None = None
        self._toast_job: str | None = None
        self._spinner_job: str | None = None
        self._spinner_index = 0
        self._cta_text_id: int | None = None
        self._drawer_slide_job: str | None = None
        self._drawer_enter = False
        self._stage_job: str | None = None
        self._stage_idle_job: str | None = None
        self._canvas_cursor = ""
        self._stage_photo: ImageTk.PhotoImage | None = None
        self._stage_image_id: int | None = None
        self._stage_pending: tuple[SchemeRecord, int, int, int, int] | None = None
        self._stage_frames: list[Image.Image] = []
        self._stage_bg: Image.Image | None = None
        self._stage_geom: tuple[int, int, int, int] | None = None
        self._stage_tick = 0
        self._anim_cache: dict[str, tuple[list[Image.Image], Any]] = {}
        self._scene_cache: dict[tuple[str, str, int, int], Image.Image] = {}
        self._favorites: set[str] = set()
        self._recent: list[str] = []
        self._extra_roots: list[str] = []
        self._font_preset = "standard"
        self._cursor_size = current_cursor_size()
        self._cursor_size_preview = self._cursor_size
        self._size_dragging = False
        self._size_track_x1 = 0.0
        self._size_track_x2 = 0.0
        self._drawer_size_items: dict[str, int] = {}
        self._source_roots: list[str] = []
        self._prefs_path = self._prefs_file()
        self._search_job: str | None = None
        self._drawer_slide_offset = 0
        self._stage_parsed: Any = None
        self._load_prefs()
        self._lock = read_lock()
        self._lock_error = self._lock.error
        if self._lock.locked:
            try:
                enforce_if_locked(self._lock)
                register_startup_guard()
                self._cursor_size = current_cursor_size()
                self._cursor_size_preview = self._cursor_size
            except BaseException as exc:
                if isinstance(exc, KeyboardInterrupt):
                    raise
                self._lock_error = str(exc)

        self.root.title("光标图鉴 · Cursor Atlas")
        self.root.configure(bg=self.theme.bg)
        self.root.minsize(1180, 700)
        self.root.resizable(True, True)
        apply_window_mode(self.root, self.view_mode)
        self.root.update_idletasks()
        self.width = max(1180, self.root.winfo_width())
        self.height = max(700, self.root.winfo_height())
        self.canvas = tk.Canvas(self.root, bg=self.theme.bg, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.search_entry = tk.Entry(self.root, relief="flat", bd=0, highlightthickness=0, font=ui_font(11), bg=self.theme.panel, fg=self.theme.faint, insertbackground=self.theme.text, selectbackground=self.theme.accent, selectforeground=self.theme.on_accent)
        self.search_entry.insert(0, self.SEARCH_HINT)
        self.search_entry.bind("<FocusIn>", self._search_focus_in)
        self.search_entry.bind("<FocusOut>", self._search_focus_out)
        self.search_entry.bind("<KeyRelease>", self._search_key)
        self.search_entry.bind("<Escape>", self._search_escape)
        self.search_entry.bind("<MouseWheel>", self._on_search_wheel, add="+")
        self.canvas.bind("<MouseWheel>", self._on_wheel, add="+")
        self.canvas.bind("<Motion>", self._on_canvas_motion, add="+")
        self.canvas.bind("<Leave>", self._on_canvas_leave, add="+")
        self.root.bind("<Configure>", self._on_configure, add="+")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        for sequence, handler in (
            ("<F5>", self._hotkey_rescan), ("<Control-o>", self._hotkey_choose),
            ("<F11>", self._hotkey_view), ("<Control-t>", self._hotkey_theme),
            ("<Control-f>", self._hotkey_search),
        ):
            self.root.bind(sequence, handler)
        apply_titlebar(self.root, self.theme.dark)
        self._poll_job = self.root.after(80, self._poll_results)
        requested: str | list[str] | None = initial_scan
        if requested is None and self._extra_roots:
            requested = list(dict.fromkeys([*discover_roots(), *self._extra_roots]))
        if initial_action == "switch-skin":
            self._after_scan_toast = ("info", "已进入皮肤切换 · 选择一张卡片即可预览或应用", 5200)
        self.start_scan(requested)
        if initial_action == "switch-skin":
            # Explorer may still be in its "Show desktop" state when the native
            # menu command starts us; explicitly restore and foreground twice
            # (immediately and after the first paint) so Windows cannot leave
            # the newly launched window minimized behind the desktop.
            self.root.after(40, self._activate_window)
            self.root.after(420, self._activate_window)
        if not self._developer_notice_ack:
            self.root.after(320, self._maybe_show_developer_notice)
        self._lock_watchdog_job = self.root.after(1000, self._lock_watchdog)
        if os.environ.get("CURSOR_ATLAS_DISABLE_AUTO_UPDATE") != "1":
            self._auto_update_job = self.root.after(1300, self._auto_check_updates)

    def _prefs_file(self) -> Path:
        local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local) / "CursorAtlas" / "preferences.json"

    def _load_prefs(self) -> None:
        try:
            data = json.loads(self._prefs_path.read_text(encoding="utf-8"))
            self._favorites = {str(x) for x in data.get("favorites", [])}
            self._recent = [str(x) for x in data.get("recent", [])][:5]
            self._scene = data.get("scene", "desktop") if data.get("scene") in ("desktop", "document", "game") else "desktop"
            preset = data.get("font_preset", "standard")
            self._font_preset = preset if preset in FONT_PRESETS else "standard"
            self._developer_notice_ack = bool(data.get("developer_notice_ack", False))
            self._update_notice_ack_version = str(data.get("update_notice_ack_version", "") or "")
            self._extra_roots = [str(x) for x in data.get("extra_roots", []) if Path(str(x)).is_dir()]
        except (OSError, ValueError, TypeError):
            pass
        set_font_scale(FONT_PRESETS[self._font_preset][1])

    def _save_prefs(self) -> None:
        try:
            self._prefs_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"favorites": sorted(self._favorites), "recent": self._recent[:5], "scene": self._scene, "font_preset": self._font_preset, "developer_notice_ack": self._developer_notice_ack, "update_notice_ack_version": self._update_notice_ack_version, "extra_roots": self._extra_roots}
            temp = self._prefs_path.with_suffix(".tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, self._prefs_path)
        except OSError:
            pass

    @property
    def compact(self) -> bool:
        return self.width < 1500

    @property
    def sidebar_w(self) -> int:
        return 196 if self.compact else 220

    @property
    def drawer_w(self) -> int:
        return 372 if self.compact else 424

    @property
    def main_w(self) -> int:
        return self.width - self.sidebar_w - self.drawer_w

    @property
    def main_x(self) -> int:
        return self.sidebar_w

    @property
    def drawer_x(self) -> int:
        return self.width - self.drawer_w

    @property
    def grid_x(self) -> int:
        return self.main_x + 24

    @property
    def grid_w(self) -> int:
        return self.main_w - 48

    @property
    def grid_top(self) -> int:
        return self.TOPBAR_H + 10

    @property
    def viewport_bottom(self) -> int:
        return self.height - self.STATUS_H

    @property
    def margin_right(self) -> int:
        return 18

    def _close_popup(self) -> None:
        if self._popup is not None:
            self._popup.close()

    def _cancel_job(self, name: str) -> None:
        job = getattr(self, name)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except (tk.TclError, ValueError):
                pass
            setattr(self, name, None)

    def _cancel_stage(self) -> None:
        self._cancel_job("_stage_job")
        self._cancel_job("_stage_idle_job")
        self._stage_photo = None

    def _cancel_drawer_slide(self) -> None:
        self._cancel_job("_drawer_slide_job")

    def _set_toast(self, kind: str, message: str, timeout: int | None = 4200) -> None:
        self._cancel_job("_toast_job")
        self._toast = (kind, message)
        if timeout:
            self._toast_job = self.root.after(timeout, self._expire_toast)

    def _expire_toast(self) -> None:
        self._toast_job = None
        self._toast = None
        if self.report is not None:
            self._render_report(self.report)

    def _ensure_spinner(self) -> None:
        if self._spinner_job is None:
            self._spinner_job = self.root.after(130, self._spin_tick)

    def _spin_tick(self) -> None:
        self._spinner_job = None
        if not self._applying:
            return
        self._spinner_index = (self._spinner_index + 1) % 4
        glyph = "◐◓◑◒"[self._spinner_index]
        if self._cta_text_id is not None:
            try:
                self.canvas.itemconfigure(self._cta_text_id, text=f"{glyph} 正在应用中…")
            except tk.TclError:
                pass
        self._spinner_job = self.root.after(130, self._spin_tick)

    def _stop_spinner(self) -> None:
        self._cancel_job("_spinner_job")
        self._cta_text_id = None

    def _on_wheel(self, event: Any) -> None:
        if self.report is None or self._nav in ("authors", "settings"):
            return
        if not (self.main_x <= event.x < self.drawer_x and 0 <= event.y < self.viewport_bottom):
            return
        self._scroll_grid_by(event.delta)

    def _on_search_wheel(self, event: Any) -> str:
        # The search box is an embedded Tk window, so its wheel events do not
        # bubble to the canvas.  Forward them to the same scroll container.
        if self.report is not None and self._nav not in ("authors", "settings"):
            self._scroll_grid_by(event.delta)
        return "break"

    def _scroll_grid_by(self, wheel_delta: int) -> None:
        if self._grid_max_scroll <= 0:
            return
        notches = int(wheel_delta / 120)
        delta = notches * 92 if notches else (36 if wheel_delta < 0 else -36)
        new = max(0, min(self._grid_max_scroll, self._grid_scroll - delta))
        diff = new - self._grid_scroll
        if diff:
            self.canvas.move("grid", 0, -diff)
            self.canvas.move("scroll_header", 0, -diff)
            self._grid_scroll = new
            self._position_scrollbar()
            self._sync_search_entry_visibility()

    def _sync_search_entry_visibility(self) -> None:
        if self._search_window_id is None:
            return
        try:
            state = "hidden" if self._grid_scroll >= self.TOPBAR_H else "normal"
            self.canvas.itemconfigure(self._search_window_id, state=state)
        except tk.TclError:
            pass

    @staticmethod
    def _cursor_for_tags(tags: tuple[str, ...] | list[str]) -> str:
        values = set(tags)
        if "search_box" in values:
            return "xterm"
        prefixes = ("card_", "apply_", "nav_", "filter_", "author_card_", "setact_", "recent_", "fav_", "states_", "folder_", "export_", "scene_", "drawer_apply_", "drawer_delete_", "drawer_size", "drawer_lock", "fontpreset_")
        exact = {"theme_toggle", "window_button", "sort_button", "drawer_close", "default_restore", "tech_toggle", "status_toggle", "clear_filters", "retry_scan"}
        if values.intersection(exact) or any(tag.startswith(prefixes) for tag in values):
            return "hand2"
        return ""

    def _on_canvas_motion(self, _event: Any) -> None:
        want = self._cursor_for_tags(self.canvas.gettags("current"))
        if want != self._canvas_cursor:
            self._canvas_cursor = want
            self.canvas.configure(cursor=want)

    def _on_canvas_leave(self, _event: Any) -> None:
        if self._canvas_cursor:
            self._canvas_cursor = ""
            self.canvas.configure(cursor="")

    def _position_scrollbar(self) -> None:
        if self._scroll_thumb_id is None or self._grid_max_scroll <= 0:
            return
        available = self._grid_viewport_h
        thumb_h = max(40, int(available * available / max(self._grid_content_h, available)))
        travel = max(1, available - thumb_h)
        y = self.grid_top + int((self._grid_scroll / self._grid_max_scroll) * travel)
        x = self.drawer_x - 8
        try:
            self.canvas.coords(self._scroll_thumb_id, x, y, x + 4, y + thumb_h)
        except tk.TclError:
            pass

    def _on_configure(self, event: Any) -> None:
        if event.widget is not self.root or event.width < 400 or event.height < 300:
            return
        if event.width == self.width and event.height == self.height:
            return
        self.width, self.height = event.width, event.height
        self._cancel_job("_resize_job")
        self._resize_job = self.root.after(110, self._finish_resize)

    def _finish_resize(self) -> None:
        self._resize_job = None
        if not self.root.winfo_exists():
            return
        self._close_popup()
        if self.report is not None:
            self._render_report(self.report)
        elif self._last_error is not None:
            self._render_error(self._last_error)
        else:
            self._draw_loading()

    def toggle_theme(self, name: str | None = None) -> None:
        target = name or ("light" if self.theme_name == "dark" else "dark")
        if target not in THEMES or target == self.theme_name:
            return
        self._close_popup()
        self.theme_name = target
        self.theme = THEMES[target]
        self.root.configure(bg=self.theme.bg)
        self.canvas.configure(bg=self.theme.bg)
        apply_titlebar(self.root, self.theme.dark)
        if self.report is not None:
            self._render_report(self.report)
        elif self._last_error is not None:
            self._render_error(self._last_error)
        else:
            self._draw_loading()
        if self._detail is not None:
            try:
                if self._detail.window.winfo_exists():
                    self._detail.apply_theme(self.theme)
            except tk.TclError:
                pass

    def toggle_view(self, mode: str | None = None) -> None:
        target = mode or ("full" if self.view_mode == "half" else "half")
        if target not in ("half", "full") or target == self.view_mode:
            return
        self._close_popup()
        self.view_mode = target
        apply_window_mode(self.root, target)
        self.root.update_idletasks()
        self.width = max(400, self.root.winfo_width())
        self.height = max(300, self.root.winfo_height())
        self._grid_scroll = 0
        self._finish_resize()
        if self._detail is not None:
            try:
                if self._detail.window.winfo_exists():
                    self._detail.on_parent_layout()
            except tk.TclError:
                pass

    def _hotkey_rescan(self, _event: Any = None) -> str:
        self.rescan()
        return "break"

    def _hotkey_choose(self, _event: Any = None) -> str:
        self._choose_directory()
        return "break"

    def _hotkey_view(self, _event: Any = None) -> str:
        self.toggle_view()
        return "break"

    def _hotkey_theme(self, _event: Any = None) -> str:
        self.toggle_theme()
        return "break"

    def _hotkey_search(self, _event: Any = None) -> str:
        self._search_focus_in(None)
        self.search_entry.focus_set()
        return "break"

    def rescan(self) -> None:
        self.start_scan(list(self._source_roots) if self._source_roots else self.initial_scan, force=True)

    def start_scan(self, path: str | list[str] | None = None, force: bool = False) -> None:
        self._close_popup()
        self._cancel_stage()
        self._cancel_drawer_slide()
        self._cancel_job("_toast_job")
        self._stop_spinner()
        try:
            self.canvas.delete("all")
        except tk.TclError:
            pass
        self._generation += 1
        generation = self._generation
        if isinstance(path, list):
            self._scan_roots = list(path)
        elif isinstance(path, str):
            self._scan_roots = [path]
        else:
            self._scan_roots = None
        self._source_roots = list(self._scan_roots) if self._scan_roots is not None else discover_roots()
        self.report = None
        self._last_error = None
        self._applying = False
        self._apply_target = ""
        self._last_apply = None
        self._toast = None
        self._selected_card_uid = None
        self._selected_record_uid = None
        self._tech_open = False
        self._grid_scroll = 0
        self._photos.clear()
        self._loading_target = "  ·  ".join(self._scan_roots) if self._scan_roots else "自动发现当前方案与作者订阅素材"
        self.canvas.configure(bg=self.theme.bg)
        self._draw_loading()
        roots = self._scan_roots

        def worker() -> None:
            try:
                report = scan_workspace(roots, force=force)
            except BaseException as exc:
                self._results.put((generation, None, exc))
            else:
                self._results.put((generation, report, None))

        threading.Thread(target=worker, name="cursor-atlas-scan", daemon=True).start()

    def _poll_results(self) -> None:
        try:
            while True:
                self._handle_instance_action(self._instance_actions.get_nowait())
        except queue.Empty:
            pass
        try:
            while True:
                generation, report, error = self._results.get_nowait()
                if generation != self._generation:
                    continue
                if error is not None:
                    self._last_error = error
                    self._render_error(error)
                elif report is not None:
                    self.report = report
                    self._scan_time = time.strftime("%H:%M")
                    name = report.active.scheme_name
                    self._recent = [x for x in self._recent if x != name]
                    self._recent.insert(0, name)
                    self._recent = self._recent[:5]
                    if self._lock.locked and self._lock_error and self._toast is None:
                        self._set_toast("error", f"锁定恢复异常：{self._lock_error}", 8000)
                    if self._after_scan_toast is not None:
                        kind, message, timeout = self._after_scan_toast
                        self._after_scan_toast = None
                        self._set_toast(kind, message, timeout)
                    self._render_report(report)
        except queue.Empty:
            pass
        try:
            while True:
                kind, payload, error = self._apply_results.get_nowait()
                if kind == "undo":
                    self._finish_undo(payload, error)
                elif kind == "default":
                    self._finish_restore_default(payload, error)
                else:
                    self._finish_apply(payload, error)
        except queue.Empty:
            pass
        try:
            while True:
                result, error = self._update_results.get_nowait()
                self._finish_update_check(result, error)
        except queue.Empty:
            pass
        if self.root.winfo_exists():
            self._poll_job = self.root.after(80, self._poll_results)

    def _on_close(self) -> None:
        self._close_popup()
        if self._instance_server is not None:
            try:
                self._instance_server.close()
            except Exception:
                pass
            self._instance_server = None
        if self._notice_dialog is not None:
            self._notice_dialog.close_without_ack()
        if self._update_dialog is not None:
            self._update_dialog._close()
        self._cancel_stage()
        self._stop_spinner()
        self._cancel_job("_drawer_slide_job")
        if self._detail is not None:
            try:
                if self._detail.window.winfo_exists():
                    self._detail.close()
            except tk.TclError:
                pass
            self._detail = None
        self._cancel_job("_toast_job")
        self._cancel_job("_auto_update_job")
        self._cancel_job("_poll_job")
        self._cancel_job("_lock_watchdog_job")
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _activate_window(self) -> None:
        try:
            self.root.deiconify()
            if self.root.state() == "iconic":
                self.root.state("normal")
            self.root.lift()
            self.root.focus_force()
            if sys.platform == "win32":
                hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
                user32 = ctypes.windll.user32
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            self.root.attributes("-topmost", True)
            self.root.after(220, lambda: self._drop_topmost())
        except tk.TclError:
            pass

    def _drop_topmost(self) -> None:
        try:
            if self.root.winfo_exists():
                self.root.attributes("-topmost", False)
                self.root.lift()
        except tk.TclError:
            pass

    def _handle_instance_action(self, action: str) -> None:
        if action != "switch-skin":
            return
        self._activate_window()
        if self.report is None or self._applying:
            self._after_scan_toast = ("info", "已从桌面右键菜单进入 · 皮肤列表就绪后即可切换", 5200)
            return
        self._set_nav("all")
        self._set_toast("info", "已从桌面右键菜单进入 · 点击卡片选择皮肤", 5200)
        if self.report is not None:
            self._render_report(self.report)

    def menu_items(self) -> list[tuple[Any, ...]]:
        items: list[tuple[Any, ...]] = [
            ("item", "半屏显示", "Ctrl+Alt+←", lambda: self.toggle_view("half"), self.view_mode == "half"),
            ("item", "全屏显示", "F11", lambda: self.toggle_view("full"), self.view_mode == "full"),
            ("sep",),
        ]
        if self._last_apply is not None and self._last_apply.previous is not None:
            items.append(("item", "撤销上次应用", "", self.undo_last_apply, False))
        items.extend([
            ("item", "恢复默认光标", "", self.request_restore_default, False),
            ("item", "重新扫描", "F5", self.rescan, False),
            ("item", "导入皮肤 ZIP…", "", self._import_skins, False),
            ("sep",),
            ("item", "关于光标图鉴", "", self._show_about, False),
            ("item", "退出", "Alt+F4", self._on_close, False),
        ])
        return items

    def _show_menu(self, _event: Any = None) -> None:
        if self._popup is not None:
            self._close_popup()
            return
        self._popup = PopupMenu(self)

    def _show_about(self) -> None:
        AboutDialog(self)

    def _maybe_show_developer_notice(self) -> None:
        if self._developer_notice_ack:
            return
        if self._notice_dialog is not None:
            try:
                if self._notice_dialog.top.winfo_exists():
                    self._notice_dialog.top.lift()
                    return
            except tk.TclError:
                pass
        self._notice_dialog = DeveloperNoticeDialog(self)

    def _acknowledge_developer_notice(self) -> None:
        self._developer_notice_ack = True
        self._save_prefs()

    def _launch_url(self, url: str) -> bool:
        if not url.startswith(("https://", "http://")):
            return False
        try:
            return bool(webbrowser.open_new_tab(url))
        except (OSError, webbrowser.Error):
            return False

    def _open_repository_link(self, _event: Any = None) -> None:
        if not repository_configured():
            self._set_toast("error", "开源仓库 URL 待补充：请配置 project_info.py 的 REPOSITORY_URL。", 6500)
        elif not self._launch_url(repository_url()):
            self._set_toast("error", "无法调用默认浏览器，请手动访问开源仓库。", 5500)
        if self.report is not None:
            self._render_report(self.report)

    def _open_developer_bili(self, _event: Any = None) -> None:
        if not self._launch_url(DEVELOPER_BILI_URL):
            self._set_toast("error", "无法调用默认浏览器打开洛雨烟云的 B 站主页。")
            if self.report is not None:
                self._render_report(self.report)

    def _open_skin_author_bili(self, _event: Any = None) -> None:
        if not self._launch_url(SKIN_AUTHOR_BILI_URL):
            self._set_toast("error", "无法调用默认浏览器打开闪电蘑菇的 B 站主页。")
            if self.report is not None:
                self._render_report(self.report)

    def _check_updates(self, _event: Any = None) -> None:
        self._start_update_check(manual=True)

    def _auto_check_updates(self) -> None:
        self._auto_update_job = None
        if self._update_checking:
            return
        self._start_update_check(manual=False)

    def _start_update_check(self, manual: bool) -> None:
        if self._update_checking:
            return
        self._update_check_manual = manual
        if not api_endpoint():
            self._finish_update_check(check_for_update(), None)
            return
        self._update_checking = True
        if manual:
            self._set_toast("info", "正在向开源仓库检查更新…", None)
            if self.report is not None:
                self._render_report(self.report)

        def worker() -> None:
            try:
                result = check_for_update()
            except BaseException as exc:
                self._update_results.put((None, exc))
            else:
                self._update_results.put((result, None))

        threading.Thread(target=worker, name="cursor-atlas-update", daemon=True).start()

    def _finish_update_check(self, result: UpdateResult | None, error: BaseException | None) -> None:
        self._update_checking = False
        if error is not None or result is None:
            self._update_result = UpdateResult("error", __version__, message=f"检查更新失败：{error}")
        else:
            self._update_result = result
        manual = self._update_check_manual
        if manual:
            kind = "success" if self._update_result.status == "update_available" else ("info" if self._update_result.status == "up_to_date" else "error")
            self._set_toast(kind, self._update_result.message, 6000)
            if self.report is not None:
                self._render_report(self.report)
        elif self.report is not None and self._nav == "settings":
            self._render_report(self.report)
        if self._update_result.status == "update_available":
            self._maybe_show_update_notice()

    def _maybe_show_update_notice(self) -> None:
        result = self._update_result
        if result is None or result.status != "update_available" or not result.latest_version:
            return
        if result.latest_version == self._update_notice_ack_version:
            return
        if self._update_dialog is not None:
            try:
                if self._update_dialog.top.winfo_exists():
                    self._update_dialog.top.lift()
                    return
            except tk.TclError:
                self._update_dialog = None
        if self._notice_dialog is not None:
            try:
                if self._notice_dialog.top.winfo_exists():
                    self.root.after(500, self._maybe_show_update_notice)
                    return
            except tk.TclError:
                self._notice_dialog = None
        self._update_dialog = UpdateNoticeDialog(self, result)

    def _acknowledge_update(self, version: str) -> None:
        self._update_notice_ack_version = str(version)
        self._save_prefs()

    def _open_update_target(self, _event: Any = None) -> None:
        result = self._update_result
        if result is not None and result.status == "update_available" and result.release_url.startswith(("https://", "http://")):
            if self._launch_url(result.release_url):
                self._acknowledge_update(result.latest_version)
        else:
            self._check_updates()

    def _ensure_cover(self, record: SchemeRecord) -> bool:
        if record.cover is not None:
            return True
        try:
            _attach_cover(record)
            record.preview_error = ""
            return True
        except (SourceReadError, CursorFormatError) as exc:
            record.preview_error = str(exc)
            return False

    def _record_by_uid(self, uid: str | None) -> SchemeRecord | None:
        if self.report is None or not uid:
            return None
        return next((r for r in self.report.all_records() if r.uid == uid), None)

    def _card_by_uid(self, uid: str | None) -> SkinCard | None:
        if self.report is None or not uid:
            return None
        return next((c for c in self.report.cards if c.uid == uid), None)

    def _selected_card(self) -> SkinCard | None:
        return self._card_by_uid(self._selected_card_uid)

    def _selected_record(self) -> SchemeRecord | None:
        return self._record_by_uid(self._selected_record_uid)

    def _search_focus_in(self, _event: Any = None) -> None:
        if self._search_placeholder:
            self._search_placeholder = False
            self.search_entry.delete(0, "end")
            self.search_entry.configure(fg=self.theme.text)

    def _search_focus_out(self, _event: Any = None) -> None:
        if not self.search_entry.get().strip():
            self._search_placeholder = True
            self.search_entry.delete(0, "end")
            self.search_entry.insert(0, self.SEARCH_HINT)
            self.search_entry.configure(fg=self.theme.faint)

    def _search_key(self, _event: Any = None) -> None:
        if self._search_placeholder:
            return
        value = self.search_entry.get().strip()
        if value != self._search_text:
            self._search_text = value
            self._grid_scroll = 0
            self._cancel_job("_search_job")
            self._search_job = self.root.after(140, self._render_search)

    def _render_search(self) -> None:
        self._search_job = None
        if self.report is not None:
            self._render_report(self.report)

    def _search_escape(self, _event: Any = None) -> None:
        self._search_text = ""
        self._search_placeholder = True
        self.search_entry.delete(0, "end")
        self.search_entry.insert(0, self.SEARCH_HINT)
        self.search_entry.configure(fg=self.theme.faint)
        self.root.focus_set()
        if self.report is not None:
            self._render_report(self.report)

    def _select_card(self, card_uid: str, record_uid: str | None = None) -> None:
        if self.report is None:
            return
        card = self._card_by_uid(card_uid)
        if card is None:
            return
        record = self._record_by_uid(record_uid) if record_uid else None
        if record is None or record.uid not in {m.uid for m in card.members}:
            record = card.active_member() or card.primary
        changed = self._selected_card_uid != card.uid or self._selected_record_uid != record.uid
        self._selected_card_uid = card.uid
        self._selected_record_uid = record.uid
        self._selected_variant[card.uid] = record.uid
        if changed:
            self._drawer_enter = True
            self._tech_open = False
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
        self._close_popup()
        self._render_report(self.report)

    def _clear_selection(self) -> None:
        self._selected_card_uid = None
        self._selected_record_uid = None
        self._tech_open = False
        self._cancel_stage()
        if self.report is not None:
            self._render_report(self.report)

    def _open_recent(self, record: SchemeRecord) -> None:
        if self.report is None:
            return
        card = next((c for c in self.report.cards if any(m.uid == record.uid for m in c.members)), None)
        if card is not None:
            self._select_card(card.uid, record.uid)

    def _open_card_detail(self, card: SkinCard) -> None:
        record = self._record_by_uid(self._selected_variant.get(card.uid)) if self._selected_card_uid == card.uid else None
        if record is None or record.uid not in {m.uid for m in card.members}:
            record = card.active_member() or card.primary
        self.open_detail(record)

    def _right_click_card(self, _event: Any, card_uid: str) -> None:
        if self.report is None or self._applying:
            return
        card = self._card_by_uid(card_uid)
        if card is None:
            return
        record = card.active_member() or card.primary
        self._select_card(card.uid, record.uid)
        self.open_detail(record)

    def _set_nav(self, mode: str) -> None:
        if mode == "import":
            self._import_skins()
            return
        self._close_popup()
        self._nav = mode
        self._filter = "all"
        self._grid_scroll = 0
        self._selected_card_uid = None
        self._selected_record_uid = None
        self._tech_open = False
        self._cancel_stage()
        if self.report is not None:
            self._render_report(self.report)

    def _set_filter(self, key: str) -> None:
        self._filter = key
        self._grid_scroll = 0
        if self.report is not None:
            self._render_report(self.report)

    def _cycle_sort(self, _event: Any = None) -> None:
        order = ["recent", "name", "author"]
        self._sort = order[(order.index(self._sort) + 1) % len(order)]
        self._grid_scroll = 0
        if self.report is not None:
            self._render_report(self.report)

    def _set_scene(self, scene: str) -> None:
        if scene not in ("desktop", "document", "game") or scene == self._scene:
            return
        self._scene = scene
        self._save_prefs()
        if self.report is not None:
            self._render_report(self.report)

    def _set_font_preset(self, key: str) -> None:
        if key not in FONT_PRESETS or key == self._font_preset:
            return
        self._font_preset = key
        set_font_scale(FONT_PRESETS[key][1])
        self._save_prefs()
        self.search_entry.configure(font=ui_font(11))
        if self.report is not None:
            self._render_report(self.report)
        self._sync_detail_window()

    def _snap_cursor_size(self, value: float) -> int:
        steps = max(1, (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN) // CURSOR_SIZE_STEP)
        index = int(round((float(value) - CURSOR_SIZE_MIN) / CURSOR_SIZE_STEP))
        return CURSOR_SIZE_MIN + max(0, min(steps, index)) * CURSOR_SIZE_STEP

    def _set_cursor_size_preview(self, value: float, redraw_drawer: bool = True) -> None:
        if self._lock.locked:
            return
        snapped = self._snap_cursor_size(value)
        if snapped == self._cursor_size_preview:
            return
        self._cursor_size_preview = snapped
        if redraw_drawer:
            self._update_drawer_size_controls()
            if self._stage_bg is not None:
                self._compose_stage_frame()

    def _cursor_size_from_pointer(self, x: float) -> int:
        if self._size_track_x2 <= self._size_track_x1:
            return self._cursor_size_preview
        ratio = max(0.0, min(1.0, (float(x) - self._size_track_x1) / (self._size_track_x2 - self._size_track_x1)))
        return self._snap_cursor_size(CURSOR_SIZE_MIN + ratio * (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN))

    def _drawer_size_press(self, event: Any) -> None:
        self._size_dragging = True
        self._set_cursor_size_preview(self._cursor_size_from_pointer(event.x))

    def _drawer_size_motion(self, event: Any) -> None:
        if self._size_dragging:
            self._set_cursor_size_preview(self._cursor_size_from_pointer(event.x))

    def _drawer_size_release(self, _event: Any = None) -> None:
        self._size_dragging = False
        if self.report is not None and self._selected_card_uid is not None:
            self._render_report(self.report)

    def _lock_current(self, record: SchemeRecord, cursor_size: int) -> None:
        try:
            current = read_active_cursors()
            if current.scheme_name != record.scheme_name:
                raise OSError(f"当前系统方案为 {current.scheme_name}，与所选 {record.scheme_name} 不一致")
            roles = {role: path for role, path in current.roles_existing.items() if path}
            if len(roles) != 17:
                raise OSError(f"当前方案只有 {len(roles)}/17 个角色，无法锁定")
            self._lock = save_lock(record.scheme_name, cursor_size, roles)
            try:
                register_startup_guard()
            except OSError as exc:
                self._lock_error = f"开机守护注册失败：{exc}"
                self._set_toast("error", f"已保存锁定，但系统登录守护注册失败：{exc}", 8000)
            else:
                self._lock_error = ""
                self._set_toast("success", f"已锁定 {record.scheme_name} · {cursor_size}px；休眠或重启后自动恢复", 6000)
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
        except (OSError, ValueError, KeyError) as exc:
            self._set_toast("error", f"锁定失败：{exc}", 7000)
        if self.report is not None:
            self._render_report(self.report)
        self._sync_detail_window()

    def _unlock_current(self) -> None:
        clear_lock()
        remove_startup_guard()
        self._lock = CursorLock()
        self._lock_error = ""
        self._cursor_size = current_cursor_size()
        self._cursor_size_preview = self._cursor_size
        self._set_toast("info", "已解除锁定，可以继续更换皮肤和调整大小。", 4500)
        if self.report is not None:
            self._render_report(self.report)
        self._sync_detail_window()

    def _toggle_lock_for(self, record: SchemeRecord, cursor_size: int | None = None) -> None:
        if self._applying:
            return
        if self._lock.locked:
            self._unlock_current()
            return
        target_size = self._cursor_size_preview if cursor_size is None else int(cursor_size)
        self._cursor_size = current_cursor_size()
        if record.is_active and target_size == self._cursor_size:
            self._lock_current(record, target_size)
            return
        self._lock_after_apply = (record.scheme_name, target_size)
        self.request_apply(record, target_size)

    def _toggle_current_lock_from_settings(self, _event: Any = None) -> None:
        if self._applying or self.report is None:
            return
        if self._lock.locked:
            self._unlock_current()
        else:
            self._cursor_size = current_cursor_size()
            self._lock_current(self.report.active, self._cursor_size)

    def _lock_watchdog(self) -> None:
        self._lock_watchdog_job = None
        if self._lock.locked and not self._applying and self._lock_after_apply is None:
            try:
                restored = enforce_if_locked(self._lock)
                if restored:
                    self._lock_error = ""
                    self._cursor_size = current_cursor_size()
                    self._cursor_size_preview = self._cursor_size
                    self._set_toast("success", f"检测到光标被系统重置，已恢复锁定：{self._lock.scheme_name} · {self._lock.cursor_size}px", 5000)
                    if self.report is not None:
                        self._render_report(self.report)
                    self._sync_detail_window()
            except BaseException as exc:
                if isinstance(exc, KeyboardInterrupt):
                    raise
                message = str(exc)
                if message != self._lock_error:
                    self._lock_error = message
                    self._set_toast("error", f"锁定恢复失败：{message}", 8000)
                    if self.report is not None:
                        self._render_report(self.report)
        if self.root.winfo_exists():
            self._lock_watchdog_job = self.root.after(1000, self._lock_watchdog)

    def _update_drawer_size_controls(self) -> None:
        if not self._drawer_size_items:
            return
        value = self._cursor_size_preview
        x = self._size_track_x1 + (value - CURSOR_SIZE_MIN) / (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN) * (self._size_track_x2 - self._size_track_x1)
        c = self.canvas
        try:
            c.coords(self._drawer_size_items["fill"], self._size_track_x1 + 3, self._drawer_size_items["y"], max(self._size_track_x1 + 3, x), self._drawer_size_items["y"])
            c.coords(self._drawer_size_items["thumb"], x - 9, self._drawer_size_items["y"] - 9, x + 9, self._drawer_size_items["y"] + 9)
            c.itemconfigure(self._drawer_size_items["value"], text=f"{value} px")
        except (tk.TclError, KeyError):
            pass

    def _sync_detail_window(self) -> None:
        if self._detail is not None:
            try:
                if self._detail.window.winfo_exists():
                    self._detail.apply_theme(self.theme)
            except tk.TclError:
                pass

    def _open_workspace_folder(self, _event: Any = None) -> None:
        target = library_dir()
        try:
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(str(target))
        except OSError as exc:
            self._set_toast("error", f"无法打开工作文件夹：{exc}")
            if self.report is not None:
                self._render_report(self.report)

    def _toggle_favorite(self, card: SkinCard) -> None:
        if card.family_key in self._favorites:
            self._favorites.remove(card.family_key)
            self._set_toast("info", f"已取消收藏 {card.title}")
        else:
            self._favorites.add(card.family_key)
            self._set_toast("success", f"已收藏 {card.title}")
        self._save_prefs()
        if self.report is not None:
            self._render_report(self.report)

    def _remember_recent(self, name: str) -> None:
        self._recent = [x for x in self._recent if x != name]
        self._recent.insert(0, name)
        self._recent = self._recent[:5]
        self._save_prefs()

    def _open_recent_menu(self, event: Any, record: SchemeRecord) -> None:
        self._close_popup()
        x = getattr(event, "x_root", self.root.winfo_pointerx())
        y = getattr(event, "y_root", self.root.winfo_pointery())
        items: list[tuple[Any, ...]] = [
            ("header", record.scheme_name, "仅整理最近使用历史，不改动原文件"),
            ("item", "删除记录（保留原文件）", lambda r=record: self._remove_recent_record(r), True),
        ]
        self._popup = ActionMenu(self, items, x, y, width=338)

    def _remove_recent_record(self, record: SchemeRecord) -> None:
        name = record.scheme_name
        updated = remove_recent_history(self._recent, name)
        if updated == self._recent:
            return
        self._recent = updated
        self._save_prefs()
        self._set_toast("info", f"已删除最近使用记录：{name} · 原文件保留", 5200)
        if self.report is not None:
            self._render_report(self.report)

    def _request_delete_card(self, card_uid: str, parent: tk.Misc | None = None) -> None:
        if self.report is None or self._applying:
            return
        card = self._card_by_uid(card_uid)
        if card is None:
            return
        dialog_parent = parent or self.root
        active = card.active_member() is not None
        if active and self._lock.locked:
            messagebox.showwarning("暂时无法删除", "当前正在使用的皮肤处于锁定状态。请先点击“解除锁定”，再删除这张卡片。", parent=dialog_parent)
            return
        try:
            plan = build_delete_plan(self.report, card_uid, self._source_roots)
        except (DeleteError, OSError, ValueError) as exc:
            messagebox.showerror("无法删除皮肤", f"没有找到可以安全删除的原始文件：\n{exc}", parent=dialog_parent)
            return
        if plan.is_empty:
            messagebox.showinfo("没有可删除的内容", f"《{plan.title}》没有可追溯的原始文件或应用副本。", parent=dialog_parent)
            return

        count = len(plan.originals)
        if count:
            summary = f"将把《{plan.title}》的 {count} 个原始皮肤文件/文件夹（{format_size(plan.original_bytes)}）移入回收站。"
        else:
            summary = f"《{plan.title}》的原始文件已经不存在，本次将清理残留的应用副本。"
        lines = [
            summary,
            "这会同时移除这张卡片的全部款式与档位，并清理它在收藏、最近使用和应用缓存中的记录。",
        ]
        if len(plan.affected_titles) > 1:
            others = "、".join(title for title in plan.affected_titles if title != plan.title)
            lines.append(f"同一原文件还关联其他卡片：{others}，它们也会一并消失。")
        if plan.missing:
            lines.append(f"另有 {len(plan.missing)} 个关联路径已经不存在。")
        if count:
            lines.append("")
            lines.append("原始位置：")
            for text in plan.originals[:4]:
                short = text if len(text) <= 92 else text[:42] + "…" + text[-47:]
                lines.append("• " + short)
            if count > 4:
                lines.append(f"• …以及其余 {count - 4} 个原始文件/文件夹")
        lines.append("")
        lines.append("原始文件会进入系统回收站，误删后可从回收站恢复。这不是仅删除图鉴记录。")
        if active:
            lines.append("该皮肤正在使用：删除前会先自动切换到另一套可用皮肤，避免系统光标失效。")
        if not messagebox.askyesno(
            "删除皮肤及原文件",
            "\n".join(lines),
            parent=dialog_parent,
            icon="warning",
            default=messagebox.NO,
        ):
            return
        self._perform_delete_card(card, plan, dialog_parent)

    def _switch_away_before_delete(self, card: SkinCard, plan: DeletePlan) -> str:
        """Apply another complete skin before the active skin's files are removed."""

        size = current_cursor_size()
        deleted = {name.casefold() for name in plan.scheme_names}
        failures: list[str] = []
        if self.report is not None:
            for other in self.report.cards:
                if other.uid == card.uid:
                    continue
                candidates = [other.primary, *other.members]
                seen: set[str] = set()
                for record in candidates:
                    if record.uid in seen or record.scheme_name.casefold() in deleted:
                        continue
                    seen.add(record.uid)
                    if not record.complete or record.primary.source.kind not in ("zip", "folder"):
                        continue
                    try:
                        apply_scheme(record, size)
                    except Exception as exc:
                        failures.append(f"{record.scheme_name}：{exc}")
                        continue
                    return record.scheme_name
        # If no catalogue skin can be used, the saved pre-application default
        # is a valid fallback only when it is not part of the card being removed.
        try:
            raw = json.loads(default_backup_path().read_text(encoding="utf-8"))
            backup_name = str(raw.get("values", {}).get("", ["", 0])[0])
        except (OSError, ValueError, TypeError, KeyError):
            backup_name = ""
        if backup_name and backup_name.casefold() not in deleted:
            try:
                restored = restore_default_backup()
            except Exception as exc:
                failures.append(f"默认备份：{exc}")
            else:
                if restored.casefold() not in deleted:
                    return restored
        detail = f"（最近一次尝试：{failures[-1]}）" if failures else ""
        raise DeleteError("没有其他可用的完整皮肤可自动切换，原文件未删除。请先应用或导入另一套皮肤后再试。" + detail)

    def _perform_delete_card(self, card: SkinCard, plan: DeletePlan, dialog_parent: tk.Misc) -> None:
        fallback_name = ""
        try:
            if card.active_member() is not None:
                fallback_name = self._switch_away_before_delete(card, plan)
            outcome = execute_delete_plan(plan)
        except Exception as exc:
            messagebox.showerror("删除未完成", f"删除《{plan.title}》时遇到问题：\n{exc}", parent=self.root if not dialog_parent.winfo_exists() else dialog_parent)
            if self.report is not None:
                self._render_report(self.report)
            return

        changed = bool(outcome.deleted_originals or outcome.removed_links or outcome.removed_derived_dirs)
        if outcome.failed:
            lines = [f"《{plan.title}》有 {len(outcome.failed)} 项没有删除成功："]
            for path, reason in outcome.failed[:4]:
                lines.append(f"• {Path(path).name}：{reason}")
            if len(outcome.failed) > 4:
                lines.append(f"• 其余 {len(outcome.failed) - 4} 项")
            lines.append("")
            lines.append("为保留可恢复性，应用不会在原始文件删除失败时清理它的镜像。请关闭占用文件的程序后重试。")
            messagebox.showwarning("部分内容未删除", "\n".join(lines), parent=self.root)
        else:
            self._recent = [name for name in self._recent if name not in set(plan.scheme_names)]
            self._favorites.discard(card.family_key)
            self._save_prefs()
            self._selected_card_uid = None
            self._selected_record_uid = None
            self._tech_open = False
            self._last_apply = None
            if self._detail is not None:
                try:
                    if self._detail.window.winfo_exists():
                        self._detail.close()
                except tk.TclError:
                    pass
            if fallback_name:
                self._cursor_size = current_cursor_size()
                self._cursor_size_preview = self._cursor_size
                suffix = f" · 已切换到 {fallback_name}"
            else:
                suffix = ""
            if outcome.deleted_originals:
                message = f"已删除《{plan.title}》及 {len(outcome.deleted_originals)} 个原始文件/文件夹（回收站可恢复）{suffix}"
            else:
                message = f"已清理《{plan.title}》的残留副本{suffix}"
            self._after_scan_toast = ("success", message, 7200)
        if changed or not outcome.failed:
            self.start_scan(list(self._source_roots) if self._source_roots else None, force=True)

    def _clear_recent(self) -> None:
        self._recent = []
        if self.report is not None:
            self._recent = [self.report.active.scheme_name]
        self._save_prefs()
        self._set_toast("info", "已清空最近使用")
        if self.report is not None:
            self._render_report(self.report)

    def _clear_favorites(self) -> None:
        self._favorites.clear()
        self._save_prefs()
        self._set_toast("info", "已清空收藏")
        if self.report is not None:
            self._render_report(self.report)

    def _open_folder(self, record: SchemeRecord) -> None:
        variant = record.primary
        target = variant.source.location if variant.source.kind in ("zip", "folder") else variant.roles.get("Arrow", "")
        if not target or not Path(target).exists():
            if record.copies:
                candidate = record.copies[0].variant.source.location
                target = candidate if Path(candidate).exists() else target
        if not target or not Path(target).exists():
            self._set_toast("error", "原文件已不存在，无法打开文件夹")
            self._render_report(self.report)
            return
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(target)])
        except OSError as exc:
            self._set_toast("error", f"无法打开文件夹：{exc}")
            self._render_report(self.report)

    def _export_share(self, record: SchemeRecord) -> None:
        archive = ""
        if record.primary.source.kind == "zip" and Path(record.primary.source.location).is_file():
            archive = record.primary.source.location
        else:
            archive = next((c.variant.source.location for c in record.copies if c.variant.source.kind == "zip" and Path(c.variant.source.location).is_file()), "")
        if not archive:
            self._set_toast("error", "该方案没有可导出的原始 ZIP 包")
            self._render_report(self.report)
            return
        safe = "".join("_" if ch in '\\/:*?"<>|' else ch for ch in record.scheme_name)
        choice = filedialog.asksaveasfilename(parent=self.root, title="导出分享皮肤包", defaultextension=".zip", initialfile=f"{safe}.zip", filetypes=[("光标皮肤包", "*.zip")])
        if not choice:
            return
        try:
            if os.path.normcase(os.path.abspath(choice)) == os.path.normcase(os.path.abspath(archive)):
                self._set_toast("info", "目标位置就是原始皮肤包，无需重复导出")
            else:
                shutil.copyfile(archive, choice)
                self._set_toast("success", f"已导出分享：{Path(choice).name}")
        except OSError as exc:
            self._set_toast("error", f"导出失败：{exc}")
        self._render_report(self.report)

    def _import_skins(self) -> None:
        if self._applying:
            return
        downloads = Path.home() / "Downloads"
        initial = str(downloads) if downloads.is_dir() else str(Path.home())
        chosen = filedialog.askopenfilenames(parent=self.root, title="批量选择光标皮肤 ZIP（只读扫描）", initialdir=initial, filetypes=[("光标皮肤 ZIP", "*.zip")])
        if not chosen:
            return
        parents: list[str] = []
        for item in chosen:
            path = Path(item)
            if path.suffix.lower() != ".zip" or not path.is_file():
                continue
            parent = str(path.resolve().parent)
            if os.path.normcase(parent) not in {os.path.normcase(x) for x in parents}:
                parents.append(parent)
        if not parents:
            self._set_toast("error", "没有可导入的 ZIP 文件")
            self._render_report(self.report)
            return
        existing = list(self._source_roots) if self._source_roots else list(self._extra_roots)
        self._extra_roots = list(dict.fromkeys([*self._extra_roots, *parents]))
        self._save_prefs()
        roots = list(dict.fromkeys([*existing, *parents]))
        self.start_scan(roots)

    def _choose_directory(self, _event: Any = None) -> None:
        initial = self._source_roots[0] if self._source_roots else str(Path.home() / "Desktop")
        chosen = filedialog.askdirectory(parent=self.root, initialdir=initial, mustexist=True, title="选择只读扫描目录")
        if chosen:
            self.start_scan([chosen])

    def request_apply(self, record: SchemeRecord, cursor_size: int | None = None) -> None:
        target_size = self._cursor_size if cursor_size is None else int(cursor_size)
        if self._lock.locked:
            self._set_toast("info", "当前样式与大小已锁定；请先点击“解除锁定”再更换。", 4500)
            if self.report is not None:
                self._render_report(self.report)
            return
        if self._applying or self.report is None or (record.is_active and target_size == self._cursor_size):
            return
        self._close_popup()
        self._applying = True
        self._apply_target = record.uid
        self._set_toast("info", f"正在应用 {record.scheme_name} · {target_size}px…", None)
        self._render_report(self.report)
        self._sync_detail_window()
        self._ensure_spinner()

        def worker() -> None:
            try:
                result = apply_scheme(record, target_size)
            except BaseException as exc:
                self._apply_results.put(("apply", None, exc))
            else:
                self._apply_results.put(("apply", result, None))

        threading.Thread(target=worker, name="cursor-atlas-apply", daemon=True).start()

    def _finish_apply(self, result: ApplyResult | None, error: BaseException | None) -> None:
        self._applying = False
        self._apply_target = ""
        self._stop_spinner()
        if self.report is None:
            return
        if error is not None or result is None:
            self._lock_after_apply = None
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("error", f"应用失败：{error}", 8000)
        elif result.already_active:
            self._lock_after_apply = None
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("info", result.message)
        elif result.applied is not None:
            applied = result.applied
            self._last_apply = result
            for record in self.report.all_records():
                record.is_active = record.uid == applied.uid
            self.report.active = applied
            card = next((c for c in self.report.cards if any(m.uid == applied.uid for m in c.members)), None)
            if card is not None:
                self._selected_card_uid = card.uid
                self._selected_record_uid = applied.uid
                self._selected_variant[card.uid] = applied.uid
                self._drawer_enter = True
                self._tech_open = False
            self._remember_recent(applied.scheme_name)
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("success", f"已切换为 {applied.scheme_name} · 鼠标大小 {self._cursor_size}px", 4800)
            if self._lock_after_apply is not None:
                pending_name, pending_size = self._lock_after_apply
                self._lock_after_apply = None
                if pending_name == applied.scheme_name and pending_size == self._cursor_size:
                    self._lock_current(applied, self._cursor_size)
                    return
        self._render_report(self.report)
        self._sync_detail_window()

    def undo_last_apply(self) -> None:
        if self._lock.locked:
            self._set_toast("info", "当前样式与大小已锁定；请先解除锁定。", 4500)
            if self.report is not None:
                self._render_report(self.report)
            return
        if self._applying or self.report is None or self._last_apply is None or self._last_apply.previous is None:
            return
        previous_result = self._last_apply
        previous_name = previous_result.previous.scheme_name
        self._applying = True
        self._apply_target = ""
        self._set_toast("info", f"正在恢复上一方案 {previous_name}…", None)
        self._render_report(self.report)
        self._sync_detail_window()
        self._ensure_spinner()

        def worker() -> None:
            try:
                undo_apply(previous_result)
            except BaseException as exc:
                self._apply_results.put(("undo", None, exc))
            else:
                self._apply_results.put(("undo", previous_result, None))

        threading.Thread(target=worker, name="cursor-atlas-undo", daemon=True).start()

    def _finish_undo(self, result: ApplyResult | None, error: BaseException | None) -> None:
        self._applying = False
        self._apply_target = ""
        self._stop_spinner()
        if self.report is None:
            return
        if error is not None or result is None or result.previous is None:
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("error", f"恢复失败：{error}", 8000)
        else:
            name = result.previous.scheme_name
            target = next((r for r in self.report.all_records() if r.scheme_name == name), None)
            if target is not None:
                for record in self.report.all_records():
                    record.is_active = record.uid == target.uid
                self.report.active = target
                card = next((c for c in self.report.cards if any(m.uid == target.uid for m in c.members)), None)
                if card is not None:
                    self._selected_card_uid = card.uid
                    self._selected_record_uid = target.uid
                    self._selected_variant[card.uid] = target.uid
                    self._drawer_enter = True
            self._last_apply = None
            self._remember_recent(name)
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("success", f"已恢复上一方案：{name}", 4500)
        self._render_report(self.report)
        self._sync_detail_window()

    def request_restore_default(self, _event: Any = None) -> None:
        if self._lock.locked:
            self._set_toast("info", "当前样式与大小已锁定；请先解除锁定，再恢复默认光标。", 4500)
            if self.report is not None:
                self._render_report(self.report)
            return
        if self._applying or self.report is None:
            return
        if not has_default_backup():
            self._set_toast("error", "尚未保存默认光标备份：请先应用一次皮肤；应用前会自动保存原始方案。", 7000)
            self._render_report(self.report)
            return
        self._close_popup()
        self._applying = True
        self._apply_target = ""
        self._set_toast("info", "正在恢复默认光标…", None)
        self._render_report(self.report)
        self._sync_detail_window()

        def worker() -> None:
            try:
                name = restore_default_backup()
            except BaseException as exc:
                self._apply_results.put(("default", None, exc))
            else:
                self._apply_results.put(("default", name, None))

        threading.Thread(target=worker, name="cursor-atlas-default", daemon=True).start()

    def _finish_restore_default(self, name: object, error: BaseException | None) -> None:
        self._applying = False
        self._apply_target = ""
        self._stop_spinner()
        if self.report is None:
            return
        if error is not None or not isinstance(name, str):
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("error", f"恢复默认失败：{error}", 8000)
        else:
            target = next((r for r in self.report.all_records() if r.scheme_name == name), None)
            if target is not None:
                for record in self.report.all_records():
                    record.is_active = record.uid == target.uid
                self.report.active = target
                card = next((c for c in self.report.cards if any(m.uid == target.uid for m in c.members)), None)
                if card is not None:
                    self._selected_card_uid = card.uid
                    self._selected_record_uid = target.uid
                    self._selected_variant[card.uid] = target.uid
                    self._drawer_enter = True
            self._last_apply = None
            self._remember_recent(name)
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("success", f"已恢复默认光标：{name}", 5000)
        self._render_report(self.report)
        self._sync_detail_window()

    def _draw_loading(self) -> None:
        c, p = self.canvas, self.theme
        c.delete("all")
        c.configure(bg=p.bg)
        x = 48
        rounded(c, x, 34, x + 42, 76, 12, fill=p.accent, outline="")
        c.create_polygon(x + 9, 45, x + 28, 63, x + 18, 63, x + 24, 74, x + 18, 76, x + 13, 65, x + 8, 70, fill=p.logo_ink, outline="")
        c.create_text(x + 58, 54, text="光标图鉴", font=ui_font(25, "bold"), fill=p.text, anchor="w")
        cx, cy = self.width / 2, self.height * 0.43
        c.create_oval(cx - 24, cy - 62, cx + 24, cy - 14, outline=p.accent, width=3)
        c.create_text(cx, cy, text="正在整理皮肤图鉴…", font=ui_font(22, "bold"), fill=p.text, anchor="center")
        c.create_text(cx, cy + 42, text="识别当前方案  ·  解析 ZIP 声明  ·  提取默认首帧  ·  归并大中小档位", font=ui_font(12), fill=p.dim, anchor="center")
        c.create_text(cx, cy + 82, text=clip_text(self._loading_target, ui_font(11), min(860, self.width - 120), middle=True), font=ui_font(11), fill=p.faint, anchor="center")
        for i in range(3):
            c.create_oval(cx - 30 + i * 28, cy + 124, cx - 20 + i * 28, cy + 134, fill=p.accent if i == 0 else p.border_strong, outline="")

    def _render_error(self, error: BaseException) -> None:
        c, p = self.canvas, self.theme
        c.delete("all")
        c.configure(bg=p.bg)
        x, w = 120, min(760, self.width - 240)
        rounded(c, x, 150, x + w, 470, 22, fill=p.panel, outline=p.border, width=1)
        c.create_text(x + 34, 188, text="扫描没有完成", font=ui_font(22, "bold"), fill=p.warning, anchor="nw")
        c.create_text(x + 34, 240, text=str(error) or error.__class__.__name__, font=ui_font(13), fill=p.text, anchor="nw", width=w - 68)
        rounded(c, x + 34, 350, x + 178, 392, 21, fill=p.accent_dark, outline=p.accent_line, width=1, tags=("retry_scan",))
        c.create_text(x + 106, 371, text="重新扫描", font=ui_font(12, "bold"), fill=p.accent, tags=("retry_scan",))
        c.tag_bind("retry_scan", "<Button-1>", lambda _e: self.rescan())
        c.tag_bind("retry_scan", "<Enter>", lambda _e: c.configure(cursor="hand2"))
        c.tag_bind("retry_scan", "<Leave>", lambda _e: c.configure(cursor=""))

    def _visible_cards(self, report: CatalogReport) -> list[SkinCard]:
        cards = list(report.cards)
        if self._nav == "favorites":
            cards = [c for c in cards if c.family_key in self._favorites]
        elif self._nav == "recent":
            names = set(self._recent)
            cards = [c for c in cards if any(m.scheme_name in names for m in c.members)]
        if self._filter == "animated":
            cards = [c for c in cards if any(m.edition == "animated" for m in c.members)]
        elif self._filter == "static":
            cards = [c for c in cards if any(m.edition == "static" for m in c.members)]
        elif self._filter == "favorite":
            cards = [c for c in cards if c.family_key in self._favorites]
        elif self._filter.startswith("author:"):
            author = self._filter.split(":", 1)[1]
            cards = [c for c in cards if c.author == author]
        query = self._search_text.casefold().strip()
        if query:
            def matches(card: SkinCard) -> bool:
                parts = [card.title, card.author, card.series, card.family_key]
                for m in card.members:
                    parts.extend([m.scheme_name, m.variant_label, EDITION_LABELS.get(m.edition, ""), m.ratio])
                return query in " ".join(parts).casefold()
            cards = [c for c in cards if matches(c)]
        if self._sort == "name":
            cards.sort(key=lambda c: c.title.casefold())
        elif self._sort == "author":
            cards.sort(key=lambda c: (c.author.casefold(), c.title.casefold()))
        elif self._nav == "recent":
            order = {name: i for i, name in enumerate(self._recent)}
            cards.sort(key=lambda c: min((order.get(m.scheme_name, 999) for m in c.members), default=999))
        else:
            order = {name: i for i, name in enumerate(self._recent)}
            cards.sort(key=lambda c: min((order.get(m.scheme_name, 999) for m in c.members), default=999))
        return cards

    def _render_report(self, report: CatalogReport) -> None:
        if not self.root.winfo_exists():
            return
        c, p = self.canvas, self.theme
        self._cancel_stage()
        self._cancel_drawer_slide()
        c.delete("all")
        c.configure(bg=p.bg)
        self._photos.clear()
        self._scroll_thumb_id = None
        self._search_window_id = None
        self._stage_image_id = None
        self._cta_text_id = None
        self._stage_pending = None
        if self._card_by_uid(self._selected_card_uid) is None:
            self._selected_card_uid = None
            self._selected_record_uid = None
        self._draw_sidebar(report)
        header_before = set(c.find_all())
        self._draw_topbar(report)
        for item in set(c.find_all()) - header_before:
            c.addtag_withtag("scroll_header", item)
        if self._nav == "authors":
            self._draw_authors(report)
        elif self._nav == "settings":
            self._draw_settings(report)
        else:
            self._draw_grid(report)
        if self._grid_scroll and self._nav not in ("authors", "settings"):
            # Re-renders (selection, theme, resize, timer) must preserve the
            # same offset for the header as for the cards.
            c.move("scroll_header", 0, -self._grid_scroll)
        self._sync_search_entry_visibility()
        before = set(c.find_all())
        self._draw_drawer(report)
        new_items = set(c.find_all()) - before
        for item in new_items:
            c.addtag_withtag("drawer", item)
        if self._selected_card_uid is not None and self._drawer_enter:
            c.move("drawer", 24, 0)
            self._drawer_slide_offset = 24
            self._drawer_enter = False
            self._drawer_slide_job = self.root.after(12, self._drawer_slide_tick)
        self._draw_statusbar(report)
        self._draw_toast()
        if self._selected_record_uid is not None:
            self._stage_idle_job = self.root.after(8, self._start_stage_animation)
        if self._applying:
            self._ensure_spinner()

    def _drawer_slide_tick(self) -> None:
        self._drawer_slide_job = None
        try:
            if self._drawer_slide_offset <= 0:
                return
            step = min(4, self._drawer_slide_offset)
            self.canvas.move("drawer", -step, 0)
            self._drawer_slide_offset -= step
            if self._drawer_slide_offset > 0:
                self._drawer_slide_job = self.root.after(12, self._drawer_slide_tick)
        except tk.TclError:
            pass

    def _draw_toast(self) -> None:
        if self._toast is None:
            return
        c, p = self.canvas, self.theme
        kind, message = self._toast
        if kind == "success":
            fg, bg, outline = p.green, p.green_dark, p.green
        elif kind == "error":
            fg, bg, outline = p.warning, p.float, p.warning
        else:
            fg, bg, outline = p.accent_text, p.accent_dark, p.accent_line
        font = ui_font(11, "bold")
        text = clip_text(message, font, min(620, self.width - self.sidebar_w - 80))
        width = text_width(text, font) + 52
        cx = self.sidebar_w + (self.width - self.sidebar_w) / 2
        y1 = self.height - self.STATUS_H - 58
        rounded(c, cx - width / 2, y1, cx + width / 2, y1 + 38, 19, fill=bg, outline=outline, width=1)
        c.create_text(cx, y1 + 19, text=("● " if kind != "info" else "◌ ") + text, font=font, fill=fg, anchor="center")

    def _draw_sidebar(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        w = self.sidebar_w
        c.create_rectangle(0, 0, w, self.height, fill=p.panel_soft, outline="")
        c.create_line(w, 0, w, self.height, fill=p.border, width=1)
        rounded(c, 18, 28, 54, 64, 11, fill=p.accent, outline="")
        c.create_polygon(27, 37, 43, 52, 34, 52, 39, 62, 34, 64, 30, 55, 26, 59, fill=p.logo_ink, outline="")
        c.create_text(66, 42, text="光标图鉴", font=ui_font(21, "bold"), fill=p.text, anchor="w")
        c.create_text(67, 65, text="CURSOR ATLAS", font=ui_font(8, "bold", FONT_LATIN), fill=p.faint, anchor="w")
        fav_count = sum(1 for card in report.cards if card.family_key in self._favorites)
        authors = {card.author for card in report.cards if card.author}
        nav_items = [
            ("all", "▦", "全部皮肤", len(report.cards)),
            ("recent", "◷", "最近使用", min(len(self._recent), 5)),
            ("authors", "◉", "主播 / 作者", len(authors)),
            ("favorites", "★", "收藏", fav_count),
            ("import", "＋", "导入皮肤", None),
            ("settings", "⚙", "设置", None),
        ]
        y = 106
        for key, icon, label, count in nav_items:
            tag = f"nav_{key}"
            active = self._nav == key
            shape = rounded(c, 12, y, w - 12, y + 42, 11, fill=p.accent_dark if active else p.panel_soft, outline="", tags=(tag,))
            if active:
                rounded(c, 12, y + 9, 15, y + 33, 1.5, fill=p.accent, outline="", tags=(tag,))
            c.create_text(30, y + 21, text=icon, font=ui_font(13, "bold"), fill=p.accent if active else p.dim, anchor="w", tags=(tag,))
            c.create_text(56, y + 21, text=label, font=ui_font(12, "bold" if active else "normal"), fill=p.accent if active else p.dim, anchor="w", tags=(tag,))
            if count is not None:
                c.create_text(w - 23, y + 21, text=str(count), font=ui_font(10, "bold"), fill=p.accent if active else p.faint, anchor="e", tags=(tag,))
            c.tag_bind(tag, "<Button-1>", lambda _e, k=key: self._set_nav(k))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape, on=active: (c.itemconfigure(s, fill=p.accent_dark if on else p.panel_hover), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, on=active: (c.itemconfigure(s, fill=p.accent_dark if on else p.panel_soft), c.configure(cursor="")))
            y += 46
        y += 14
        c.create_text(22, y, text="最近使用", font=ui_font(9, "bold"), fill=p.faint, anchor="w")
        y += 22
        records = []
        for name in self._recent:
            rec = next((r for r in report.all_records() if r.scheme_name == name), None)
            if rec is not None and rec.uid not in {x.uid for x in records}:
                records.append(rec)
        for rec in records[:5]:
            tag = f"recent_{rec.uid}"
            shape = rounded(c, 10, y, w - 10, y + 34, 9, fill=p.panel_soft, outline="", tags=(tag,))
            self._ensure_cover(rec)
            if rec.cover is not None:
                photo = make_tile_photo(rec.cover.image, 26, p, radius=7, padding=2)
                self._photos.append(photo)
                c.create_image(16, y + 4, image=photo, anchor="nw", tags=(tag,))
            else:
                rounded(c, 16, y + 4, 42, y + 30, 7, fill=p.tile, outline="", tags=(tag,))
            c.create_text(50, y + 17, text=clip_text(rec.scheme_name, ui_font(10), w - 70), font=ui_font(10), fill=p.dim, anchor="w", tags=(tag,))
            c.tag_bind(tag, "<Button-1>", lambda _e, r=rec: self._open_recent(r))
            c.tag_bind(tag, "<Button-3>", lambda e, r=rec: self._open_recent_menu(e, r))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel_hover), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel_soft), c.configure(cursor="")))
            y += 38
        c.create_text(w / 2, self.height - 22, text=f"v{__version__}  ·  本地皮肤管理器", font=ui_font(9), fill=p.faint, anchor="center")

    def _draw_topbar(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        x0, right = self.sidebar_w, self.width
        c.create_rectangle(x0, 0, right, self.TOPBAR_H, fill=p.bg, outline="")
        c.create_line(x0, self.TOPBAR_H, right, self.TOPBAR_H, fill=p.border, width=1)
        titles = {"all": "全部皮肤", "recent": "最近使用", "authors": "主播 / 作者", "favorites": "我的收藏", "settings": "设置"}
        title = titles.get(self._nav, "全部皮肤")
        title_x = x0 + 24
        c.create_text(title_x, 42, text=title, font=ui_font(21, "bold"), fill=p.text, anchor="w")
        controls_y = 23
        win_label = "▣ 窗口 ▾"
        theme_label = "☀ 日间" if self.theme_name == "dark" else "☾ 夜间"
        font_c = ui_font(11, "bold")
        win_w = text_width(win_label, font_c) + 30
        theme_w = text_width(theme_label, font_c) + 30
        win_x = right - 18 - win_w
        theme_x = win_x - 8 - theme_w
        self._top_control(win_x, controls_y, win_w, 38, win_label, "window_button", self._show_menu)
        self._top_control(theme_x, controls_y, theme_w, 38, theme_label, "theme_toggle", lambda _e: self.toggle_theme())
        if self._nav in ("authors", "settings"):
            return
        sort_label = {"recent": "最近使用", "name": "名称", "author": "作者"}[self._sort]
        sort_text = f"排序 · {sort_label} ▾"
        sort_w = text_width(sort_text, ui_font(10, "bold")) + 26
        sort_x = theme_x - 10 - sort_w
        self._top_control(sort_x, controls_y + 1, sort_w, 36, sort_text, "sort_button", self._cycle_sort, ui_font(10, "bold"))
        title_w = text_width(title, ui_font(21, "bold"))
        search_x = title_x + title_w + 18
        available = sort_x - 12 - search_x
        filters = [("all", "全部"), ("animated", "动态"), ("static", "静态"), ("favorite", "收藏")]
        authors = list(dict.fromkeys(card.author for card in report.cards if card.author))
        for author in authors:
            filters.append((f"author:{author}", author))
        chip_font = ui_font(10, "bold")
        while True:
            chips_w = sum(text_width(label, chip_font) + 24 for _, label in filters) + 6 * (len(filters) - 1)
            search_w = min(230, available - chips_w - 12)
            if search_w >= 132 or len(filters) <= 4:
                break
            filters.pop()
        search_w = max(110, search_w)
        rounded(c, search_x, controls_y, search_x + search_w, controls_y + 38, 19, fill=p.panel, outline=p.border, width=1, tags=("search_box",))
        c.create_oval(search_x + 15, controls_y + 11, search_x + 25, controls_y + 21, outline=p.faint, width=2, tags=("search_box",))
        c.create_line(search_x + 24, controls_y + 20, search_x + 30, controls_y + 26, fill=p.faint, width=2, tags=("search_box",))
        self.search_entry.configure(bg=p.panel, fg=p.faint if self._search_placeholder else p.text, insertbackground=p.text, selectbackground=p.accent, selectforeground=p.on_accent)
        self._search_window_id = c.create_window(search_x + 36, controls_y + 19, window=self.search_entry, width=max(40, search_w - 48), height=26, anchor="w")
        c.tag_bind("search_box", "<Button-1>", lambda _e: self.search_entry.focus_set())
        c.tag_bind("search_box", "<Enter>", lambda _e: c.configure(cursor="xterm"))
        c.tag_bind("search_box", "<Leave>", lambda _e: c.configure(cursor=""))
        fx = search_x + search_w + 10
        for key, label in filters:
            active = self._filter == key
            tw = text_width(label, chip_font) + 24
            tag = f"filter_{key}"
            shape = rounded(c, fx, controls_y + 3, fx + tw, controls_y + 35, 16, fill=p.accent if active else p.panel, outline=p.accent if active else p.border, width=1, tags=(tag,))
            c.create_text(fx + tw / 2, controls_y + 19, text=label, font=chip_font, fill=p.on_accent if active else p.dim, tags=(tag,))
            c.tag_bind(tag, "<Button-1>", lambda _e, k=key: self._set_filter(k))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape, on=active: (c.itemconfigure(s, fill=p.accent if on else p.panel_hover), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, on=active: (c.itemconfigure(s, fill=p.accent if on else p.panel), c.configure(cursor="")))
            fx += tw + 6

    def _top_control(self, x: float, y: float, w: float, h: float, label: str, tag: str, callback: Any, font: tuple[str, int, str] | None = None) -> None:
        c, p = self.canvas, self.theme
        font = font or ui_font(11, "bold")
        shape = rounded(c, x, y, x + w, y + h, h / 2, fill=p.panel, outline=p.border, width=1, tags=(tag,))
        c.create_text(x + w / 2, y + h / 2, text=label, font=font, fill=p.dim, tags=(tag,))
        c.tag_bind(tag, "<Button-1>", callback)
        c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel_hover, outline=p.accent_line), c.configure(cursor="hand2")))
        c.tag_bind(tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel, outline=p.border), c.configure(cursor="")))

    def _grid_metrics(self, count: int) -> tuple[int, float, int, int, int]:
        cols = min(5, max(1, int((self.grid_w + self.GAP) // (272 + self.GAP))))
        cols = min(cols, max(1, count))
        card_w = (self.grid_w - self.GAP * (cols - 1)) / cols
        thumb_w = int(card_w - 28)
        thumb_h = int(round(thumb_w * 0.62))
        card_h = thumb_h + 148
        rows = math.ceil(count / cols)
        return cols, card_w, thumb_h, card_h, rows

    def _draw_grid_item(self, card: SkinCard, x: float, y: float, card_w: float, thumb_h: int, card_h: int) -> None:
        c, p = self.canvas, self.theme
        record = card.primary
        active = card.active_member() is not None
        selected = self._selected_card_uid == card.uid
        uid = card.uid
        click_tag = f"card_{uid}"
        lift_tag = f"lift_{uid}"
        tags = ("grid", click_tag, lift_tag)
        outer_fill = p.green_dark if active else (p.accent_dark if selected else "")
        if outer_fill:
            rounded(c, x - 4, y - 4, x + card_w + 4, y + card_h + 4, 22, fill=outer_fill, outline="", tags=tags)
        outline = p.green if active else (p.accent if selected else p.border)
        shape = rounded(c, x, y, x + card_w, y + card_h, 19, fill=p.panel_hover if selected else p.panel, outline=outline, width=2 if (active or selected) else 1, tags=tags)
        self._ensure_cover(record)
        px, py = x + 14, y + 14
        thumb_w = int(card_w - 28)
        if record.cover is not None:
            photo = make_panel_photo(record.cover.image, thumb_w, thumb_h, p, radius=14, padding=10)
            self._photos.append(photo)
            c.create_image(px, py, image=photo, anchor="nw", tags=tags)
        else:
            rounded(c, px, py, px + thumb_w, py + thumb_h, 14, fill=p.tile, outline="", tags=tags)
            c.create_text(px + thumb_w / 2, py + thumb_h / 2, text="无法预览", font=ui_font(11, "bold"), fill=p.tile_ink, anchor="center", tags=tags)
        if active:
            pill(c, px + 10, py + 10, "● 使用中", ui_font(10, "bold"), "#062e23", "#7ff0c3", pad_x=10, pad_y=5, tags=tags)
        if card.family_key in self._favorites:
            c.create_text(px + thumb_w - 12, py + 12, text="★", font=ui_font(16, "bold"), fill="#ffcf70", anchor="ne", tags=tags)
        cx = x + card_w / 2
        right = x + card_w - 16
        title_y = py + thumb_h + 12
        title_font = ui_font(17, "bold")
        c.create_text(cx, title_y, text=clip_text(card.title, title_font, int(card_w - 32)), font=title_font, fill=p.text, anchor="n", tags=tags)
        author_text = card.author + (f" · {card.series}系列" if card.series else "")
        c.create_text(cx, title_y + 26, text=clip_text(author_text, ui_font(10), int(card_w - 32)), font=ui_font(10), fill=p.dim, anchor="n", tags=tags)
        edition = EDITION_LABELS.get(record.edition, record.edition)
        tag_text = edition + (f" · {len(card.tiers)}档" if card.has_size_tiers else "")
        tw = text_width(tag_text, ui_font(9, "bold")) + 20
        tag_y = title_y + 49
        tag_bg = p.purple_dark if record.edition == "animated" else (p.accent_dark if record.edition == "static" else p.panel_hover)
        tag_fg = p.purple if record.edition == "animated" else (p.accent_text if record.edition == "static" else p.dim)
        rounded(c, cx - tw / 2, tag_y, cx + tw / 2, tag_y + 21, 10.5, fill=tag_bg, outline="", tags=tags)
        c.create_text(cx, tag_y + 10, text=tag_text, font=ui_font(9, "bold"), fill=tag_fg, anchor="center", tags=tags)
        by = y + card_h - 14 - 34
        self._card_apply_button(record, x + 14, by, card_w - 28, 34, lift_tag)
        def enter(_e: Any) -> None:
            c.itemconfigure(shape, fill=p.panel_hover, outline=p.accent if not active else p.green, width=2)
        def leave(_e: Any) -> None:
            c.itemconfigure(shape, fill=p.panel_hover if selected else p.panel, outline=outline, width=2 if (active or selected) else 1)
        c.tag_bind(lift_tag, "<Enter>", enter)
        c.tag_bind(lift_tag, "<Leave>", leave)
        c.tag_bind(click_tag, "<Button-1>", lambda _e, cu=uid: self._select_card(cu))
        c.tag_bind(click_tag, "<Double-Button-1>", lambda _e, cd=card: self._open_card_detail(cd))
        c.tag_bind(click_tag, "<Button-3>", lambda e, cu=uid: self._right_click_card(e, cu))

    def _card_apply_button(self, record: SchemeRecord, x: float, y: float, width: float, height: float, lift_tag: str) -> None:
        c, p = self.canvas, self.theme
        tag = f"apply_{record.uid}"
        busy = self._applying and self._apply_target == record.uid
        if busy:
            label, fg, bg, outline = "◐ 正在应用中…", p.accent_text, p.accent_dark, p.accent_line
        elif record.is_active:
            label, fg, bg, outline = "正在使用", p.green, p.green_dark, p.green
        elif self._applying:
            label, fg, bg, outline = "请稍候…", p.faint, p.panel_hover, p.border
        else:
            label, fg, bg, outline = "应用", p.on_accent, p.accent, p.accent
        tags = (tag, lift_tag, "grid")
        shape = rounded(c, x, y, x + width, y + height, height / 2, fill=bg, outline=outline, width=1, tags=tags)
        c.create_text(x + width / 2, y + height / 2, text=label, font=ui_font(11, "bold"), fill=fg, tags=tags)
        if not record.is_active and not self._applying:
            c.tag_bind(tag, "<Button-1>", lambda _e, rec=record: self.request_apply(rec))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: c.itemconfigure(s, outline=p.text, width=2))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape: c.itemconfigure(s, outline=outline, width=1))

    def _draw_grid(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        visible = self._visible_cards(report)
        if not visible:
            message = "还没有收藏的皮肤" if self._nav == "favorites" else ("最近使用还是空的" if self._nav == "recent" else "没有找到匹配的皮肤")
            hint = "在右侧详情点击“收藏”，常用皮肤就会固定到这里。" if self._nav == "favorites" else "试试更换关键词、清除筛选，或导入更多 ZIP 皮肤包。"
            cx = self.main_x + self.main_w / 2
            cy = self.grid_top + (self.viewport_bottom - self.grid_top) / 2 - 30
            c.create_text(cx, cy, text=message, font=ui_font(18, "bold"), fill=p.text, anchor="center")
            c.create_text(cx, cy + 34, text=hint, font=ui_font(11), fill=p.dim, anchor="center")
            if self._search_text or self._filter != "all":
                rounded(c, cx - 72, cy + 62, cx + 72, cy + 98, 18, fill=p.accent_dark, outline=p.accent_line, width=1, tags=("clear_filters",))
                c.create_text(cx, cy + 80, text="清除搜索与筛选", font=ui_font(11, "bold"), fill=p.accent, tags=("clear_filters",))
                c.tag_bind("clear_filters", "<Button-1>", lambda _e: self._clear_search_filters())
            self._grid_scroll = 0
            self._grid_max_scroll = 0
            self._scroll_thumb_id = None
            return
        cols, card_w, thumb_h, card_h, rows = self._grid_metrics(len(visible))
        self._grid_cols = cols
        content_h = rows * card_h + (rows - 1) * self.GAP
        viewport_h = self.viewport_bottom - self.grid_top - 8
        self._grid_viewport_h = viewport_h
        self._grid_content_h = content_h
        self._grid_max_scroll = max(0, int(content_h - viewport_h + 12))
        self._grid_scroll = max(0, min(self._grid_scroll, self._grid_max_scroll))
        start_x = self.grid_x + (self.grid_w - (cols * card_w + (cols - 1) * self.GAP)) / 2
        y0 = self.grid_top + 2 - self._grid_scroll
        for index, card in enumerate(visible):
            row, col = divmod(index, cols)
            self._draw_grid_item(card, start_x + col * (card_w + self.GAP), y0 + row * (card_h + self.GAP), card_w, thumb_h, card_h)
        self._scroll_thumb_id = None
        if self._grid_max_scroll > 0:
            x = self.drawer_x - 8
            self._scroll_thumb_id = c.create_rectangle(x, self.grid_top, x + 4, self.grid_top + 40, fill=p.border_strong, outline="", tags=("scrollbar",))
            self._position_scrollbar()

    def _clear_search_filters(self) -> None:
        self._filter = "all"
        self._search_text = ""
        self._search_placeholder = True
        self.search_entry.delete(0, "end")
        self.search_entry.insert(0, self.SEARCH_HINT)
        self.search_entry.configure(fg=self.theme.faint)
        self._grid_scroll = 0
        if self.report is not None:
            self._render_report(self.report)

    def _draw_authors(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        groups: dict[str, list[SkinCard]] = {}
        for card in report.cards:
            groups.setdefault(card.author or "未知作者", []).append(card)
        x, w = self.grid_x, self.grid_w
        y = self.grid_top + 4
        c.create_text(x, y, text="选择作者查看其全部皮肤", font=ui_font(12, "bold"), fill=p.dim, anchor="nw", tags=("grid",))
        y += 34
        for index, (author, cards) in enumerate(groups.items()):
            tag = f"author_card_{index}"
            shape = rounded(c, x, y, x + w, y + 112, 18, fill=p.panel, outline=p.border, width=1, tags=("grid", tag))
            first = cards[0]
            self._ensure_cover(first.primary)
            if first.primary.cover is not None:
                photo = make_tile_photo(first.primary.cover.image, 76, p, radius=18, padding=6)
                self._photos.append(photo)
                c.create_image(x + 18, y + 18, image=photo, anchor="nw", tags=("grid", tag))
            c.create_text(x + 112, y + 34, text=author, font=ui_font(18, "bold"), fill=p.text, anchor="w", tags=("grid", tag))
            schemes = sum(len(card.members) for card in cards)
            c.create_text(x + 112, y + 66, text=f"{len(cards)} 个皮肤系列  ·  {schemes} 个方案", font=ui_font(11), fill=p.dim, anchor="w", tags=("grid", tag))
            c.create_text(x + w - 24, y + 56, text="查看全部  →", font=ui_font(11, "bold"), fill=p.accent, anchor="e", tags=("grid", tag))
            c.tag_bind(tag, "<Button-1>", lambda _e, a=author: self._open_author(a))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel_hover, outline=p.accent), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel, outline=p.border), c.configure(cursor="")))
            y += 126

    def _open_author(self, author: str) -> None:
        self._nav = "all"
        self._filter = f"author:{author}"
        self._grid_scroll = 0
        self._selected_card_uid = None
        self._selected_record_uid = None
        if self.report is not None:
            self._render_report(self.report)

    def _draw_settings(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        x, w = self.grid_x, min(self.grid_w, 720)
        y = self.grid_top + 4
        rounded(c, x, y, x + w, y + 132, 16, fill=p.panel, outline=p.border, width=1, tags=("grid",))
        c.create_text(x + 18, y + 23, text="全局字体大小", font=ui_font(14, "bold"), fill=p.text, anchor="w", tags=("grid",))
        c.create_text(x + 18, y + 48, text="四档即时切换，作用于主界面、抽屉、设置与方案详情；偏好会保留。", font=ui_font(10), fill=p.dim, anchor="w", tags=("grid",))
        gap = 10.0
        bw = (w - 36 - gap * 3) / 4
        for i, (key, (label, scale)) in enumerate(FONT_PRESETS.items()):
            tag = f"fontpreset_{key}"
            bx = x + 18 + i * (bw + gap)
            active = self._font_preset == key
            shape = rounded(c, bx, y + 72, bx + bw, y + 112, 20, fill=p.accent if active else p.panel_hover, outline=p.accent if active else p.border, width=1, tags=("grid", tag))
            c.create_text(bx + bw / 2, y + 92, text=f"{label} · {int(round(scale * 100))}%", font=ui_font(11, "bold"), fill=p.on_accent if active else p.dim, anchor="center", tags=("grid", tag))
            c.tag_bind(tag, "<Button-1>", lambda _e, k=key: self._set_font_preset(k))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape, on=active: c.itemconfigure(s, fill=p.accent if on else p.panel_hover, outline=p.accent if on else p.accent_line))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, on=active: c.itemconfigure(s, fill=p.accent if on else p.panel_hover, outline=p.accent if on else p.border))
        y += 148
        update_title, update_desc, update_action = "检查更新", "以上游开源仓库的最新 Release 为唯一更新来源", self._check_updates
        if self._update_checking:
            update_title, update_desc, update_action = "正在检查更新…", "正在连接上游开源仓库", self._check_updates
        elif self._update_result is not None:
            result = self._update_result
            if result.status == "update_available":
                update_title, update_desc, update_action = f"发现新版本 v{result.latest_version} · 前往上游更新", f"当前 v{__version__} · 点击打开上游发布页下载新版", self._open_update_target
            elif result.status == "up_to_date":
                update_title, update_desc = f"当前已是最新版本 v{__version__}", f"上游检查完成 · {result.message}"
            elif result.status == "error":
                update_title, update_desc = "检查更新失败 · 点击重试", result.message
            else:
                update_title, update_desc = "检查更新（仓库地址待补充）", result.message
        repo_desc = repository_url() if repository_configured() else "仓库 URL 待补充：请在 project_info.py 配置上游地址"
        if self._lock.locked:
            lock_title, lock_desc = "解除鼠标锁定", f"已锁定 {self._lock.scheme_name} · {self._lock.cursor_size}px · 休眠/重启自动恢复"
        else:
            lock_title, lock_desc = "锁定当前鼠标样式与大小", f"当前 {self.report.active.scheme_name} · {current_cursor_size()}px · 重启与休眠后保持"
        actions = [
            (lock_title, lock_desc, self._toggle_current_lock_from_settings),
            (f"{DEVELOPER_NAME} · B 站主页", f"项目开发者 · UID {DEVELOPER_BILI_UID} · 点击前往空间", self._open_developer_bili),
            (f"{SKIN_AUTHOR_NAME} · B 站主页", f"皮肤来源作者 · UID {SKIN_AUTHOR_BILI_UID} · 点击前往空间", self._open_skin_author_bili),
            ("开源仓库 · 点个 Star ★", repo_desc, self._open_repository_link),
            (update_title, update_desc, update_action),
            ("切换为日间模式" if self.theme_name == "dark" else "切换为夜间模式", f"当前为{('夜间' if self.theme_name == 'dark' else '日间')}主题，仅重绘界面不重新扫描", lambda: self.toggle_theme()),
            ("切换为全屏显示" if self.view_mode == "half" else "切换为半屏显示", "只调整窗口形态和卡片列数，不重新读取注册表或皮肤文件", lambda: self.toggle_view()),
            ("打开素材工作文件夹", "查看已归纳的原始 ZIP、缓存与运行数据", self._open_workspace_folder),
            ("清空最近使用", f"当前记录 {len(self._recent)} 条；清空后仅保留正在使用的方案", self._clear_recent),
            ("清空收藏", f"当前收藏 {len(self._favorites)} 个系列", self._clear_favorites),
            ("恢复默认光标", "使用首次应用前保存的原始光标备份；没有备份时会明确提示", self.request_restore_default),
            ("重新扫描并重建缓存", "F5 · 重新识别素材，完成后刷新素材缓存", self.rescan),
            ("更换扫描目录", "Ctrl+O · 选择要归纳进工作文件夹的素材目录", self._choose_directory),
            ("导入皮肤 ZIP…", "批量选择 ZIP 归纳到素材工作文件夹", self._import_skins),
            ("关于光标图鉴", f"Cursor Atlas v{__version__} · 本地离线运行", self._show_about),
        ]
        c.create_text(x, y, text="设置与数据", font=ui_font(13, "bold"), fill=p.dim, anchor="nw", tags=("grid",))
        y += 32
        for index, (title, desc, callback) in enumerate(actions):
            tag = f"setact_{index}"
            shape = rounded(c, x, y, x + w, y + 56, 14, fill=p.panel, outline=p.border, width=1, tags=("grid", tag))
            c.create_text(x + 18, y + 19, text=title, font=ui_font(12, "bold"), fill=p.text, anchor="w", tags=("grid", tag))
            c.create_text(x + 18, y + 39, text=clip_text(desc, ui_font(9), w - 70), font=ui_font(9), fill=p.dim, anchor="w", tags=("grid", tag))
            c.create_text(x + w - 20, y + 28, text="›", font=ui_font(20, "bold"), fill=p.faint, anchor="e", tags=("grid", tag))
            c.tag_bind(tag, "<Button-1>", lambda _e, fn=callback: fn())
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel_hover, outline=p.accent_line), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel, outline=p.border), c.configure(cursor="")))
            y += 64
        self._grid_scroll = 0
        self._grid_max_scroll = 0

    def _draw_statusbar(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        y = self.height - self.STATUS_H
        x0 = self.sidebar_w
        c.create_rectangle(x0, y, self.width, self.height, fill=p.panel_soft, outline="")
        c.create_line(x0, y, self.width, y, fill=p.border, width=1)
        state = "应用中…" if self._applying else "就绪"
        s = report.stats
        cache_note = " · 缓存命中" if getattr(report, "cache_hit", False) else ""
        text = f"已扫描 {s.cards} 个皮肤系列 · {s.schemes_recognized} 个方案 · 上次更新 {self._scan_time} · {state}{cache_note}"
        c.create_text(x0 + 18, y + 16, text=clip_text(text, ui_font(10), self.width - x0 - 170), font=ui_font(10), fill=p.dim, anchor="w", tags=("status_toggle",))
        label = ("收起诊断  ▾" if self._tech_open else "扫描诊断  ▴")
        c.create_text(self.width - 18, y + 16, text=label, font=ui_font(10, "bold"), fill=p.accent, anchor="e", tags=("status_toggle",))
        c.tag_bind("status_toggle", "<Button-1>", lambda _e: self._toggle_tech_from_status())
        c.tag_bind("status_toggle", "<Enter>", lambda _e: c.configure(cursor="hand2"))
        c.tag_bind("status_toggle", "<Leave>", lambda _e: c.configure(cursor=""))
        if self._tech_open:
            self._draw_diagnostics(report)

    def _toggle_tech_from_status(self) -> None:
        self._tech_open = not self._tech_open
        if self.report is not None:
            self._render_report(self.report)

    def _draw_diagnostics(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        s = report.stats
        width = min(820, self.width - self.sidebar_w - 40)
        x = self.width - 20 - width
        lines = []
        lines.append("扫描目录")
        for root in report.scanned_roots:
            lines.append("  " + clip_text(root, ui_font(9, "normal", FONT_MONO), width - 210, middle=True))
        lines.append(f"ZIP 总数 {s.zips_seen}  ·  实际检查 {s.zips_inspected}  ·  忽略无光标/工具包 {s.ignored_non_cursor_zips}")
        lines.append(f"光标归档 {s.cursor_archives}  ·  逻辑方案 {s.schemes_recognized}  ·  归并重复副本 {s.copies_collapsed}  ·  耗时 {s.elapsed_ms / 1000:.2f}s")
        mode = "缓存命中（复用上次识别结果）" if getattr(report, "cache_hit", False) else "已重新识别并刷新缓存"
        lines.append(f"本次启动：{mode}  ·  工作区同步 {getattr(report, 'workspace_sync_ms', 0.0):.0f}ms  ·  读取索引 {getattr(report, 'cache_lookup_ms', 0.0):.0f}ms")
        lines.append("工作文件夹：" + clip_text(str(workspace_dir()), ui_font(9), width - 110, middle=True))
        lines.append(f"原始归档 {getattr(report, 'library_archives', 0)} 个  ·  首次归纳新建 {getattr(report, 'library_created', 0)}  ·  复用 {getattr(report, 'library_reused', 0)}  ·  字体 {FONT_PRESETS[self._font_preset][0]} {int(round(FONT_PRESETS[self._font_preset][1] * 100))}%")
        lines.append(f"当前视图：{self._nav}  ·  筛选：{self._filter}  ·  搜索：{self._search_text or '—'}  ·  排序：{self._sort}")
        lines.append("模式：外部素材只读；工作文件夹以硬链接归纳原始 ZIP，不重复占用磁盘；应用仅写运行数据与 HKCU。")
        if report.notices:
            lines.append(f"解析失败/跳过 {len(report.notices)} 条")
            for notice in report.notices[:4]:
                lines.append("  " + clip_text(notice.message, ui_font(9), width - 70, middle=True))
        else:
            lines.append("校验日志：当前没有解析失败或跳过记录；全部识别方案均为 17/17 可读角色。")
        pad = 16
        line_h = 20
        h = pad * 2 + 24 + len(lines) * line_h
        y2 = self.height - self.STATUS_H - 8
        y1 = y2 - h
        rounded(c, x, y1, x + width, y2, 14, fill=p.float, outline=p.border_strong, width=1, tags=("diag",))
        c.create_text(x + pad, y1 + pad, text="扫描与校验日志", font=ui_font(12, "bold"), fill=p.text, anchor="nw", tags=("diag",))
        ty = y1 + pad + 26
        for i, line in enumerate(lines):
            color = p.accent_text if i == 0 or line == "扫描目录" else p.dim
            font = ui_font(10, "bold") if line == "扫描目录" else ui_font(9)
            c.create_text(x + pad, ty, text=line, font=font, fill=color, anchor="nw", tags=("diag",))
            ty += line_h

    def _draw_drawer(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        x0, y0 = self.drawer_x, self.TOPBAR_H
        y1 = self.height - self.STATUS_H
        c.create_rectangle(x0, y0, self.width, y1, fill=p.float, outline="")
        c.create_line(x0, y0, x0, y1, fill=p.border, width=1)
        card = self._selected_card()
        record = self._selected_record()
        if card is None or record is None:
            cx, cy = x0 + self.drawer_w / 2, y0 + (y1 - y0) * 0.38
            c.create_oval(cx - 46, cy - 46, cx + 46, cy + 46, fill=p.accent_dark, outline=p.accent_line, width=1)
            c.create_polygon(cx - 15, cy - 23, cx + 20, cy + 4, cx + 1, cy + 8, cx + 11, cy + 24, cx + 2, cy + 28, cx - 8, cy + 11, cx - 17, cy + 20, fill=p.accent, outline="")
            c.create_text(cx, cy + 80, text="选择一张皮肤查看详情", font=ui_font(15, "bold"), fill=p.text, anchor="center")
            c.create_text(cx, cy + 110, text="单击卡片在这里预览，双击直接打开 17 个状态", font=ui_font(10), fill=p.dim, anchor="center")
            return
        self._ensure_cover(record)
        self._draw_drawer_detail(card, record, x0, y0, y1)

    def _draw_drawer_detail(self, card: SkinCard, record: SchemeRecord, x0: int, y0: int, y1: int) -> None:
        c, p = self.canvas, self.theme
        self._drawer_size_items = {}
        ix = x0 + 20
        sw = self.drawer_w - 40
        sy = y0 + 18
        sh = int(sw * 0.62)
        rounded(c, ix, sy, ix + sw, sy + sh, 20, fill=p.panel, outline="")
        self._stage_image_id = c.create_image(ix, sy, anchor="nw")
        self._stage_pending = (record, ix, sy, sw, sh)
        close_x = ix + sw - 13
        rounded(c, close_x - 13, sy + 12, close_x + 13, sy + 38, 13, fill="#1B2639", outline="")
        c.create_text(close_x, sy + 25, text="×", font=ui_font(14, "bold"), fill="#EAF2FF", tags=("drawer_close",))
        c.tag_bind("drawer_close", "<Button-1>", lambda _e: self._clear_selection())
        c.tag_bind("drawer_close", "<Enter>", lambda _e: c.configure(cursor="hand2"))
        c.tag_bind("drawer_close", "<Leave>", lambda _e: c.configure(cursor=""))
        pill(c, ix + 12, sy + 12, {"desktop": "桌面预览", "document": "文档预览", "game": "游戏预览"}[self._scene], ui_font(9, "bold"), "#EAF2FF", "#1B2639", pad_x=10, pad_y=5)
        tabs = [("desktop", "桌面"), ("document", "文档"), ("game", "游戏")]
        tab_font = ui_font(9, "bold")
        total = sum(text_width(label, tab_font) + 22 for _, label in tabs) + 4
        tx = ix + (sw - total) / 2
        ty = sy + sh - 38
        rounded(c, tx, ty, tx + total, ty + 30, 15, fill="#1B2639", outline="#33445E", width=1)
        cur = tx + 3
        for key, label in tabs:
            tw = text_width(label, tab_font) + 22
            tag = f"scene_{key}"
            active = self._scene == key
            if active:
                rounded(c, cur, ty + 3, cur + tw, ty + 27, 12, fill=p.accent, outline="", tags=(tag,))
            c.create_text(cur + tw / 2, ty + 15, text=label, font=tab_font, fill=p.on_accent if active else "#C7D4E8", tags=(tag,))
            c.tag_bind(tag, "<Button-1>", lambda _e, k=key: self._set_scene(k))
            if not active:
                c.tag_bind(tag, "<Enter>", lambda _e: c.configure(cursor="hand2"))
                c.tag_bind(tag, "<Leave>", lambda _e: c.configure(cursor=""))
            cur += tw
        y = self._draw_drawer_size_control(ix, sy + sh + 14, sw) + 13
        title_font = ui_font(22, "bold")
        c.create_text(ix, y, text=clip_text(card.title, title_font, sw), font=title_font, fill=p.text, anchor="nw")
        y += 33
        c.create_text(ix, y, text=clip_text(record.scheme_name, ui_font(11), sw), font=ui_font(11), fill=p.dim, anchor="nw")
        y += 26
        bx = ix
        edition = EDITION_LABELS.get(record.edition, record.edition)
        if record.is_active:
            w, _ = pill(c, bx, y, "● 正在使用", ui_font(10, "bold"), p.green, p.green_dark, pad_x=11, pad_y=5)
            bx += w + 7
        else:
            w, _ = pill(c, bx, y, edition, ui_font(10, "bold"), p.accent_text, p.accent_dark, pad_x=11, pad_y=5)
            bx += w + 7
        if record.ratio:
            label = f"{record.ratio} 档"
            w, _ = pill(c, bx, y, label, ui_font(10, "bold"), p.purple, p.purple_dark, pad_x=10, pad_y=5)
            bx += w + 7
        if record.is_active and edition:
            pill(c, bx, y, edition, ui_font(10, "bold"), p.accent_text, p.accent_dark, pad_x=10, pad_y=5)
        y += 36
        cover = record.cover
        version = edition
        if record.ratio:
            version += f" · {record.ratio} 档"
        if record.variant_label:
            version += f" · {record.variant_label}"
        if cover is not None:
            sizes = cover.embedded_sizes
            rng = f"{sizes[0]}–{sizes[-1]}px" if len(sizes) > 1 else f"{sizes[-1]}px"
            size_text = f"内嵌 {rng} · {cover.frame_count} 帧" if cover.animated else f"内嵌 {rng} · 单帧静态"
        else:
            size_text = "预览不可用"
        status_text = "当前正在使用" if record.is_active else ("正在应用…" if self._applying and self._apply_target == record.uid else ("其他操作进行中" if self._applying else "可立即应用"))
        rows = [
            ("作者", card.author or "未知"),
            ("系列", card.series or card.title),
            ("版本", version),
            ("尺寸", size_text),
            ("状态", status_text),
        ]
        for label, value in rows:
            c.create_text(ix, y, text=label, font=ui_font(10), fill=p.faint, anchor="nw")
            color = p.green if label == "状态" and record.is_active else (p.warning if label == "状态" and self._applying else p.text)
            c.create_text(ix + 46, y, text=clip_text(value, ui_font(11, "bold" if label == "状态" else "normal"), sw - 46), font=ui_font(11, "bold" if label == "状态" else "normal"), fill=color, anchor="nw")
            y += 26
        y += 8
        self._draw_drawer_cta(record, ix, y, sw, 48)
        y += 48 + 12
        self._draw_drawer_lock(record, ix, y, sw, 40)
        y += 40 + 10
        self._draw_drawer_actions(card, record, ix, y, sw, 34)
        y += 34 + 12
        self._draw_drawer_delete(card, ix, y, sw, 36)
        y += 36 + 12
        if has_default_backup():
            c.create_text(ix, y, text="↺ 恢复默认光标", font=ui_font(11, "bold"), fill=p.warning, anchor="nw", tags=("default_restore",))
            c.tag_bind("default_restore", "<Button-1>", self.request_restore_default)
            c.tag_bind("default_restore", "<Enter>", lambda _e: c.configure(cursor="hand2"))
            c.tag_bind("default_restore", "<Leave>", lambda _e: c.configure(cursor=""))
            y += 28
        y += 4
        c.create_line(ix, y, ix + sw, y, fill=p.border, width=1)
        y += 14
        hint = "路径 · 指纹 · ZIP（排错用）"
        c.create_text(ix, y, text=("▾ " if self._tech_open else "▸ ") + "技术详情", font=ui_font(11, "bold"), fill=p.dim, anchor="nw", tags=("tech_toggle",))
        c.create_text(ix + sw, y + 1, text=hint, font=ui_font(9), fill=p.faint, anchor="ne")
        c.tag_bind("tech_toggle", "<Button-1>", lambda _e: self._toggle_drawer_tech())
        c.tag_bind("tech_toggle", "<Enter>", lambda _e: c.configure(cursor="hand2"))
        c.tag_bind("tech_toggle", "<Leave>", lambda _e: c.configure(cursor=""))
        y += 28
        if self._tech_open:
            self._draw_technical_details(record, ix, y, sw, y1 - 14)

    def _draw_drawer_size_control(self, x: float, y: float, w: float) -> float:
        c, p = self.canvas, self.theme
        rounded(c, x, y, x + w, y + 72, 14, fill=p.panel, outline=p.border, width=1)
        c.create_text(x + 14, y + 17, text="鼠标大小", font=ui_font(11, "bold"), fill=p.text, anchor="w")
        value_id = c.create_text(x + w - 14, y + 17, text=f"{self._cursor_size_preview} px", font=ui_font(13, "bold"), fill=p.accent, anchor="e")
        tx1, tx2, ty = x + 20, x + w - 20, y + 49
        self._size_track_x1, self._size_track_x2 = tx1, tx2
        tag = "drawer_size_slider"
        c.create_line(tx1, ty, tx2, ty, width=6, capstyle="round", fill=p.border_strong, tags=(tag,))
        px = tx1 + (self._cursor_size_preview - CURSOR_SIZE_MIN) / (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN) * (tx2 - tx1)
        fill_id = c.create_line(tx1 + 3, ty, max(tx1 + 3, px), ty, width=6, capstyle="round", fill=p.accent, tags=(tag,))
        thumb_id = c.create_oval(px - 9, ty - 9, px + 9, ty + 9, fill=p.text, outline=p.accent, width=2, tags=(tag,))
        c.tag_bind(tag, "<Button-1>", self._drawer_size_press)
        c.tag_bind(tag, "<B1-Motion>", self._drawer_size_motion)
        c.tag_bind(tag, "<ButtonRelease-1>", self._drawer_size_release)
        self._drawer_size_items = {"fill": fill_id, "thumb": thumb_id, "value": value_id, "y": ty}
        return y + 72

    def _toggle_drawer_tech(self) -> None:
        self._tech_open = not self._tech_open
        if self.report is not None:
            self._render_report(self.report)

    def _draw_drawer_cta(self, record: SchemeRecord, x: float, y: float, w: float, h: float) -> None:
        c, p = self.canvas, self.theme
        tag = f"drawer_apply_{record.uid}"
        busy = self._applying and self._apply_target == record.uid
        if busy:
            label, fg, bg, outline = "◐ 正在应用中…", p.accent_text, p.accent_dark, p.accent_line
        elif self._lock.locked and not record.is_active:
            label, fg, bg, outline = "已锁定当前样式 · 请先解锁", p.green, p.green_dark, p.green
        elif record.is_active and self._cursor_size_preview == self._cursor_size:
            label, fg, bg, outline = "✓ 正在使用中", p.green, p.green_dark, p.green
        elif self._applying:
            label, fg, bg, outline = "请稍候…", p.faint, p.panel_hover, p.border
        else:
            label, fg, bg, outline = ("应用大小" if record.is_active else "应用此皮肤") + f" · {self._cursor_size_preview}px", p.on_accent, p.accent, p.accent
        shape = rounded(c, x, y, x + w, y + h, 24, fill=bg, outline=outline, width=1, tags=(tag,))
        self._cta_text_id = c.create_text(x + w / 2, y + h / 2, text=label, font=ui_font(13, "bold"), fill=fg, tags=(tag,))
        if (not record.is_active or self._cursor_size_preview != self._cursor_size) and not self._applying and not self._lock.locked:
            c.tag_bind(tag, "<Button-1>", lambda _e, rec=record: self.request_apply(rec, self._cursor_size_preview))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, outline=p.text, width=2), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, outline=outline, width=1), c.configure(cursor="")))

    def _draw_drawer_lock(self, record: SchemeRecord, x: float, y: float, w: float, h: float) -> None:
        c, p = self.canvas, self.theme
        tag = "drawer_lock"
        locked = self._lock.locked
        if self._applying:
            label, fg, bg, outline = "请稍候…", p.faint, p.panel_hover, p.border
        elif locked:
            label, fg, bg, outline = f"已锁定 {self._lock.cursor_size}px · 点击解锁", p.green, p.green_dark, p.green
        else:
            label, fg, bg, outline = "锁定当前样式与大小 · 重启后保持", p.accent_text, p.accent_dark, p.accent_line
        shape = rounded(c, x, y, x + w, y + h, h / 2, fill=bg, outline=outline, width=1, tags=(tag,))
        c.create_text(x + w / 2, y + h / 2, text=clip_text(label, ui_font(11, "bold"), int(w - 24)), font=ui_font(11, "bold"), fill=fg, tags=(tag,))
        if not self._applying:
            c.tag_bind(tag, "<Button-1>", lambda _e, rec=record: self._toggle_lock_for(rec, self._cursor_size_preview))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, outline=p.text, width=2), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, o=outline: (c.itemconfigure(s, outline=o, width=1), c.configure(cursor="")))

    def _draw_drawer_actions(self, card: SkinCard, record: SchemeRecord, x: float, y: float, w: float, h: float) -> None:
        c, p = self.canvas, self.theme
        gap = 6.0
        bw = (w - gap * 3) / 4
        fav = card.family_key in self._favorites
        items = [
            ("fav_" + card.uid, "★ 已收藏" if fav else "☆ 收藏", self._toggle_favorite, (card,), p.purple if fav else p.dim, p.purple_dark if fav else p.panel, p.purple if fav else p.border),
            ("states_" + record.uid, "17 状态", self.open_detail, (record,), p.dim, p.panel, p.border),
            ("folder_" + record.uid, "文件夹", self._open_folder, (record,), p.dim, p.panel, p.border),
            ("export_" + record.uid, "导出分享", self._export_share, (record,), p.dim, p.panel, p.border),
        ]
        for i, (tag, label, callback, args, fg, bg, outline) in enumerate(items):
            bx = x + i * (bw + gap)
            shape = rounded(c, bx, y, bx + bw, y + h, 17, fill=bg, outline=outline, width=1, tags=(tag,))
            c.create_text(bx + bw / 2, y + h / 2, text=label, font=ui_font(9, "bold"), fill=fg, tags=(tag,))
            c.tag_bind(tag, "<Button-1>", lambda _e, fn=callback, a=args: fn(*a))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, outline=p.accent_line), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, o=outline: (c.itemconfigure(s, outline=o), c.configure(cursor="")))

    def _draw_drawer_delete(self, card: SkinCard, x: float, y: float, w: float, h: float) -> None:
        c, p = self.canvas, self.theme
        danger, danger_bg, danger_line = danger_colors(p)
        tag = f"drawer_delete_{card.uid}"
        label = "删除皮肤及原文件"
        if self._applying:
            label, danger, danger_bg, danger_line = "操作进行中…", p.faint, p.panel_hover, p.border
        shape = rounded(c, x, y, x + w, y + h, h / 2, fill=danger_bg, outline=danger_line, width=1, tags=(tag,))
        c.create_text(x + 16, y + h / 2, text="●", font=ui_font(9, "bold"), fill=danger, anchor="w", tags=(tag,))
        c.create_text(x + w / 2 + 7, y + h / 2, text=label, font=ui_font(11, "bold"), fill=danger, anchor="center", tags=(tag,))
        if not self._applying:
            c.tag_bind(tag, "<Button-1>", lambda _e, cu=card.uid: self._request_delete_card(cu))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape, fg=danger, bg=danger_bg: (c.itemconfigure(s, fill=bg, outline=fg, width=2), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, ol=danger_line, bg=danger_bg: (c.itemconfigure(s, fill=bg, outline=ol, width=1), c.configure(cursor="")))

    def _draw_technical_details(self, record: SchemeRecord, x: float, y: float, w: float, bottom: int) -> None:
        c, p = self.canvas, self.theme
        v = record.primary
        src_kind = {"zip": "ZIP 归档", "folder": "文件夹", "registry": "当前 HKCU"}.get(v.source.kind, v.source.kind)
        digest = (v.digest[:36] + "…") if len(v.digest) > 36 else (v.digest or "未计算")
        fingerprint_kind = "逐角色 SHA-256 清单" if v.file_hashes else "CRC/大小清单摘要"
        rows = [
            ("方案名", record.scheme_name),
            ("来源", f"{src_kind} · {v.source.describe()}"),
            ("绝对位置", v.source.location or "（注册表多目录）"),
            ("ZIP 成员目录", v.source.member_prefix or "—"),
            ("角色声明", f"{v.roles_found}/17 · {EDITION_LABELS.get(record.edition, record.edition)}" + (f" · {record.ratio} 档" if record.ratio else "")),
            ("默认映射", f"Arrow → {v.roles.get('Arrow', '—').replace(chr(92), '/').rsplit('/', 1)[-1]}"),
            ("内容指纹", digest),
            ("指纹类型", fingerprint_kind),
            ("同款副本", f"{len(record.copies)} 个归档已归并" if record.copies else "无"),
        ]
        for label, value in rows:
            if y + 14 > bottom:
                break
            c.create_text(x, y, text=label, font=ui_font(9, "bold"), fill=p.faint, anchor="nw")
            item = c.create_text(x + 62, y, text=value, font=ui_font(9, "normal", FONT_MONO if value.isascii() else FONT_UI), fill=p.dim, anchor="nw", width=w - 62)
            bbox = c.bbox(item)
            y = (bbox[3] if bbox else y + 14) + 6

    def _stage_frames_for(self, record: SchemeRecord) -> tuple[list[Image.Image], Any]:
        cached = self._anim_cache.get(record.uid)
        if cached is not None:
            return cached
        data = read_variant_bytes(record.primary, "Arrow")
        frames, parsed = load_animation(data, target_width=192)
        if len(self._anim_cache) >= 8:
            self._anim_cache.pop(next(iter(self._anim_cache)))
        self._anim_cache[record.uid] = (frames, parsed)
        return frames, parsed

    def _start_stage_animation(self) -> None:
        self._stage_idle_job = None
        pending = self._stage_pending
        if pending is None or self._stage_image_id is None or self.report is None:
            return
        record, x, y, w, h = pending
        if record.uid != self._selected_record_uid:
            return
        self._cancel_job("_stage_job")
        try:
            frames, parsed = self._stage_frames_for(record)
            key = (self.theme_name, self._scene, w, h)
            bg = self._scene_cache.get(key)
            if bg is None:
                bg = render_scene(self.theme_name, self._scene, w, h, radius=20)
                self._scene_cache[key] = bg
            self._stage_frames = frames
            self._stage_bg = bg
            self._stage_geom = (x, y, w, h)
            self._stage_tick = 0
            self._stage_parsed = parsed
            self._compose_stage_frame()
            self._stage_job = self.root.after(75, self._advance_stage_animation)
        except (SourceReadError, CursorFormatError, tk.TclError):
            pass

    def _compose_stage_frame(self) -> None:
        if self._stage_bg is None or self._stage_geom is None or self._stage_image_id is None or not self._stage_frames:
            return
        x, y, w, h = self._stage_geom
        count = len(self._stage_frames)
        delay = max(40.0, float(getattr(self._stage_parsed, "frame_delay_ms", 83.0) or 83.0))
        fi = int(self._stage_tick * 75 / delay) % count if count > 1 else 0
        disp = int(round(h * 0.35 * self._cursor_size_preview / CURSOR_SIZE_MIN))
        disp = max(36, min(h - 18, disp))
        frame = self._stage_frames[fi]
        if frame.width != disp:
            frame = frame.resize((disp, disp), Image.Resampling.LANCZOS)
        t = (self._stage_tick * 0.075 / 5.6) % 1.0
        phase = t * 2
        p = phase if phase <= 1 else 2 - phase
        p = p * p * (3 - 2 * p)
        margin = 14
        cx = margin + p * (w - disp - margin * 2)
        cy = (h - disp) / 2 + math.sin(t * 2 * math.pi) * max(0.0, (h - disp) / 2 - 4)
        comp = self._stage_bg.copy()
        comp.alpha_composite(frame, (int(cx), int(cy)))
        self._stage_photo = ImageTk.PhotoImage(comp)
        self.canvas.itemconfigure(self._stage_image_id, image=self._stage_photo)

    def _advance_stage_animation(self) -> None:
        self._stage_job = None
        if self._stage_image_id is None or self._stage_bg is None:
            return
        try:
            self._stage_tick += 1
            self._compose_stage_frame()
            self._stage_job = self.root.after(75, self._advance_stage_animation)
        except tk.TclError:
            pass

    def open_detail(self, record: SchemeRecord) -> None:
        self._close_popup()
        self._ensure_cover(record)
        if self._detail is not None:
            try:
                if self._detail.window.winfo_exists():
                    self._detail.show_record(record, self.theme)
                    self._detail.window.lift()
                    return
            except tk.TclError:
                pass
        self._detail = DetailWindow(self.root, record, self.theme, self.width, self.height, self)


def run_gui(initial_scan: str | None = None, theme_name: str = "dark", view_mode: str = "half", initial_action: str = "") -> int:
    from .instance import InstanceServer, acquire_switch_launch_mutex

    mutex = acquire_switch_launch_mutex() if initial_action == "switch-skin" else None
    if initial_action == "switch-skin" and mutex is None:
        return 0
    try:
        for call in (
            lambda: ctypes.windll.shcore.SetProcessDpiAwareness(1),
            lambda: ctypes.windll.user32.SetProcessDPIAware(),
        ):
            try:
                call()
                break
            except Exception:
                continue
        root = tk.Tk()
        app = CursorAtlasApp(root, initial_scan=initial_scan, theme_name=theme_name, view_mode=view_mode, initial_action=initial_action)
        app._instance_server = InstanceServer(app._instance_actions.put)
        root.mainloop()
    finally:
        if mutex is not None:
            mutex.close()
    return 0


class DetailWindow:
    def __init__(self, parent: tk.Tk, record: SchemeRecord, theme: Palette, parent_w: int, parent_h: int, app: CursorAtlasApp):
        self.parent = parent
        self.app = app
        self.theme = theme
        self.record: SchemeRecord | None = None
        self.window = tk.Toplevel(parent)
        self.window.resizable(True, True)
        self.window.minsize(820, 640)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.canvas = tk.Canvas(self.window, bg=theme.bg, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.window.bind("<Escape>", lambda _e: self.close())
        self.window.bind("<MouseWheel>", self._on_wheel)
        self.window.bind("<F11>", lambda _e: self.parent.focus_set())
        self._photos: list[ImageTk.PhotoImage] = []
        self._hero_photos: list[ImageTk.PhotoImage] = []
        self._hero_frames: list[Image.Image] = []
        self._anim_job: str | None = None
        self._anim_index = 0
        self._alive = True
        self._tile_shapes: dict[str, int] = {}
        self._role_cache: dict[str, tuple[Any, str]] = {}
        self._role_loaded: str | None = None
        self._hero_image_id: int | None = None
        self._hero_title_id: int | None = None
        self._hero_meta_id: int | None = None
        self._hero_file_id: int | None = None
        self._d_size_x1 = 0.0
        self._d_size_x2 = 0.0
        self._d_size_dragging = False
        self._detail_size_items: dict[str, Any] = {}
        self._content_bottom = 1000
        self._position(parent_w, parent_h)
        self.show_record(record, theme)

    def _position(self, parent_w: int, parent_h: int) -> None:
        self.width = min(1180, max(860, parent_w - 80))
        self.height = min(860, max(640, parent_h - 70))
        try:
            sw, sh = self.window.winfo_screenwidth(), self.window.winfo_screenheight()
            x = max(0, min(self.parent.winfo_rootx() + max(0, (self.parent.winfo_width() - self.width) // 2), sw - self.width))
            y = max(0, min(self.parent.winfo_rooty() + max(0, (self.parent.winfo_height() - self.height) // 2), sh - self.height - 40))
            self.window.geometry(f"{self.width}x{self.height}+{x}+{y}")
        except tk.TclError:
            pass

    def on_parent_layout(self) -> None:
        if not self._alive or self.record is None:
            return
        self._position(self.parent.winfo_width(), self.parent.winfo_height())
        role = self._role_loaded or "Arrow"
        self._draw_page(self.record)
        self.window.after(60, lambda: self.select_role(role, animate=True))

    def apply_theme(self, theme: Palette) -> None:
        if not self._alive or self.record is None:
            return
        self.theme = theme
        self.window.configure(bg=theme.bg)
        self.canvas.configure(bg=theme.bg)
        apply_titlebar(self.window, theme.dark)
        role = self._role_loaded or "Arrow"
        self._draw_page(self.record)
        self.window.after(60, lambda: self.select_role(role, animate=True))

    def show_record(self, record: SchemeRecord, theme: Palette | None = None) -> None:
        if theme is not None:
            self.theme = theme
        self._cancel_animation()
        self.record = record
        self._role_cache.clear()
        self._role_loaded = None
        self.window.title(f"{record.scheme_name} · 光标图鉴")
        self.window.configure(bg=self.theme.bg)
        self.canvas.configure(bg=self.theme.bg)
        self._position(self.parent.winfo_width(), self.parent.winfo_height())
        apply_titlebar(self.window, self.theme.dark)
        self._draw_page(record)
        self.window.after(60, lambda: self.select_role("Arrow", animate=True))

    def close(self) -> None:
        self._alive = False
        self._cancel_animation()
        try:
            self.window.destroy()
        except tk.TclError:
            pass

    def _on_wheel(self, event: Any) -> None:
        try:
            self.canvas.yview_scroll(int(-event.delta / 120), "units")
        except tk.TclError:
            pass

    def _cancel_animation(self) -> None:
        if self._anim_job is not None:
            try:
                self.window.after_cancel(self._anim_job)
            except (tk.TclError, ValueError):
                pass
            self._anim_job = None

    def _draw_page(self, record: SchemeRecord) -> None:
        c, p = self.canvas, self.theme
        self._cancel_animation()
        c.configure(bg=p.bg)
        c.delete("all")
        self._photos.clear()
        self._hero_photos.clear()
        self._tile_shapes.clear()
        c.yview_moveto(0)
        self._draw_topbar(record)
        self._draw_hero(record)
        y = self._draw_size_panel(record)
        self._draw_states(record, y)
        c.configure(scrollregion=(0, 0, self.width, self._content_bottom))

    def _draw_topbar(self, record: SchemeRecord) -> None:
        c, p = self.canvas, self.theme
        margin = 36
        label = "←  返回图鉴"
        bw = text_width(label, ui_font(11, "bold")) + 28
        rounded(c, margin, 25, margin + bw, 59, 17, fill=p.panel, outline=p.border_strong, width=1, tags=("back",))
        c.create_text(margin + bw / 2, 42, text=label, font=ui_font(11, "bold"), fill=p.text, tags=("back",))
        c.tag_bind("back", "<Button-1>", lambda _e: self.close())
        c.tag_bind("back", "<Enter>", lambda _e: c.configure(cursor="hand2"))
        c.tag_bind("back", "<Leave>", lambda _e: c.configure(cursor=""))
        c.create_text(margin + bw + 20, 43, text="方案详情", font=ui_font(13, "bold"), fill=p.dim, anchor="w")
        ro = "●  拖动调节大小 · 点击应用后生效"
        rw = text_width(ro, ui_font(10, "bold")) + 26
        danger, danger_bg, danger_line = danger_colors(p)
        delete_label = "●  删除皮肤及原文件"
        delete_w = text_width(delete_label, ui_font(11, "bold")) + 34
        delete_x2 = self.width - margin
        delete_x1 = delete_x2 - delete_w
        delete_tag = "detail_delete"
        delete_shape = rounded(c, delete_x1, 25, delete_x2, 59, 17, fill=danger_bg, outline=danger_line, width=1, tags=(delete_tag,))
        c.create_text((delete_x1 + delete_x2) / 2, 42, text=delete_label, font=ui_font(11, "bold"), fill=danger, tags=(delete_tag,))
        c.tag_bind(delete_tag, "<Button-1>", lambda _e: self._detail_delete_click())
        c.tag_bind(delete_tag, "<Enter>", lambda _e: (c.itemconfigure(delete_shape, outline=danger, width=2), c.configure(cursor="hand2")))
        c.tag_bind(delete_tag, "<Leave>", lambda _e: (c.itemconfigure(delete_shape, outline=danger_line, width=1), c.configure(cursor="")))
        pill(c, delete_x1 - 10 - rw, 27, ro, ui_font(10, "bold"), p.green, p.green_dark, pad_x=13, pad_y=6)

    def _draw_hero(self, record: SchemeRecord) -> None:
        c, p = self.canvas, self.theme
        margin = 36
        x1, y1, x2, y2 = margin, 78, self.width - margin, 330
        rounded(c, x1, y1, x2, y2, 22, fill=p.panel, outline=p.border, width=1)
        rounded(c, x1 + 28, y1 + 34, x1 + 212, y1 + 218, 26, fill=p.tile, outline="")
        self._hero_image_id = c.create_image(x1 + 28, y1 + 34, anchor="nw")
        if record.cover is not None:
            self._set_hero_image(record.cover.image)
        tx = x1 + 242
        bx = tx
        if record.is_active:
            w, _ = pill(c, bx, y1 + 28, "● 使用中", ui_font(11, "bold"), p.green, p.green_dark, pad_x=12, pad_y=5)
        else:
            w, _ = pill(c, bx, y1 + 28, EDITION_LABELS.get(record.edition, record.primary_label or "方案"), ui_font(11, "bold"), p.accent_text, p.accent_dark, pad_x=12, pad_y=5)
        bx += w + 8
        if record.visual is not None:
            pill(c, bx, y1 + 28, record.visual.label, ui_font(11, "bold"), p.purple, p.purple_dark, pad_x=12, pad_y=5)
        c.create_text(tx, y1 + 70, text=clip_text(record.scheme_name, ui_font(27, "bold", FONT_LATIN), x2 - tx - 230), font=ui_font(27, "bold", FONT_LATIN), fill=p.text, anchor="nw")
        subtitle = EDITION_LABELS.get(record.edition, "作者方案")
        if record.ratio:
            subtitle += f"   ·   {record.ratio} 档"
        if record.is_active:
            subtitle += "   ·   当前正在使用"
        else:
            subtitle += "   ·   可预览并应用"
        c.create_text(tx, y1 + 107, text=subtitle, font=ui_font(11), fill=p.dim, anchor="nw")
        c.create_line(tx, y1 + 136, x2 - 24, y1 + 136, fill=p.border, width=1)
        self._hero_title_id = c.create_text(tx, y1 + 151, text="", font=ui_font(13, "bold"), fill=p.accent, anchor="nw")
        self._hero_meta_id = c.create_text(tx, y1 + 180, text="", font=ui_font(11), fill=p.dim, anchor="nw")
        self._hero_file_id = c.create_text(tx, y1 + 208, text="", font=ui_font(11), fill=p.dim, anchor="nw")
        c.create_text(x2 - 24, y1 + 28, text="点击下方状态切换此处预览", font=ui_font(10), fill=p.faint, anchor="ne")

    def _set_hero_image(self, image: Image.Image) -> None:
        if not self._alive or self._hero_image_id is None:
            return
        size = max(64, min(184, int(round(88 * self.app._cursor_size_preview / CURSOR_SIZE_MIN))))
        photo = make_tile_photo(image, size, self.theme, radius=max(12, int(size * 0.14)), padding=8)
        self._hero_photos.append(photo)
        if len(self._hero_photos) > 30:
            self._hero_photos = self._hero_photos[-30:]
        offset = (184 - size) // 2
        self.canvas.coords(self._hero_image_id, 64 + offset, 112 + offset)
        self.canvas.itemconfigure(self._hero_image_id, image=photo)

    def _draw_size_panel(self, record: SchemeRecord) -> int:
        c, p = self.canvas, self.theme
        x1, x2 = 36, self.width - 36
        y1 = 348
        y2 = y1 + 132
        rounded(c, x1, y1, x2, y2, 20, fill=p.panel, outline=p.border, width=1)
        c.create_text(x1 + 24, y1 + 23, text="鼠标大小", font=ui_font(14, "bold"), fill=p.text, anchor="w")
        preview = self.app._cursor_size_preview
        value_id = c.create_text(x1 + 24, y1 + 62, text=f"{preview} px", font=ui_font(24, "bold"), fill=p.accent, anchor="w")
        c.create_text(x1 + 24, y1 + 103, text=f"拖动预览 · {CURSOR_SIZE_MIN}–{CURSOR_SIZE_MAX} px", font=ui_font(10), fill=p.dim, anchor="w")
        tx1, tx2, ty = x1 + 260, x2 - 434, y1 + 57
        self._d_size_x1, self._d_size_x2 = tx1, tx2
        tag = "detail_size_slider"
        c.create_line(tx1, ty, tx2, ty, width=7, capstyle="round", fill=p.border_strong, tags=(tag,))
        px = tx1 + (preview - CURSOR_SIZE_MIN) / (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN) * (tx2 - tx1)
        fill_id = c.create_line(tx1 + 3, ty, max(tx1 + 3, px), ty, width=7, capstyle="round", fill=p.accent, tags=(tag,))
        thumb_id = c.create_oval(px - 10, ty - 10, px + 10, ty + 10, fill=p.text, outline=p.accent, width=2, tags=(tag,))
        c.create_text(tx1, ty + 27, text="小", font=ui_font(9), fill=p.faint, anchor="sw")
        c.create_text(tx2, ty + 27, text="大", font=ui_font(9), fill=p.faint, anchor="se")
        for sequence, handler in (("<Button-1>", self._detail_size_press), ("<B1-Motion>", self._detail_size_motion), ("<ButtonRelease-1>", self._detail_size_release)):
            c.tag_bind(tag, sequence, handler)
        bx2 = x2 - 24
        bx1 = bx2 - 190
        apply_tag = "detail_apply"
        apply_shape = rounded(c, bx1, y1 + 41, bx2, y1 + 91, 25, fill=p.accent, outline=p.accent, width=1, tags=(apply_tag,))
        apply_text = c.create_text((bx1 + bx2) / 2, y1 + 66, text="", font=ui_font(12, "bold"), fill=p.on_accent, tags=(apply_tag,))
        c.tag_bind(apply_tag, "<Button-1>", lambda _e: self._detail_apply_click())
        lock_tag = "detail_lock"
        lock_bx2, lock_bx1 = bx1 - 10, bx1 - 10 - 190
        lock_shape = rounded(c, lock_bx1, y1 + 41, lock_bx2, y1 + 91, 25, fill=p.accent_dark, outline=p.accent_line, width=1, tags=(lock_tag,))
        lock_text = c.create_text((lock_bx1 + lock_bx2) / 2, y1 + 66, text="", font=ui_font(11, "bold"), fill=p.accent_text, tags=(lock_tag,))
        c.tag_bind(lock_tag, "<Button-1>", lambda _e: self.app._toggle_lock_for(record, self.app._cursor_size_preview))
        self._detail_size_items = {"fill": fill_id, "thumb": thumb_id, "value": value_id, "y": ty, "apply_shape": apply_shape, "apply_text": apply_text, "lock_shape": lock_shape, "lock_text": lock_text}
        self._update_detail_controls()
        return y2 + 28

    def _detail_value_from_x(self, x: float) -> int:
        if self._d_size_x2 <= self._d_size_x1:
            return self.app._cursor_size_preview
        ratio = max(0.0, min(1.0, (float(x) - self._d_size_x1) / (self._d_size_x2 - self._d_size_x1)))
        return self.app._snap_cursor_size(CURSOR_SIZE_MIN + ratio * (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN))

    def _detail_size_press(self, event: Any) -> None:
        if self.app._lock.locked:
            return
        self._d_size_dragging = True
        self.canvas.configure(cursor="hand2")
        self._detail_set_size(self._detail_value_from_x(event.x))

    def _detail_size_motion(self, event: Any) -> None:
        if self._d_size_dragging:
            self._detail_set_size(self._detail_value_from_x(event.x))

    def _detail_size_release(self, _event: Any = None) -> None:
        self._d_size_dragging = False
        self.canvas.configure(cursor="")
        if self.app.report is not None:
            self.app._render_report(self.app.report)

    def _detail_set_size(self, value: int) -> None:
        self.app._set_cursor_size_preview(value, redraw_drawer=False)
        self._update_detail_controls()
        if self._hero_frames:
            self._set_hero_image(self._hero_frames[self._anim_index])

    def _update_detail_controls(self) -> None:
        if not self._detail_size_items or self.record is None:
            return
        c, p = self.canvas, self.theme
        preview = self.app._cursor_size_preview
        x = self._d_size_x1 + (preview - CURSOR_SIZE_MIN) / (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN) * (self._d_size_x2 - self._d_size_x1)
        y = self._detail_size_items["y"]
        try:
            c.coords(self._detail_size_items["fill"], self._d_size_x1 + 3, y, max(self._d_size_x1 + 3, x), y)
            c.coords(self._detail_size_items["thumb"], x - 10, y - 10, x + 10, y + 10)
            c.itemconfigure(self._detail_size_items["value"], text=f"{preview} px")
            record = self.record
            busy = self.app._applying and self.app._apply_target == record.uid
            if busy:
                label, fg, bg, outline = "正在应用中…", p.accent_text, p.accent_dark, p.accent_line
            elif self.app._applying:
                label, fg, bg, outline = "请稍候…", p.faint, p.panel_hover, p.border
            elif self.app._lock.locked and not record.is_active:
                label, fg, bg, outline = "已锁定 · 请先解锁", p.green, p.green_dark, p.green
            elif self.app._lock.locked:
                label, fg, bg, outline = "✓ 已锁定使用中", p.green, p.green_dark, p.green
            elif record.is_active and preview == self.app._cursor_size:
                label, fg, bg, outline = "✓ 正在使用", p.green, p.green_dark, p.green
            else:
                label, fg, bg, outline = ("应用大小" if record.is_active else "应用此皮肤") + f" · {preview}px", p.on_accent, p.accent, p.accent
            c.itemconfigure(self._detail_size_items["apply_shape"], fill=bg, outline=outline)
            c.itemconfigure(self._detail_size_items["apply_text"], text=label, fill=fg)
            locked = self.app._lock.locked
            llabel = "已锁定 · 点击解锁" if locked else "锁定样式与大小"
            c.itemconfigure(self._detail_size_items["lock_shape"], fill=p.green_dark if locked else p.accent_dark, outline=p.green if locked else p.accent_line)
            c.itemconfigure(self._detail_size_items["lock_text"], text=llabel, fill=p.green if locked else p.accent_text)
        except (tk.TclError, KeyError):
            pass

    def _detail_apply_click(self) -> None:
        if self.record is None or self.app._applying:
            return
        if self.app._lock.locked:
            self.app._set_toast("info", "当前样式与大小已锁定；请先点击“解除锁定”。", 4500)
            return
        if self.record.is_active and self.app._cursor_size_preview == self.app._cursor_size:
            return
        self.app.request_apply(self.record, self.app._cursor_size_preview)

    def _detail_delete_click(self) -> None:
        if not self._alive or self.record is None or self.app._applying:
            return
        card = next((candidate for candidate in (self.app.report.cards if self.app.report is not None else []) if any(member.uid == self.record.uid for member in candidate.members)), None)
        if card is None:
            return
        self.app._request_delete_card(card.uid, parent=self.window)

    def _draw_states(self, record: SchemeRecord, y: int) -> None:
        c, p = self.canvas, self.theme
        x1, x2 = 36, self.width - 36
        c.create_text(x1, y, text="这套皮肤的 17 个状态", font=ui_font(19, "bold"), fill=p.text, anchor="nw")
        c.create_text(x2, y + 7, text="动态光标默认显示代表帧  ·  点击任一状态在上方播放", font=ui_font(10), fill=p.dim, anchor="ne")
        y += 44
        cols = 5 if self.width >= 1040 else 4 if self.width >= 840 else 3
        gap = 12
        tile_w = (x2 - x1 - gap * (cols - 1)) / cols
        tile_h = 150
        for group_title, roles in ROLE_GROUPS:
            rounded(c, x1, y + 7, x1 + 8, y + 15, 4, fill=p.accent, outline="")
            c.create_text(x1 + 17, y, text=group_title, font=ui_font(12, "bold"), fill=p.dim, anchor="nw")
            c.create_line(x1 + 17 + text_width(group_title, ui_font(12, "bold")) + 14, y + 10, x2, y + 10, fill=p.border, width=1)
            y += 31
            rows = math.ceil(len(roles) / cols)
            for index, role in enumerate(roles):
                row, col = divmod(index, cols)
                self._draw_role_tile(record, role, x1 + col * (tile_w + gap), y + row * (tile_h + gap), tile_w, tile_h)
            y += rows * (tile_h + gap) + 12
        self._content_bottom = int(y + 72)
        c.create_text(x1, y + 8, text="拖动上方滑块预览大小，点击应用后固定到 Windows；点击任意状态可在这里播放。", font=ui_font(10), fill=p.success, anchor="nw")

    def _draw_role_tile(self, record: SchemeRecord, role: str, x: float, y: float, w: float, h: float) -> None:
        c, p = self.canvas, self.theme
        present = role in record.primary.roles
        shape = rounded(c, x, y, x + w, y + h, 15, fill=p.panel, outline=p.border, width=1)
        self._tile_shapes[role] = shape
        tag = f"role_{role}"
        center = x + w / 2
        label = f"{role} · {ROLE_LABELS_ZH.get(role, role)}"
        if not present:
            rounded(c, center - 32, y + 18, center + 32, y + 82, 16, fill=p.panel_hover, outline="")
            c.create_text(center, y + 48, text="—", font=ui_font(22, "bold"), fill=p.faint, anchor="center", tags=(tag,))
            c.create_text(center, y + 96, text=label, font=ui_font(11, "bold"), fill=p.faint, anchor="n", tags=(tag,))
            c.create_text(center, y + 118, text="未声明或缺失，未猜角色", font=ui_font(9), fill=p.warning, anchor="n", tags=(tag,))
            return
        if role not in self._role_cache:
            try:
                data = read_variant_bytes(record.primary, role)
                parsed = parse_cursor(data)
                image, _ = parsed.render(0, 80)
                self._role_cache[role] = ((image, parsed), "")
            except (SourceReadError, CursorFormatError) as exc:
                self._role_cache[role] = (None, str(exc))
        payload, error = self._role_cache[role]
        if payload is None:
            rounded(c, center - 32, y + 18, center + 32, y + 82, 16, fill=p.panel_hover, outline="")
            c.create_text(center, y + 49, text="!", font=ui_font(20, "bold"), fill=p.warning, anchor="center", tags=(tag,))
            c.create_text(center, y + 96, text=label, font=ui_font(11, "bold"), fill=p.dim, anchor="n", tags=(tag,))
            c.create_text(center, y + 118, text=clip_text("无法预览：" + error, ui_font(9), int(w - 16)), font=ui_font(9), fill=p.warning, anchor="n", tags=(tag,))
            self._bind_role(tag, role, True)
            return
        image, parsed = payload
        photo = make_tile_photo(image, 68, p, radius=17, padding=4)
        self._photos.append(photo)
        c.create_image(center, y + 15, image=photo, anchor="n", tags=(tag,))
        if parsed.animated:
            rounded(c, x + w - 44, y + 10, x + w - 10, y + 27, 8, fill=p.purple_dark, outline="", tags=(tag,))
            c.create_text(x + w - 27, y + 18, text="动态", font=ui_font(8, "bold"), fill=p.purple, anchor="center", tags=(tag,))
        filename = record.primary.roles[role].replace("\\", "/").rsplit("/", 1)[-1]
        file_font = ui_font(9, "normal", FONT_MONO) if filename.isascii() else ui_font(9)
        c.create_text(center, y + 92, text=label, font=ui_font(11, "bold"), fill=p.text, anchor="n", tags=(tag,))
        c.create_text(center, y + 113, text=clip_text(filename, file_font, int(w - 16)), font=file_font, fill=p.dim, anchor="n", tags=(tag,))
        detail = f"{parsed.kind}  ·  {parsed.frame_count} 帧  ·  {parsed.embedded_sizes[0]}–{parsed.embedded_sizes[-1]}px" if parsed.animated else f"{parsed.kind}  ·  静态  ·  最大 {parsed.embedded_sizes[-1]}px"
        c.create_text(center, y + 130, text=detail, font=ui_font(9), fill=p.faint, anchor="n", tags=(tag,))
        self._bind_role(tag, role, True)

    def _bind_role(self, tag: str, role: str, present: bool) -> None:
        c = self.canvas
        c.tag_bind(tag, "<Enter>", lambda _e: c.configure(cursor="hand2" if present else ""))
        c.tag_bind(tag, "<Leave>", lambda _e: c.configure(cursor=""))
        if present:
            c.tag_bind(tag, "<Button-1>", lambda _e, r=role: self.select_role(r, animate=True))

    def select_role(self, role: str, animate: bool = True) -> None:
        if not self._alive or self.record is None or self._hero_image_id is None or role not in self.record.primary.roles:
            return
        record, p = self.record, self.theme
        self._cancel_animation()
        self._anim_index = 0
        self._role_loaded = role
        for name, shape in self._tile_shapes.items():
            try:
                self.canvas.itemconfigure(shape, outline=p.accent if name == role else p.border, fill=p.panel_hover if name == role else p.panel, width=2 if name == role else 1)
            except tk.TclError:
                pass
        label = f"{role} · {ROLE_LABELS_ZH.get(role, role)}"
        filename = record.primary.roles[role].replace("\\", "/").rsplit("/", 1)[-1]
        try:
            frames, parsed = load_animation(read_variant_bytes(record.primary, role), target_width=256)
        except (SourceReadError, CursorFormatError) as exc:
            self.canvas.itemconfigure(self._hero_title_id, text=label, fill=p.warning)
            self.canvas.itemconfigure(self._hero_meta_id, text=f"无法解码此状态：{exc}", fill=p.warning)
            self.canvas.itemconfigure(self._hero_file_id, text="")
            return
        self.canvas.itemconfigure(self._hero_title_id, text="正在预览   " + label, fill=p.accent)
        sizes = f"{parsed.embedded_sizes[0]} / {parsed.embedded_sizes[1]} / … / {parsed.embedded_sizes[-1]} px" if len(parsed.embedded_sizes) > 2 else f"{parsed.embedded_sizes[-1]} px"
        meta = f"{parsed.frame_count} 帧  ·  {parsed.steps} 步循环  ·  约 {parsed.duration_ms / 1000.0:.1f} 秒  ·  每帧约 {parsed.frame_delay_ms:.0f}ms" if parsed.animated else "单帧静态光标"
        state = "正在播放动画  ●" if parsed.animated else "静态光标"
        self.canvas.itemconfigure(self._hero_meta_id, text=meta)
        self.canvas.itemconfigure(self._hero_file_id, text=f"{filename}   ·   内嵌 {sizes}   ·   主色偏{record.hue_family or '未知'}   ·   {state}")
        self._hero_photos = []
        self._hero_frames = frames
        self._set_hero_image(frames[0])
        if animate and parsed.animated and len(frames) > 1:
            self._advance_animation(max(20, int(round(parsed.frame_delay_ms or 83.0))))

    def _advance_animation(self, delay: int) -> None:
        if not self._alive or len(self._hero_frames) <= 1 or self._role_loaded is None:
            return
        self._anim_index = (self._anim_index + 1) % len(self._hero_frames)
        self._set_hero_image(self._hero_frames[self._anim_index])
        try:
            self._anim_job = self.window.after(delay, lambda: self._advance_animation(delay))
        except tk.TclError:
            self._anim_job = None


def run_gui(initial_scan: str | None = None, theme_name: str = "dark", view_mode: str = "half", initial_action: str = "") -> int:
    from .instance import InstanceServer, acquire_switch_launch_mutex

    mutex = acquire_switch_launch_mutex() if initial_action == "switch-skin" else None
    if initial_action == "switch-skin" and mutex is None:
        return 0
    try:
        for call in (
            lambda: ctypes.windll.shcore.SetProcessDpiAwareness(1),
            lambda: ctypes.windll.user32.SetProcessDPIAware(),
        ):
            try:
                call()
                break
            except Exception:
                continue
        root = tk.Tk()
        app = CursorAtlasApp(root, initial_scan=initial_scan, theme_name=theme_name, view_mode=view_mode, initial_action=initial_action)
        app._instance_server = InstanceServer(app._instance_actions.put)
        root.mainloop()
    finally:
        if mutex is not None:
            mutex.close()
    return 0
