"""Common transcription engine interface (SPEC section 5)."""

from __future__ import annotations

from abc import ABC, abstractmethod

import numpy as np

from ..audio import SAMPLE_RATE


class Engine(ABC):
    name: str = "engine"
    loaded: bool = False  # set by the loader after load() + warm_up()
    cpu_threads: int = 0

    def is_available(self) -> bool:
        """Whether the engine's Python package is installed."""
        return True

    def is_downloaded(self) -> bool:
        """Whether the model files are already on disk (checked without touching the network)."""
        return True

    @abstractmethod
    def load(self) -> None:
        """Load the model (downloads it on first use unless offline)."""

    @abstractmethod
    def transcribe(self, audio: np.ndarray) -> str:
        """Transcribe float32 mono audio at 16 kHz."""

    def warm_up(self) -> None:
        self.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))
