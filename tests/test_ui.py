import io
import wave

from voiceto.app import State
from voiceto.ui.bridge import UiBridge
from voiceto.ui.sounds import SOUND_SPECS, TONE_RATE, Sounds, tone_wav, write_sound_files
from voiceto.ui.tray import mic_label, recent_label


def test_tone_wav_is_valid_pcm16():
    data = tone_wav([880.0], 60)
    with wave.open(io.BytesIO(data), "rb") as wav:
        assert wav.getnchannels() == 1 and wav.getsampwidth() == 2 and wav.getframerate() == TONE_RATE
        assert wav.getnframes() == int(TONE_RATE * 0.06)
    double = tone_wav([440.0, 440.0], 90, gap_ms=40)
    with wave.open(io.BytesIO(double), "rb") as wav:
        assert wav.getnframes() == 2 * int(TONE_RATE * 0.09) + int(TONE_RATE * 0.04)


def test_sound_files_are_written_once_and_refreshed_if_corrupt(tmp_path):
    files = write_sound_files(tmp_path / "sounds")
    assert set(files) == set(SOUND_SPECS)
    for path in files.values():
        with wave.open(str(path), "rb") as wav:
            assert wav.getnframes() > 0
    stamp = files["start"].stat().st_mtime_ns
    write_sound_files(tmp_path / "sounds")
    assert files["start"].stat().st_mtime_ns == stamp  # unchanged content is not rewritten
    files["start"].write_bytes(b"garbage")
    write_sound_files(tmp_path / "sounds")
    assert files["start"].read_bytes() == tone_wav(*SOUND_SPECS["start"])


def test_disabled_sounds_never_write_or_play(tmp_path):
    sounds = Sounds(enabled=False, sound_dir=tmp_path / "sounds")
    sounds.play("start")
    sounds.play("missing")
    assert not (tmp_path / "sounds").exists()


class FakeOverlay:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def show_listening(self, locked: bool = False) -> None:
        self.calls.append(("listening", locked) if locked else ("listening",))

    def show_transcribing(self) -> None:
        self.calls.append(("transcribing",))

    def show_message(self, text: str, ms) -> None:
        self.calls.append(("message", text, ms))

    def set_level(self, level: float) -> None:
        self.calls.append(("level", level))

    def hide(self) -> None:
        self.calls.append(("hide",))


class FakeTray:
    def __init__(self) -> None:
        self.states: list[tuple[str, str]] = []
        self.refreshes = 0

    def set_state(self, colour: str, title: str) -> None:
        self.states.append((colour, title))

    def refresh_menu(self) -> None:
        self.refreshes += 1


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_bridge_routes_updates_on_drain():
    overlay, tray, clock = FakeOverlay(), FakeTray(), Clock()
    bridge = UiBridge(overlay=overlay, tray=tray, sounds=Sounds(enabled=False), clock=clock)
    bridge.set_state(State.RECORDING)
    bridge.set_level(0.2)
    bridge.set_state(State.TRANSCRIBING)
    bridge.set_state(State.LOADING)
    bridge.set_state(State.IDLE)
    bridge.refresh_menu()
    assert overlay.calls == []  # nothing happens until the main thread drains
    assert bridge.drain() is True
    assert overlay.calls == [
        ("listening",),
        ("level", 0.2),
        ("transcribing",),
        ("message", "Loading model…", None),
        ("hide",),
    ]
    assert [c for c, _ in tray.states] == ["recording", "transcribing", "dim", "idle"]
    assert tray.refreshes == 1


def test_timed_messages_survive_the_return_to_idle():
    """'Nothing heard' / errors / 'Ready: …' are posted right before set_state(IDLE); the
    IDLE hide must not cancel them - the overlay's own timer hides them when they expire."""
    overlay, clock = FakeOverlay(), Clock()
    bridge = UiBridge(overlay=overlay, sounds=Sounds(enabled=False), clock=clock)
    bridge.notify("Nothing heard")
    bridge.set_state(State.IDLE)
    bridge.drain()
    assert overlay.calls == [("message", "Nothing heard", 1500)]
    clock.t = 2.0  # expired: a later IDLE hides normally
    bridge.set_state(State.IDLE)
    bridge.drain()
    assert overlay.calls[-1] == ("hide",)
    # recording pre-empts a live message
    bridge.error("boom")
    bridge.set_state(State.RECORDING)
    bridge.set_state(State.IDLE)
    bridge.drain()
    assert overlay.calls[-3:] == [("message", "Error: boom", 3500), ("listening",), ("hide",)]
    # a persistent message does not block the hide
    bridge.notify("Loading x…", None)
    bridge.set_state(State.IDLE)
    bridge.drain()
    assert overlay.calls[-2:] == [("message", "Loading x…", None), ("hide",)]


def test_locked_recording_is_shown_as_listening_locked():
    overlay, tray = FakeOverlay(), FakeTray()
    bridge = UiBridge(overlay=overlay, tray=tray, sounds=Sounds(enabled=False))
    bridge.set_state(State.RECORDING_LOCKED)
    bridge.set_level(0.3)
    bridge.drain()
    assert overlay.calls == [("listening", True), ("level", 0.3)]
    assert tray.states == [("recording", "VoiceTo – listening (locked)")]


def test_tray_menu_refreshes_when_enabled_toggles():
    tray = FakeTray()
    bridge = UiBridge(tray=tray, sounds=Sounds(enabled=False))
    for state in (State.IDLE, State.RECORDING, State.IDLE):
        bridge.set_state(state)
    bridge.drain()
    assert tray.refreshes == 0
    bridge.set_state(State.DISABLED)
    bridge.set_state(State.DISABLED)
    bridge.drain()
    assert tray.refreshes == 1
    bridge.set_state(State.IDLE)
    bridge.drain()
    assert tray.refreshes == 2


def test_recent_transcript_menu_label():
    assert recent_label("How many invoices are still unpaid? ") == "“How many invoices are still unpaid?”"
    long = recent_label("Dear team,\nplease send the R&D report by Friday afternoon at the latest.\n")
    assert long == "“Dear team, please send the R&&D report by Friday a…”"  # one line, 50 shown, "&" kept


def test_tray_microphone_line():
    assert mic_label("Headset Microphone (Jabra Link 390)") == "Microphone: Headset Microphone (Jabra Link 390)"
    assert mic_label("Desk Mic (Sound & Vision)") == "Microphone: Desk Mic (Sound && Vision)"  # "&" kept
    assert mic_label("") == "Microphone: none"  # no stream open


def test_bridge_quit_and_resilience():
    class BrokenOverlay(FakeOverlay):
        def hide(self) -> None:
            raise RuntimeError("tk gone")

    bridge = UiBridge(overlay=BrokenOverlay(), sounds=Sounds(enabled=False))
    bridge.set_state(State.IDLE)
    bridge.quit()
    bridge.set_state(State.DISABLED)
    assert bridge.drain() is False
    bridge.sound("start")  # no-op with sounds disabled


def test_bridge_runs_callables_on_drain():
    bridge = UiBridge(sounds=Sounds(enabled=False))
    calls = []
    bridge.run_on_main(lambda: calls.append("settings"))
    assert calls == []
    bridge.drain()
    assert calls == ["settings"]


def test_bridge_keeps_a_load_failure_on_screen():
    overlay, tray, clock = FakeOverlay(), FakeTray(), Clock()
    bridge = UiBridge(overlay=overlay, tray=tray, sounds=Sounds(enabled=False), clock=clock)
    bridge.error("could not load parakeet: no internet")
    bridge.set_state(State.FAILED)
    bridge.drain()
    assert overlay.calls == [
        ("message", "Error: could not load parakeet: no internet", 3500),
        ("message", "Error: speech model not loaded", None),  # short enough for the pill; stays
    ]
    assert tray.states[-1] == ("dim", "VoiceTo – could not load parakeet: no internet")  # the reason
    # a timed message (a dock notice) gives way to the failure pill again when it expires
    bridge.notify("Microphone: Realtek", 2500)
    bridge.drain()
    clock.t += 2.6
    bridge.drain()
    assert overlay.calls[-2:] == [
        ("message", "Microphone: Realtek", 2500),
        ("message", "Error: speech model not loaded", None),
    ]
    # pausing and resuming keeps the reason
    bridge.set_state(State.DISABLED)
    bridge.notify("VoiceTo resumed")
    bridge.set_state(State.FAILED)
    bridge.drain()
    assert tray.states[-1] == ("dim", "VoiceTo – could not load parakeet: no internet")
    # a new load attempt clears it
    bridge.set_state(State.LOADING)
    bridge.drain()
    assert tray.states[-1] == ("dim", "VoiceTo – loading model…")
