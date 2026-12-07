import sys
import wave

import numpy as np
import pytest

from tests.conftest import silent_clip, speech_clip
from voiceto.audio import (
    SAMPLE_RATE,
    CaptureBuffer,
    DefaultInputWatcher,
    MicRecorder,
    RingBuffer,
    full_device_name,
    is_digital_silence,
    is_near_silent,
    is_silent,
    load_wav,
    loudest_window_rms,
    make_clip,
    peak,
    pick_input_device,
    resample,
    rms,
    save_wav,
    split_at_pauses,
)
from voiceto.config import AudioConfig


def arr(*values):
    return np.array(values, dtype=np.float32)


def tone(seconds: float, amplitude: float, freq: float = 220.0) -> np.ndarray:
    t = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    return (np.sin(2 * np.pi * freq * t) * amplitude).astype(np.float32)


def noise(seconds: float, amplitude: float) -> np.ndarray:
    rng = np.random.default_rng(1)
    return (rng.uniform(-1, 1, int(SAMPLE_RATE * seconds)) * amplitude).astype(np.float32)


def test_ring_buffer_before_full():
    rb = RingBuffer(10)
    rb.write(arr(1, 2, 3))
    assert rb.read_all().tolist() == [1, 2, 3]


def test_ring_buffer_wraps_and_keeps_newest():
    rb = RingBuffer(5)
    rb.write(arr(1, 2, 3))
    rb.write(arr(4, 5, 6, 7))
    assert rb.read_all().tolist() == [3, 4, 5, 6, 7]
    rb.write(arr(8))
    assert rb.read_all().tolist() == [4, 5, 6, 7, 8]


def test_ring_buffer_oversized_block_and_clear():
    rb = RingBuffer(3)
    rb.write(arr(1, 2, 3, 4, 5, 6, 7, 8, 9, 10))
    assert rb.read_all().tolist() == [8, 9, 10]
    rb.clear()
    assert rb.read_all().tolist() == []


def test_ring_buffer_zero_capacity():
    rb = RingBuffer(0)
    rb.write(arr(1, 2))
    assert rb.read_all().tolist() == []


def test_capture_preroll_then_blocks_then_stop():
    cb = CaptureBuffer(preroll_samples=4)
    cb.feed(arr(1, 2, 3))
    cb.feed(arr(4, 5, 6))
    assert not cb.recording
    cb.start()
    assert cb.recording and cb.recorded_samples == 4 and cb.preroll_samples == 4
    cb.feed(arr(7, 8))
    cb.feed(arr(9))
    assert cb.recorded_samples == 7
    clip = cb.stop()
    assert clip.dtype == np.float32
    assert clip.tolist() == [3, 4, 5, 6, 7, 8, 9]
    assert not cb.recording
    # audio captured during the recording is not replayed as pre-roll of the next clip
    cb.feed(arr(10, 11))
    cb.start()
    assert cb.preroll_samples == 2
    assert cb.stop().tolist() == [10, 11]


def test_capture_stop_without_data_is_empty_float32():
    clip = CaptureBuffer(0).stop()
    assert clip.dtype == np.float32 and len(clip) == 0


def test_rms_and_peak():
    assert rms(np.zeros(0, np.float32)) == 0.0 and peak(np.zeros(0, np.float32)) == 0.0
    clip = speech_clip(1.0, amplitude=0.5)
    assert clip.rms == pytest.approx(0.5 / np.sqrt(2), rel=1e-3)
    assert clip.peak == pytest.approx(0.5, rel=1e-3)
    assert clip.loudest_rms == pytest.approx(clip.rms, rel=1e-2)
    assert clip.duration_s == 1.0 and clip.spoken_s == 1.0


def test_peak_ignores_the_key_click_at_the_edges():
    audio = np.zeros(SAMPLE_RATE, np.float32)
    audio[:400] = 0.9  # click in the first 25 ms
    audio[-400:] = 0.9
    assert make_clip(audio).peak == 0.0
    audio[8000:8010] = 0.5  # a real peak in the middle survives
    assert make_clip(audio).peak == pytest.approx(0.5)
    short = np.zeros(3000, np.float32)  # < 0.4 s: nothing is trimmed
    short[0] = 0.3
    assert make_clip(short).peak == pytest.approx(0.3)


def test_loudest_window_rms():
    audio = np.concatenate([noise(2.8, 0.003), tone(0.5, 0.04), noise(0.5, 0.003)])
    assert rms(audio) < 0.02
    assert loudest_window_rms(audio, SAMPLE_RATE) == pytest.approx(0.04 / np.sqrt(2), rel=0.05)
    assert loudest_window_rms(tone(0.1, 0.1), SAMPLE_RATE) == pytest.approx(rms(tone(0.1, 0.1)))
    assert loudest_window_rms(np.zeros(0, np.float32), SAMPLE_RATE) == 0.0


def test_silence_rules():
    cfg = AudioConfig()  # silence_rms 0.01, silence_peak 0.03
    assert is_silent(speech_clip(0.3, amplitude=0.5), cfg)  # too short
    assert is_silent(silent_clip(1.0, amplitude=0.0), cfg)
    assert is_silent(silent_clip(1.0, amplitude=0.012), cfg)  # rms ~0.007, peak 0.012: ambient noise
    assert not is_silent(speech_clip(1.0, amplitude=0.1), cfg)
    click = np.zeros(SAMPLE_RATE, np.float32)
    click[8000:8010] = 0.5  # quiet overall but a clear peak
    assert not is_silent(make_clip(click), cfg)


def test_minimum_length_excludes_the_preroll():
    cfg = AudioConfig()
    audio = tone(0.6, 0.1)
    assert not is_silent(make_clip(audio, preroll_samples=0), cfg)
    assert is_silent(make_clip(audio, preroll_samples=int(0.3 * SAMPLE_RATE)), cfg)  # only 0.3 s after key-down
    assert make_clip(audio, preroll_samples=99_999).spoken_s == 0.0


def test_levels_ignore_the_preroll_and_mute_latency():
    cfg = AudioConfig()
    music = tone(0.3, 0.1, freq=440.0)  # captured before the mute landed
    silence = noise(2.5, 0.004)
    whole = np.concatenate([music, silence])
    unaware = make_clip(whole)  # no key-down context: everything counts
    assert not is_silent(unaware, cfg)
    clip = make_clip(whole, preroll_samples=len(music))
    assert len(clip.audio) == len(whole)  # the engine still gets the whole recording
    assert clip.rms < 0.005 and clip.peak < 0.01 and clip.loudest_rms < 0.005
    assert is_silent(clip, cfg) and is_near_silent(clip, cfg)
    # the first 50 ms after the pre-roll (mute latency) are skipped as well
    late = np.concatenate([music, tone(0.04, 0.1, freq=440.0), silence])
    assert make_clip(late, preroll_samples=len(music)).peak < 0.01
    speech = np.concatenate([music, tone(1.0, 0.1)])
    assert not is_silent(make_clip(speech, preroll_samples=len(music)), cfg)


def test_near_silent_uses_the_loudest_window():
    cfg = AudioConfig(silence_rms=0.01)
    assert is_near_silent(speech_clip(1.0, amplitude=0.02), cfg)  # rms 0.014 everywhere
    assert not is_near_silent(speech_clip(1.0, amplitude=0.05), cfg)
    short_reply = make_clip(np.concatenate([noise(2.8, 0.003), tone(0.5, 0.04)]))
    assert short_reply.rms < 0.02  # the whole-clip RMS would wrongly call this near-silent
    assert not is_near_silent(short_reply, cfg)


def test_digital_silence_is_no_signal_not_a_quiet_room():
    cfg = AudioConfig()
    assert is_digital_silence(silent_clip(22.0, amplitude=0.0))  # zeros: the headset is switched off
    assert is_digital_silence(silent_clip(1.0, amplitude=0.00003))  # zeros through a 16-bit conversion
    # a live microphone with nobody speaking: discarded as silent, but there is a signal
    for amplitude in (0.001, 0.006, 0.012):  # the quietest clip logged; a headset turned down; room noise
        clip = silent_clip(1.0, amplitude=amplitude)
        assert is_silent(clip, cfg) and not is_digital_silence(clip)
    assert not is_digital_silence(speech_clip(1.0))
    # under 0.4 s after key-down there is too little to judge (no samples at all also peak at 0)
    assert not is_digital_silence(silent_clip(0.3, amplitude=0.0))
    assert not is_digital_silence(make_clip(np.zeros(SAMPLE_RATE, np.float32), preroll_samples=SAMPLE_RATE))


DEVICES = [
    {"index": 0, "name": "Microsoft Sound Mapper - Input", "hostapi": 0, "max_input_channels": 2},
    {"index": 1, "name": "Microphone Array (Realtek(R) Audio)", "hostapi": 0, "max_input_channels": 2},
    {"index": 2, "name": "Speakers (Realtek(R) Audio)", "hostapi": 0, "max_input_channels": 0},
    {"index": 3, "name": "Microphone Array (Realtek(R) Audio)", "hostapi": 2, "max_input_channels": 2},
    {"index": 4, "name": "Microphone Array (Realtek HD Audio Mic input)", "hostapi": 3, "max_input_channels": 2},
    {"index": 5, "name": "USB Audio Device", "hostapi": 3, "max_input_channels": 1},
]
HOSTAPIS = [{"name": "MME"}, {"name": "Windows DirectSound"}, {"name": "Windows WASAPI"}, {"name": "Windows WDM-KS"}]


def test_pick_input_device():
    assert pick_input_device(DEVICES, HOSTAPIS, "") is None
    assert pick_input_device(DEVICES, HOSTAPIS, "   ") is None
    assert pick_input_device(DEVICES, HOSTAPIS, 3) == 3
    assert pick_input_device(DEVICES, HOSTAPIS, "3") == 3
    assert pick_input_device(DEVICES, HOSTAPIS, "realtek") == 1  # MME preferred over WASAPI and WDM-KS
    assert pick_input_device(DEVICES, HOSTAPIS, "HD Audio") == 4  # only a WDM-KS match
    assert pick_input_device(DEVICES, HOSTAPIS, "usb") == 5
    with pytest.raises(ValueError):
        pick_input_device(DEVICES, HOSTAPIS, "speakers")  # not an input
    with pytest.raises(ValueError):
        pick_input_device(DEVICES, HOSTAPIS, 2)
    with pytest.raises(ValueError):
        pick_input_device(DEVICES, HOSTAPIS, 99)


def mic(name: str, hostapi: int, inputs: int = 1) -> dict:
    return {"name": name, "hostapi": hostapi, "max_input_channels": inputs}


JABRA, REALTEK = "Headset Microphone (Jabra Link 390)", "Microphone Array (Realtek(R) Audio)"
CUT_DEVICES = [  # as Windows lists them: MME (host API 0) cuts every name to 31 characters
    mic("Microsoft Sound Mapper - Input", 0),
    mic(JABRA[:31], 0),
    mic(REALTEK[:31], 0),
    mic(JABRA, 1),
    mic(REALTEK, 1),
    mic(JABRA, 2),
    mic(REALTEK, 2),
    mic("Microphone Array (Realtek HD Audio Mic Array input)", 3),
]


def test_full_device_name_completes_a_name_cut_by_mme():
    assert JABRA[:31] == "Headset Microphone (Jabra Link " and REALTEK[:31] == "Microphone Array (Realtek(R) Au"
    assert full_device_name(CUT_DEVICES, JABRA[:31]) == JABRA
    assert full_device_name(CUT_DEVICES, REALTEK[:31]) == REALTEK  # the WDM-KS entry is named differently
    assert full_device_name(CUT_DEVICES, JABRA) == JABRA  # already whole (a WASAPI device)
    # shorter than MME's limit means not cut: a longer name that starts the same is another microphone
    desk = [mic("Desk Mic", 0), mic("Desk Mic Two", 0), mic("Desk Mic Two", 2)]
    assert full_device_name(desk, "Desk Mic") == "Desk Mic"
    # kept as cut when nothing continues it, only a loudspeaker does, or two microphones do
    one, two = "Boundary Microphone (Meeting Room One)", "Boundary Microphone (Meeting Room Two)"
    cut = one[:31]
    assert cut == two[:31]
    assert full_device_name([mic(cut, 0)], cut) == cut
    assert full_device_name([mic(cut, 0), mic(one, 2, inputs=0)], cut) == cut
    assert full_device_name([mic(cut, 0), mic(cut, 0), mic(one, 2), mic(two, 2)], cut) == cut


class FakeSounddevice:
    """As much of the sounddevice module as MicRecorder uses; the default input is CUT_DEVICES[1]."""

    class InputStream:
        def __init__(self, *, device, **_settings) -> None:
            self.device = device

        def start(self) -> None: ...

        def stop(self) -> None: ...

        def close(self) -> None: ...

    def query_devices(self, device=None, kind=None):
        return CUT_DEVICES if kind is None else CUT_DEVICES[1 if device is None else device]

    def query_hostapis(self, index=None):
        return HOSTAPIS if index is None else HOSTAPIS[index]

    def _terminate(self) -> None: ...

    def _initialize(self) -> None: ...


def test_mic_recorder_gives_its_microphone_the_whole_name(monkeypatch):
    monkeypatch.setitem(sys.modules, "sounddevice", FakeSounddevice())
    recorder = MicRecorder(AudioConfig())
    assert recorder.device_name == ""  # no stream open
    recorder.open()
    assert recorder.device_name == JABRA  # not the "Headset Microphone (Jabra Link " that MME reports
    assert recorder.reopen() == JABRA  # the "Microphone: …" pill after the default changed
    recorder.close()
    assert recorder.device_name == ""


def test_wav_roundtrip(tmp_path):
    clip = speech_clip(0.5, amplitude=0.3)
    path = tmp_path / "clip.wav"
    save_wav(path, clip.audio)
    loaded = load_wav(path)
    assert loaded.dtype == np.float32
    assert len(loaded) == len(clip.audio)
    assert np.max(np.abs(loaded - clip.audio)) < 1e-3


def test_load_wav_stereo_44k_is_downmixed_and_resampled(tmp_path):
    rate, n = 44100, 44100
    t = np.arange(n) / rate
    left = (np.sin(2 * np.pi * 440 * t) * 0.4 * 32767).astype(np.int16)
    right = np.zeros(n, np.int16)
    path = tmp_path / "stereo.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(np.column_stack([left, right]).tobytes())
    audio = load_wav(path)
    assert len(audio) == SAMPLE_RATE
    assert peak(audio) == pytest.approx(0.2, abs=0.02)  # averaged with the silent channel


def test_split_at_pauses_keeps_short_audio_whole():
    audio = tone(3.0, 0.1)
    pieces = split_at_pauses(audio, 5.0)
    assert len(pieces) == 1 and np.array_equal(pieces[0], audio)


def test_split_at_pauses_cuts_long_audio_in_the_pauses():
    # 24 s of "speech": 2.5 s of sound, then half a second of quiet, eight times
    quiet = noise(0.5, 0.001)
    audio = np.concatenate([part for _ in range(8) for part in (tone(2.5, 0.2), quiet)])
    pauses = [(3.0 * i + 2.5, 3.0 * i + 3.0) for i in range(8)]
    pieces = split_at_pauses(audio, 10.0)
    assert len(pieces) > 2
    assert np.array_equal(np.concatenate(pieces), audio)  # nothing lost, nothing repeated
    assert all(len(piece) <= 10 * SAMPLE_RATE for piece in pieces)
    cut = 0
    for piece in pieces[:-1]:
        cut += len(piece)
        assert any(start * SAMPLE_RATE <= cut <= end * SAMPLE_RATE for start, end in pauses), cut / SAMPLE_RATE


def test_resample_lengths():
    assert len(resample(np.zeros(44100, np.float32), 44100, 16000)) == 16000
    assert len(resample(np.zeros(0, np.float32), 44100, 16000)) == 0
    same = np.ones(5, np.float32)
    assert resample(same, 16000, 16000).tolist() == same.tolist()


def test_input_device_choices_lists_mme_and_wasapi_inputs_by_name():
    from voiceto.audio import input_device_choices, pick_input_device

    choices = input_device_choices(DEVICES, HOSTAPIS)
    assert choices == [
        ("Microsoft Sound Mapper - Input (MME)", "Microsoft Sound Mapper - Input"),
        ("Microphone Array (Realtek(R) Audio) (MME)", "Microphone Array (Realtek(R) Audio)"),
        ("Microphone Array (Realtek(R) Audio) (Windows WASAPI)", "Microphone Array (Realtek(R) Audio)"),
    ]
    for _label, value in choices:  # every value resolves again through the normal config path
        assert pick_input_device(DEVICES, HOSTAPIS, value) in (0, 1)


def test_default_input_watcher_reports_changes_after_the_first_look():
    ids = iter(["dock mic", "dock mic", "laptop mic", None, "laptop mic", "dock mic"])
    changes = []
    watcher = DefaultInputWatcher(lambda: changes.append(True), probe=lambda: next(ids))
    # first look only records; a mic vanishing with none left is not a change; its return is
    assert [watcher.poll() for _ in range(6)] == [False, False, True, False, True, True]
    assert len(changes) == 3
