"""The level bars' geometry (shared by the overlay pill and the tray icon's heritage) and the
tray icon built from the app icon."""

import pytest

from voiceto.ui.logo import BAR_WIDTH, GAP, LEVEL_HEIGHT, MAX_HEIGHT, REST, bar_boxes, bars_span


def heights(boxes):
    return [y1 - y0 for _, y0, _, y1 in boxes]


def test_resting_bars_three_with_the_middle_tallest():
    boxes = bar_boxes(50, 50, 100)
    assert len(boxes) == 3
    widths = [x1 - x0 for x0, _, x1, _ in boxes]
    assert widths == pytest.approx([100 * BAR_WIDTH] * 3)
    left, middle, right = heights(boxes)
    assert middle > right > left
    assert [left, middle, right] == pytest.approx([100 * MAX_HEIGHT * r for r in REST])
    assert all(0 <= y0 and y1 <= 100 for _, y0, _, y1 in boxes)
    assert all((y0 + y1) / 2 == pytest.approx(50) for _, y0, _, y1 in boxes)
    assert boxes[0][0] + boxes[2][2] == pytest.approx(100)  # symmetric about cx
    assert boxes[1][0] - boxes[0][2] == pytest.approx(100 * GAP)
    assert boxes[2][0] - boxes[1][2] == pytest.approx(100 * GAP)
    assert bars_span(100) == pytest.approx(3 * 100 * BAR_WIDTH + 2 * 100 * GAP)


def test_level_grows_dots_into_bars_up_to_the_maximum():
    dots = heights(bar_boxes(0, 0, 100, 0.0))
    half = heights(bar_boxes(0, 0, 100, 0.5))
    full = heights(bar_boxes(0, 0, 100, 1.0))
    assert dots == pytest.approx([100 * BAR_WIDTH] * 3)  # nothing heard: each as tall as it is wide
    assert all(d < h < f for d, h, f in zip(dots, half, full, strict=True))
    assert full[1] == pytest.approx(100 * LEVEL_HEIGHT)  # the middle bar reaches the top
    assert full[0] < full[1] and full[2] < full[1]  # the sides never overtake it
    assert heights(bar_boxes(0, 0, 100, 5.0)) == pytest.approx(full)  # clamped
    assert heights(bar_boxes(0, 0, 100, -1.0)) == pytest.approx(dots)
    for box, resting in zip(bar_boxes(50, 50, 100, 1.0), bar_boxes(50, 50, 100), strict=True):
        assert 0 <= box[1] and box[3] <= 100  # inside the disc
        assert (box[1] + box[3]) / 2 == pytest.approx(50)
        assert (box[0], box[2]) == resting[::2]  # only the height follows the level


def test_bars_never_shorter_than_wide():
    for box in bar_boxes(0, 0, 10, 0.0):
        assert box[3] - box[1] >= box[2] - box[0]


def test_tray_icon_is_the_logo_with_a_status_dot():
    from voiceto.ui.tray import STATES, draw_icon

    idle = draw_icon("idle")
    assert idle.size == (64, 64) and idle.mode == "RGBA"
    assert idle.getpixel((0, 0))[3] == 0  # outside the disc
    assert idle.getpixel((32, 4))[3] > 200  # the disc
    recording = draw_icon("recording")
    dot = STATES["recording"][0][:3]
    assert all(abs(recording.getpixel((50, 50))[i] - dot[i]) < 8 for i in range(3))
    assert idle.getpixel((50, 50))[:3] != recording.getpixel((50, 50))[:3]
    amber = STATES["transcribing"][0][:3]
    assert all(abs(draw_icon("transcribing").getpixel((50, 50))[i] - amber[i]) < 8 for i in range(3))
    assert draw_icon("dim").getpixel((32, 4))[3] < idle.getpixel((32, 4))[3] // 2 + 4


def test_tray_dot_leaves_the_caret_visible():
    """At the sizes Windows shows the tray icon the dot covers none of the caret: it keeps nearly
    as many pixels as without the dot (the mark is drawn a little smaller then)."""
    from PIL import Image

    from voiceto.ui.tray import draw_icon

    def caret_pixels(icon, size):  # the off-white caret is the only near-white ink in the icon
        small = icon.convert("RGBa").resize((size, size), Image.LANCZOS).convert("RGBA")
        return sum(1 for p in small.get_flattened_data() if min(p[:3]) > 200 and p[3] > 200)

    idle = draw_icon("idle")
    for state in ("recording", "transcribing"):
        icon = draw_icon(state)
        for size in (16, 20, 24, 32):
            assert caret_pixels(icon, size) >= 0.85 * caret_pixels(idle, size) > 0, (state, size)
