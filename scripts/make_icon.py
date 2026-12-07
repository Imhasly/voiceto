"""Draw the VoiceTo logo and write the icon assets.

The logo is "sound into the caret", read as ')) |': two equal blue arcs, one behind the other
like a typed "))", travelling right into an off-white text caret, on a near-black disc.  It is
drawn here with Pillow primitives (geometry in units of the icon's width) at WORK px and
reduced, so the assets are original to this project and the same on every run:

    assets/voiceto.ico       16-256 px, each frame reduced from the drawing to its own size
                             (Settings title bar, desktop shortcut)
    assets/voiceto.png       the same at 256 px (the tray icon is built from it at run time)
    assets/voiceto_mark.png  the arcs and the caret alone on transparency (the overlay badge)

Run with the project venv:  .venv\\Scripts\\python.exe scripts\\make_icon.py
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "assets"
WORK = 4096  # drawing size; every output is reduced from it
SIZES = [16, 24, 32, 48, 64, 128, 256]
MARK_SIZE = 256
MARK_MARGIN = 0.06  # clear space around the mark, as a fraction of its larger side

DISC = (0x10, 0x12, 0x16, 255)
BLUE = (0x7C, 0xC4, 0xFF, 255)
WHITE = (0xEC, 0xE8, 0xE1, 255)

STROKE = 0.09  # stroke width, about 1/11 of the icon (heavier strokes close the gap between the arcs at 16 px)
NUDGE = {24: 0.39}  # frame size -> px the mark moves right in that frame: puts the 24 px caret on whole pixels

Point = tuple[float, float]


def dot(draw: ImageDraw.ImageDraw, c: Point, r: float, colour: tuple[int, ...]) -> None:
    x, y, rr = c[0] * WORK, c[1] * WORK, r * WORK
    draw.ellipse((x - rr, y - rr, x + rr, y + rr), fill=colour)


def line(draw: ImageDraw.ImageDraw, p0: Point, p1: Point, w: float, colour: tuple[int, ...]) -> None:
    """A straight stroke with round ends."""
    x0, y0, x1, y1 = p0[0] * WORK, p0[1] * WORK, p1[0] * WORK, p1[1] * WORK
    h = w * WORK / 2
    a = math.atan2(y1 - y0, x1 - x0)
    nx, ny = -math.sin(a) * h, math.cos(a) * h
    draw.polygon([(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)], fill=colour)
    dot(draw, p0, w / 2, colour)
    dot(draw, p1, w / 2, colour)


def arc(
    draw: ImageDraw.ImageDraw, c: Point, r: float, a0: float, a1: float, w: float, colour: tuple[int, ...]
) -> None:
    """An arc stroke with round ends; degrees, 0 = right, clockwise (y down)."""
    cx, cy = c[0] * WORK, c[1] * WORK
    ro, ri = (r + w / 2) * WORK, (r - w / 2) * WORK
    steps = 400
    outer, inner = [], []
    for i in range(steps + 1):
        t = math.radians(a0 + (a1 - a0) * i / steps)
        outer.append((cx + ro * math.cos(t), cy + ro * math.sin(t)))
        inner.append((cx + ri * math.cos(t), cy + ri * math.sin(t)))
    draw.polygon(outer + inner[::-1], fill=colour)
    for a in (a0, a1):
        t = math.radians(a)
        dot(draw, (c[0] + r * math.cos(t), c[1] + r * math.sin(t)), w / 2, colour)


def layer(dx: float = 0.0) -> Image.Image:
    """The mark on transparency at WORK px, centred by its ink box and moved right by dx (in
    units of the icon's width): two equal arcs, one behind the other, travelling right into a caret."""
    image = Image.new("RGBA", (WORK, WORK), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    r, sweep, step = 0.20, 44, 0.20
    arc(draw, (0.10, 0.50), r, -sweep, sweep, STROKE, BLUE)
    arc(draw, (0.10 + step, 0.50), r, -sweep, sweep, STROKE, BLUE)
    line(draw, (0.71, 0.335), (0.71, 0.665), STROKE, WHITE)
    x0, y0, x1, y1 = image.getbbox()
    centred = Image.new("RGBA", (WORK, WORK), (0, 0, 0, 0))
    centred.paste(image, (WORK // 2 - (x0 + x1) // 2 + round(dx * WORK), WORK // 2 - (y0 + y1) // 2))
    return centred


def icon(lay: Image.Image) -> Image.Image:
    """The mark on the disc at WORK px."""
    image = Image.new("RGBA", (WORK, WORK), (0, 0, 0, 0))
    ImageDraw.Draw(image).ellipse((0, 0, WORK - 1, WORK - 1), fill=DISC)
    return Image.alpha_composite(image, lay)


def mark(lay: Image.Image) -> Image.Image:
    """The mark alone, cropped to a square around its ink with MARK_MARGIN of clear space."""
    x0, y0, x1, y1 = lay.getbbox()
    side = int(max(x1 - x0, y1 - y0) * (1 + 2 * MARK_MARGIN))
    left, top = (x0 + x1) // 2 - side // 2, (y0 + y1) // 2 - side // 2
    return lay.crop((left, top, left + side, top + side))


def scaled(image: Image.Image, n: int) -> Image.Image:
    """Reduce with premultiplied alpha so transparent pixels do not bleed into the edges."""
    return image.convert("RGBa").resize((n, n), Image.LANCZOS).convert("RGBA")


def main() -> None:
    lay = layer()
    drawn = icon(lay)
    frames = {  # each frame reduced from the large drawing to its own size
        n: scaled(icon(layer(NUDGE[n] / n)) if n in NUDGE else drawn, n) for n in SIZES
    }
    frames[256].save(
        OUT / "voiceto.ico",
        format="ICO",
        sizes=[(n, n) for n in SIZES],
        append_images=[frames[n] for n in SIZES if n != 256],
    )
    frames[256].save(OUT / "voiceto.png")
    scaled(mark(lay), MARK_SIZE).save(OUT / "voiceto_mark.png")
    print(OUT / "voiceto.ico", OUT / "voiceto.png", OUT / "voiceto_mark.png")


if __name__ == "__main__":
    main()
