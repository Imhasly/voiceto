"""The state machine (SPEC section 10): IDLE -> RECORDING -> TRANSCRIBING -> TYPING -> IDLE.

Pure logic over injected collaborators (`Recorder`, `Muter`, `Engine`, `Output`, `Ui`).
Two threads drive it in production: the event thread (`run_events`, handles key events,
starts/stops the recorder, mutes/unmutes) and one worker thread (`run_worker`, transcribes
queued clips and types them in order; Enter presses go through the same FIFO so "send" never
overtakes a paste).  Tests call `handle()` and `process_pending_jobs()` directly.  Any
exception in a stage is logged, shown in the overlay and returns the machine to IDLE.
"""

from __future__ import annotations

import enum
import logging
import queue
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from . import textproc
from .audio import Clip, is_digital_silence, is_near_silent, is_silent, save_wav
from .config import Config
from .engines.base import Engine
from .hotkeys import friendly_key_name
from .mute import com_initialize
from .output import FocusLost

log = logging.getLogger(__name__)

RECORD_ACTIONS = ("transcribe", "transcribe_and_send")
RECENT_KEPT = 2  # transcripts held in RAM for the tray's "Copy recent transcript" (never on disk)
NOTHING_HEARD_MS = 2500  # it names the microphone: on screen as long as "Microphone: …"
NO_SIGNAL_MS = 3500  # a fault to act on: as long as an error


class State(enum.Enum):
    LOADING = "loading"
    FAILED = "failed"  # no engine: the model could not be loaded (the error stays on screen)
    DISABLED = "disabled"
    IDLE = "idle"
    RECORDING = "recording"
    RECORDING_LOCKED = "recording_locked"  # hands-free: a double tap locked the recording on
    TRANSCRIBING = "transcribing"
    TYPING = "typing"


# Hold-mode lock phases while `_recording` is True.
LOCK_NONE = ""  # a plain hold
LOCK_PENDING = "pending"  # one short tap happened; waiting double_tap_ms for a second one
LOCK_LOCKED = "locked"  # hands-free: the next tap of a record key stops


# --------------------------------------------------------------------------- collaborators


class Recorder(Protocol):
    @property
    def device_name(self) -> str: ...  # the microphone in use; "" when none is open
    def start(self) -> None: ...
    def stop(self) -> Clip: ...
    def reopen(self) -> str: ...  # open again on the current default device; returns its name


class Muter(Protocol):
    def mute(self) -> None: ...
    def unmute(self) -> None: ...


class Output(Protocol):
    def insert(self, text: str, target: int = 0) -> None: ...
    def send_enter(self, target: int = 0) -> None: ...


class Ui(Protocol):
    def set_state(self, state: State) -> None: ...
    def notify(self, text: str, ms: int | None = 1500) -> None: ...
    def error(self, text: str) -> None: ...
    def sound(self, name: str) -> None: ...
    def refresh_menu(self) -> None: ...


class Tidier(Protocol):
    def tidy(self, text: str) -> str: ...


# --------------------------------------------------------------------------- events


@dataclass(frozen=True)
class HotkeyEvent:
    action: str  # transcribe | transcribe_and_send | send | toggle_enabled
    down: bool


@dataclass(frozen=True)
class AutoStop:
    token: int


@dataclass(frozen=True)
class TapTimeout:
    """The double-tap window closed after a single short tap."""

    token: int


@dataclass(frozen=True)
class ToggleEnabled:
    pass


@dataclass(frozen=True)
class EngineLoading:
    name: str
    downloading: bool = False


@dataclass(frozen=True)
class EngineReady:
    engine: Engine


@dataclass(frozen=True)
class EngineFailed:
    message: str


@dataclass(frozen=True)
class Reconfigure:
    cfg: Config
    output: Output | None = None
    muter: Muter | None = None


@dataclass(frozen=True)
class MicChanged:
    """The Windows default microphone changed (dock, headset)."""


@dataclass(frozen=True)
class Quit:
    pass


@dataclass(frozen=True)
class Job:
    clip: Clip | None  # None: just press Enter (the `send` action), in FIFO order
    send_after: bool
    near_silent: bool
    target: int = 0  # window focused at key-down (0 = unknown)
    mic: str = ""  # the microphone that recorded the clip (it may have changed since)


Timer = Callable[[float, Callable[[], None]], Any]  # returns an object with .cancel()


def silence_notice(clip: Clip, mic: str) -> tuple[str, int]:
    """What the pill says, and for how many ms, when a clip gave no text.  It names the
    microphone, so a wrong or dead one shows.  Only digital silence is called a fault: a
    microphone set too quiet and a key held without speaking look alike in one clip."""
    if is_digital_silence(clip):
        return f"No signal from {mic or 'the microphone'}", NO_SIGNAL_MS
    return (f"Nothing heard · {mic}" if mic else "Nothing heard"), NOTHING_HEARD_MS


def _threading_timer(delay_s: float, fn: Callable[[], None]) -> threading.Timer:
    timer = threading.Timer(delay_s, fn)
    timer.daemon = True
    timer.start()
    return timer


def _default_foreground() -> Callable[[], int]:
    if sys.platform == "win32":
        from . import win32

        return win32.foreground_window
    return lambda: 0


# --------------------------------------------------------------------------- app


class App:
    def __init__(
        self,
        cfg: Config,
        *,
        recorder: Recorder,
        muter: Muter,
        output: Output,
        ui: Ui,
        engine: Engine | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        timer: Timer = _threading_timer,
        foreground: Callable[[], int] | None = None,
    ) -> None:
        self.cfg = cfg
        self.recorder = recorder
        self.muter = muter
        self.output = output
        self.ui = ui
        self.engine = engine
        self.ready = engine is not None
        self.load_error: str | None = None  # why the engine could not be loaded, while there is none
        self.tidier: Tidier | None = None  # the AI tidy-up, set once its model has loaded
        self.recent: deque[str] = deque(maxlen=RECENT_KEPT)  # the last transcripts, newest first
        self.enabled = True
        self.on_quit: Callable[[], None] | None = None
        self.debug_dir: Path | None = None

        self._clock = clock
        self._sleep = sleep
        self._timer = timer
        self._foreground = foreground or _default_foreground()
        self._record_target = 0
        self._events: queue.Queue[Any] = queue.Queue()
        self._jobs: queue.Queue[Job | None] = queue.Queue()
        self._recording = False
        self._record_action = ""
        self._record_started = 0.0
        self._record_token = 0
        self._send_after = False
        self._auto_stop: Any = None
        self._lock_phase = LOCK_NONE
        self._tap_token = 0
        self._tap_timer: Any = None
        self._swallow: set[str] = set()  # record actions whose key-up is still owed (lock tap / stop tap)
        self._pipeline = State.IDLE
        self._muted = False
        self._starting = False  # between mute and `_recording = True`: the worker must not unmute
        self._pending_muter: Muter | None = None
        self._mute_lock = threading.Lock()
        self._quit = False
        self._mic_change_pending = False  # the default microphone changed during a recording

    # ------------------------------------------------------------------ state

    @property
    def state(self) -> State:
        if not self.enabled:
            return State.DISABLED
        if self._recording:  # the mic is live: shown even while an engine reloads
            return State.RECORDING_LOCKED if self._lock_phase == LOCK_LOCKED else State.RECORDING
        if not self.ready:
            return State.FAILED if self.load_error else State.LOADING
        return self._pipeline

    @property
    def recording(self) -> bool:
        return self._recording

    @property
    def locked(self) -> bool:
        return self._recording and self._lock_phase == LOCK_LOCKED

    @property
    def pending_jobs(self) -> int:
        return self._jobs.qsize()

    # ------------------------------------------------------------------ thread entry points

    def post(self, event: Any) -> None:
        """Enqueue an event from any thread (hook thread, tray, loader)."""
        self._events.put(event)

    def run_events(self) -> None:
        com_initialize()  # pycaw muting happens on this thread
        while not self._quit:
            self.handle(self._events.get())

    def run_worker(self) -> None:
        com_initialize()  # restore_audio = "after_typing" unmutes from here
        while True:
            job = self._jobs.get()
            if job is None:
                self._jobs.task_done()
                return
            self.process_job(job)  # calls task_done() once the job is finished

    # ------------------------------------------------------------------ synchronous handling

    def handle(self, event: Any) -> None:
        try:
            self._dispatch(event)
        except Exception as exc:  # noqa: BLE001
            self._fail(exc)

    def process_pending_jobs(self) -> None:
        """Run every queued job on the calling thread (tests, shutdown)."""
        while True:
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                return
            if job is None:
                self._jobs.task_done()
            else:
                self.process_job(job)

    def _dispatch(self, event: Any) -> None:
        match event:
            case HotkeyEvent():
                self._on_key(event)
            case AutoStop():
                if self._recording and event.token == self._record_token:
                    if self._lock_phase == LOCK_PENDING:
                        self._cancel_recording("max_record_s reached during a tap", unmute_now=False)
                    else:
                        log.info("max_record_s reached; stopping")
                        self.ui.sound("warn")
                        self._stop_recording(from_key_up=False)
            case TapTimeout():
                if self._recording and self._lock_phase == LOCK_PENDING and event.token == self._tap_token:
                    self._cancel_recording("single tap", unmute_now=False)
            case ToggleEnabled():
                self._toggle_enabled("tray menu")
            case EngineLoading():
                self.ready = False
                self.load_error = None
                self.ui.set_state(self.state)
                self.ui.notify(f"{'Downloading' if event.downloading else 'Loading'} {event.name}…", None)
            case EngineReady():
                self.engine = event.engine
                self.ready = True
                self.load_error = None
                self.ui.notify(f"Ready: {event.engine.name}")
                self.ui.set_state(self.state)
            case EngineFailed():
                self.ready = self.engine is not None
                self.load_error = None if self.ready else event.message
                self.ui.error(event.message)
                self.ui.sound("error")
                self.ui.set_state(self.state)
            case Reconfigure():
                self._reconfigure(event)
            case MicChanged():
                self._on_mic_changed()
            case Quit():
                self._shutdown()
            case _:
                log.warning("unknown event %r", event)

    # ------------------------------------------------------------------ keys

    def _on_key(self, event: HotkeyEvent) -> None:
        if event.action == "toggle_enabled":
            if event.down:
                self._toggle_enabled("hotkey")
            return
        if event.action in self._swallow:
            # A lock tap or a stop tap still owes its key-up: swallow it, and swallow any leaked
            # auto-repeat key-down that arrives before it (it must not stop the hands-free session).
            if not event.down:
                self._swallow.discard(event.action)
            return
        if not self.enabled:
            if event.down:
                self._say_paused(event.action)
            return
        if event.action == "send":
            if not event.down:
                return
            if not self._can_start():
                return
            self._jobs.put(Job(None, True, False, target=self._foreground()))  # after queued transcriptions
            return
        if event.action not in RECORD_ACTIONS:
            return
        send_after = event.action == "transcribe_and_send"
        if self.cfg.hotkeys.mode == "toggle":
            if not event.down:
                return
            if self._recording:
                self._stop_recording()
            elif self._can_start():
                self._start_recording(event.action, send_after)
            return
        # hold mode (readiness only gates the start: an engine reload never swallows a stop)
        if event.down:
            if not self._recording:
                if self._can_start():
                    self._start_recording(event.action, send_after)
            elif self._lock_phase == LOCK_PENDING:
                self._lock_recording(event.action)  # second tap
            elif self._lock_phase == LOCK_LOCKED:
                self._swallow.add(event.action)  # its key-up must not start anything
                self._stop_recording()  # any record key stops a locked recording
            # else: key-down (auto-repeat / another record key) during a hold is ignored
        elif self._recording and self._lock_phase == LOCK_NONE and event.action == self._record_action:
            self._stop_recording()
        # key-ups while PENDING or LOCKED are swallowed (the lock tap's release, the stop tap's release)

    def _can_start(self) -> bool:
        if self.ready:
            return True
        if self.load_error:
            self.ui.sound("error")
            self.ui.set_state(self.state)  # shows the failure pill again (the reason is in the tray tooltip)
            return False
        self.ui.sound("busy")
        self.ui.notify("Loading model…")
        return False

    def _start_recording(self, action: str, send_after: bool) -> None:
        self._record_target = self._foreground()  # where the text must go
        self._mute()  # before the start sound (SPEC section 6); pins the mute until `_recording` is set
        try:
            self.recorder.start()
        except Exception:
            self._unmute()
            raise
        self._recording = True
        with self._mute_lock:
            self._starting = False
        self._record_action = action
        self._send_after = send_after
        self._record_started = self._clock()
        self._record_token += 1
        token = self._record_token
        self._auto_stop = self._timer(self.cfg.audio.max_record_s, lambda: self.post(AutoStop(token)))
        self.ui.sound("start")
        self.ui.set_state(self.state)

    def _stop_recording(self, *, from_key_up: bool = True) -> None:
        """`_recording` stays True until the clip is queued, so a worker finishing the previous
        job meanwhile keeps the music muted (restore_audio = "after_typing").  Only a key-up can
        be a tap: an AutoStop always transcribes."""
        held_ms = (self._clock() - self._record_started) * 1000
        hold_mode = self.cfg.hotkeys.mode == "hold"
        tap = from_key_up and hold_mode and self._lock_phase == LOCK_NONE and held_ms < self.cfg.hotkeys.min_hold_ms
        if tap and self.cfg.hotkeys.lock_on_double_tap:
            self._await_second_tap()  # keep recording: a second tap locks, else it is cancelled
            return
        self._cancel_auto_stop()
        self._cancel_tap_timer()
        try:
            clip = self.recorder.stop()
        except Exception:
            self._recording_ended()
            raise
        if self.cfg.music.restore_audio == "on_release":
            self._unmute()
        if tap:
            log.debug("hold of %.0f ms below min_hold_ms; cancelled", held_ms)
            self._recording_ended()
            self._release_mute()
            self.ui.set_state(self.state)
            return
        self.ui.sound("stop")
        if self.debug_dir is not None:
            self._save_debug_clip(clip)
        mic = self.recorder.device_name  # read now: `_recording_ended` may switch the microphone
        if is_silent(clip, self.cfg.audio):
            log.info(
                "clip discarded as silent (%.2fs spoken, rms %.4f, peak %.3f)", clip.spoken_s, clip.rms, clip.peak
            )
            self._recording_ended()
            self.ui.notify(*silence_notice(clip, mic))
            self._unmute_if_done()
            self.ui.set_state(self.state)
            return
        log.info("queued %.2fs clip (rms %.4f, loudest %.4f)", clip.duration_s, clip.rms, clip.loudest_rms)
        near_silent = is_near_silent(clip, self.cfg.audio)
        self._jobs.put(Job(clip, self._send_after, near_silent, target=self._record_target, mic=mic))
        self._recording_ended()
        if self._pipeline is State.IDLE:
            self._pipeline = State.TRANSCRIBING
        self.ui.set_state(self.state)

    def _recording_ended(self) -> None:
        self._recording = False
        self._lock_phase = LOCK_NONE
        self._cancel_tap_timer()
        self._apply_pending_muter()
        if self._mic_change_pending and not self._quit:
            self._switch_mic()

    # ------------------------------------------------------------------ default microphone

    def _on_mic_changed(self) -> None:
        """Follow the Windows default microphone, unless a specific one is configured; never
        in the middle of a recording (its audio is kept, the switch follows its end)."""
        if str(self.cfg.audio.input_device).strip():
            return
        if self._recording:
            self._mic_change_pending = True
            return
        self._switch_mic()

    def _switch_mic(self) -> None:
        self._mic_change_pending = False
        try:
            name = self.recorder.reopen()
        except Exception as exc:  # noqa: BLE001
            log.exception("could not switch to the new default microphone")
            self.ui.error(f"microphone: {exc}")
            self.ui.sound("error")
            return
        finally:
            self.ui.refresh_menu()  # the tray's "Microphone: …" line
        log.info("default microphone changed; now using %s", name)
        self.ui.notify(f"Microphone: {name}", 2500)

    # ------------------------------------------------------------------ hands-free lock

    def _await_second_tap(self) -> None:
        self._lock_phase = LOCK_PENDING
        self._tap_token += 1
        token = self._tap_token
        self._tap_timer = self._timer(self.cfg.hotkeys.double_tap_ms / 1000, lambda: self.post(TapTimeout(token)))
        log.debug("short tap; waiting %d ms for a second tap", self.cfg.hotkeys.double_tap_ms)

    def _lock_recording(self, action: str) -> None:
        self._cancel_tap_timer()
        self._lock_phase = LOCK_LOCKED
        self._swallow.add(action)  # the lock tap's key-up must not stop the recording
        self._send_after = action == "transcribe_and_send"
        log.info("recording locked (hands-free); tap a record key to stop")
        self.ui.sound("locked")
        self.ui.set_state(self.state)

    def _cancel_tap_timer(self) -> None:
        if self._tap_timer is not None:
            self._tap_timer.cancel()
            self._tap_timer = None

    def _cancel_recording(self, reason: str, *, unmute_now: bool = True) -> None:
        """Stop and discard the current recording without transcribing (no stop tick).
        `unmute_now=False` (a cancelled tap) keeps the music muted while queued text is still
        being typed under restore_audio = "after_typing"; pause and quit restore it at once."""
        log.debug("recording cancelled: %s", reason)
        self._cancel_auto_stop()
        self._cancel_tap_timer()
        try:
            self.recorder.stop()
        except Exception:  # noqa: BLE001
            log.debug("recorder.stop failed while cancelling", exc_info=True)
        finally:
            self._recording_ended()
            if unmute_now:
                self._unmute()
            else:
                self._release_mute()
        self.ui.set_state(self.state)

    def _save_debug_clip(self, clip: Clip) -> None:
        try:
            save_wav(self.debug_dir / time.strftime("clip-%Y%m%d-%H%M%S.wav"), clip.audio, clip.sample_rate)
        except Exception:  # noqa: BLE001
            log.warning("could not save debug clip", exc_info=True)

    def _cancel_auto_stop(self) -> None:
        if self._auto_stop is not None:
            self._auto_stop.cancel()
            self._auto_stop = None

    def _toggle_enabled(self, source: str) -> None:
        self.enabled = not self.enabled
        log.info("VoiceTo %s (%s)", "resumed" if self.enabled else "paused", source)
        if not self.enabled and self._recording:
            self._cancel_recording("VoiceTo paused")
        self.ui.notify("VoiceTo resumed" if self.enabled else "VoiceTo paused")
        self.ui.set_state(self.state)

    def _say_paused(self, action: str) -> None:
        """A VoiceTo key pressed while paused: say so, because the resting badge looks the same
        paused or ready and the key otherwise just seems dead."""
        log.info("%s key ignored: VoiceTo is paused", action)
        key = self.cfg.hotkeys.toggle_enabled
        how = f"{friendly_key_name(key).replace(' + ', '+')} resumes" if key.strip() else "resume from the tray menu"
        self.ui.notify(f"VoiceTo is paused – {how}", 2500)

    # ------------------------------------------------------------------ worker

    def process_job(self, job: Job) -> None:
        if job.clip is None:
            try:
                self.output.send_enter(job.target)
            except FocusLost as exc:
                log.warning("Enter not sent: %s", exc)
                self.ui.notify("Focus changed – Enter not sent", 3500)
                self.ui.sound("warn")
            except Exception as exc:  # noqa: BLE001
                self._report_job_error(exc)
            finally:
                self._finish_job()
            return
        self._pipeline = State.TRANSCRIBING
        self.ui.set_state(self.state)
        try:
            engine = self.engine
            if engine is None:
                raise RuntimeError("no engine loaded")
            started = self._clock()
            raw = engine.transcribe(job.clip.audio)
            log.info(
                "%s transcribed %.2fs of audio in %.2fs", engine.name, job.clip.duration_s, self._clock() - started
            )
            if self.cfg.privacy.log_transcripts:
                log.info("transcript: %r", raw)
            text = textproc.process(raw, self.cfg.text, near_silent=job.near_silent)
            tidier = self.tidier
            if text and self.cfg.cleanup.enabled and tidier is not None:
                body = text.rstrip()  # tidy the words; keep textproc's trailing space or newline
                text = tidier.tidy(body) + text[len(body):]
            if text:
                self.recent.appendleft(text)  # first: kept even if the paste lands outside a text box
                self.ui.refresh_menu()
                self._pipeline = State.TYPING
                self.ui.set_state(self.state)
                self.output.insert(text, job.target)
                if job.send_after:
                    self._sleep(self.cfg.output.send_delay_ms / 1000)
                    self.output.send_enter(job.target)
            else:
                self.ui.notify(*silence_notice(job.clip, job.mic))
        except FocusLost as exc:
            log.warning("text not inserted: %s", exc)
            self.ui.notify("Focus changed – text left on the clipboard", 3500)
            self.ui.sound("warn")
        except Exception as exc:  # noqa: BLE001
            self._report_job_error(exc)
        finally:
            self._finish_job()

    def _report_job_error(self, exc: Exception) -> None:
        log.exception("job failed")
        self.ui.error(str(exc) or type(exc).__name__)
        self.ui.sound("error")

    def _finish_job(self) -> None:
        self._jobs.task_done()  # before the unmute check: this job no longer counts as pending
        # Another queued job keeps the pipeline busy: no IDLE flicker between them.
        self._pipeline = State.IDLE if self._jobs.empty() else State.TRANSCRIBING
        self._unmute_if_done()
        self.ui.set_state(self.state)

    # ------------------------------------------------------------------ muting

    def _mute(self) -> None:
        with self._mute_lock:
            self._starting = True  # a recording is starting: `_unmute_if_done` must wait for it
            if self._muted:
                return
            self._muted = True
            muter = self.muter
        try:
            muter.mute()
        except Exception:  # noqa: BLE001 - a mute failure must never block recording
            log.warning("mute failed", exc_info=True)

    def _unmute(self, *, only_if_done: bool = False) -> None:
        with self._mute_lock:
            if only_if_done and (self._recording or self._starting or self._jobs.unfinished_tasks):
                return  # checked and flipped under the one lock: no unmute can slip past a starting recording
            self._starting = False
            was_muted, self._muted = self._muted, False
            muter = self.muter
        if was_muted:
            try:
                muter.unmute()
            except Exception:  # noqa: BLE001
                log.warning("unmute failed", exc_info=True)
        self._apply_pending_muter()

    def _unmute_if_done(self) -> None:
        """restore_audio = "after_typing": unmute once nothing is recording, starting, queued or
        still being typed (the worker dequeues before it types, hence `unfinished_tasks`)."""
        self._unmute(only_if_done=True)

    def _release_mute(self) -> None:
        """Music back after a recording ended without a clip: at once for on_release, otherwise
        only once the queued text has been typed."""
        if self.cfg.music.restore_audio == "on_release":
            self._unmute()
        else:
            self._unmute_if_done()

    def _apply_pending_muter(self) -> None:
        with self._mute_lock:
            if self._pending_muter is not None and not self._muted and not self._recording:
                self.muter, self._pending_muter = self._pending_muter, None

    # ------------------------------------------------------------------ misc

    def _reconfigure(self, event: Reconfigure) -> None:
        self.cfg = event.cfg
        hk = event.cfg.hotkeys
        if self._lock_phase == LOCK_PENDING and not (hk.lock_on_double_tap and hk.mode == "hold"):
            self._cancel_recording("config changed: double-tap lock no longer applies", unmute_now=False)
        if event.output is not None:
            self.output = event.output
        if event.muter is not None:
            with self._mute_lock:
                self._pending_muter = event.muter  # applied once the current mute hold ends
            self._apply_pending_muter()
        self.ui.notify("Config reloaded")
        log.info("config reloaded")

    def _fail(self, exc: Exception) -> None:
        log.exception("stage failed: %s", exc)
        self._cancel_auto_stop()
        self._cancel_tap_timer()
        if self._recording:
            self._recording_ended()
            try:
                self.recorder.stop()
            except Exception:  # noqa: BLE001
                log.debug("recorder.stop failed during recovery", exc_info=True)
        self._unmute()
        self.ui.error(str(exc) or type(exc).__name__)
        self.ui.sound("error")
        self.ui.set_state(self.state)

    def _shutdown(self) -> None:
        self._quit = True
        self._cancel_auto_stop()
        self._cancel_tap_timer()
        if self._recording:
            self._recording_ended()
            try:
                self.recorder.stop()
            except Exception:  # noqa: BLE001
                pass
        self._unmute()
        self._jobs.put(None)
        if self.on_quit is not None:
            self.on_quit()
