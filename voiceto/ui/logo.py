"""The VoiceTo artwork and the level bars shared by the overlay and the tray icon.

`load_mark()` is the logo's mark, two blue arcs travelling into a text caret
(assets/voiceto_mark.png, on transparency), shown on the overlay badge; `load_icon()` is the
app icon the tray icon is built from, the mark on its near-black disc (assets/voiceto.png).
`bar_boxes()` is the geometry of the three rounded bars inside the expanded pill: while
listening each is a dot that grows into a line with the microphone level, otherwise they are a
small fixed voice glyph.  Everything is relative to a diameter so it reads from a few pixels
up.
"""

from __future__ import annotations

import logging
from typing import Any

from .. import paths

log = logging.getLogger(__name__)

REST = (0.42, 0.74, 0.56)  # the glyph's bar heights (left, middle, right) as a fraction of the maximum
GAIN = (0.85, 1.0, 0.7)  # how far each bar grows from a dot towards LEVEL_HEIGHT at full level
BAR_WIDTH = 0.16  # bar width as a fraction of the diameter
GAP = 0.10  # gap between bars
MAX_HEIGHT = 0.62  # the glyph's tallest bar as a fraction of the diameter
LEVEL_HEIGHT = 0.9  # the tallest bar at full level as a fraction of the diameter

Box = tuple[float, float, float, float]

_cache: dict[str, Any] = {}


def bar_boxes(cx: float, cy: float, diameter: float, level: float | None = None) -> list[Box]:
    """Bounding boxes (x0, y0, x1, y1) of the three bars for a disc of `diameter` centred at
    (cx, cy).  `level` in 0..1 grows each bar from a dot (as tall as it is wide: nothing
    heard) into a line, the middle one up to LEVEL_HEIGHT; None is the fixed glyph.  A bar is
    never shorter than it is wide (it degrades to a dot, not a sliver)."""
    width = diameter * BAR_WIDTH
    gap = diameter * GAP
    x0 = cx - (3 * width + 2 * gap) / 2
    if level is not None:
        level = min(1.0, max(0.0, level))
    boxes = []
    for i, rest in enumerate(REST):
        if level is None:
            height = max(width, diameter * MAX_HEIGHT * rest)
        else:
            height = width + (diameter * LEVEL_HEIGHT - width) * level * GAIN[i]
        bx = x0 + i * (width + gap)
        boxes.append((bx, cy - height / 2, bx + width, cy + height / 2))
    return boxes


def bars_span(diameter: float) -> float:
    """Overall width of the three bars for a given diameter."""
    boxes = bar_boxes(0, 0, diameter)
    return boxes[-1][2] - boxes[0][0]


def _load(name: str) -> Any | None:
    if name not in _cache:
        path = paths.asset(name)
        try:
            from PIL import Image

            image = Image.open(path).convert("RGBA")
            image.load()
            _cache[name] = image
        except Exception:  # noqa: BLE001 - a missing asset degrades the look, never the app
            log.warning("could not load %s", path, exc_info=True)
            _cache[name] = None
    return _cache[name]


def load_mark() -> Any | None:
    """The mark as an RGBA PIL image (None when the asset is missing)."""
    return _load("voiceto_mark.png")


def load_icon(size: int = 256) -> Any | None:
    """A copy of the app icon at `size` px (None when the asset is missing)."""
    icon = _load("voiceto.png")
    if icon is None:
        return None
    from PIL import Image

    return icon.resize((size, size), Image.LANCZOS) if icon.size != (size, size) else icon.copy()


def paste_fit(target: Any, source: Any, box: Box, cache: dict[tuple[int, int], Any] | None = None) -> None:
    """Alpha-composite `source` into `target`, scaled to fit `box` (aspect kept, centred).
    `cache` keeps the scaled copies by size, for animations that redraw the same sizes."""
    from PIL import Image

    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    scale = min(bw / source.width, bh / source.height)
    size = (max(1, round(source.width * scale)), max(1, round(source.height * scale)))
    scaled = cache.get(size) if cache is not None else None
    if scaled is None:
        scaled = source.convert("RGBa").resize(size, Image.LANCZOS).convert("RGBA")
        if cache is not None:
            cache[size] = scaled
    target.alpha_composite(scaled, (round(x0 + (bw - size[0]) / 2), round(y0 + (bh - size[1]) / 2)))
