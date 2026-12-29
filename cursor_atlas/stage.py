"""In-memory scene previews for the detail drawer."""

from __future__ import annotations

from PIL import Image, ImageDraw


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(int(round(a[i] * (1 - t) + b[i] * t)) for i in range(3))


def _gradient(size: tuple[int, int], top: tuple[int, int, int], bottom: tuple[int, int, int], horizontal: bool = False) -> Image.Image:
    w, h = size
    image = Image.new("RGBA", size)
    draw = ImageDraw.Draw(image)
    span = w if horizontal else h
    for i in range(span):
        color = _mix(top, bottom, i / max(span - 1, 1)) + (255,)
        if horizontal:
            draw.line((i, 0, i, h), fill=color)
        else:
            draw.line((0, i, w, i), fill=color)
    return image


def _desktop(w: int, h: int, dark: bool) -> Image.Image:
    if dark:
        image = _gradient((w, h), (22, 34, 64), (62, 42, 102))
        glow1, glow2, hill1, hill2 = (90, 140, 255, 70), (170, 110, 255, 55), (24, 35, 70), (17, 26, 52)
        star = (220, 230, 255)
        task = (12, 19, 34)
    else:
        image = _gradient((w, h), (184, 218, 255), (238, 222, 255))
        glow1, glow2, hill1, hill2 = (255, 255, 255, 125), (255, 230, 245, 115), (121, 164, 224), (91, 130, 198)
        star = (255, 255, 255)
        task = (246, 249, 255)
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.ellipse((int(w * 0.58), int(h * 0.10), int(w * 0.58) + 96, int(h * 0.10) + 96), fill=glow1)
    od.ellipse((int(w * 0.05), int(h * 0.30), int(w * 0.05) + 84, int(h * 0.30) + 84), fill=glow2)
    image = Image.alpha_composite(image, overlay)
    draw = ImageDraw.Draw(image)
    for i in range(11):
        x = int((i * 83 + 31) % max(w - 8, 1)) + 4
        y = int((i * 37 + 17) % max(int(h * 0.42), 1)) + 6
        r = 1 if i % 3 else 2
        draw.ellipse((x - r, y - r, x + r, y + r), fill=star + (190,))
    draw.ellipse((-int(w * 0.22), int(h * 0.56), int(w * 0.52), int(h * 1.26)), fill=hill1 + (230,))
    draw.ellipse((int(w * 0.38), int(h * 0.63), int(w * 1.18), int(h * 1.38)), fill=hill2 + (240,))
    draw.rounded_rectangle((int(w * 0.06), int(h * 0.11), int(w * 0.54), int(h * 0.57)), radius=12, fill=(255, 255, 255, 34), outline=(255, 255, 255, 45), width=1)
    draw.rounded_rectangle((int(w * 0.47), int(h * 0.29), int(w * 0.93), int(h * 0.69)), radius=12, fill=(255, 255, 255, 25), outline=(255, 255, 255, 40), width=1)
    bar_h = max(24, int(h * 0.14))
    draw.rectangle((0, h - bar_h, w, h), fill=task + (235,))
    bx = int(w * 0.39)
    for i in range(5):
        c = (112, 183, 255) if i == 0 else ((140, 160, 190) if dark else (130, 150, 180))
        draw.rounded_rectangle((bx + i * 30, h - bar_h + 7, bx + i * 30 + 15, h - bar_h + 17), radius=3, fill=c + (230,))
    return image


def _document(w: int, h: int, dark: bool) -> Image.Image:
    desk = (23, 31, 46) if dark else (220, 227, 237)
    page = (249, 250, 252) if dark else (255, 255, 255)
    shadow = (8, 12, 20) if dark else (145, 158, 180)
    image = Image.new("RGBA", (w, h), desk + (255,))
    draw = ImageDraw.Draw(image)
    px, py, pw, ph = 28, 15, w - 56, h - 30
    draw.rounded_rectangle((px + 4, py + 5, px + pw + 4, py + ph + 5), radius=12, fill=shadow + (110 if dark else 90,))
    draw.rounded_rectangle((px, py, px + pw, py + ph), radius=12, fill=page + (255,))
    accent = (66, 126, 245) if dark else (46, 104, 224)
    heading = (31, 42, 61) if dark else (28, 42, 66)
    text = (92, 105, 126) if dark else (113, 126, 148)
    soft = (230, 236, 246) if dark else (232, 238, 247)
    draw.rounded_rectangle((px + 17, py + 15, px + 58, py + 21), radius=3, fill=accent + (255,))
    draw.rounded_rectangle((px + 17, py + 32, px + int(pw * 0.58), py + 45), radius=4, fill=heading + (255,))
    draw.rounded_rectangle((px + 17, py + 56, px + int(pw * 0.40), py + 65), radius=4, fill=text + (190,))
    y = py + 80
    for i, frac in enumerate((0.86, 0.94, 0.73, 0.90, 0.60)):
        if y + 8 > py + ph - 18:
            break
        if i == 2:
            draw.rounded_rectangle((px + 17, y - 4, px + int(pw * 0.35), y + 13), radius=4, fill=soft + (255,))
            y += 20
        draw.rounded_rectangle((px + 17, y, px + int(pw * frac), y + 5), radius=2.5, fill=text + (150,))
        y += 15
    draw.rounded_rectangle((px + pw - 98, py + ph - 25, px + pw - 15, py + ph - 11), radius=7, fill=accent + (230,))
    draw.rounded_rectangle((px + pw - 82, py + ph - 20, px + pw - 31, py + ph - 16), radius=2, fill=(255, 255, 255, 220))
    return image


def _game(w: int, h: int, dark: bool) -> Image.Image:
    image = _gradient((w, h), (24, 18, 62), (10, 43, 69))
    draw = ImageDraw.Draw(image)
    for x in range(0, w, 32):
        draw.line((x, 0, x, h), fill=(120, 170, 255, 24), width=1)
    for y in range(0, h, 32):
        draw.line((0, y, w, y), fill=(120, 170, 255, 24), width=1)
    draw.ellipse((int(w * 0.10), int(h * 0.16), int(w * 0.52), int(h * 0.70)), fill=(40, 61, 112, 190), outline=(103, 221, 255, 190), width=2)
    draw.ellipse((int(w * 0.21), int(h * 0.29), int(w * 0.41), int(h * 0.55)), fill=(50, 46, 112, 190), outline=(196, 161, 255, 180), width=2)
    draw.polygon([(int(w * 0.10), int(h * 0.16)), (int(w * 0.30), int(h * 0.07)), (int(w * 0.53), int(h * 0.28)), (int(w * 0.33), int(h * 0.37))], fill=(64, 74, 146, 200))
    draw.rounded_rectangle((int(w * 0.61), int(h * 0.12), int(w * 0.93), int(h * 0.38)), radius=9, fill=(18, 24, 52, 220), outline=(196, 161, 255, 190), width=2)
    for i in range(4):
        draw.rounded_rectangle((int(w * 0.61) + 12, int(h * 0.12) + 10 + i * 11, int(w * 0.61) + 67, int(h * 0.12) + 16 + i * 11), radius=3, fill=(126, 215, 255, 170))
    draw.rounded_rectangle((int(w * 0.61), int(h * 0.47), int(w * 0.93), int(h * 0.59)), radius=8, fill=(18, 24, 52, 220), outline=(103, 221, 255, 170), width=2)
    draw.rounded_rectangle((int(w * 0.61) + 9, int(h * 0.47) + 9, int(w * 0.61) + 108, int(h * 0.47) + 19), radius=5, fill=(24, 42, 68, 255))
    draw.rounded_rectangle((int(w * 0.61) + 9, int(h * 0.47) + 9, int(w * 0.61) + 76, int(h * 0.47) + 19), radius=5, fill=(255, 93, 143, 235))
    for i, color in enumerate(((103, 221, 255), (196, 161, 255), (255, 120, 166), (255, 208, 128))):
        cx = int(w * 0.66) + i * 27
        cy = int(h * 0.77)
        draw.rounded_rectangle((cx, cy, cx + 19, cy + 19), radius=5, fill=(18, 24, 52, 230), outline=color + (210,), width=2)
    draw.line((0, h - 26, w, h - 26), fill=(103, 221, 255, 70), width=1)
    return image


def render_scene(theme_name: str, scene: str, width: int, height: int, radius: int = 20) -> Image.Image:
    dark = theme_name == "dark"
    if scene == "document":
        image = _document(width, height, dark)
    elif scene == "game":
        image = _game(width, height, dark)
    else:
        image = _desktop(width, height, dark)
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
    out = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    out.paste(image, (0, 0), mask)
    return out

