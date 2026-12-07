"""System tray icon and menu (SPEC section 9) using pystray in its own thread."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

log = logging.getLogger(__name__)

# state -> (status dot colour or None, dimmed)
STATES: dict[str, tuple[tuple[int, int, int, int] | None, bool]] = {
    "idle": (None, False),
    "recording": ((255, 92, 31, 255), False),  # orange-red, as the overlay's listening bars
    "transcribing": ((255, 179, 0, 255), False),  # amber, as the overlay's transcribing glyph
    "dim": (None, True),
}
COLOURS = STATES  # the names the UI bridge uses
FALLBACK_DISC = (31, 41, 55, 255)
DOT = (156, 156, 255, 255)  # the status dot in the bottom-right corner, at 256 px
MARK_BOX = (37, 37, 187, 187)  # where the mark goes while a dot is shown: a little smaller, up and to the left
RECENT_LABEL_CHARS = 50  # a recent transcript's menu item shows at most this much of it


def draw_icon(state: str):
    """The VoiceTo icon with a status dot in its corner: none when idle, orange-red while
    recording, amber while transcribing; the whole icon is dimmed while loading or paused.
    While a dot is shown the mark is drawn a little smaller, up and to the left, so the dot
    never covers the caret at the 16-32 px Windows shows."""
    from PIL import Image, ImageDraw

    from .logo import load_icon, load_mark, paste_fit

    dot, dim = STATES[state]
    icon = load_icon(256)
    mark = load_mark() if dot is not None else None
    if icon is None:  # asset missing: a plain disc keeps the tray usable
        icon = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        ImageDraw.Draw(icon).ellipse((16, 16, 240, 240), fill=FALLBACK_DISC)
    elif mark is not None:
        disc = Image.new("RGBA", icon.size, icon.getpixel((128, 24)))  # the disc's colour, above the mark
        disc.putalpha(icon.getchannel("A"))
        icon = disc
        paste_fit(icon, mark, MARK_BOX)
    if dot is not None:
        ImageDraw.Draw(icon, "RGBA").ellipse(DOT, fill=dot, outline=(18, 18, 20, 255), width=12)
    icon = icon.convert("RGBa").resize((64, 64), Image.LANCZOS).convert("RGBA")
    if dim:
        icon.putalpha(icon.getchannel("A").point(lambda v: v * 45 // 100))
    return icon


def recent_label(text: str) -> str:
    """A recent transcript as a menu item: one line, in quotes, cut with an ellipsis; '&' is
    doubled because a single one marks a Win32 menu mnemonic."""
    flat = " ".join(text.split())
    if len(flat) > RECENT_LABEL_CHARS:
        flat = flat[: RECENT_LABEL_CHARS - 1].rstrip() + "…"
    return "“" + flat.replace("&", "&&") + "”"


def mic_label(name: str) -> str:
    """The menu line naming the microphone in use ('&' doubled as in `recent_label`)."""
    return "Microphone: " + (name.replace("&", "&&") or "none")


@dataclass
class TrayCallbacks:
    is_enabled: Callable[[], bool]
    microphone: Callable[[], str]  # the name of the microphone in use, "" when none is open
    on_toggle_enabled: Callable[[], None]
    on_open_settings: Callable[[], None]
    on_open_config: Callable[[], None]
    on_open_log: Callable[[], None]
    on_reload_config: Callable[[], None]
    on_quit: Callable[[], None]
    recent: Callable[[], list[str]]  # the last transcripts, newest first
    on_copy: Callable[[str], None]


class Tray:
    def __init__(self, callbacks: TrayCallbacks) -> None:
        self.cb = callbacks
        self._icon = None
        self._images: dict[str, object] = {}

    def start(self) -> None:
        import pystray

        self._images = {name: draw_icon(name) for name in STATES}
        cb = self.cb

        def copy(text: str):  # a closure: pystray rejects actions with more parameters than (icon, item)
            return lambda icon, item: cb.on_copy(text)  # bound to its own text: label and copy always match

        def recent_items():  # rebuilt by refresh_menu() (pystray builds Win32 menus ahead of time)
            texts = cb.recent()
            if not texts:
                yield pystray.MenuItem("None since VoiceTo started", None, enabled=False)
            for text in texts:
                yield pystray.MenuItem(recent_label(text), copy(text))

        menu = pystray.Menu(
            pystray.MenuItem("Settings…", lambda icon, item: cb.on_open_settings(), default=True),
            pystray.MenuItem(
                "Enabled", lambda icon, item: cb.on_toggle_enabled(), checked=lambda item: cb.is_enabled()
            ),
            pystray.MenuItem(lambda item: mic_label(cb.microphone()), None, enabled=False),  # read at each refresh
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Copy recent transcript", pystray.Menu(recent_items)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open config file", lambda icon, item: cb.on_open_config()),
            pystray.MenuItem("Open log", lambda icon, item: cb.on_open_log()),
            pystray.MenuItem("Reload config", lambda icon, item: cb.on_reload_config()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda icon, item: cb.on_quit()),
        )
        self._icon = pystray.Icon("VoiceTo", icon=self._images["dim"], title="VoiceTo – loading", menu=menu)
        self._icon.run_detached()

    def set_state(self, colour: str, title: str) -> None:
        if self._icon is None:
            return
        try:
            self._icon.icon = self._images[colour]
            self._icon.title = title
        except Exception:  # noqa: BLE001
            log.debug("tray update failed", exc_info=True)

    def refresh_menu(self) -> None:
        if self._icon is not None:
            try:
                self._icon.update_menu()
            except Exception:  # noqa: BLE001
                log.debug("tray menu refresh failed", exc_info=True)

    def stop(self) -> None:
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:  # noqa: BLE001
                log.debug("tray stop failed", exc_info=True)
            self._icon = None
