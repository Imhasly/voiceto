"""Audio capture (SPEC section 4): pre-roll ring buffer, clip assembly and silence detection
(pure numpy), WAV helpers for the CLI, and the sounddevice microphone stream."""

from __future__ import annotations

import logging
import threading
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .config import AudioConfig

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
BLOCK_SAMPLES = 320  # 20 ms at 16 kHz
MIN_CLIP_S = 0.4
EDGE_TRIM_S = 0.1  # the key click at either end is ignored for the peak
LOUDEST_WINDOW_S = 0.3
MUTE_LATENCY_S = 0.05  # other apps are still audible this long after key-down
PAUSE_S = 0.25  # split_at_pauses cuts a long recording in the quietest stretch this long
NO_SIGNAL_PEAK = 1e-4  # a peak below this is a dead input, not a quiet room (see is_digital_silence)
PREFERRED_HOSTAPIS = ("MME", "Windows WASAPI")
MME_NAME_CHARS = 31  # the MME host API cuts device names to this length


class RingBuffer:
    """Fixed-capacity float32 buffer holding the most recent samples written."""

    def __init__(self, capacity: int) -> None:
        self.capacity = max(0, int(capacity))
        self._buf = np.zeros(self.capacity, dtype=np.float32)
        self._pos = 0
        self._filled = 0

    def write(self, block: np.ndarray) -> None:
        n = len(block)
        if self.capacity == 0 or n == 0:
            return
        if n >= self.capacity:
            self._buf[:] = block[-self.capacity :]
            self._pos = 0
            self._filled = self.capacity
            return
        end = self._pos + n
        if end <= self.capacity:
            self._buf[self._pos : end] = block
        else:
            first = self.capacity - self._pos
            self._buf[self._pos :] = block[:first]
            self._buf[: n - first] = block[first:]
        self._pos = end % self.capacity
        self._filled = min(self.capacity, self._filled + n)

    def read_all(self) -> np.ndarray:
        """Oldest to newest, at most `capacity` samples."""
        if self._filled < self.capacity:
            return self._buf[: self._filled].copy()
        return np.concatenate([self._buf[self._pos :], self._buf[: self._pos]])

    def clear(self) -> None:
        self._pos = 0
        self._filled = 0


class CaptureBuffer:
    """Keeps `preroll` samples while idle; while recording appends every block to a list.

    `feed` is called from the audio callback thread, `start`/`stop` from the app thread.
    """

    def __init__(self, preroll_samples: int) -> None:
        self._ring = RingBuffer(preroll_samples)
        self._blocks: list[np.ndarray] = []
        self._recording = False
        self._recorded = 0
        self._preroll = 0
        self._lock = threading.Lock()

    @property
    def recording(self) -> bool:
        return self._recording

    @property
    def recorded_samples(self) -> int:
        return self._recorded

    @property
    def preroll_samples(self) -> int:
        """Pre-roll samples at the start of the current (or last) clip."""
        return self._preroll

    def feed(self, block: np.ndarray) -> None:
        block = np.asarray(block, dtype=np.float32).reshape(-1)
        with self._lock:
            if self._recording:
                self._blocks.append(block.copy())
                self._recorded += len(block)
            else:
                self._ring.write(block)

    def start(self) -> None:
        with self._lock:
            pre = self._ring.read_all()
            self._blocks = [pre] if len(pre) else []
            self._recorded = len(pre)
            self._preroll = len(pre)
            self._recording = True

    def stop(self) -> np.ndarray:
        with self._lock:
            self._recording = False
            blocks, self._blocks = self._blocks, []
            self._ring.clear()
        if not blocks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(blocks)


@dataclass(frozen=True)
class Clip:
    """`audio` is the whole recording (pre-roll included: the engine gets it all).  The
    level figures are measured on the samples after key-down plus the mute latency only,
    because the pre-roll may hold music that was still playing before the mute landed."""

    audio: np.ndarray
    sample_rate: int
    rms: float
    peak: float  # ignoring the first/last 100 ms (the key click)
    loudest_rms: float  # RMS of the loudest 300 ms window
    preroll_samples: int = 0

    @property
    def duration_s(self) -> float:
        return len(self.audio) / self.sample_rate

    @property
    def spoken_s(self) -> float:
        """Seconds captured after key-down (without the pre-roll)."""
        return max(0, len(self.audio) - self.preroll_samples) / self.sample_rate


def rms(audio: np.ndarray) -> float:
    if len(audio) == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))


def peak(audio: np.ndarray) -> float:
    if len(audio) == 0:
        return 0.0
    return float(np.max(np.abs(audio)))


def loudest_window_rms(audio: np.ndarray, sample_rate: int, window_s: float = LOUDEST_WINDOW_S) -> float:
    """Maximum RMS over sliding windows of `window_s` (hop = window / 3)."""
    n = len(audio)
    window = max(1, int(sample_rate * window_s))
    if n <= window:
        return rms(audio)
    hop = max(1, window // 3)
    squares = np.square(audio, dtype=np.float64)
    cumulative = np.concatenate([[0.0], np.cumsum(squares)])
    starts = np.arange(0, n - window + 1, hop)
    sums = cumulative[starts + window] - cumulative[starts]
    return float(np.sqrt(np.max(sums) / window))


def trimmed_peak(audio: np.ndarray, sample_rate: int, trim_s: float = EDGE_TRIM_S) -> float:
    trim = int(sample_rate * trim_s)
    if len(audio) > 4 * trim:
        audio = audio[trim:-trim]
    return peak(audio)


def split_at_pauses(audio: np.ndarray, max_s: float, sample_rate: int = SAMPLE_RATE) -> list[np.ndarray]:
    """Cut a long recording into pieces of at most `max_s` seconds.  Each cut is in the middle
    of the quietest stretch of PAUSE_S in the second half of the piece: a pause between words,
    not the short gap inside one.  Audio up to `max_s` long comes back whole."""
    limit = max(1, int(sample_rate * max_s))
    window = max(1, int(sample_rate * PAUSE_S))
    pieces = []
    start = 0
    while len(audio) - start > limit:
        lo, hi = start + limit // 2, start + limit
        squares = np.square(audio[lo:hi], dtype=np.float64)
        if len(squares) < window:
            cut = hi
        else:
            cumulative = np.concatenate([[0.0], np.cumsum(squares)])
            starts = np.arange(0, len(squares) - window + 1, max(1, window // 5))
            quietest = starts[np.argmin(cumulative[starts + window] - cumulative[starts])]
            cut = lo + int(quietest) + window // 2
        pieces.append(audio[start:cut])
        start = cut
    pieces.append(audio[start:])
    return pieces


def make_clip(audio: np.ndarray, sample_rate: int = SAMPLE_RATE, preroll_samples: int = 0) -> Clip:
    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    preroll = min(preroll_samples, len(audio))
    # Judge the level on what was captured after key-down (and after the mute took effect).
    skip = min(len(audio), preroll + int(sample_rate * MUTE_LATENCY_S)) if preroll else 0
    spoken = audio[skip:]
    return Clip(
        audio=audio,
        sample_rate=sample_rate,
        rms=rms(spoken),
        peak=trimmed_peak(spoken, sample_rate),
        loudest_rms=loudest_window_rms(spoken, sample_rate),
        preroll_samples=preroll,
    )


def is_silent(clip: Clip, cfg: AudioConfig) -> bool:
    """Less than 0.4 s after key-down, or both RMS and peak below the configured thresholds."""
    if clip.spoken_s < MIN_CLIP_S:
        return True
    return clip.rms < cfg.silence_rms and clip.peak < cfg.silence_peak


def is_near_silent(clip: Clip, cfg: AudioConfig) -> bool:
    """Even the loudest 300 ms is quiet: a short, generic transcript is probably a
    hallucination.  (The whole-clip RMS would wrongly flag a short reply inside a long hold.)"""
    return clip.loudest_rms < 2 * cfg.silence_rms


def is_digital_silence(clip: Clip) -> bool:
    """No signal at all, which a quiet room never gives: a headset that is switched off or
    muted delivers zeros.  NO_SIGNAL_PEAK is about 3 steps of a 16-bit converter (-80 dBFS),
    so zeros that picked up rounding in a format conversion still count, while the quietest
    live clips logged (a headset, nobody speaking) peak about ten times higher, at 0.001.
    Needs the 0.4 s after key-down that `is_silent` needs: no samples would also "peak" at 0."""
    return clip.spoken_s >= MIN_CLIP_S and clip.peak < NO_SIGNAL_PEAK


# --------------------------------------------------------------------------- devices


def pick_input_device(devices: list[dict], hostapis: list[dict], spec: str | int) -> int | None:
    """Resolve the `input_device` setting to a sounddevice index (None = default).

    `devices` / `hostapis` are the dict lists from sounddevice.query_devices() and
    query_hostapis().  A name substring that matches several entries prefers the MME and
    WASAPI host APIs over WDM-KS.
    """
    if isinstance(spec, int):
        if 0 <= spec < len(devices) and devices[spec]["max_input_channels"] > 0:
            return spec
        raise ValueError(f"device index {spec} is not an input device")
    needle = spec.strip().lower()
    if not needle:
        return None
    if needle.isdigit():
        return pick_input_device(devices, hostapis, int(needle))
    matches = [d for d in devices if d["max_input_channels"] > 0 and needle in d["name"].lower()]
    if not matches:
        raise ValueError(f"no input device matching {spec!r} (see --list-devices)")

    def rank(device: dict) -> int:
        api = hostapis[device["hostapi"]]["name"]
        return PREFERRED_HOSTAPIS.index(api) if api in PREFERRED_HOSTAPIS else len(PREFERRED_HOSTAPIS)

    return min(matches, key=rank)["index"]


def input_device_choices(devices: list[dict], hostapis: list[dict]) -> list[tuple[str, str]]:
    """(label, `input_device` value) pairs for the Settings window: every MME / WASAPI input
    device by name, MME first.  The value is the device name, which `pick_input_device`
    resolves again at start-up (so a changed device index does not matter)."""
    choices: list[tuple[str, str]] = []
    for api in PREFERRED_HOSTAPIS:
        for device in devices:
            if device["max_input_channels"] <= 0 or hostapis[device["hostapi"]]["name"] != api:
                continue
            entry = (f"{device['name']} ({api})", device["name"])
            if entry not in choices:
                choices.append(entry)
    return choices


def list_input_device_choices() -> list[tuple[str, str]]:
    import sounddevice as sd

    return input_device_choices(list(sd.query_devices()), list(sd.query_hostapis()))


def full_device_name(devices: list[dict], name: str) -> str:
    """The whole name of a microphone whose `name` MME may have cut ("Headset Microphone
    (Jabra Link "): the same microphone's entry under another host API carries it.  `devices`
    is the dict list from sounddevice.query_devices().  When no entry, or more than one
    different name, continues `name`, it comes back as given."""
    if len(name) != MME_NAME_CHARS:
        return name
    whole = {d["name"] for d in devices if d["max_input_channels"] > 0 and d["name"].startswith(name)} - {name}
    return whole.pop() if len(whole) == 1 else name


# --------------------------------------------------------------------------- WAV files


def resample(audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if src_rate == dst_rate or len(audio) == 0:
        return audio.astype(np.float32)
    n_out = int(round(len(audio) * dst_rate / src_rate))
    positions = np.linspace(0, len(audio) - 1, n_out)
    return np.interp(positions, np.arange(len(audio)), audio).astype(np.float32)


def load_wav(path: Path, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Read a PCM WAV file as float32 mono at `sample_rate`."""
    with wave.open(str(path), "rb") as wav:
        channels, width, rate, frames = wav.getparams()[:4]
        raw = wav.readframes(frames)
    if width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif width == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        ints = (b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)) - ((b[:, 2] & 0x80) << 17)
        data = ints.astype(np.float32) / 8388608.0
    elif width == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"unsupported sample width {width}")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return resample(data, rate, sample_rate)


def save_wav(path: Path, audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(audio, -1.0, 1.0)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes((pcm * 32767).astype(np.int16).tobytes())


# --------------------------------------------------------------------------- microphone


def default_input_id() -> str | None:
    """Windows: the endpoint id of the default microphone (capture, multimedia role), or None
    when there is none.  The calling thread must have initialised COM."""
    from pycaw.pycaw import AudioUtilities

    try:
        return str(AudioUtilities.GetMicrophone().GetId())
    except Exception:  # noqa: BLE001 - COMError E_NOTFOUND when no microphone is present
        return None


class DefaultInputWatcher:
    """Reports when the Windows default microphone changes (docking or undocking a laptop,
    plugging in a headset): `poll()` compares the current default with the last one seen and
    calls `on_change()`; the first poll only records it.  A microphone disappearing with none
    left is not a change (there is nothing to switch to); the next one to appear is.
    `start()` polls every `interval_s` on a daemon thread; `probe` is injectable for tests."""

    def __init__(self, on_change: Callable[[], None], *, probe: Callable[[], str | None] | None = None,
                 interval_s: float = 2.0) -> None:
        self._on_change = on_change
        self._probe = probe or default_input_id
        self._interval_s = interval_s
        self._last: str | None = None
        self._primed = False
        self._stop = threading.Event()

    def poll(self) -> bool:
        current = self._probe()
        changed = self._primed and current is not None and current != self._last
        self._last, self._primed = current, True
        if changed:
            self._on_change()
        return changed

    def start(self) -> None:
        threading.Thread(target=self._run, name="voiceto-mic-watch", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        from comtypes import CoInitialize

        CoInitialize()
        while True:
            try:
                self.poll()
            except Exception:  # noqa: BLE001 - keep watching
                log.debug("default microphone check failed", exc_info=True)
            if self._stop.wait(self._interval_s):
                return


class MicRecorder:
    """The real recorder: a permanently open 16 kHz mono sounddevice.InputStream."""

    def __init__(self, cfg: AudioConfig, on_level: Callable[[float], None] | None = None) -> None:
        self.cfg = cfg
        self._buffer = CaptureBuffer(int(cfg.preroll_ms * SAMPLE_RATE / 1000))
        self._on_level = on_level
        self._stream = None
        self._device_name = ""
        self._blocks_seen = 0

    @property
    def is_open(self) -> bool:
        return self._stream is not None

    def open(self) -> None:
        import sounddevice as sd

        devices = list(sd.query_devices())
        device = pick_input_device(devices, list(sd.query_hostapis()), self.cfg.input_device)
        self._buffer = CaptureBuffer(int(self.cfg.preroll_ms * SAMPLE_RATE / 1000))
        info = sd.query_devices(device, "input")
        hostapi = sd.query_hostapis(info["hostapi"])["name"]
        log.info("input device: %s (%s)", info["name"], hostapi)
        self._device_name = full_device_name(devices, str(info["name"]))
        extra = sd.WasapiSettings(auto_convert=True) if hostapi == "Windows WASAPI" else None
        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            blocksize=BLOCK_SAMPLES,
            device=device,
            callback=self._callback,
            extra_settings=extra,
        )
        self._stream.start()

    def close(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def reopen(self) -> str:
        """Open the stream again on the current device; returns its name.  PortAudio fixes its
        device list and default at initialisation, so it is restarted in between (the private
        sounddevice functions are the documented way to do that); otherwise "Windows default"
        would stay on a microphone that has gone (a laptop leaving its dock)."""
        import sounddevice as sd

        try:
            self.close()
        except Exception:  # noqa: BLE001 - the old device may have vanished mid-stream
            log.debug("closing the old input stream failed", exc_info=True)
            self._stream = None
        sd._terminate()
        sd._initialize()
        self.open()
        return self.device_name

    @property
    def device_name(self) -> str:
        """The microphone in use by its whole name; "" while no stream is open.  Kept from
        `open()`: the tray menu reads it on another thread, which must not call PortAudio
        while `reopen()` restarts it."""
        return self._device_name if self._stream is not None else ""

    def _callback(self, indata, frames, time_info, status) -> None:  # noqa: ARG002 - PortAudio signature
        if status:
            log.debug("audio stream status: %s", status)
        block = indata[:, 0]
        self._buffer.feed(block)
        self._blocks_seen += 1
        if self._on_level is not None and self._buffer.recording and self._blocks_seen % 3 == 0:
            self._on_level(rms(block))

    def start(self) -> None:
        if self._stream is None:
            raise RuntimeError("microphone stream is not open")
        self._buffer.start()

    def stop(self) -> Clip:
        return make_clip(self._buffer.stop(), preroll_samples=self._buffer.preroll_samples)
