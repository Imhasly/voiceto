"""SPEC section 10: the state machine with fakes, including queueing and error recovery."""

from __future__ import annotations

import logging
import threading

import numpy as np
import pytest

from tests.conftest import silent_clip, speech_clip
from voiceto.app import (
    App,
    AutoStop,
    EngineFailed,
    EngineLoading,
    EngineReady,
    HotkeyEvent,
    MicChanged,
    Quit,
    Reconfigure,
    State,
    TapTimeout,
    ToggleEnabled,
    silence_notice,
)
from voiceto.audio import SAMPLE_RATE, Clip, make_clip
from voiceto.config import Config
from voiceto.engines.base import Engine
from voiceto.output import FocusLost


class FakeRecorder:
    def __init__(self, events: list, clips: list[Clip]) -> None:
        self.events = events
        self.clips = list(clips)
        self.fail_start = False
        self.fail_reopen = False
        self.started = 0
        self.device_name = "Dock mic"

    def start(self) -> None:
        if self.fail_start:
            raise RuntimeError("mic unplugged")
        self.started += 1
        self.events.append("rec.start")

    def stop(self) -> Clip:
        self.events.append("rec.stop")
        return self.clips.pop(0)

    def reopen(self) -> str:
        self.events.append("rec.reopen")
        if self.fail_reopen:
            raise RuntimeError("no microphone")
        self.device_name = "Laptop mic"
        return self.device_name


class FakeMuter:
    def __init__(self, events: list, tag: str = "") -> None:
        self.events = events
        self.tag = tag

    def mute(self) -> None:
        self.events.append("mute" + self.tag)

    def unmute(self) -> None:
        self.events.append("unmute" + self.tag)


class FakeEngine(Engine):
    name = "fake"

    def __init__(self, results: list) -> None:
        self.results = list(results)
        self.seen: list[np.ndarray] = []

    def load(self) -> None:
        pass

    def transcribe(self, audio: np.ndarray) -> str:
        self.seen.append(audio)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class FakeOutput:
    def __init__(self, events: list) -> None:
        self.events = events
        self.inserted: list[str] = []
        self.targets: list[int] = []
        self.enters = 0
        self.fail = False
        self.focus_lost = False

    def insert(self, text: str, target: int = 0) -> None:
        if self.fail:
            raise RuntimeError("paste blocked")
        if self.focus_lost:
            raise FocusLost("gone")
        self.inserted.append(text)
        self.targets.append(target)
        self.events.append(("insert", text))

    def send_enter(self, target: int = 0) -> None:
        if self.focus_lost:
            raise FocusLost("gone")
        self.enters += 1
        self.targets.append(target)
        self.events.append("enter")


class FakeUi:
    def __init__(self, events: list) -> None:
        self.events = events
        self.states: list[State] = []
        self.messages: list[str] = []
        self.message_ms: list[int | None] = []
        self.errors: list[str] = []
        self.sounds: list[str] = []
        self.menu_refreshes = 0

    def set_state(self, state: State) -> None:
        self.states.append(state)

    def notify(self, text: str, ms: int | None = 1500) -> None:
        self.messages.append(text)
        self.message_ms.append(ms)

    def error(self, text: str) -> None:
        self.errors.append(text)

    def sound(self, name: str) -> None:
        self.sounds.append(name)
        self.events.append(("sound", name))

    def refresh_menu(self) -> None:
        self.menu_refreshes += 1


class FakeTimer:
    def __init__(self, delay: float, fn) -> None:
        self.delay = delay
        self.fn = fn
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


class Harness:
    def __init__(self, cfg: Config | None = None, *, clips=None, results=None, engine_ready=True) -> None:
        self.cfg = cfg or Config()
        self.events: list = []
        self.recorder = FakeRecorder(self.events, clips if clips is not None else [speech_clip()])
        self.muter = FakeMuter(self.events)
        self.engine = FakeEngine(results if results is not None else ["hello world"])
        self.output = FakeOutput(self.events)
        self.ui = FakeUi(self.events)
        self.clock = Clock()
        self.timers: list[FakeTimer] = []
        self.sleeps: list[float] = []
        self.foreground = 100

        def timer(delay, fn):
            t = FakeTimer(delay, fn)
            self.timers.append(t)
            return t

        self.app = App(
            self.cfg,
            recorder=self.recorder,
            muter=self.muter,
            output=self.output,
            ui=self.ui,
            engine=self.engine if engine_ready else None,
            clock=self.clock,
            sleep=self.sleeps.append,
            timer=timer,
            foreground=lambda: self.foreground,
        )

    def press(self, action: str = "transcribe") -> None:
        self.app.handle(HotkeyEvent(action, True))

    def release(self, action: str = "transcribe", held_s: float = 1.0) -> None:
        self.clock.t += held_s
        self.app.handle(HotkeyEvent(action, False))

    def dictate(self, action: str = "transcribe", held_s: float = 1.0) -> None:
        self.press(action)
        self.release(action, held_s)

    def drain_posted(self) -> None:
        while not self.app._events.empty():
            self.app.handle(self.app._events.get_nowait())

    def tap(self, action: str = "transcribe", gap_s: float = 0.1) -> None:
        self.press(action)
        self.release(action, gap_s)

    def tap_timer(self) -> FakeTimer:
        timers = [t for t in self.timers if t.delay == 0.4]
        assert timers, "no double-tap timer armed"
        return timers[-1]


def test_full_cycle_in_order():
    h = Harness()
    assert h.app.state is State.IDLE
    h.press()
    assert h.app.state is State.RECORDING
    assert h.events[:3] == ["mute", "rec.start", ("sound", "start")]  # mute before the start sound
    h.release()
    assert h.app.state is State.TRANSCRIBING
    assert h.app.pending_jobs == 1
    assert h.events[3:] == ["rec.stop", "unmute", ("sound", "stop")]  # on_release: music back before transcribing
    h.app.process_pending_jobs()
    assert h.output.inserted == ["Hello world "]
    assert h.output.enters == 0
    assert h.app.state is State.IDLE
    assert State.TYPING in h.ui.states
    assert h.ui.states[-1] is State.IDLE
    assert h.ui.errors == []
    assert len(h.engine.seen) == 1 and len(h.engine.seen[0]) == len(speech_clip().audio)


def test_short_hold_is_cancelled_silently():
    h = Harness()
    h.dictate(held_s=0.1)
    assert h.app.pending_jobs == 0
    assert h.app.state is State.RECORDING  # the double-tap window is open
    h.tap_timer().fn()  # no second tap
    h.drain_posted()
    assert h.app.state is State.IDLE
    assert "stop" not in h.ui.sounds
    assert h.events.count("unmute") == 1
    assert h.ui.messages == []


def test_silent_clip_is_discarded():
    h = Harness(clips=[silent_clip(amplitude=0.004)])  # room noise
    h.dictate()
    assert h.app.pending_jobs == 0
    assert h.ui.messages == ["Nothing heard · Dock mic"]
    assert h.output.inserted == []
    assert h.app.state is State.IDLE


def test_hallucination_on_near_silent_clip_is_dropped():
    h = Harness(clips=[speech_clip(amplitude=0.02)], results=["Thank you."])  # loudest rms 0.014 < 2 * 0.01
    h.dictate()
    assert h.app.pending_jobs == 1
    h.app.process_pending_jobs()
    assert h.output.inserted == []
    assert h.ui.messages == ["Nothing heard · Dock mic"]


def test_hallucination_text_kept_on_loud_clip():
    h = Harness(clips=[speech_clip(amplitude=0.2)], results=["Thank you."])
    h.dictate()
    h.app.process_pending_jobs()
    assert h.output.inserted == ["Thank you. "]


def test_short_reply_inside_a_long_hold_is_typed():
    rng = np.random.default_rng(2)
    quiet = (rng.uniform(-1, 1, int(2.8 * SAMPLE_RATE)) * 0.003).astype(np.float32)
    t = np.arange(int(0.5 * SAMPLE_RATE)) / SAMPLE_RATE
    reply = (np.sin(2 * np.pi * 220 * t) * 0.04).astype(np.float32)
    clip = make_clip(np.concatenate([quiet, reply]))
    assert clip.rms < 0.02  # whole-clip RMS alone would call this "near silent"
    h = Harness(clips=[clip], results=["Thank you."])
    h.dictate(held_s=3.3)
    h.app.process_pending_jobs()
    assert h.output.inserted == ["Thank you. "]


def test_text_goes_to_the_window_focused_at_key_down():
    h = Harness()
    h.press()
    h.foreground = 200  # a toast took the foreground during the hold
    h.release()
    h.app.handle(HotkeyEvent("send", True))  # F13 pressed while window 200 is up
    h.foreground = 300
    h.app.process_pending_jobs()
    assert h.output.targets == [100, 200]


def test_transcribe_and_send_uses_the_same_target_for_enter():
    h = Harness()
    h.dictate("transcribe_and_send")
    h.foreground = 200
    h.app.process_pending_jobs()
    assert h.output.targets == [100, 100]


def test_focus_lost_is_reported_not_treated_as_an_error():
    h = Harness(clips=[speech_clip(), speech_clip()], results=["one", "two"])
    h.output.focus_lost = True
    h.dictate()
    h.app.process_pending_jobs()
    assert h.ui.messages[-1] == "Focus changed – text left on the clipboard"
    assert h.ui.errors == [] and h.ui.sounds[-1] == "warn"
    assert h.app.state is State.IDLE
    h.app.handle(HotkeyEvent("send", True))
    h.app.process_pending_jobs()
    assert h.ui.messages[-1] == "Focus changed – Enter not sent"
    h.output.focus_lost = False
    h.dictate()
    h.app.process_pending_jobs()
    assert h.output.inserted == ["Two "]


def test_music_in_the_preroll_does_not_rescue_a_silent_hold():
    rng = np.random.default_rng(3)
    t = np.arange(int(0.3 * SAMPLE_RATE)) / SAMPLE_RATE
    music = (np.sin(2 * np.pi * 440 * t) * 0.1).astype(np.float32)  # still audible before the mute
    silence = (rng.uniform(-1, 1, int(2.5 * SAMPLE_RATE)) * 0.004).astype(np.float32)
    clip = make_clip(np.concatenate([music, silence]), preroll_samples=len(music))
    h = Harness(clips=[clip], results=["Just"])
    h.dictate(held_s=2.5)
    assert h.app.pending_jobs == 0
    assert h.ui.messages == ["Nothing heard · Dock mic"]


def test_single_word_out_of_near_silence_is_dropped():
    h = Harness(clips=[speech_clip(amplitude=0.02)], results=["Just"])  # loudest rms 0.014
    h.dictate()
    h.app.process_pending_jobs()
    assert h.output.inserted == []


def test_key_down_while_recording_is_ignored():
    h = Harness()
    h.press()
    h.press()
    h.press("transcribe_and_send")
    assert h.recorder.started == 1
    assert h.events.count("mute") == 1


def test_other_record_key_release_does_not_stop():
    h = Harness()
    h.press("transcribe")
    h.release("transcribe_and_send")
    assert h.app.state is State.RECORDING
    h.release("transcribe")
    assert h.app.state is State.TRANSCRIBING


def test_new_utterance_while_transcribing_is_queued_fifo():
    h = Harness(clips=[speech_clip(1.0), speech_clip(2.0)], results=["first", "second"])
    h.dictate()
    h.dictate()  # the first job has not been processed yet
    assert h.app.pending_jobs == 2
    assert h.app.state is State.TRANSCRIBING
    h.app.process_pending_jobs()
    assert h.output.inserted == ["First ", "Second "]
    assert [len(a) for a in h.engine.seen] == [16000, 32000]
    assert h.app.state is State.IDLE


def test_pipeline_stays_busy_between_queued_jobs():
    h = Harness(clips=[speech_clip(), speech_clip()], results=["one", "two"])
    h.dictate()
    h.dictate()
    h.app.process_job(h.app._jobs.get_nowait())
    assert h.app.state is State.TRANSCRIBING  # a second job is still queued: no IDLE flicker
    h.app.process_pending_jobs()
    assert h.app.state is State.IDLE


def test_recording_while_a_job_runs_shows_recording_then_returns_to_pipeline_state():
    h = Harness(clips=[speech_clip(), speech_clip()], results=["one", "two"])
    h.dictate()
    h.press()
    assert h.app.state is State.RECORDING
    h.release()
    assert h.app.state is State.TRANSCRIBING
    h.app.process_pending_jobs()
    assert h.output.inserted == ["One ", "Two "]


def test_engine_error_is_reported_and_the_next_job_still_runs():
    h = Harness(clips=[speech_clip(), speech_clip()], results=[RuntimeError("boom"), "second"])
    h.dictate()
    h.dictate()
    h.app.process_pending_jobs()
    assert h.ui.errors == ["boom"]
    assert "error" in h.ui.sounds
    assert h.output.inserted == ["Second "]
    assert h.app.state is State.IDLE


def test_recorder_start_failure_returns_to_idle_and_unmutes():
    h = Harness()
    h.recorder.fail_start = True
    h.press()
    assert h.app.state is State.IDLE
    assert h.events == ["mute", "unmute", ("sound", "error")]
    assert h.ui.errors == ["mic unplugged"]
    assert h.timers == []


def test_recorder_stop_failure_is_recovered():
    h = Harness(clips=[])  # stop() will raise IndexError
    h.press()
    h.release()
    assert h.app.state is State.IDLE
    assert len(h.ui.errors) == 1
    assert h.events.count("unmute") == 1
    assert h.timers[0].cancelled


def test_output_failure_is_reported():
    h = Harness()
    h.output.fail = True
    h.dictate()
    h.app.process_pending_jobs()
    assert h.ui.errors == ["paste blocked"]
    assert h.app.state is State.IDLE


def test_transcribe_and_send_presses_enter_after_delay():
    h = Harness()
    h.dictate("transcribe_and_send")
    h.app.process_pending_jobs()
    assert h.output.inserted == ["Hello world "]
    assert h.output.enters == 1
    assert h.sleeps == [0.15]
    assert h.events[-2:] == [("insert", "Hello world "), "enter"]


def test_send_action_is_queued_behind_pending_transcriptions():
    h = Harness()
    h.dictate()  # transcription queued but not processed yet
    h.app.handle(HotkeyEvent("send", True))
    h.app.handle(HotkeyEvent("send", False))
    assert h.app.pending_jobs == 2
    assert h.output.enters == 0
    h.app.process_pending_jobs()
    assert h.events[-2:] == [("insert", "Hello world "), "enter"]
    assert h.output.enters == 1
    assert h.recorder.started == 1
    assert h.app.state is State.IDLE


def test_send_alone_presses_enter_without_changing_state():
    h = Harness()
    h.app.handle(HotkeyEvent("send", True))
    assert h.app.state is State.IDLE
    h.app.process_pending_jobs()
    assert h.output.enters == 1
    assert State.TRANSCRIBING not in h.ui.states


def test_hotkeys_ignored_until_engine_ready():
    h = Harness(engine_ready=False)
    assert h.app.state is State.LOADING
    h.press()
    assert h.recorder.started == 0
    assert h.ui.sounds == ["busy"]  # not the "locked" tone: that one means hands-free
    assert h.ui.messages == ["Loading model…"]
    h.app.handle(EngineReady(h.engine))
    assert h.app.state is State.IDLE
    h.dictate()
    h.app.process_pending_jobs()
    assert h.output.inserted == ["Hello world "]


def test_key_up_during_engine_reload_still_stops_the_recording():
    h = Harness()
    h.press()
    h.app.handle(EngineLoading("parakeet", downloading=True))
    assert h.ui.messages[-1] == "Downloading parakeet…"
    assert h.app.state is State.RECORDING  # the mic is live: that wins over "Loading…"
    assert h.ui.states[-1] is State.RECORDING
    h.release()
    assert h.app.state is State.LOADING
    assert not h.app.recording
    assert h.app.pending_jobs == 1
    assert h.events.count("unmute") == 1
    assert h.timers[0].cancelled
    h.app.process_pending_jobs()  # the queued job uses whatever engine is current
    assert h.output.inserted == ["Hello world "]


def test_toggle_tap_during_engine_reload_stops_the_recording():
    cfg = Config()
    cfg.hotkeys.mode = "toggle"
    h = Harness(cfg)
    h.press()
    h.app.handle(EngineLoading("parakeet"))
    h.clock.t += 1
    h.press()
    assert not h.app.recording and h.app.pending_jobs == 1


def test_engine_switch_loading_and_failure():
    h = Harness()
    h.app.handle(EngineLoading("parakeet"))
    assert h.ui.messages[-1] == "Loading parakeet…"
    assert h.app.state is State.LOADING
    h.press()
    assert h.recorder.started == 0
    h.app.handle(EngineFailed("could not load"))
    assert h.app.state is State.IDLE  # the previous engine stays usable
    assert h.ui.errors == ["could not load"]
    h.dictate()
    h.app.process_pending_jobs()
    assert h.output.inserted == ["Hello world "]


def test_toggle_enabled_pauses_and_discards_a_recording():
    h = Harness(clips=[speech_clip(), speech_clip()])
    h.app.handle(ToggleEnabled())
    assert h.app.state is State.DISABLED
    h.press()
    assert h.recorder.started == 0
    h.app.handle(ToggleEnabled())
    assert h.app.state is State.IDLE
    h.press()
    h.app.handle(HotkeyEvent("toggle_enabled", True))
    assert h.app.state is State.DISABLED
    assert h.events[-2:] == ["rec.stop", "unmute"]
    assert h.app.pending_jobs == 0
    h.app.handle(HotkeyEvent("toggle_enabled", False))  # key-up does nothing
    assert h.app.state is State.DISABLED


def test_a_key_pressed_while_paused_says_so(caplog):
    caplog.set_level(logging.INFO)
    h = Harness()
    h.app.handle(ToggleEnabled())
    h.press()
    h.release()  # the key-up says nothing
    assert h.recorder.started == 0
    assert h.ui.messages == ["VoiceTo paused", "VoiceTo is paused – Ctrl+Alt+V resumes"]
    assert h.ui.sounds == []  # no tone while paused (LOCAL_TEST_CHECKLIST item 41)
    h.app.handle(HotkeyEvent("send", True))
    assert h.ui.messages.count("VoiceTo is paused – Ctrl+Alt+V resumes") == 2
    h.app.handle(HotkeyEvent("toggle_enabled", True))
    assert "VoiceTo paused (tray menu)" in caplog.text
    assert "transcribe key ignored: VoiceTo is paused" in caplog.text
    assert "VoiceTo resumed (hotkey)" in caplog.text


def test_the_paused_reminder_without_a_pause_key():
    cfg = Config()
    cfg.hotkeys.toggle_enabled = ""
    h = Harness(cfg)
    h.app.handle(ToggleEnabled())
    h.press()
    assert h.ui.messages[-1] == "VoiceTo is paused – resume from the tray menu"


def test_toggle_mode_tap_starts_and_tap_stops():
    cfg = Config()
    cfg.hotkeys.mode = "toggle"
    h = Harness(cfg)
    h.press()
    h.release(held_s=0.05)  # key-up is ignored in toggle mode
    assert h.app.state is State.RECORDING
    h.press()  # second tap stops; min_hold_ms does not apply
    assert h.app.state is State.TRANSCRIBING
    assert h.app.pending_jobs == 1


def test_auto_stop_after_max_record_s():
    h = Harness()
    h.press()
    assert len(h.timers) == 1 and h.timers[0].delay == 600  # 10 minutes
    h.clock.t += 600
    h.timers[0].fn()  # the timer fires: posts AutoStop from its own thread
    h.drain_posted()
    assert h.app.state is State.TRANSCRIBING
    assert h.ui.sounds == ["start", "warn", "stop"]
    assert h.app.pending_jobs == 1


def test_stale_auto_stop_is_ignored():
    h = Harness(clips=[speech_clip(), speech_clip()])
    h.press()
    stale = h.timers[0]
    h.release()
    assert stale.cancelled
    h.press()
    h.app.handle(AutoStop(stale_token := 1))
    assert stale_token == 1 and h.app.state is State.RECORDING


def test_restore_audio_after_typing_waits_for_the_last_queued_job():
    cfg = Config()
    cfg.music.restore_audio = "after_typing"
    h = Harness(cfg, clips=[speech_clip(), speech_clip()], results=["a", "b"])
    h.dictate()
    assert "unmute" not in h.events
    h.dictate()
    assert h.events.count("mute") == 1  # still held: no second mute call
    h.app.process_pending_jobs()
    assert h.events.count("unmute") == 1
    assert h.events.index("unmute") > h.events.index(("insert", "B "))


def test_restore_audio_after_typing_holds_while_a_clip_is_being_queued():
    """The worker finishing job 1 exactly while key-up of utterance 2 is handled must not
    unmute: `_recording` stays True until the new clip is in the queue."""
    cfg = Config()
    cfg.music.restore_audio = "after_typing"
    h = Harness(cfg, clips=[speech_clip(), speech_clip()], results=["a", "b"])
    h.dictate()
    h.app.process_pending_jobs()
    assert h.events.count("unmute") == 1
    h.press()
    assert h.events.count("mute") == 2

    class SpyRecorder:
        device_name = "Dock mic"

        def stop(self_inner):
            clip = h.recorder.stop()
            assert h.app.recording  # still flagged as recording during stop()
            h.app._unmute_if_done()  # a concurrent worker finishing right now
            return clip

    h.app.recorder = SpyRecorder()
    h.release()
    assert h.events.count("unmute") == 1  # not unmuted: a clip is pending
    h.app.process_pending_jobs()
    assert h.events.count("unmute") == 2


def test_restore_audio_after_typing_on_silent_clip():
    cfg = Config()
    cfg.music.restore_audio = "after_typing"
    h = Harness(cfg, clips=[silent_clip()])
    h.dictate()
    assert h.events.count("unmute") == 1


def test_quit_stops_recording_unmutes_and_releases_the_worker():
    h = Harness()
    quit_calls = []
    h.app.on_quit = lambda: quit_calls.append(1)
    h.press()
    h.app.handle(Quit())
    assert h.events[-2:] == ["rec.stop", "unmute"]
    assert quit_calls == [1]
    h.app.run_worker()  # returns immediately on the sentinel
    h.app.run_events()  # returns immediately once quit


def test_reconfigure_swaps_collaborators_and_config():
    h = Harness()
    new_cfg = Config()
    new_cfg.output.send_delay_ms = 500
    new_output = FakeOutput(h.events)
    new_muter = FakeMuter(h.events, tag="2")
    h.app.handle(Reconfigure(new_cfg, output=new_output, muter=new_muter))
    assert h.app.cfg is new_cfg and h.app.output is new_output and h.app.muter is new_muter
    h.dictate("transcribe_and_send")
    h.app.process_pending_jobs()
    assert new_output.inserted == ["Hello world "]
    assert h.sleeps == [0.5]
    assert "mute2" in h.events and "unmute2" in h.events


def test_muter_swap_is_deferred_until_the_current_mute_ends():
    cfg = Config()
    cfg.music.restore_audio = "after_typing"
    h = Harness(cfg)
    h.press()
    new_muter = FakeMuter(h.events, tag="2")
    h.app.handle(Reconfigure(Config(), muter=new_muter))
    assert h.app.muter is h.muter  # the old muter still owns the muted sessions
    h.release()
    h.app.process_pending_jobs()
    assert h.events.count("unmute") == 1 and "unmute2" not in h.events
    assert h.app.muter is new_muter
    h.recorder.clips.append(speech_clip())
    h.engine.results.append("again")
    h.dictate()
    assert "mute2" in h.events


def test_threaded_event_and_worker_loops():
    cfg = Config()
    cfg.hotkeys.min_hold_ms = 0  # the fake clock is not advanced between the posted events
    h = Harness(cfg, clips=[speech_clip(), speech_clip()], results=["one", "two"])
    done = threading.Event()
    h.app.on_quit = done.set
    threads = [
        threading.Thread(target=h.app.run_events, daemon=True),
        threading.Thread(target=h.app.run_worker, daemon=True),
    ]
    for t in threads:
        t.start()
    for _ in range(2):
        h.app.post(HotkeyEvent("transcribe", True))
        h.app.post(HotkeyEvent("transcribe", False))
    deadline = threading.Event()
    for _ in range(200):
        if len(h.output.inserted) == 2:
            break
        deadline.wait(0.01)
    h.app.post(Quit())
    assert done.wait(2)
    for t in threads:
        t.join(2)
    assert h.output.inserted == ["One ", "Two "]
    assert h.app.state is State.IDLE


def test_debug_wav_is_saved_only_when_enabled(tmp_path):
    h = Harness()
    h.dictate()
    assert list(tmp_path.glob("*.wav")) == []
    h.app.debug_dir = tmp_path / "debug"
    h.recorder.clips.append(speech_clip())
    h.dictate()
    assert len(list((tmp_path / "debug").glob("clip-*.wav"))) == 1


def test_transcripts_are_logged_only_when_enabled(caplog):
    caplog.set_level(logging.INFO)
    h = Harness(clips=[speech_clip(), speech_clip()], results=["secret words", "public words"])
    h.dictate()
    h.app.process_pending_jobs()
    assert "secret words" not in caplog.text
    h.app.cfg.privacy.log_transcripts = True
    h.dictate()
    h.app.process_pending_jobs()
    assert "public words" in caplog.text


def test_unknown_event_is_logged_not_fatal(caplog):
    h = Harness()
    h.app.handle(object())
    assert h.app.state is State.IDLE
    assert "unknown event" in caplog.text


@pytest.mark.parametrize("action", ["transcribe", "transcribe_and_send"])
def test_both_record_actions_record(action):
    h = Harness()
    h.dictate(action)
    assert h.app.pending_jobs == 1


# ---------------------------------------------------------------- hands-free lock (double tap)


def test_double_tap_locks_the_recording():
    h = Harness()
    h.tap()  # first tap: recording keeps running while we wait for a second tap
    assert h.app.state is State.RECORDING and h.app.recording and not h.app.locked
    assert h.app.pending_jobs == 0 and "stop" not in h.ui.sounds
    assert h.tap_timer().delay == 0.4 and not h.tap_timer().cancelled
    assert h.events.count("unmute") == 0  # still muted: the recording did not end
    h.clock.t += 0.2
    h.press()  # second tap within 400 ms
    assert h.app.state is State.RECORDING_LOCKED and h.app.locked
    assert h.tap_timer().cancelled
    assert h.ui.sounds[-1] == "locked"
    assert h.recorder.started == 1  # no restart: one continuous clip
    h.release(held_s=0.1)  # the lock tap's key-up is swallowed
    assert h.app.state is State.RECORDING_LOCKED
    assert h.ui.states[-1] is State.RECORDING_LOCKED


def test_single_tap_times_out_and_cancels_silently():
    h = Harness()
    h.tap()
    h.clock.t += 0.4
    h.tap_timer().fn()  # the double-tap window closes
    h.drain_posted()
    assert h.app.state is State.IDLE and not h.app.recording
    assert h.app.pending_jobs == 0
    assert h.events[-2:] == ["rec.stop", "unmute"]
    assert "stop" not in h.ui.sounds and h.ui.messages == []
    assert h.timers[0].cancelled  # the max_record_s timer too
    h.recorder.clips.append(speech_clip())
    h.dictate()  # everything works as before afterwards
    assert h.app.pending_jobs == 1


def test_stale_tap_timeout_is_ignored():
    h = Harness()
    h.tap()
    stale = h.tap_timer()
    h.press()  # locks
    h.app.handle(TapTimeout(stale_token := 1))
    assert stale_token == 1 and h.app.state is State.RECORDING_LOCKED
    stale.fn()
    h.drain_posted()
    assert h.app.state is State.RECORDING_LOCKED


def test_tap_while_locked_stops_and_types_into_the_original_window():
    h = Harness()
    h.tap()
    h.press()  # locked
    h.release(held_s=0.1)
    h.foreground = 200
    h.clock.t += 5
    h.press()  # the stop tap
    assert h.app.state is State.TRANSCRIBING and h.app.pending_jobs == 1
    assert h.ui.sounds[-1] == "stop" and h.events.count("unmute") == 1
    h.release(held_s=0.1)  # the stop tap's key-up must not start anything
    assert not h.app.recording and h.recorder.started == 1
    h.app.process_pending_jobs()
    assert h.output.inserted == ["Hello world "]
    assert h.output.targets == [100]  # the window focused at the very first key-down
    assert h.app.state is State.IDLE


def test_any_record_key_stops_a_locked_recording():
    h = Harness()
    h.tap()
    h.press()  # locked with "transcribe"
    h.release(held_s=0.1)
    h.clock.t += 2
    h.press("transcribe_and_send")
    assert h.app.state is State.TRANSCRIBING
    h.app.process_pending_jobs()
    assert h.output.enters == 0  # the locking action decides about Enter, not the stop tap


def test_lock_with_transcribe_and_send_presses_enter_after_the_text():
    h = Harness()
    h.tap("transcribe_and_send")
    h.press("transcribe_and_send")  # locked
    h.release("transcribe_and_send", held_s=0.1)
    h.clock.t += 3
    h.press("transcribe_and_send")
    h.app.process_pending_jobs()
    assert h.events[-2:] == [("insert", "Hello world "), "enter"]
    assert h.sleeps == [0.15]


def test_second_tap_with_another_record_key_locks_with_its_send_setting():
    h = Harness()
    h.tap("transcribe")
    h.press("transcribe_and_send")  # second tap on F14 locks and makes it a send
    assert h.app.locked
    h.clock.t += 3
    h.press("transcribe")
    h.app.process_pending_jobs()
    assert h.output.enters == 1


def test_hold_longer_than_min_hold_is_unchanged_with_lock_enabled():
    h = Harness()
    h.dictate(held_s=1.0)
    assert h.app.pending_jobs == 1 and not h.app.recording
    assert all(t.delay != 0.4 for t in h.timers)  # no double-tap timer for a real hold


def test_max_record_s_still_stops_a_locked_recording():
    h = Harness()
    h.tap()
    h.press()  # locked
    h.release(held_s=0.1)
    h.clock.t += 120
    h.timers[0].fn()
    h.drain_posted()
    assert not h.app.recording and h.app.pending_jobs == 1
    assert h.ui.sounds[-2:] == ["warn", "stop"]


def test_toggle_enabled_cancels_a_locked_recording():
    h = Harness()
    h.tap()
    h.press()  # locked
    h.app.handle(ToggleEnabled())
    assert h.app.state is State.DISABLED and not h.app.recording
    assert h.app.pending_jobs == 0 and h.events[-2:] == ["rec.stop", "unmute"]
    assert h.tap_timer().cancelled and h.timers[0].cancelled


def test_toggle_enabled_cancels_a_pending_tap():
    h = Harness()
    h.tap()
    h.app.handle(ToggleEnabled())
    assert not h.app.recording and h.tap_timer().cancelled and h.events[-2:] == ["rec.stop", "unmute"]


def test_engine_reload_does_not_block_stopping_a_locked_recording():
    h = Harness()
    h.tap()
    h.press()  # locked
    h.release(held_s=0.1)
    h.app.handle(EngineLoading("parakeet"))
    h.clock.t += 2
    h.press()  # stop tap while the engine reloads
    assert not h.app.recording and h.app.pending_jobs == 1
    h.release(held_s=0.1)
    assert not h.app.recording


def test_quit_cancels_a_locked_recording():
    h = Harness()
    h.tap()
    h.press()  # locked
    h.app.handle(Quit())
    assert not h.app.recording and h.events[-2:] == ["rec.stop", "unmute"]


def test_lock_feature_off_keeps_the_old_tap_behaviour():
    cfg = Config()
    cfg.hotkeys.lock_on_double_tap = False
    h = Harness(cfg)
    h.tap()
    assert h.app.state is State.IDLE and not h.app.recording
    assert all(t.delay != 0.4 for t in h.timers)
    assert h.events[-2:] == ["rec.stop", "unmute"]
    h.recorder.clips.append(speech_clip())
    h.press()  # a second quick press simply starts a new hold
    assert h.app.state is State.RECORDING and h.recorder.started == 2


def test_toggle_mode_is_unaffected_by_the_lock_feature():
    cfg = Config()
    cfg.hotkeys.mode = "toggle"
    h = Harness(cfg)
    h.tap()  # tap starts
    assert h.app.state is State.RECORDING and all(t.delay != 0.4 for t in h.timers)
    h.tap()  # tap stops
    assert h.app.state is State.TRANSCRIBING


def test_send_key_is_unaffected_while_locked():
    h = Harness()
    h.tap()
    h.press()  # locked
    h.app.handle(HotkeyEvent("send", True))
    assert h.app.locked and h.app.pending_jobs == 1


# ---------------------------------------------------------------- hands-free lock: review findings


def test_auto_stop_never_takes_the_tap_path():
    """max_record_s shorter than min_hold_ms: the AutoStop transcribes instead of waiting for a
    second tap (which would lock a recording with no live max_record_s timer)."""
    cfg = Config()
    cfg.audio.max_record_s = 0.2
    h = Harness(cfg)
    h.press()
    h.clock.t += 0.2
    h.timers[0].fn()
    h.drain_posted()
    assert not h.app.recording and h.app.pending_jobs == 1
    assert all(t.delay != 0.4 for t in h.timers)
    assert h.ui.sounds == ["start", "warn", "stop"]


def test_auto_stop_while_a_tap_is_pending_cancels_silently():
    cfg = Config()
    cfg.audio.max_record_s = 0.3
    h = Harness(cfg)
    h.tap()
    assert h.app.recording
    h.clock.t += 0.3
    h.timers[0].fn()  # the max_record_s timer fires inside the double-tap window
    h.drain_posted()
    assert not h.app.recording and h.app.pending_jobs == 0
    assert h.tap_timer().cancelled and "stop" not in h.ui.sounds
    assert h.events[-2:] == ["rec.stop", "unmute"]
    h.press()  # a late second tap starts a fresh recording
    assert h.app.state is State.RECORDING and not h.app.locked and h.recorder.started == 2


def test_stop_tap_whose_recorder_stop_raises_recovers():
    h = Harness(clips=[])  # recorder.stop() raises IndexError
    h.tap()
    h.press()  # locked
    h.release(held_s=0.1)
    h.clock.t += 2
    h.press()  # the stop tap
    assert h.app.state is State.IDLE and not h.app.recording
    assert len(h.ui.errors) == 1 and h.events.count("unmute") == 1
    assert all(t.cancelled for t in h.timers)
    h.release(held_s=0.1)  # the stop tap's key-up is still swallowed
    assert h.app.state is State.IDLE and h.recorder.started == 1
    h.recorder.clips.append(speech_clip())
    h.press()
    assert h.app.state is State.RECORDING and h.recorder.started == 2


def test_lock_tap_during_engine_reload_locks():
    h = Harness()
    h.tap()
    h.app.handle(EngineLoading("parakeet"))
    assert h.app.state is State.RECORDING and h.ui.states[-1] is State.RECORDING
    h.press()  # the second tap: readiness only gates the start
    assert h.app.state is State.RECORDING_LOCKED and h.app.locked
    h.release(held_s=0.1)
    assert h.app.locked


def test_locked_recording_state_survives_engine_loading_and_ready():
    h = Harness()
    h.tap()
    h.press()  # locked
    h.app.handle(EngineLoading("parakeet"))
    assert h.ui.states[-1] is State.RECORDING_LOCKED  # the tray stays red, the pill says locked
    h.app.handle(EngineReady(h.engine))
    assert h.app.state is State.RECORDING_LOCKED and h.ui.states[-1] is State.RECORDING_LOCKED
    h.release(held_s=0.1)
    h.clock.t += 1
    h.press()  # stop
    assert h.app.state is State.TRANSCRIBING


def test_engine_failed_while_locked_keeps_the_recording():
    h = Harness()
    h.tap()
    h.press()  # locked
    h.app.handle(EngineFailed("could not load"))
    assert h.app.locked and h.app.state is State.RECORDING_LOCKED
    assert h.ui.errors == ["could not load"] and h.events.count("unmute") == 0
    h.release(held_s=0.1)
    h.clock.t += 1
    h.press()
    assert h.app.pending_jobs == 1


def test_reconfigure_turning_the_lock_off_while_pending_cancels_the_tap():
    h = Harness()
    h.tap()
    cfg = Config()
    cfg.hotkeys.lock_on_double_tap = False
    h.app.handle(Reconfigure(cfg))
    assert not h.app.recording and h.tap_timer().cancelled and h.timers[0].cancelled
    assert h.events[-2:] == ["rec.stop", "unmute"] and "stop" not in h.ui.sounds
    h.recorder.clips.append(speech_clip())
    h.press()  # what would have been the second tap starts a fresh recording
    assert h.app.state is State.RECORDING and not h.app.locked and h.recorder.started == 2


def test_reconfigure_to_toggle_mode_while_pending_cancels_the_tap():
    h = Harness()
    h.tap()
    cfg = Config()
    cfg.hotkeys.mode = "toggle"
    h.app.handle(Reconfigure(cfg))
    assert not h.app.recording and h.tap_timer().cancelled
    h.tap_timer().fn()  # the stale timer is harmless
    h.drain_posted()
    assert h.app.state is State.IDLE


def test_reconfigure_keeping_the_lock_leaves_a_pending_tap_alone():
    h = Harness()
    h.tap()
    cfg = Config()
    cfg.hotkeys.double_tap_ms = 800
    h.app.handle(Reconfigure(cfg))
    assert h.app.recording and not h.tap_timer().cancelled
    h.press()
    assert h.app.locked


def test_reconfigure_while_locked_keeps_recording_and_defers_the_muter_swap():
    cfg = Config()
    cfg.music.restore_audio = "after_typing"
    h = Harness(cfg)
    h.tap()
    h.press()  # locked
    new_cfg = Config()
    new_cfg.music.restore_audio = "after_typing"
    new_cfg.hotkeys.lock_on_double_tap = False  # only matters for the next tap
    new_muter = FakeMuter(h.events, tag="2")
    h.app.handle(Reconfigure(new_cfg, muter=new_muter))
    assert h.app.locked and h.app.muter is h.muter
    h.release(held_s=0.1)
    h.clock.t += 2
    h.press()  # stop
    assert h.app.pending_jobs == 1 and h.app.muter is h.muter  # still muted until typed
    h.app.process_pending_jobs()
    assert h.events.count("unmute") == 1 and "unmute2" not in h.events
    assert h.app.muter is new_muter


def test_quit_while_a_tap_is_pending():
    h = Harness()
    quit_calls = []
    h.app.on_quit = lambda: quit_calls.append(1)
    h.tap()
    h.app.handle(Quit())
    assert not h.app.recording and h.events[-2:] == ["rec.stop", "unmute"]
    assert h.tap_timer().cancelled and h.timers[0].cancelled and quit_calls == [1]
    h.tap_timer().fn()  # a timer that already fired its thread before cancel() reached it
    h.drain_posted()
    assert not h.app.recording and h.events.count("unmute") == 1 and h.ui.errors == []


def test_full_trace_tap_caps_lock_with_f14_held_stop_with_caps():
    h = Harness()
    h.tap("transcribe")  # tap Caps
    h.press("transcribe_and_send")  # F14 down: locks, and the session will end with Enter
    assert h.app.locked
    h.clock.t += 3
    h.press("transcribe")  # Caps down while F14 is still held: stops
    assert not h.app.recording and h.app.pending_jobs == 1
    h.release("transcribe_and_send", held_s=0.1)  # F14 up
    assert not h.app.recording
    h.release("transcribe", held_s=0.1)  # Caps up
    assert not h.app.recording and h.recorder.started == 1
    h.app.process_pending_jobs()
    assert h.events[-2:] == [("insert", "Hello world "), "enter"]
    h.recorder.clips.append(speech_clip())
    h.press("transcribe")  # both keys are free again
    assert h.app.state is State.RECORDING


def test_stop_tap_key_up_after_the_other_key_started_a_new_recording():
    h = Harness(clips=[speech_clip(), speech_clip()], results=["one", "two"])
    h.tap("transcribe")
    h.press("transcribe")  # locked
    h.release("transcribe", held_s=0.1)
    h.clock.t += 2
    h.press("transcribe_and_send")  # F14 stops the locked recording
    assert h.app.pending_jobs == 1
    h.press("transcribe")  # Caps starts a new hold while F14 is still down
    assert h.app.state is State.RECORDING and h.recorder.started == 2
    h.release("transcribe_and_send", held_s=0.1)  # F14's owed key-up: ignored
    assert h.app.recording
    h.release("transcribe", held_s=1.0)
    assert not h.app.recording and h.app.pending_jobs == 2
    h.app.process_pending_jobs()
    assert h.output.inserted == ["One ", "Two "] and h.output.enters == 0


def test_leaked_auto_repeat_after_the_lock_tap_does_not_stop():
    h = Harness()
    h.tap()
    h.press()  # locks; its key-up is owed
    h.press()  # a typematic repeat that slipped past the hook: swallowed
    assert h.app.state is State.RECORDING_LOCKED and h.app.pending_jobs == 0
    h.release(held_s=0.1)
    assert h.app.locked
    h.clock.t += 1
    h.press("transcribe_and_send")  # a real tap of the other record key stops
    assert not h.app.recording and h.app.pending_jobs == 1


def test_leaked_auto_repeat_after_the_stop_tap_does_not_start():
    h = Harness(clips=[speech_clip(), speech_clip()])
    h.tap()
    h.press()  # locked
    h.release(held_s=0.1)
    h.clock.t += 1
    h.press()  # stop
    h.press()  # leaked repeat of the stop key: must not start a recording
    assert not h.app.recording and h.recorder.started == 1
    h.release(held_s=0.1)
    h.press()  # the next real press records
    assert h.app.recording and h.recorder.started == 2


def test_f14_tap_then_caps_lock_locks_without_enter():
    h = Harness()
    h.tap("transcribe_and_send")
    h.press("transcribe")  # the locking tap decides: plain transcribe
    h.release("transcribe", held_s=0.1)
    h.clock.t += 2
    h.press("transcribe")
    h.app.process_pending_jobs()
    assert h.output.inserted == ["Hello world "] and h.output.enters == 0


def test_after_typing_a_cancelled_tap_waits_for_the_job_being_typed():
    cfg = Config()
    cfg.music.restore_audio = "after_typing"
    h = Harness(cfg, clips=[speech_clip(), speech_clip()], results=["one", "two"])
    h.dictate()
    job = h.app._jobs.get_nowait()  # a busy worker has dequeued job 1 but not typed it yet
    h.tap()
    h.tap_timer().fn()
    h.drain_posted()
    assert not h.app.recording
    assert "unmute" not in h.events  # the single tap must not unmute mid-typing
    h.app.process_job(job)
    assert h.events.count("unmute") == 1
    assert h.events.index("unmute") > h.events.index(("insert", "One "))


def test_after_typing_worker_finishing_while_a_tap_is_pending_does_not_unmute():
    cfg = Config()
    cfg.music.restore_audio = "after_typing"
    h = Harness(cfg, clips=[speech_clip(), speech_clip()], results=["one", "two"])
    h.dictate()
    h.tap()  # still muted (same hold), a second tap is awaited
    h.app.process_pending_jobs()  # the worker finishes job 1 while the tap is pending
    assert "unmute" not in h.events
    h.press()  # locks
    h.release(held_s=0.1)
    h.clock.t += 2
    h.press()  # stop
    assert "unmute" not in h.events
    h.app.process_pending_jobs()
    assert h.events.count("unmute") == 1 and h.events.count("mute") == 1


def test_after_typing_locked_stop_then_worker_unmutes_once():
    cfg = Config()
    cfg.music.restore_audio = "after_typing"
    h = Harness(cfg)
    h.tap()
    h.press()  # locked
    h.release(held_s=0.1)
    h.clock.t += 2
    h.press()  # stop
    assert "unmute" not in h.events
    h.app.process_pending_jobs()
    assert h.events.count("unmute") == 1
    assert h.events.index("unmute") > h.events.index(("insert", "Hello world "))


def test_worker_unmute_cannot_slip_between_mute_and_recording_start():
    """restore_audio = "after_typing": the worker finishing the previous job exactly while a new
    recording is being started (after `_mute()`, before `_recording` is set) must not unmute."""
    cfg = Config()
    cfg.music.restore_audio = "after_typing"
    h = Harness(cfg, clips=[speech_clip(), speech_clip()], results=["one", "two"])
    h.dictate()
    job = h.app._jobs.get_nowait()

    class RacingRecorder:
        device_name = "Dock mic"

        def start(self_inner):
            h.recorder.start()
            h.app.process_job(job)  # the worker finishes right now
            assert "unmute" not in h.events

        def stop(self_inner):
            return h.recorder.stop()

    h.app.recorder = RacingRecorder()
    h.press()
    assert h.app.recording and h.events.count("mute") == 1 and "unmute" not in h.events
    h.release()
    h.app.process_pending_jobs()
    assert h.events.count("unmute") == 1 and h.output.inserted == ["One ", "Two "]


def test_recorder_start_failure_clears_the_starting_flag():
    cfg = Config()
    cfg.music.restore_audio = "after_typing"
    h = Harness(cfg)
    h.recorder.fail_start = True
    h.press()
    assert h.events.count("unmute") == 1
    h.recorder.fail_start = False
    h.dictate()
    h.app.process_pending_jobs()
    assert h.events.count("unmute") == 2  # the flag from the failed start does not block this one


def test_locked_stop_with_toggle_enabled_before_the_owed_key_up():
    h = Harness(clips=[speech_clip(), speech_clip()])
    h.tap()
    h.press()  # locked; key-up owed
    h.app.handle(ToggleEnabled())  # paused
    h.release(held_s=0.1)  # the owed key-up arrives while paused: swallowed, not stuck
    h.app.handle(ToggleEnabled())
    h.press()
    assert h.app.state is State.RECORDING and h.recorder.started == 2


# --------------------------------------------------------------------------- AI tidy-up (SPEC 7a)


class FakeTidier:
    def __init__(self, result: str) -> None:
        self.result = result
        self.seen: list[str] = []

    def tidy(self, text: str) -> str:
        self.seen.append(text)
        return self.result


def test_tidier_rewrites_the_processed_text_and_keeps_the_trailing_space():
    h = Harness(results=["hello um there my friend"])
    h.app.tidier = tidier = FakeTidier("Hello there,\nmy friend")
    h.dictate()
    h.app.process_pending_jobs()
    assert tidier.seen == ["Hello there my friend"]  # after fillers and capitalisation, without the space
    assert h.output.inserted == ["Hello there,\nmy friend "]


def test_tidier_keeps_a_trailing_newline_from_a_voice_command():
    h = Harness(results=["dear team please read this new line"])
    h.app.tidier = tidier = FakeTidier("Dear team,\nplease read this")
    h.dictate()
    h.app.process_pending_jobs()
    assert tidier.seen == ["Dear team please read this"]
    assert h.output.inserted == ["Dear team,\nplease read this\n"]


def test_tidier_is_skipped_when_disabled_or_still_loading():
    cfg = Config()
    cfg.cleanup.enabled = False
    h = Harness(cfg, results=["hello world again today"])
    h.app.tidier = tidier = FakeTidier("changed")
    h.dictate()
    h.app.process_pending_jobs()
    assert tidier.seen == [] and h.output.inserted == ["Hello world again today "]

    loading = Harness(results=["hello world again today"])  # enabled, model not loaded yet
    loading.dictate()
    loading.app.process_pending_jobs()
    assert loading.output.inserted == ["Hello world again today "]


# --------------------------------------------------------------------------- recent transcripts (SPEC 9, 12)


def test_the_last_two_transcripts_are_kept_newest_first():
    h = Harness(clips=[speech_clip(), speech_clip(), speech_clip()], results=["one", "two", "three"])
    for _ in range(2):
        h.dictate()
        h.app.process_pending_jobs()
    h.app.tidier = FakeTidier("Three, tidied")
    h.dictate()
    h.app.process_pending_jobs()
    assert list(h.app.recent) == ["Three, tidied ", "Two "]  # exactly what was typed; the oldest is gone
    assert h.ui.menu_refreshes == 3


def test_a_transcript_that_was_not_pasted_is_kept():
    h = Harness(clips=[speech_clip(), silent_clip(), speech_clip(amplitude=0.02)], results=["lost words", "Thank you."])
    h.output.focus_lost = True
    h.dictate()
    h.app.process_pending_jobs()
    assert list(h.app.recent) == ["Lost words "]
    h.dictate()  # "Nothing heard": nothing to keep
    h.dictate()  # a hallucination out of near-silence is dropped
    h.app.process_pending_jobs()
    assert list(h.app.recent) == ["Lost words "]
    assert h.ui.menu_refreshes == 1


# --------------------------------------------------------------------------- default microphone (SPEC 4)


def test_default_mic_change_reopens_the_microphone_when_idle():
    h = Harness()
    h.app.handle(MicChanged())
    assert h.events == ["rec.reopen"]
    assert h.ui.messages[-1] == "Microphone: Laptop mic"
    assert h.ui.menu_refreshes == 1  # the tray's "Microphone: …" line follows


def test_default_mic_change_waits_for_the_recording_to_end():
    h = Harness()
    h.press()
    h.app.handle(MicChanged())
    assert "rec.reopen" not in h.events  # never mid-recording
    h.release()
    assert h.events.index("rec.reopen") > h.events.index("rec.stop")
    h.app.process_pending_jobs()
    assert h.output.inserted == ["Hello world "]  # the clip recorded before the switch is kept


def test_a_chosen_microphone_is_kept_when_the_default_changes():
    cfg = Config()
    cfg.audio.input_device = "Realtek"
    h = Harness(cfg)
    h.app.handle(MicChanged())
    assert "rec.reopen" not in h.events


def test_a_failed_microphone_switch_is_reported():
    h = Harness()
    h.recorder.fail_reopen = True
    h.app.handle(MicChanged())
    assert h.ui.errors == ["microphone: no microphone"] and "error" in h.ui.sounds
    assert h.ui.menu_refreshes == 1  # the tray line must not keep naming the old one


# --------------------------------------------------------------------------- silence notices (SPEC 4)


def test_silence_notice_names_the_microphone():
    quiet, dead = silent_clip(amplitude=0.004), silent_clip()
    mic = "Headset Microphone (Jabra Link 390)"
    assert silence_notice(quiet, mic) == ("Nothing heard · Headset Microphone (Jabra Link 390)", 2500)
    assert silence_notice(dead, mic) == ("No signal from Headset Microphone (Jabra Link 390)", 3500)
    # a clip the engine found no words in had sound: never "no signal"
    assert silence_notice(speech_clip(amplitude=0.02), mic)[0].startswith("Nothing heard · ")
    # no stream open (closed by a config reload meanwhile): no name to give
    assert silence_notice(quiet, "") == ("Nothing heard", 2500)
    assert silence_notice(dead, "") == ("No signal from the microphone", 3500)


def test_digital_silence_is_reported_as_no_signal():
    h = Harness(clips=[silent_clip()])  # zeros: the headset is switched off
    h.dictate()
    assert h.app.pending_jobs == 0 and h.output.inserted == []
    assert h.ui.messages == ["No signal from Dock mic"] and h.ui.message_ms == [3500]
    assert h.app.state is State.IDLE


def test_nothing_heard_stays_long_enough_to_read_the_microphone():
    h = Harness(clips=[silent_clip(amplitude=0.004), speech_clip(amplitude=0.02)], results=["Thank you."])
    h.dictate()  # discarded as silent
    h.dictate()  # transcribed, the hallucination dropped
    h.app.process_pending_jobs()
    assert h.ui.messages == ["Nothing heard · Dock mic"] * 2 and h.ui.message_ms == [2500, 2500]


def test_the_notice_names_the_microphone_that_recorded_the_clip():
    h = Harness(clips=[silent_clip(amplitude=0.004), speech_clip(amplitude=0.02)], results=["Thank you."])
    h.press()
    h.app.handle(MicChanged())  # applied when the recording ends
    h.release()
    assert h.ui.messages == ["Microphone: Laptop mic", "Nothing heard · Dock mic"]
    h.recorder.device_name = "Dock mic"
    h.dictate()
    h.app.handle(MicChanged())  # while the clip waits to be transcribed
    h.app.process_pending_jobs()
    assert h.ui.messages[-2:] == ["Microphone: Laptop mic", "Nothing heard · Dock mic"]


def test_a_failed_first_load_stays_visible_and_blocks_dictation():
    h = Harness(engine_ready=False)
    h.app.handle(EngineLoading("parakeet", downloading=True))
    h.app.handle(EngineFailed("could not load parakeet: no internet"))
    assert h.app.state is State.FAILED  # not "Loading…" forever
    assert h.ui.errors == ["could not load parakeet: no internet"]
    assert h.ui.states[-1] is State.FAILED
    h.press()
    assert h.recorder.started == 0
    assert h.ui.sounds[-1] == "error"  # not the "busy" tone of a model that is still loading
    assert h.ui.states.count(State.FAILED) == 2  # the failure pill is shown again on the key press
    assert "Loading model…" not in h.ui.messages
    h.app.handle(EngineLoading("parakeet"))  # a retry (a config reload) clears the failure
    assert h.app.state is State.LOADING
    h.app.handle(EngineReady(h.engine))
    assert h.app.state is State.IDLE
