"""Engine construction and the loader that loads the engine in the background and rebuilds
it when a load-time setting (CPU threads, quantization) changes.

VoiceTo ships one engine: NVIDIA Parakeet TDT 0.6B v3 via onnx-asr (SPEC section 5).
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from ..config import QUANTIZATIONS, EngineConfig
from .base import Engine
from .parakeet_engine import ParakeetEngine

log = logging.getLogger(__name__)


def physical_cores() -> int:
    try:
        import psutil

        cores = psutil.cpu_count(logical=False)
    except ImportError:
        cores = None
    return cores or max(1, (os.cpu_count() or 2) // 2)


def make_engine(cfg: EngineConfig, *, hf_cache: Path) -> Engine:
    return ParakeetEngine(
        hf_cache=hf_cache,
        quantization=cfg.parakeet_quantization,
        cpu_threads=cfg.cpu_threads or physical_cores(),
    )


def engines_for_every_precision(cfg: EngineConfig, *, hf_cache: Path) -> list[Engine]:
    """One engine per precision (fp32 and int8), configured otherwise like `cfg`: what the
    installer downloads, and what has to be on disk before the process goes offline so that a
    later precision switch in Settings still works."""
    return [make_engine(replace(cfg, parakeet_quantization=q), hf_cache=hf_cache) for q in QUANTIZATIONS]


def required_models_present(cfg: EngineConfig, *, hf_cache: Path) -> bool:
    """True when the model is on disk in the configured precision (or the engine package is
    not installed, in which case nothing could be downloaded anyway).  The other precision is
    not needed for offline mode: install.ps1 fetches it, and switching to it while it is
    missing reports that clearly (ParakeetEngine.load)."""
    engine = make_engine(cfg, hf_cache=hf_cache)
    return not engine.is_available() or engine.is_downloaded()


class EngineLoader:
    """Owns the engine: builds it on demand, loads it on a background thread (one load at a
    time) and drops it when a config reload changes a load-time parameter, so the next load
    builds a fresh one."""

    def __init__(self, cfg: EngineConfig, *, hf_cache: Path) -> None:
        self.cfg = cfg
        self.hf_cache = hf_cache
        self._engine: Engine | None = None
        self._lock = threading.Lock()  # guards _engine
        self._load_lock = threading.Lock()  # one model load at a time

    def get(self) -> Engine:
        with self._lock:
            if self._engine is None:
                self._engine = make_engine(self.cfg, hf_cache=self.hf_cache)
            return self._engine

    def is_loaded(self) -> bool:
        with self._lock:
            return self._engine is not None and self._engine.loaded

    def reconfigure(self, cfg: EngineConfig) -> None:
        """Apply a reloaded config: a changed load-time parameter (threads, quantization)
        drops the current engine; the caller then loads the fresh one."""
        self.cfg = cfg
        threads = cfg.cpu_threads or physical_cores()
        wanted_quantization = cfg.parakeet_quantization or None
        with self._lock:
            engine = self._engine
            if engine is None:
                return
            if engine.cpu_threads != threads or getattr(engine, "quantization", None) != wanted_quantization:
                self._engine = None

    def load_async(
        self,
        on_ready: Callable[[Engine], None],
        on_error: Callable[[str], None],
    ) -> threading.Thread:
        def work() -> None:
            error: str | None = None
            with self._load_lock:
                engine = self.get()
                try:
                    if not engine.is_available():
                        raise RuntimeError(f"{engine.name} is not installed (run install.ps1)")
                    if not engine.loaded:
                        engine.load()
                        engine.warm_up()
                        engine.loaded = True
                except Exception as exc:  # noqa: BLE001
                    log.exception("could not load engine %s", engine.name)
                    error = f"could not load {engine.name}: {exc}"
            with self._lock:
                current = self._engine is engine
            if not current:  # a reload replaced it meanwhile: neither its success nor its failure counts
                log.info("%s was reconfigured while loading; result discarded", engine.name)
            elif error is not None:
                on_error(error)
            else:
                on_ready(engine)

        thread = threading.Thread(target=work, name="voiceto-load", daemon=True)
        thread.start()
        return thread
