"""The overlay's frame renderer (pure PIL) and its sizes."""

import pytest

from voiceto.ui import pill
from voiceto.ui.logo import BAR_WIDTH, bar_boxes, load_icon, load_mark
from voiceto.ui.overlay import FULL_RMS, bar_level, expansion
from voiceto.ui.pill import COLOURS, PILL_BG, TEXT_FG, Frame, Metrics


@pytest.fixture(scope="module")
def metrics():
    return Metrics.at(1.0)


@pytest.fixture(scope="module")
def font(metrics):
    return pill.load_font(metrics.font_px)


@pytest.fixture(scope="module")
def mark():
    return load_mark()


def opaque_bbox(image, threshold=8):
    alpha = image.getchannel("A").point(lambda v: 255 if v > threshold else 0)
    return alpha.getbbox()


def test_metrics_scale_with_dpi():
    one, two = Metrics.at(1.0), Metrics.at(2.0)
    assert (one.width, one.height, one.badge, one.pill) == (320, 44, 18, 26)
    assert (two.width, two.height, two.badge, two.pill) == (640, 88, 36, 52)
    assert two.bottom_gap == 2 * one.bottom_gap and two.font_px == 2 * one.font_px


def test_assets_load():
    assert load_mark() is not None and load_mark().mode == "RGBA"
    icon = load_icon(64)
    assert icon.size == (64, 64) and icon.getpixel((0, 0))[3] == 0  # transparent outside the disc
    assert icon.getpixel((32, 4))[3] > 200  # the disc itself is opaque


def test_idle_frame_is_a_small_centred_badge(metrics, mark, font):
    frame = Frame(width=metrics.badge, height=metrics.badge, kind="idle", text="", show_text=False, level=0, alpha=1)
    image = pill.render(frame, metrics, mark, font)
    assert image.size == (metrics.width, metrics.height) and image.mode == "RGBA"
    x0, y0, x1, y1 = opaque_bbox(image, threshold=120)
    assert x1 - x0 <= metrics.badge + 2 and y1 - y0 <= metrics.badge + 4  # the shadow adds a little
    assert abs((x0 + x1) / 2 - metrics.width / 2) <= 1.5
    assert image.getpixel((0, 0))[3] == 0 and image.getpixel((metrics.width - 1, metrics.height - 1))[3] == 0
    # the mark is on the badge: blue arcs and an off-white caret
    centre = list(image.crop((x0, y0, x1, y1)).get_flattened_data())
    assert any(p[2] > 200 and p[0] < 160 and p[3] > 150 for p in centre)
    assert any(min(p[:3]) > 200 and p[3] > 150 for p in centre)


def test_edges_are_anti_aliased(metrics, mark, font):
    frame = Frame(width=metrics.badge, height=metrics.badge, kind="idle", text="", show_text=False, level=0, alpha=1)
    image = pill.render(frame, metrics, mark, font)
    alphas = {image.getpixel((x, y))[3] for x in range(image.width) for y in range(image.height)}
    assert len([a for a in alphas if 20 < a < 235]) >= 10  # many partial-coverage pixels along the rim


def test_listening_frame_has_bars_and_text(metrics, mark, font):
    text = "Listening…"
    width = metrics.expanded_width(font, text)
    assert width > metrics.pill + metrics.bars_width + 40
    frame = Frame(width=width, height=metrics.pill, kind="listening", text=text, show_text=True, level=1.0, alpha=1)
    image = pill.render(frame, metrics, mark, font)
    x0, y0, x1, y1 = opaque_bbox(image, threshold=120)
    assert abs((x1 - x0) - width) <= 2 and abs((y1 - y0) - metrics.pill) <= 3
    pixels = list(image.get_flattened_data())
    listening = COLOURS["listening"][:3]
    assert any(all(abs(p[i] - listening[i]) < 12 for i in range(3)) for p in pixels)
    assert any(p[:3] == TEXT_FG[:3] for p in pixels)  # text glyph cores
    # a quiet frame has shorter bars: fewer orange pixels
    quiet = pill.render(Frame(width, metrics.pill, "listening", text, True, 0.0, 1), metrics, mark, font)

    def orange(img):
        return sum(1 for p in img.get_flattened_data() if abs(p[0] - 255) < 12 and abs(p[1] - 92) < 14 and p[2] < 60)

    assert orange(quiet) < orange(image)


def test_listening_bars_are_dots_until_the_microphone_hears(metrics, mark, font):
    width = metrics.expanded_width(font, "Listening…")
    left = round((metrics.width - width) / 2 + metrics.pill + metrics.gap)

    def bars(level):  # where the bars are drawn (x0, y0, x1, y1), within their strip of the pill
        frame = Frame(width, metrics.pill, "listening", "Listening…", True, level, 1)
        image = pill.render(frame, metrics, mark, font)
        strip = image.crop((left, 0, left + round(metrics.bars_width), metrics.height))
        return strip.getchannel("R").point(lambda v: 255 if v > 100 else 0).getbbox()

    dot = metrics.bars_diameter * BAR_WIDTH
    _, top, _, bottom = bars(0.0)
    assert abs((bottom - top) - dot) <= 1  # a row of dots: as tall as a bar is wide
    assert abs((top + bottom) / 2 - metrics.height / 2) <= 1
    _, top, _, bottom = bars(1.0)
    assert 0.6 * metrics.pill < bottom - top <= metrics.pill - 4  # most of the pill's height, never its edge
    assert abs((top + bottom) / 2 - metrics.height / 2) <= 1


def test_microphone_level_to_bar_height(metrics):
    def middle(rms):
        _, y0, _, y1 = bar_boxes(0, 0, metrics.bars_diameter, bar_level(rms))[1]
        return y1 - y0

    dot, full = middle(0.0), middle(1.0)
    assert bar_level(0.0) == 0.0 and bar_level(FULL_RMS) == 1.0 and bar_level(1.0) == 1.0
    assert dot == pytest.approx(metrics.bars_diameter * BAR_WIDTH)  # a dead microphone: dots
    assert 0.6 * metrics.pill < full <= metrics.bars_diameter < metrics.pill  # never taller than the pill allows
    assert middle(0.001) < 1.2 * dot  # a live headset with nobody speaking: still about a dot
    assert 1.3 * dot < middle(0.004) < 0.3 * full  # room noise: small, but more than a dot
    assert middle(0.008) == pytest.approx(full / 3, rel=0.15)  # quiet speech: about a third
    assert middle(0.03) > 0.75 * full  # ordinary speech: most of it
    heights = [middle(rms) for rms in (0, 0.001, 0.004, 0.008, 0.015, 0.03, 0.08)]
    assert all(a < b for a, b in zip(heights, heights[1:], strict=False))


def test_other_states_use_their_colours_and_no_text_when_hidden(metrics, mark, font):
    for kind in ("transcribing", "message"):
        frame = Frame(width=200, height=metrics.pill, kind=kind, text="Hello", show_text=False, level=0, alpha=1)
        image = pill.render(frame, metrics, mark, font)
        colour = COLOURS[kind][:3]
        pixels = list(image.get_flattened_data())
        assert any(all(abs(p[i] - colour[i]) < 12 for i in range(3)) for p in pixels)
        assert not any(p[:3] == TEXT_FG[:3] for p in pixels)


def test_alpha_scales_the_whole_frame(metrics, mark, font):
    frame = Frame(width=metrics.badge, height=metrics.badge, kind="idle", text="", show_text=False, level=0, alpha=0.5)
    image = pill.render(frame, metrics, mark, font)
    assert max(image.getchannel("A").get_flattened_data()) <= 128
    centre = image.getpixel((metrics.width // 2, metrics.height // 2))
    assert 110 <= centre[3] <= 128


def test_fit_text_adds_an_ellipsis_only_when_needed(metrics, font):
    assert metrics.fit_text(font, "Nothing heard") == "Nothing heard"
    long = "Error: config: unknown key 'prerol_ms' in [audio] and then some more words"
    fitted = metrics.fit_text(font, long)
    assert fitted.endswith("…") and len(fitted) < len(long)
    assert metrics.expanded_width(font, fitted) <= metrics.width - 4


def test_bgra_premultiplied_byte_order():
    from PIL import Image

    image = Image.new("RGBA", (2, 1))
    image.putpixel((0, 0), (255, 128, 0, 255))
    image.putpixel((1, 0), (255, 128, 0, 128))
    data = pill.to_bgra_premultiplied(image)
    assert data[:4] == bytes([0, 128, 255, 255])
    assert data[4:8] == bytes([0, 64, 128, 128])


def test_png_bytes_round_trip(metrics, mark, font):
    import io

    from PIL import Image

    frame = Frame(width=120, height=metrics.pill, kind="message", text="Hi", show_text=True, level=0, alpha=0.9)
    data = pill.png_bytes(pill.render(frame, metrics, mark, font))
    assert Image.open(io.BytesIO(data)).size == (metrics.width, metrics.height)


def test_expansion_progress():
    assert expansion(18, 200, 18) == 0.0
    assert expansion(200, 200, 18) == 1.0
    assert expansion(109, 200, 18) == pytest.approx(0.5)
    assert expansion(10, 200, 18) == 0.0 and expansion(300, 200, 18) == 1.0
    assert expansion(18, 18, 18) == 0.0
    assert PILL_BG[3] == 255
