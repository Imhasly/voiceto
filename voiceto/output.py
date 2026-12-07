"""Inserting text into the focused application (SPEC section 8) via the Win32 SendInput and
clipboard layer: paste through the clipboard (default) or type with Unicode key events.

With `keep_on_clipboard` (the default) the transcript stays on the clipboard and in the Win+V
history, so a paste that landed outside a text box is one Ctrl+V away; otherwise it is written
with the formats that keep it out of the history and the previous clipboard text is restored
afterwards.  Either way it is never synced by the cloud clipboard.  `output_mode = "type"`
never touches the clipboard at all.

Text goes to the window that had the focus when the record key went down (`target`): if a
notification or another app took the foreground meanwhile, the focus is restored first; if
that is impossible the transcript is left on the clipboard and `FocusLost` is raised so
nothing is pasted into the wrong app.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from . import win32
from .config import OutputConfig
from .hotkeys import chord_vks, parse_key

log = logging.getLogger(__name__)


class FocusLost(RuntimeError):
    """The target window could not be brought back to the foreground."""


def clipboard_text_snapshot() -> str | None:
    """Current clipboard text; "" when the clipboard is empty; None when it holds
    something that is not text (then we must not overwrite it afterwards)."""
    if win32.clipboard_has_text():
        return win32.clipboard_get_text()
    if win32.clipboard_is_empty():
        return ""
    return None


class KeyOutput:
    def __init__(self, cfg: OutputConfig, *, sleep: Callable[[float], None] = time.sleep) -> None:
        self._sleep = sleep
        self.configure(cfg)

    def configure(self, cfg: OutputConfig) -> None:
        self.cfg = cfg
        self._paste_vks = chord_vks(parse_key(cfg.paste_shortcut))

    def ensure_focus(self, target: int) -> None:
        """Make sure `target` (the HWND focused at key-down; 0 = unknown) is in the foreground."""
        if not self.cfg.restore_focus or not target:
            return
        if win32.foreground_window() == target:
            return
        if win32.restore_foreground(target):
            log.info("foreground window changed during dictation; restored the original one")
            return
        raise FocusLost("the window focused at key-down is gone or could not be brought back")

    def insert(self, text: str, target: int = 0) -> None:
        if not text:
            return
        keep = self.cfg.keep_on_clipboard
        try:
            self.ensure_focus(target)
        except FocusLost:
            win32.clipboard_set_text(text, private=not keep)  # nothing is lost: the user can paste it
            raise
        if self.cfg.output_mode == "type":
            win32.send_unicode(text)
            return
        previous = None if keep else clipboard_text_snapshot()
        win32.clipboard_set_text(text, private=not keep)
        win32.send_keys(self._paste_vks)
        self._sleep(self.cfg.paste_restore_ms / 1000)  # the app takes the paste before an Enter follows
        if keep:
            return  # it stays for Ctrl+V and the Win+V history
        if previous is None:
            log.debug("clipboard held non-text data; leaving the transcript on it")
            return
        try:
            win32.clipboard_set_text(previous, private=True)
        except Exception:  # noqa: BLE001
            log.warning("could not restore the clipboard", exc_info=True)

    def send_enter(self, target: int = 0) -> None:
        self.ensure_focus(target)
        win32.send_keys([win32.VK_RETURN])
