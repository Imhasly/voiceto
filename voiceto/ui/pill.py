"""Pure rendering of the overlay frames with PIL (no Tk): the pill, the VoiceTo mark in its
round cap, the three level bars and the status text.

Shapes are drawn four times larger and downsampled, so every edge is anti-aliased, and the
frame carries real per-pixel alpha: on Windows it is handed to the layered window as is
(fully transparent pixels are click-through), elsewhere it is shown in a plain Tk label.
"""

from __future__ import annotations

import io
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from .logo import bar_boxes, bars_span, paste_fit

SUPER = 4  # supersampling factor for the shapes
PILL_BG = (32, 33, 36, 255)
EDGE = (84, 87, 92, 255)
TEXT_FG = (241, 243, 244, 255)
SHADOW = (0, 0, 0, 110)
COLOURS = {
    "listening": (255, 92, 31, 255),  # orange-red, as the tray's recording dot
    "transcribing": (255, 179, 0, 255),  # amber, as the tray's transcribing dot
    "message": (138, 180, 248, 255),
}
FONT_FILES = ("segoeui.ttf", "DejaVuSans.ttf")
_mark_cache: dict[tuple[int, int], Any] = {}  # the mark scaled to each size it was drawn at


@dataclass(frozen=True)
class Metrics:
    """Pixel sizes of the overlay at a DPI scale (1.0 = 96 dpi)."""

    scale: float
    width: int  # the window; everything outside the pill is transparent
    height: int
    badge: int  # diameter of the resting badge
    pill: int  # height of the expanded pill
    pad: int  # space after the text
    gap: int  # between the cap, the bars and the text
    font_px: int
    bottom_gap: int  # from the window's bottom edge to the screen's bottom edge

    @classmethod
    def at(cls, scale: float = 1.0) -> Metrics:
        def px(value: float) -> int:
            return max(1, round(value * scale))

        return cls(
            scale=scale,
            width=px(320),
            height=px(44),
            badge=px(18),
            pill=px(26),
            pad=px(10),
            gap=px(6),
            font_px=px(13),
            bottom_gap=px(56),
        )

    @property
    def bars_diameter(self) -> float:
        return self.pill * 0.78

    @property
    def bars_width(self) -> float:
        return bars_span(self.bars_diameter)

    def expanded_width(self, font: Any, text: str) -> int:
        """Pill width that fits the cap, the bars and `text`."""
        return round(self.pill + self.gap + self.bars_width + self.gap + font.getlength(text) + self.pad)

    def fit_text(self, font: Any, text: str) -> str:
        """Shorten a long message with an ellipsis so the pill fits the window."""
        available = self.width - 4 - (self.pill + self.gap + self.bars_width + self.gap + self.pad)
        if font.getlength(text) <= available:
            return text
        while len(text) > 1 and font.getlength(text + "…") > available:
            text = text[:-1].rstrip()
        return text + "…"


@dataclass(frozen=True)
class Frame:
    width: float  # current pill width in px (the badge diameter at rest)
    height: float  # current pill height in px
    kind: str  # idle | listening | transcribing | message
    text: str
    show_text: bool
    level: float  # 0..1, only drawn while listening
    alpha: float  # whole-frame opacity


def load_font(px: int) -> Any:
    from PIL import ImageFont

    for name in FONT_FILES:
        try:
            return ImageFont.truetype(name, px)
        except OSError:
            continue
    return ImageFont.load_default(size=px)


def render(frame: Frame, m: Metrics, mark: Any | None, font: Any) -> Any:
    """One RGBA frame of `m.width` x `m.height` pixels."""
    from PIL import Image, ImageDraw, ImageFilter

    s = SUPER
    big_w, big_h = m.width * s, m.height * s
    h = frame.height * s
    w = max(frame.width, frame.height) * s
    cx, cy = big_w / 2, big_h / 2
    x0, y0, x1, y1 = cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2

    big = Image.new("RGBA", (big_w, big_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(big, "RGBA")
    draw.rounded_rectangle((x0, y0, x1, y1), radius=h / 2, fill=PILL_BG, outline=EDGE, width=s)
    if mark is not None:
        inset = h * 0.17
        paste_fit(big, mark, (x0 + inset, y0 + inset, x0 + h - inset, y1 - inset), cache=_mark_cache)
    bars_left = x0 + h + m.gap * s
    bars_w = m.bars_width * s
    if frame.kind != "idle" and w >= h + m.gap * s + bars_w + m.gap * s:
        level = frame.level if frame.kind == "listening" else None
        colour = COLOURS[frame.kind]
        for bx0, by0, bx1, by1 in bar_boxes(bars_left + bars_w / 2, cy, m.bars_diameter * s, level):
            draw.rounded_rectangle((bx0, by0, bx1, by1), radius=(bx1 - bx0) / 2, fill=colour)

    # A soft drop shadow, drawn at the final size (it is blurred anyway) under the pill.
    image = Image.new("RGBA", (m.width, m.height), (0, 0, 0, 0))
    ImageDraw.Draw(image).rounded_rectangle(
        (x0 / s, y0 / s + 1.5, x1 / s, y1 / s + 1.5), radius=h / s / 2, fill=SHADOW
    )
    image = image.filter(ImageFilter.BoxBlur(1.5))
    image.alpha_composite(big.reduce(s))  # box-filter downsample: the 4x4 average per pixel
    if frame.show_text and frame.kind != "idle":
        text_x = (bars_left + bars_w + m.gap * s) / s
        ImageDraw.Draw(image, "RGBA").text((text_x, m.height / 2), frame.text, font=font, fill=TEXT_FG, anchor="lm")
    if frame.alpha < 1.0:
        alpha = frame.alpha
        image.putalpha(image.getchannel("A").point(lambda v: round(v * alpha)))
    return image


def to_bgra_premultiplied(image: Any) -> bytes:
    """The frame as the 32-bit premultiplied BGRA bitmap UpdateLayeredWindow expects."""
    rgba = np.asarray(image.convert("RGBA"), dtype=np.float32)
    alpha = rgba[..., 3:4] / 255.0
    out = np.empty(rgba.shape, dtype=np.uint8)
    out[..., 0] = np.rint(rgba[..., 2] * alpha[..., 0])
    out[..., 1] = np.rint(rgba[..., 1] * alpha[..., 0])
    out[..., 2] = np.rint(rgba[..., 0] * alpha[..., 0])
    out[..., 3] = rgba[..., 3]
    return out.tobytes()


def png_bytes(image: Any) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


Renderer = Callable[[Frame], Any]
