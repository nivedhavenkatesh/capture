"""Screenshots: pull extra frames from the video and draw click highlights."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

DOC_WIDTH = 1600          # max width of images placed in the doc
CLICK = (236, 72, 153)     # soft pink click spot


def extract_frames(video: Path, times: list[float], out_dir: Path, prefix: str = "frame") -> dict[float, Path]:
    """Grab one frame at each video timestamp (seconds). Returns {time: png_path}."""
    if not times or not video.exists():
        return {}
    import av

    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[float, Path] = {}
    with av.open(str(video)) as container:
        stream = container.streams.video[0]
        tb = stream.time_base
        for i, t in enumerate(sorted(times)):
            target = max(0.0, t)
            container.seek(int(target / tb), stream=stream, backward=True, any_frame=False)
            chosen = None
            for frame in container.decode(stream):
                chosen = frame
                if frame.time is not None and frame.time >= target:
                    break
            if chosen is None:
                continue
            path = out_dir / f"{prefix}_{i + 1:03d}.png"
            chosen.to_image().save(path)
            results[t] = path
    return results


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("/System/Library/Fonts/SFNS.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_for_doc(src: Path, dest: Path, clicks: list[tuple[float, float, str]] | None = None,
                   crop_top: int = 0, crop_bottom: int = 0) -> Path:
    """Copy a screenshot into the doc folder, resized, with a soft pink spot where you clicked.

    clicks: [(px, py, label)] in the source image's pixel coordinates.
    """
    img = Image.open(src).convert("RGB")
    if 0 < crop_top < img.height // 4:   # drop the macOS menu bar (recording timer, system icons)
        img = img.crop((0, crop_top, img.width, img.height))
        clicks = [(px, py - crop_top, label) for px, py, label in (clicks or []) if py - crop_top > 0]
    if 0 < crop_bottom < img.height // 4:   # older recordings: the recording pill along the bottom edge
        img = img.crop((0, 0, img.width, img.height - crop_bottom))
        clicks = [(px, py, label) for px, py, label in (clicks or []) if py < img.height]
    scale = min(1.0, DOC_WIDTH / img.width)
    if scale < 1.0:
        img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)

    if clicks:
        # A soft pink spot where you clicked: a hint, not an annotation.
        r = max(18, img.width // 70)
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        spot = ImageDraw.Draw(layer)
        for px, py, _ in clicks:
            x, y = px * scale, py * scale
            spot.ellipse([x - r, y - r, x + r, y + r], fill=CLICK + (64,))
            c = r * 0.34
            spot.ellipse([x - c, y - c, x + c, y + c], fill=CLICK + (140,))
        layer = layer.filter(ImageFilter.GaussianBlur(r * 0.22))
        img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
        draw = ImageDraw.Draw(img, "RGBA")
        font = _font(max(16, r))
        for px, py, label in clicks:
            if not label:
                continue
            x, y = px * scale, py * scale
            bx, by = x + r * 0.8, y - r * 1.9
            tw = draw.textlength(label, font=font)
            pad = r * 0.35
            draw.rounded_rectangle([bx, by, bx + tw + pad * 2, by + font.size + pad * 2], radius=pad, fill=CLICK)
            draw.text((bx + pad, by + pad * 0.8), label, font=font, fill="white")

    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, "PNG", optimize=True)
    return dest
