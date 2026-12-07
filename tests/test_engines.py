import threading
from pathlib import Path

import numpy as np
import pytest

from voiceto.audio import SAMPLE_RATE
from voiceto.config import EngineConfig
from voiceto.engines import (
    EngineLoader,
    engines_for_every_precision,
    make_engine,
    physical_cores,
    required_models_present,
)
from voiceto.engines.base import Engine
from voiceto.engines.parakeet_engine import CHUNK_S, ParakeetEngine, required_files


def touch(directory: Path, *names: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        (directory / name).write_bytes(b"")


def test_parakeet_is_downloaded_needs_the_complete_file_set(tmp_path):
    snapshot = tmp_path / "models--istupakov--parakeet-tdt-0.6b-v3-onnx" / "snapshots" / "x"
    touch(snapshot, "encoder-model.onnx", "decoder_joint-model.onnx", "vocab.txt", "config.json")
    fp32 = ParakeetEngine(hf_cache=tmp_path)
    assert not fp32.is_downloaded()  # the fp32 encoder's weights live in a separate .data file
    touch(snapshot, "encoder-model.onnx.data")
    assert fp32.is_downloaded() and fp32.snapshot_dir() == snapshot
    int8 = ParakeetEngine(hf_cache=tmp_path, quantization="int8")
    assert not int8.is_downloaded()
    touch(snapshot, "encoder-model.int8.onnx", "decoder_joint-model.int8.onnx")
    assert int8.is_downloaded()
    assert required_files(None) == [
        "encoder-model.onnx", "encoder-model.onnx.data", "decoder_joint-model.onnx", "vocab.txt", "config.json",
    ]


def test_make_engine_uses_config(tmp_path):
    engine = make_engine(EngineConfig(cpu_threads=3), hf_cache=tmp_path)
    assert isinstance(engine, ParakeetEngine) and engine.name == "parakeet"
    assert engine.cpu_threads == 3 and engine.quantization is None and engine.hf_cache == tmp_path
    quantised = make_engine(EngineConfig(parakeet_quantization="int8"), hf_cache=tmp_path)
    assert quantised.quantization == "int8"
    assert quantised.cpu_threads == physical_cores() >= 1


def test_required_models_present_checks_the_configured_precision(tmp_path, monkeypatch):
    monkeypatch.setattr(ParakeetEngine, "is_available", lambda self: True)
    assert not required_models_present(EngineConfig(), hf_cache=tmp_path)
    monkeypatch.setattr(ParakeetEngine, "is_downloaded", lambda self: self.quantization is None)  # fp32 only
    assert required_models_present(EngineConfig(), hf_cache=tmp_path)  # offline as soon as the model in use is here
    assert not required_models_present(EngineConfig(parakeet_quantization="int8"), hf_cache=tmp_path)
    both = engines_for_every_precision(EngineConfig(cpu_threads=3), hf_cache=tmp_path)
    assert [e.quantization for e in both] == [None, "int8"] and all(e.cpu_threads == 3 for e in both)
    # a missing package means nothing could be downloaded: offline mode is safe
    monkeypatch.setattr(ParakeetEngine, "is_downloaded", lambda self: False)
    monkeypatch.setattr(ParakeetEngine, "is_available", lambda self: False)
    assert required_models_present(EngineConfig(), hf_cache=tmp_path)


def test_a_missing_precision_offline_says_how_to_get_it(tmp_path, monkeypatch):
    import sys
    import types

    monkeypatch.setitem(sys.modules, "onnx_asr", types.ModuleType("onnx_asr"))
    monkeypatch.setitem(sys.modules, "onnxruntime", types.SimpleNamespace(SessionOptions=object))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    engine = ParakeetEngine(hf_cache=tmp_path, quantization="int8")
    with pytest.raises(RuntimeError, match="int8 model not downloaded; restart VoiceTo with internet"):
        engine.load()


def test_a_missing_model_online_is_left_to_onnx_asr_to_download(tmp_path, monkeypatch):
    import sys
    import types

    calls = []
    monkeypatch.setitem(sys.modules, "onnx_asr", types.SimpleNamespace(load_model=lambda *a, **k: calls.append(k)))
    monkeypatch.setitem(sys.modules, "onnxruntime", types.SimpleNamespace(SessionOptions=object))
    ParakeetEngine(hf_cache=tmp_path, quantization="int8").load()  # HF_HUB_OFFLINE unset (conftest)
    assert calls and calls[0]["path"] is None


class StubEngine(Engine):
    def __init__(self, name: str, fail: bool = False, cpu_threads: int = 2, quantization: str | None = None) -> None:
        self.name = name
        self.fail = fail
        self.cpu_threads = cpu_threads
        self.quantization = quantization
        self.loads = 0
        self.warmed = 0

    def load(self) -> None:
        if self.fail:
            raise RuntimeError("no model")
        self.loads += 1

    def transcribe(self, audio: np.ndarray) -> str:
        self.warmed += 1
        return ""


def test_loader_builds_once_loads_once_and_reports_errors(tmp_path, monkeypatch):
    import voiceto.engines as engines

    made: list[EngineConfig] = []

    def fake_make(cfg, **kwargs):
        made.append(cfg)
        return StubEngine("stub", fail=cfg.parakeet_quantization == "broken", cpu_threads=cfg.cpu_threads)

    monkeypatch.setattr(engines, "make_engine", fake_make)
    loader = EngineLoader(EngineConfig(cpu_threads=2), hf_cache=tmp_path)
    assert loader.get() is loader.get()
    assert len(made) == 1
    assert not loader.is_loaded()

    ready: list[Engine] = []
    errors: list[str] = []
    loader.load_async(ready.append, errors.append).join(5)
    loader.load_async(ready.append, errors.append).join(5)
    assert len(ready) == 2 and ready[0] is ready[1]
    assert ready[0].loads == 1 and ready[0].warmed == 1 and ready[0].loaded
    assert loader.is_loaded()

    loader.reconfigure(EngineConfig(cpu_threads=2, parakeet_quantization="broken"))
    loader.load_async(ready.append, errors.append).join(5)
    assert errors == ["could not load stub: no model"]
    assert not loader.is_loaded()


def test_loader_reports_a_missing_package(tmp_path, monkeypatch):
    import voiceto.engines as engines

    class Missing(StubEngine):
        def is_available(self) -> bool:
            return False

    monkeypatch.setattr(engines, "make_engine", lambda cfg, **kw: Missing("parakeet"))
    loader = EngineLoader(EngineConfig(), hf_cache=tmp_path)
    errors: list[str] = []
    loader.load_async(lambda e: None, errors.append).join(5)
    assert errors == ["could not load parakeet: parakeet is not installed (run install.ps1)"]


def test_loader_discards_a_load_whose_engine_was_reconfigured_away(tmp_path, monkeypatch):
    import voiceto.engines as engines

    started = threading.Event()
    release = threading.Event()

    class SlowEngine(StubEngine):
        def load(self) -> None:
            started.set()
            release.wait(5)
            super().load()

    monkeypatch.setattr(
        engines, "make_engine", lambda cfg, **kw: SlowEngine("parakeet", cpu_threads=cfg.cpu_threads or 8)
    )
    loader = EngineLoader(EngineConfig(cpu_threads=4), hf_cache=tmp_path)
    ready: list[Engine] = []
    thread = loader.load_async(ready.append, lambda m: None)
    assert started.wait(5)
    loader.reconfigure(EngineConfig(cpu_threads=2))  # drops the engine being loaded
    release.set()
    thread.join(5)
    assert ready == []
    assert not loader.is_loaded()  # the fresh engine is unloaded and will be loaded on demand
    assert loader.get().cpu_threads == 2


def test_loader_discards_a_failure_of_an_engine_reconfigured_away(tmp_path, monkeypatch):
    import voiceto.engines as engines

    started = threading.Event()
    release = threading.Event()

    class SlowBroken(StubEngine):
        def load(self) -> None:
            started.set()
            release.wait(5)
            raise RuntimeError("download failed")

    monkeypatch.setattr(engines, "make_engine", lambda cfg, **kw: SlowBroken("parakeet", cpu_threads=cfg.cpu_threads))
    loader = EngineLoader(EngineConfig(cpu_threads=4), hf_cache=tmp_path)
    ready: list[Engine] = []
    errors: list[str] = []
    thread = loader.load_async(ready.append, errors.append)
    assert started.wait(5)
    loader.reconfigure(EngineConfig(cpu_threads=2))
    release.set()
    thread.join(5)
    assert ready == [] and errors == []  # the stale failure is not shown as an error


def test_loader_reconfigure_keeps_or_drops_the_engine(tmp_path):
    loader = EngineLoader(EngineConfig(cpu_threads=4), hf_cache=tmp_path)
    engine = loader.get()
    engine.loaded = True
    loader.reconfigure(EngineConfig(cpu_threads=4))  # nothing load-time changed
    assert loader.get() is engine and loader.is_loaded()
    loader.reconfigure(EngineConfig(cpu_threads=2))
    assert loader.get() is not engine and not loader.is_loaded()
    fresh = loader.get()
    loader.reconfigure(EngineConfig(cpu_threads=2, parakeet_quantization="int8"))
    assert loader.get() is not fresh and loader.get().quantization == "int8"
    loader.reconfigure(EngineConfig(cpu_threads=physical_cores() + 1, parakeet_quantization="int8"))
    explicit = loader.get()
    loader.reconfigure(EngineConfig(cpu_threads=0, parakeet_quantization="int8"))  # auto threads: a change too
    assert loader.get() is not explicit and loader.get().cpu_threads == physical_cores()


def test_loader_loads_are_serialised(tmp_path, monkeypatch):
    import voiceto.engines as engines

    active = {"n": 0, "max": 0}
    lock = threading.Lock()

    class SlowEngine(StubEngine):
        def load(self) -> None:
            with lock:
                active["n"] += 1
                active["max"] = max(active["max"], active["n"])
            threading.Event().wait(0.05)
            with lock:
                active["n"] -= 1
                self.loads += 1

    monkeypatch.setattr(engines, "make_engine", lambda cfg, **kw: SlowEngine("parakeet"))
    loader = EngineLoader(EngineConfig(), hf_cache=tmp_path)
    threads = [loader.load_async(lambda e: None, lambda m: None) for _ in range(3)]
    for t in threads:
        t.join(5)
    assert active["max"] == 1
    assert loader.get().loads == 1  # the later calls found it loaded


class PieceModel:
    """Stands in for onnx-asr: records each piece's length; the second piece is silent."""

    def __init__(self) -> None:
        self.seconds: list[float] = []

    def recognize(self, audio, sample_rate):
        self.seconds.append(len(audio) / sample_rate)
        return "  " if len(self.seconds) == 2 else f" part{len(self.seconds)} "


def test_long_recordings_are_transcribed_in_pieces_cut_at_pauses(tmp_path):
    engine = ParakeetEngine(hf_cache=tmp_path)
    engine._model = model = PieceModel()
    speech, pause = np.full(int(9.5 * SAMPLE_RATE), 0.1, np.float32), np.zeros(SAMPLE_RATE // 2, np.float32)
    audio = np.concatenate([speech, pause] * 12)  # 2 minutes with a pause every 10 s
    text = engine.transcribe(audio)
    assert len(model.seconds) > 2 and all(s <= CHUNK_S for s in model.seconds)
    assert sum(model.seconds) == pytest.approx(120.0)  # every sample transcribed exactly once
    assert text == " ".join(f"part{n}" for n in range(1, len(model.seconds) + 1) if n != 2)  # silent piece adds nothing


def test_a_usual_dictation_is_one_piece(tmp_path):
    engine = ParakeetEngine(hf_cache=tmp_path)
    engine._model = model = PieceModel()
    assert engine.transcribe(np.full(30 * SAMPLE_RATE, 0.1, np.float32)) == "part1"
    assert model.seconds == [30.0]
