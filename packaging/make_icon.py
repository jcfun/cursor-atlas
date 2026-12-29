from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter


def build_icon(path: Path) -> None:
    size = 1024
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((40, 40, size - 40, size - 40), radius=220, fill=255)
    gradient = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(gradient)
    top, bottom = (104, 183, 255), (37, 99, 235)
    for y in range(size):
        t = y / (size - 1)
        draw.line((0, y, size, y), fill=tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3)) + (255,))
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    image.paste(gradient, (0, 0), mask)
    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).polygon([(286, 185), (845, 510), (600, 565), (770, 835), (630, 910), (470, 640), (300, 805)], fill=(6, 24, 54, 120))
    shadow = shadow.filter(ImageFilter.GaussianBlur(22))
    offset = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    offset.alpha_composite(shadow, (0, 22))
    clipped = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    clipped.paste(offset, (0, 0), mask)
    image = Image.alpha_composite(image, clipped)
    arrow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(arrow).polygon([(280, 170), (835, 500), (590, 555), (760, 825), (620, 900), (460, 630), (290, 795)], fill=(249, 252, 255, 255))
    image = Image.alpha_composite(image, arrow)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="ICO", sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    build_icon(Path(__file__).with_name("cursor_atlas.ico"))

