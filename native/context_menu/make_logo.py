"""Create the package logo from Cursor Atlas' own generated application icon."""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image


def main() -> int:
    target = Path(sys.argv[1])
    repo = Path(__file__).resolve().parents[2]
    icon = repo / "packaging" / "cursor_atlas.ico"
    if not icon.is_file():
        raise SystemExit(f"missing application icon: {icon}")
    target.parent.mkdir(parents=True, exist_ok=True)
    image = Image.open(icon).convert("RGBA")
    image.thumbnail((150, 150), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (150, 150), (16, 20, 28, 255))
    canvas.alpha_composite(image, ((150 - image.width) // 2, (150 - image.height) // 2))
    canvas.save(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
