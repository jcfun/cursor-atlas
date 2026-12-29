"""Palette, silhouette and composition similarity for RGBA cursor art."""

from __future__ import annotations

import colorsys
from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image

from .models import CursorFormatError, VisualComparison


_HUE_NAMES = ("红", "橙", "黄", "黄绿", "绿", "青绿", "青", "蓝", "蓝紫", "紫", "品红", "玫红")


@dataclass
class StyleFeatures:
    hue_hist: np.ndarray
    value_hist: np.ndarray
    alpha_vector: np.ndarray
    layout_vector: np.ndarray
    chromatic_weight: float
    dominant_colors: tuple[str, ...]
    hue_family: str
    mean_rgb: tuple[int, int, int]


def _normalized_hist(values: np.ndarray, bins: int, weights: np.ndarray) -> np.ndarray:
    hist, _ = np.histogram(values, bins=bins, range=(0.0, 1.0), weights=weights)
    total = float(hist.sum())
    return (hist / total).astype(np.float32) if total > 0 else hist.astype(np.float32)


def extract_style_features(image: Any) -> StyleFeatures:
    try:
        rgba = image.convert("RGBA")
    except Exception as exc:
        raise CursorFormatError(f"无法转换 RGBA 预览图：{exc}") from exc
    if rgba.width != 128 or rgba.height != 128:
        rgba = rgba.copy()
        rgba.thumbnail((128, 128), Image.Resampling.LANCZOS)
    arr = np.asarray(rgba, dtype=np.float32) / 255.0
    if arr.ndim != 3 or arr.shape[2] != 4 or arr.size == 0:
        raise CursorFormatError("预览图为空，无法进行视觉比较")
    rgb = arr[..., :3]
    alpha = arr[..., 3]
    visible_weight = float(alpha.sum())
    if visible_weight < 1.0:
        raise CursorFormatError("预览图完全透明，无法进行视觉比较")

    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    value = rgb.max(axis=2)
    minimum = rgb.min(axis=2)
    delta = value - minimum
    saturation = np.zeros_like(value)
    nz = value > 1e-6
    saturation[nz] = delta[nz] / value[nz]
    hue = np.zeros_like(value)
    denom = np.where(delta > 1e-6, delta, 1.0)
    rmask = (value == r) & (delta > 1e-6)
    gmask = (value == g) & (delta > 1e-6) & ~rmask
    bmask = (value == b) & (delta > 1e-6) & ~rmask & ~gmask
    hue[rmask] = ((g - b)[rmask] / denom[rmask]) % 6.0
    hue[gmask] = ((b - r)[gmask] / denom[gmask]) + 2.0
    hue[bmask] = ((r - g)[bmask] / denom[bmask]) + 4.0
    hue = (hue / 6.0) % 1.0

    visible = (alpha >= 0.25) & (value >= 0.10)
    chromatic = visible & (saturation >= 0.18)
    hue_hist = _normalized_hist(hue[chromatic], 12, alpha[chromatic] * saturation[chromatic])
    value_hist = _normalized_hist(value[visible], 8, alpha[visible])
    chromatic_weight = float((alpha[chromatic] * saturation[chromatic]).sum())

    alpha_img = Image.fromarray(np.uint8(np.clip(alpha, 0.0, 1.0) * 255.0), "L")
    binary = alpha_img.point(lambda p: 255 if p >= 20 else 0)
    bbox = binary.getbbox()
    if bbox is None:
        raise CursorFormatError("预览图没有可见轮廓")
    cropped = alpha_img.crop(bbox).resize((32, 32), Image.Resampling.LANCZOS)
    alpha_vector = np.asarray(cropped, dtype=np.float32).ravel() / 255.0
    alpha_vector = alpha_vector / (float(np.linalg.norm(alpha_vector)) + 1e-9)

    premultiplied = np.uint8(np.clip(rgb * alpha[..., None], 0.0, 1.0) * 255.0)
    layout = Image.fromarray(premultiplied, "RGB").resize((4, 4), Image.Resampling.BOX)
    layout_vector = np.asarray(layout, dtype=np.float32).ravel() / 255.0
    layout_vector = layout_vector / (float(np.linalg.norm(layout_vector)) + 1e-9)

    quant = np.uint8(np.clip(rgb, 0.0, 1.0) * 255.0) // 32
    opaque = alpha >= 0.25
    codes = (quant[..., 0].astype(np.int32) << 6) | (quant[..., 1].astype(np.int32) << 3) | quant[..., 2].astype(np.int32)
    counts = np.bincount(codes[opaque].ravel(), weights=alpha[opaque].ravel(), minlength=512)
    top = np.argsort(counts)[::-1]
    swatches: list[str] = []
    for code in top:
        if counts[code] <= 0 or len(swatches) >= 4:
            break
        rr, gg, bb = int(code) >> 6, (int(code) >> 3) & 7, int(code) & 7
        color = "#{:02x}{:02x}{:02x}".format(rr * 32 + 16, gg * 32 + 16, bb * 32 + 16)
        if color not in swatches:
            swatches.append(color)

    if chromatic_weight > 0:
        top_bin = int(np.argmax(hue_hist))
        hue_family = _HUE_NAMES[top_bin]
    else:
        hue_family = "中性色"
    mean = rgb * alpha[..., None]
    mean_rgb = tuple(int(round(float(mean[..., i].sum() / max(visible_weight, 1e-6) * 255.0))) for i in range(3))
    return StyleFeatures(
        hue_hist=hue_hist,
        value_hist=value_hist,
        alpha_vector=alpha_vector,
        layout_vector=layout_vector,
        chromatic_weight=chromatic_weight,
        dominant_colors=tuple(swatches),
        hue_family=hue_family,
        mean_rgb=mean_rgb,
    )


def _bhattacharyya(p: np.ndarray, q: np.ndarray) -> float:
    return float(np.sum(np.sqrt(np.maximum(p, 0.0) * np.maximum(q, 0.0))))


def visual_label(score: float) -> str:
    if score >= 0.85:
        return "视觉高度相近"
    if score >= 0.70:
        return "风格相近"
    if score >= 0.52:
        return "部分配色或轮廓相近"
    return "视觉差异明显"


def compare_style(reference: StyleFeatures, candidate: StyleFeatures) -> VisualComparison:
    hue = _bhattacharyya(reference.hue_hist, candidate.hue_hist)
    value = _bhattacharyya(reference.value_hist, candidate.value_hist)
    if reference.chromatic_weight <= 1e-6 or candidate.chromatic_weight <= 1e-6:
        palette = value
    else:
        palette = 0.70 * hue + 0.30 * value
    silhouette = float(np.dot(reference.alpha_vector, candidate.alpha_vector))
    composition = float(np.dot(reference.layout_vector, candidate.layout_vector))
    palette = float(np.clip(palette, 0.0, 1.0))
    silhouette = float(np.clip(silhouette, 0.0, 1.0))
    composition = float(np.clip(composition, 0.0, 1.0))
    total = float(np.clip(0.40 * palette + 0.35 * silhouette + 0.25 * composition, 0.0, 1.0))
    return VisualComparison(
        total=total,
        palette=palette,
        silhouette=silhouette,
        composition=composition,
        label=visual_label(total),
        dominant_colors=candidate.dominant_colors,
        hue_family=candidate.hue_family,
    )
