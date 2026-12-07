"""NVIDIA Parakeet TDT 0.6B v3 via onnx-asr (CPU, fp32 by default)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import numpy as np

from ..audio import SAMPLE_RATE, split_at_pauses
from .base import Engine

log = logging.getLogger(__name__)

MODEL_NAME = "nemo-parakeet-tdt-0.6b-v3"
REPO_ID = "istupakov/parakeet-tdt-0.6b-v3-onnx"
CHUNK_S = 45.0  # longer recordings are transcribed in pieces cut at pauses (see transcribe)


def repo_cache_dir(hf_cache: Path) -> Path:
    return hf_cache / ("models--" + REPO_ID.replace("/", "--"))


def required_files(quantization: str | None) -> list[str]:
    """Every file onnx-asr needs for this model (the fp32 encoder keeps its weights in a
    separate .data file)."""
    if quantization:
        return [
            f"encoder-model.{quantization}.onnx",
            f"decoder_joint-model.{quantization}.onnx",
            "vocab.txt",
            "config.json",
        ]
    return ["encoder-model.onnx", "encoder-model.onnx.data", "decoder_joint-model.onnx", "vocab.txt", "config.json"]


class ParakeetEngine(Engine):
    name = "parakeet"

    def __init__(self, *, hf_cache: Path, quantization: str = "", cpu_threads: int = 0) -> None:
        self.hf_cache = hf_cache
        self.quantization = quantization or None
        self.cpu_threads = cpu_threads
        self._model = None

    def is_available(self) -> bool:
        import importlib.util

        return importlib.util.find_spec("onnx_asr") is not None

    def snapshot_dir(self) -> Path | None:
        """The cached snapshot folder that holds the complete file set, if any."""
        needed = required_files(self.quantization)
        for snapshot in sorted(repo_cache_dir(self.hf_cache).glob("snapshots/*")):
            if all((snapshot / name).is_file() for name in needed):
                return snapshot
        return None

    def is_downloaded(self) -> bool:
        return self.snapshot_dir() is not None

    def load(self) -> None:
        import onnx_asr
        import onnxruntime as rt

        try:
            rt.disable_telemetry_events()
        except AttributeError:
            pass
        options = rt.SessionOptions()
        if self.cpu_threads > 0:
            options.intra_op_num_threads = self.cpu_threads
        snapshot = self.snapshot_dir()  # a local path keeps onnx-asr away from the Hub entirely
        if snapshot is None and os.environ.get("HF_HUB_OFFLINE") == "1":
            precision = self.quantization or "fp32"
            raise RuntimeError(f"{precision} model not downloaded; restart VoiceTo with internet access to fetch it")
        log.info(
            "loading %s (quantization=%s, cpu_threads=%d, local=%s)",
            MODEL_NAME, self.quantization, self.cpu_threads, snapshot is not None,
        )
        self._model = onnx_asr.load_model(
            MODEL_NAME, path=snapshot, quantization=self.quantization, sess_options=options
        )

    def transcribe(self, audio: np.ndarray) -> str:
        """In one pass the model skips whole sentences once a recording runs past about a minute
        (measured: 15 % of the words lost at 2 min) and fails outright past 6 min
        40 s (its 5000-frame position table), so a longer recording is cut at pauses into
        pieces of at most CHUNK_S seconds, transcribed one by one and joined."""
        if self._model is None:
            raise RuntimeError(f"{self.name} is not loaded")
        pieces = split_at_pauses(np.asarray(audio, dtype=np.float32), CHUNK_S)
        if len(pieces) > 1:
            log.info("%.1fs of audio cut at pauses into %d pieces", len(audio) / SAMPLE_RATE, len(pieces))
        texts = (str(self._model.recognize(piece, sample_rate=SAMPLE_RATE)).strip() for piece in pieces)
        return " ".join(text for text in texts if text)
