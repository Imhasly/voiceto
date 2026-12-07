"""Thread-safe UI facade (SPEC section 11): the app, worker, hook and audio threads only
enqueue; `drain()` runs on the main thread and touches the overlay and tray."""

from __future__ import annotations

import logging
import queue
import time
from collections.abc import Callable
from typing import Any

from ..app import State
from .sounds import Sounds

log = logging.getLogger(__name__)

TRAY_COLOUR = {
    State.LOADING: "dim",
    State.FAILED: "dim",
    State.DISABLED: "dim",
    State.IDLE: "idle",
    State.RECORDING: "recording",
    State.RECORDING_LOCKED: "recording",
    State.TRANSCRIBING: "transcribing",
    State.TYPING: "transcribing",
}
FAILED_PILL = "Error: speech model not loaded"  # short: the pill fits about 40 characters
TRAY_TITLE = {
    State.LOADING: "VoiceTo – loading model…",
    State.FAILED: "VoiceTo – speech model not loaded (see the log)",  # the reason replaces this when known
    State.DISABLED: "VoiceTo – paused",
    State.IDLE: "VoiceTo – ready",
    State.RECORDING: "VoiceTo – listening",
    State.RECORDING_LOCKED: "VoiceTo – listening (locked)",
    State.TRANSCRIBING: "VoiceTo – transcribing",
    State.TYPING: "VoiceTo – typing",
}


class UiBridge:
    def __init__(
        self,
        *,
        overlay: Any = None,
        tray: Any = None,
        sounds: Sounds | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.overlay = overlay
        self.tray = tray
        self.sounds = sounds or Sounds(enabled=False)
        self._clock = clock
        self._queue: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self._running = True
        self._message_until: float | None = None  # a timed message is on screen until then
        self._last_state: State | None = None
        self._last_message = ""  # the most recent message text
        self._failure: str | None = None  # why the speech model could not be loaded (tray tooltip)

    # ------------------------------------------------------------------ any thread

    def set_state(self, state: State) -> None:
        self._queue.put(("state", state))

    def notify(self, text: str, ms: int | None = 1500) -> None:
        self._queue.put(("message", text, ms))

    def error(self, text: str) -> None:
        self._queue.put(("message", f"Error: {text}", 3500))

    def sound(self, name: str) -> None:
        self.sounds.play(name)  # winsound is asynchronous and thread-safe

    def set_level(self, level: float) -> None:
        self._queue.put(("level", level))

    def refresh_menu(self) -> None:
        self._queue.put(("menu",))

    def run_on_main(self, fn: Callable[[], None]) -> None:
        """Run `fn` on the main (tk) thread at the next drain: opening the Settings window."""
        self._queue.put(("call", fn))

    def quit(self) -> None:
        self._queue.put(("quit",))

    # ------------------------------------------------------------------ main thread

    def drain(self) -> bool:
        """Apply every queued update. Returns False once quit was requested."""
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                self._restore_failure_pill()
                return self._running
            try:
                self._apply(item)
            except Exception:  # noqa: BLE001
                log.exception("ui update failed: %r", item[0])

    def _apply(self, item: tuple[Any, ...]) -> None:
        kind = item[0]
        if kind == "state":
            self._apply_state(item[1])
        elif kind == "message":
            text, ms = item[1], item[2]
            self._last_message = text
            self._message_until = None if ms is None else self._clock() + ms / 1000
            if self.overlay is not None:
                self.overlay.show_message(text, ms)
        elif kind == "level":
            if self.overlay is not None:
                self.overlay.set_level(item[1])
        elif kind == "menu":
            if self.tray is not None:
                self.tray.refresh_menu()
        elif kind == "call":
            item[1]()
        elif kind == "quit":
            self._running = False

    def _apply_state(self, state: State) -> None:
        if state is State.FAILED:
            if self._failure is None and self._last_message.startswith("Error: "):
                self._failure = self._last_message.removeprefix("Error: ")  # the EngineFailed error just shown
        elif state not in (State.DISABLED, State.RECORDING, State.RECORDING_LOCKED):
            self._failure = None  # loading again, or an engine is ready
        if self.tray is not None:
            title = TRAY_TITLE[state]
            if state is State.FAILED and self._failure:
                title = f"VoiceTo – {self._failure}"[:127]  # the tooltip limit
            self.tray.set_state(TRAY_COLOUR[state], title)
            # The "Enabled" check mark only changes through this state (hotkey or menu).
            if (state is State.DISABLED) != (self._last_state is State.DISABLED):
                self.tray.refresh_menu()
        self._last_state = state
        if self.overlay is None:
            return
        if state in (State.RECORDING, State.RECORDING_LOCKED):
            self._message_until = None
            self.overlay.show_listening(locked=state is State.RECORDING_LOCKED)
        elif state in (State.TRANSCRIBING, State.TYPING):
            self._message_until = None
            self.overlay.show_transcribing()
        elif state is State.LOADING:
            self._message_until = None
            self.overlay.show_message("Loading model…", None)
        elif state is State.FAILED:
            self._message_until = None  # stays until the next load; timed messages come back to it
            self.overlay.show_message(FAILED_PILL, None)
        elif self._message_until is not None and self._clock() < self._message_until:
            pass  # a timed message ("Nothing heard", errors, "Ready: …") hides itself when it expires
        else:
            self._message_until = None
            self.overlay.hide()

    def _restore_failure_pill(self) -> None:
        """While the speech model is not loaded, a timed message ("Microphone: …", the tidy-up
        model's own error) gives way to the failure pill again when it expires."""
        if self._last_state is not State.FAILED or self._message_until is None:
            return
        if self._clock() >= self._message_until:
            self._message_until = None
            if self.overlay is not None:
                self.overlay.show_message(FAILED_PILL, None)
