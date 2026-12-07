"""Short start/stop ticks (SPEC section 9), generated once as small WAV files under
%LOCALAPPDATA%\\VoiceTo\\sounds and played with winsound from our own process, so muting
other apps never silences them.  (winsound cannot play SND_MEMORY asynchronously.)"""

from __future__ import annotations

import io
import logging
import sys
import wave
from pathlib import Path

import numpy as np

from .. import paths

log = logging.getLogger(__name__)

TONE_RATE = 22_050


def tone_wav(frequencies: list[float], ms: int, *, volume: float = 0.25, gap_ms: int = 40) -> bytes:
    """A PCM16 WAV of the given tones played in sequence, each `ms` long with a short fade."""
    rate = TONE_RATE
    pieces = []
    gap = np.zeros(int(rate * gap_ms / 1000), dtype=np.float32)
    for i, freq in enumerate(frequencies):
        n = int(rate * ms / 1000)
        t = np.arange(n) / rate
        tone = np.sin(2 * np.pi * freq * t).astype(np.float32) * volume
        fade = min(n // 2, int(rate * 0.005))
        if fade:
            ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
            tone[:fade] *= ramp
            tone[-fade:] *= ramp[::-1]
        if i:
            pieces.append(gap)
        pieces.append(tone)
    samples = np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes((samples * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


SOUND_SPECS: dict[str, tuple[list[float], int]] = {
    "start": ([880.0], 60),
    "stop": ([660.0], 60),
    "warn": ([440.0, 440.0], 90),
    "error": ([220.0], 160),
    "locked": ([330.0, 262.0], 70),
    "busy": ([294.0], 120),  # "cannot start: the model is still loading"
}


def write_sound_files(directory: Path) -> dict[str, Path]:
    """Write (or refresh) one WAV per sound into `directory`; returns name -> path."""
    directory.mkdir(parents=True, exist_ok=True)
    files = {}
    for name, (freqs, ms) in SOUND_SPECS.items():
        path = directory / f"{name}.wav"
        data = tone_wav(freqs, ms)
        if not path.exists() or path.read_bytes() != data:
            path.write_bytes(data)
        files[name] = path
    return files


class Sounds:
    def __init__(self, enabled: bool = True, sound_dir: Path | None = None) -> None:
        self.enabled = enabled and sys.platform == "win32"
        self._dir = sound_dir if sound_dir is not None else paths.data_dir() / "sounds"
        self._files: dict[str, Path] = {}

    def _ensure_files(self) -> None:
        if not self._files:
            self._files = write_sound_files(self._dir)

    def play(self, name: str) -> None:
        if not self.enabled or name not in SOUND_SPECS:
            return
        try:
            import winsound

            self._ensure_files()
            flags = winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT
            winsound.PlaySound(str(self._files[name]), flags)
        except Exception:  # noqa: BLE001
            log.warning("could not play sound %s", name, exc_info=True)
