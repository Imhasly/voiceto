"""Bottom-centre overlay (SPEC section 9): a tiny VoiceTo badge that expands into a pill.

At rest a small, dimmed disc with the VoiceTo mark sits just above the taskbar.  While listening
it grows outwards into a pill: the three level bars rise with the microphone and the status
text ("Listening…", "Transcribing…", messages) appears beside them; afterwards it shrinks
back.  Each animation step is rendered by `pill.render` (PIL, anti-aliased, per-pixel alpha).

On Windows the frame is painted with UpdateLayeredWindow onto the Tk toplevel, which is
override-redirect, topmost and carries WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED:
it never takes keyboard focus, only the pill is visible and clicks pass through the
transparent rest.  Elsewhere (development) the frame is shown in a plain Tk label.  The
hidden Tk root also hosts the Settings window, so it always exists; the badge is simply never
shown when `enabled` is False.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import win32
from . import pill
from .logo import load_mark

log = logging.getLogger(__name__)

ALPHA_ACTIVE, ALPHA_IDLE = 0.86, 0.45
FRAME_MS = 16
WATCH_MS = 1000  # how often the topmost placement is checked (SPEC section 9)
EASE = 0.32  # fraction of the remaining distance covered per frame (about 180 ms per transition)
OFFSCREEN = -32000  # where the window is first mapped, before its first layered frame
DEV_BG = "#c8d2dc"  # backdrop of the development display (no transparency outside Windows)
FULL_RMS = 0.04  # microphone rms that draws the level bars at full height: loud speech (SPEC section 9)


def bar_level(rms: float) -> float:
    """The 0..1 level the bars are drawn at for a microphone rms."""
    return min(1.0, rms / FULL_RMS)


def expansion(width: float, expanded: float, badge: float) -> float:
    """How far the pill is between the badge (0) and its expanded width (1)."""
    if expanded <= badge:
        return 0.0
    return min(1.0, max(0.0, (width - badge) / (expanded - badge)))


class Overlay:
    def __init__(self, enabled: bool = True, icon: Path | None = None) -> None:
        import tkinter as tk

        self._enabled = enabled
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("VoiceTo overlay")
        if icon is not None and sys.platform == "win32":
            try:
                self.root.iconbitmap(default=str(icon))  # inherited by every Toplevel (Settings)
            except tk.TclError:
                log.warning("could not load the window icon %s", icon, exc_info=True)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)  # 1.5 on a 150 % display
        self.metrics = m = pill.Metrics.at(self.scale)
        self._font = pill.load_font(m.font_px)
        self._mark = load_mark()
        self._x = (self.root.winfo_screenwidth() - m.width) // 2
        self._y = self.root.winfo_screenheight() - m.height - m.bottom_gap
        self.root.geometry(f"{m.width}x{m.height}+{self._x}+{self._y}")
        self._hwnd = 0
        self._broken = False  # set when Windows refuses the layered update; the badge then stays hidden
        self._label: Any = None
        self._photo: Any = None
        if sys.platform != "win32":
            self.root.configure(bg=DEV_BG)
            self._label = tk.Label(self.root, bd=0, highlightthickness=0, bg=DEV_BG)
            self._label.pack()

        self._kind = "idle"  # idle | listening | transcribing | message
        self._text = ""
        self._level = 0.0
        self._width = float(m.badge)
        self._target_width = float(m.badge)
        self._expanded = float(m.badge)  # width the current text needs (for the expansion progress)
        self._alpha = ALPHA_IDLE
        self._target_alpha = ALPHA_IDLE
        self._anim_job: str | None = None
        self._hide_job: str | None = None
        self._watch_job: str | None = None
        self.frame: pill.Frame | None = None  # the last frame rendered
        self._prepare_window()

    def _prepare_window(self) -> None:
        """Map the window once, out of sight, so its native HWND exists and can be given its
        extended styles (Tk only creates the wrapper on first map, which would otherwise
        activate the window); paint the first layered frame, which also moves it into place."""
        if sys.platform != "win32":
            self._present()
            if self._enabled:
                self.root.deiconify()
            return
        foreground = win32.foreground_window()
        self.root.geometry(f"+{OFFSCREEN}+{OFFSCREEN}")
        self.root.deiconify()
        self.root.update_idletasks()
        self._hwnd = win32.wrapper_hwnd(self.root.winfo_id())
        if self._hwnd:
            win32.make_no_activate(self._hwnd, layered=True)
        self._present()
        self.root.geometry(f"+{self._x}+{self._y}")
        if self._enabled:
            self._apply_window_styles()
            self._start_watch()
        else:
            self.root.withdraw()
        if foreground and win32.foreground_window() != foreground:
            win32.set_foreground_window(foreground)

    # ------------------------------------------------------------------ main-thread API

    @property
    def enabled(self) -> bool:
        return self._enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        value = bool(value)
        if value == self._enabled:
            return
        self._enabled = value
        if value and not self._broken:
            self._map()
        else:
            self.root.withdraw()

    def show_listening(self, locked: bool = False) -> None:
        self._level = 0.0
        self._expand("listening", "Listening (locked)…" if locked else "Listening…")

    def show_transcribing(self) -> None:
        self._expand("transcribing", "Transcribing…")

    def show_message(self, text: str, ms: int | None = 1500) -> None:
        self._expand("message", text)
        if ms is not None:
            self._hide_job = self.root.after(ms, self.hide)

    def set_level(self, level: float) -> None:
        # Smooth attack/decay on an rms level.
        self._level = max(bar_level(level), self._level * 0.7)
        if self._kind == "listening" and self._anim_job is None:
            self._present()

    def hide(self) -> None:
        """Back to the resting badge."""
        self._cancel_hide()
        if self._kind == "idle":
            return
        self._kind = "idle"
        self._level = 0.0
        self._animate_to(self.metrics.badge, ALPHA_IDLE)

    def run(self, tick: Callable[[], bool], interval_ms: int = 30) -> None:
        """Run the Tk main loop, calling `tick()` every `interval_ms`; stop when it returns False."""

        def loop() -> None:
            try:
                keep_going = tick()
            except Exception:  # noqa: BLE001
                log.exception("ui tick failed")
                keep_going = True
            if keep_going:
                self.root.after(interval_ms, loop)
            else:
                self.root.quit()

        self.root.after(interval_ms, loop)
        self.root.mainloop()
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ internals

    def _expand(self, kind: str, text: str) -> None:
        self._cancel_hide()
        self._apply_window_styles()  # the pill must be seen: back on top of other topmost windows too
        self._kind = kind
        self._text = self.metrics.fit_text(self._font, text)
        self._expanded = float(self.metrics.expanded_width(self._font, self._text))
        self._animate_to(self._expanded, ALPHA_ACTIVE)

    def _animate_to(self, width: float, alpha: float) -> None:
        self._target_width = float(width)
        self._target_alpha = alpha
        if self._anim_job is None:
            self._step()

    def _step(self) -> None:
        self._anim_job = None
        dw = self._target_width - self._width
        da = self._target_alpha - self._alpha
        if abs(dw) < 0.5 and abs(da) < 0.01:
            self._width, self._alpha = self._target_width, self._target_alpha
            self._present()
            return
        self._width += dw * EASE
        self._alpha += da * EASE
        self._present()
        self._anim_job = self.root.after(FRAME_MS, self._step)

    def _present(self) -> None:
        """Render the current state and paint it."""
        m = self.metrics
        progress = expansion(self._width, self._expanded, m.badge)
        height = m.badge + (m.pill - m.badge) * progress
        self.frame = frame = pill.Frame(
            width=max(self._width, height),
            height=height,
            kind=self._kind,
            text=self._text,
            show_text=self._kind != "idle" and self._width >= self._expanded - 8 * m.scale,
            level=self._level,
            alpha=self._alpha,
        )
        image = pill.render(frame, m, self._mark, self._font)
        if sys.platform == "win32":
            if not self._hwnd or self._broken:
                return
            if not win32.update_layered_window(
                self._hwnd, pill.to_bgra_premultiplied(image), m.width, m.height, self._x, self._y
            ):
                # Never leave a half-painted window on screen: hide the overlay, keep the app.
                self._broken = True
                self.root.withdraw()
                log.warning("overlay disabled: UpdateLayeredWindow failed (see --debug log)")
        else:
            import tkinter as tk

            self._photo = tk.PhotoImage(data=pill.png_bytes(image))
            self._label.configure(image=self._photo)

    def _map(self) -> None:
        self.root.deiconify()
        self._apply_window_styles()
        self._present()
        self._start_watch()

    def _cancel_hide(self) -> None:
        if self._hide_job is not None:
            self.root.after_cancel(self._hide_job)
            self._hide_job = None

    def _start_watch(self) -> None:
        if sys.platform == "win32" and self._hwnd and self._watch_job is None:
            self._watch_job = self.root.after(WATCH_MS, self._watch)

    def _watch(self) -> None:
        """Once a second while shown: Windows can drop the window out of the topmost band
        although its style still says topmost (seen after hours of use: a
        maximised window stacked above the badge); put it back on top, never activating."""
        self._watch_job = None
        if not self._enabled or self._broken:
            return  # `_map` starts the watch again
        if win32.below_normal_window(self._hwnd):
            log.info("overlay was below an ordinary window; put back on top")
            win32.show_topmost_no_activate(self._hwnd, self._x, self._y)
        self._start_watch()

    def _apply_window_styles(self) -> None:
        """Re-assert the no-activate / tool-window / layered styles and the topmost placement
        without activating the window."""
        if sys.platform != "win32" or not self._enabled or not self._hwnd or self._broken:
            return
        win32.make_no_activate(self._hwnd, layered=True)
        win32.show_topmost_no_activate(self._hwnd, self._x, self._y)
