"""Draw the app icon (pink speech bubble with a record dot) and the browser-tab icon.

Writes <out_dir>/AppIcon-1024.png, <out_dir>/AppIcon.icns (via iconutil) and
<out_dir>/favicon.png (tighter crop, readable at 16-32 px in a browser tab).
Usage: uv run --project generator python scripts/make_icon.py <out_dir>
"""

import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

S = 1024
PINK_TOP, PINK_BOTTOM = (247, 120, 186), (214, 51, 132)
INK = (214, 51, 132)          # bubble text line
INK_SOFT = (248, 196, 222)    # lighter text lines
DOT = (255, 69, 58)           # record dot


def _tile(margin: int, radius: int, shadow: bool) -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    if shadow:
        sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle([margin, margin + 14, S - margin, S - margin + 14], radius=radius, fill=(70, 10, 40, 80))
        img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(16)))
    body = Image.new("RGBA", (S, S))
    d = ImageDraw.Draw(body)
    for y in range(S):
        t = y / S
        d.line([(0, y), (S, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(PINK_TOP, PINK_BOTTOM)) + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([margin, margin, S - margin, S - margin], radius=radius, fill=255)
    img.paste(body, (0, 0), mask)
    return img


def _artwork(img: Image.Image, k: float = 1.0) -> Image.Image:
    """Bubble + text lines + record dot; k scales the artwork around the centre."""
    def P(x, y):
        return (S / 2 + (x - S / 2) * k, S / 2 + (y - S / 2) * k)

    d = ImageDraw.Draw(img)
    x0, y0 = P(200, 250); x1, y1 = P(824, 720)
    d.rounded_rectangle([x0, y0, x1, y1], radius=110 * k, fill=(255, 255, 255))
    d.polygon([P(280, 690), P(390, 690), P(280, 830)], fill=(255, 255, 255))
    for i, w in enumerate([420, 340, 260]):
        y = 375 + i * 95
        a, b = P(290, y), P(290 + w, y + 44)
        d.rounded_rectangle([a[0], a[1], b[0], b[1]], radius=22 * k, fill=INK if i == 0 else INK_SOFT)
    cx, cy = P(760, 270); r = 105 * k
    d.ellipse([cx - r - 18 * k, cy - r - 18 * k, cx + r + 18 * k, cy + r + 18 * k], fill=(255, 255, 255))
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=DOT)
    return img


def master() -> Image.Image:
    return _artwork(_tile(100, 185, shadow=True))


def favicon() -> Image.Image:
    # Fill the whole square (no macOS margin) and enlarge the artwork so it reads in a tab.
    return _artwork(_tile(0, 210, shadow=False), k=1.18)


def main() -> None:
    out = Path(sys.argv[1])
    iconset = out / "AppIcon.iconset"
    iconset.mkdir(parents=True, exist_ok=True)
    big = master()
    big.save(out / "AppIcon-1024.png")
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            px = size * scale
            name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
            big.resize((px, px), Image.LANCZOS).save(iconset / name)
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out / "AppIcon.icns")], check=True)
    favicon().resize((96, 96), Image.LANCZOS).save(out / "favicon.png", optimize=True)
    print(out / "AppIcon.icns")


if __name__ == "__main__":
    main()
