from pathlib import Path

import pytest

from tests.conftest import speech_clip
from voiceto import cli, paths
from voiceto.audio import save_wav
from voiceto.config import Config
from voiceto.engines.base import Engine


def test_parse_defaults():
    args = cli.parse_args([])
    assert not args.debug and not args.list_devices and not args.no_tray and not args.no_overlay and not args.keytest
    assert args.transcribe is None and args.benchmark is None and args.config is None


def test_parse_flags_and_paths():
    args = cli.parse_args(
        [
            "--debug", "--no-tray", "--no-overlay", "--keytest", "--list-devices",
            "--transcribe", "a.wav", "--benchmark", "b.wav", "--config", "c.toml",
        ]
    )
    assert args.debug and args.no_tray and args.no_overlay and args.keytest and args.list_devices
    assert args.transcribe == Path("a.wav")
    assert args.benchmark == Path("b.wav")
    assert args.config == Path("c.toml")


def test_unknown_flag_exits():
    with pytest.raises(SystemExit):
        cli.parse_args(["--bogus"])


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.parse_args(["--version"])
    assert exc.value.code == 0
    assert "voiceto 1.0.0" in capsys.readouterr().out


def test_main_reports_config_errors(tmp_path, capsys):
    bad = tmp_path / "bad.toml"
    bad.write_text("[audio]\nmax_record_s = 0\n", encoding="utf-8")
    assert cli.main(["--config", str(bad), "--transcribe", "x.wav"]) == 2
    assert "config error" in capsys.readouterr().err


def test_main_does_not_create_user_config_for_cli_tools(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "transcribe_file", lambda cfg, path: 0)
    assert cli.main(["--transcribe", "x.wav"]) == 0
    assert not paths.config_path().exists()


class StubEngine(Engine):
    name = "stub"

    def __init__(self, text: str) -> None:
        self.text = text
        self.loaded = False

    def load(self) -> None:
        self.loaded = True

    def transcribe(self, audio) -> str:
        assert self.loaded
        return self.text


class StubLoader:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def get(self) -> Engine:
        return self.engine


def test_transcribe_file_prints_processed_text(tmp_path, monkeypatch, capsys):
    wav = tmp_path / "clip.wav"
    save_wav(wav, speech_clip().audio)
    monkeypatch.setattr(cli, "configure_hf_env", lambda cfg: True)
    monkeypatch.setattr(cli, "make_loader", lambda cfg: StubLoader(StubEngine("hello um there")))
    assert cli.transcribe_file(Config(), wav) == 0
    out, err = capsys.readouterr()
    assert out == "Hello there \n"
    assert "stub" in err


def test_benchmark_prints_a_table(tmp_path, monkeypatch, capsys):
    wav = tmp_path / "clip.wav"
    save_wav(wav, speech_clip(2.0).audio)
    monkeypatch.setattr(cli, "configure_hf_env", lambda cfg: True)
    monkeypatch.setattr(cli, "make_loader", lambda cfg: StubLoader(StubEngine("one two three")))
    assert cli.benchmark(Config(), wav) == 0
    out = capsys.readouterr().out
    assert "engine" in out and "RTF" in out and "stub" in out
    assert "One two three" in out


def test_predownload_fetches_both_precisions(monkeypatch, capsys):
    import voiceto.engines as engines

    monkeypatch.setattr(cli, "hf_privacy_env", lambda: None)
    monkeypatch.setattr(cli, "setup_logging", lambda *a, **k: None)
    monkeypatch.setattr(cli, "predownload_cleanup", lambda cfg: True)
    fp32, int8 = StubEngine("x"), StubEngine("y")
    fp32.quantization, int8.quantization = None, "int8"
    monkeypatch.setattr(engines, "engines_for_every_precision", lambda cfg, hf_cache: [fp32, int8])
    assert cli.predownload() == 0 and fp32.loaded and int8.loaded
    out = capsys.readouterr().out
    assert "stub (fp32): ok" in out and "stub (int8): ok" in out

    class Broken(StubEngine):
        def load(self) -> None:
            raise RuntimeError("no disk")

    monkeypatch.setattr(engines, "engines_for_every_precision", lambda cfg, hf_cache: [StubEngine("x"), Broken("y")])
    assert cli.predownload() == 1
    out = capsys.readouterr().out
    assert "stub (fp32): ok" in out and "FAILED: no disk" in out


def test_configure_hf_env_sets_offline_when_models_present(monkeypatch):
    import voiceto.engines as engines

    monkeypatch.setattr(engines, "required_models_present", lambda cfg, hf_cache: True)
    cfg = Config()
    cfg.cleanup.enabled = False
    assert cli.configure_hf_env(cfg) is True
    import os

    assert os.environ["HF_HUB_OFFLINE"] == "1"
    assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"
    assert os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] == "1"


def test_configure_hf_env_overrides_a_user_opt_in_to_telemetry(monkeypatch):
    import voiceto.engines as engines

    monkeypatch.setattr(engines, "required_models_present", lambda cfg, hf_cache: False)
    monkeypatch.setenv("HF_HUB_DISABLE_TELEMETRY", "0")
    cli.configure_hf_env(Config())
    import os

    assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"
    assert "HF_HUB_OFFLINE" not in os.environ


def test_configure_hf_env_respects_privacy_offline(monkeypatch):
    import voiceto.engines as engines

    monkeypatch.setattr(engines, "required_models_present", lambda cfg, hf_cache: False)
    cfg = Config()
    assert cli.configure_hf_env(cfg) is False
    cfg.privacy.offline = True
    assert cli.configure_hf_env(cfg) is True


def test_first_run_opens_the_settings_window_not_notepad(monkeypatch, tmp_path):
    from voiceto.ui.bridge import UiBridge
    from voiceto.ui.sounds import Sounds

    def no_notepad(*args, **kwargs):
        raise AssertionError("Notepad must not be opened on first run")

    monkeypatch.setattr(cli.subprocess, "Popen", no_notepad)
    ui = UiBridge(sounds=Sounds(enabled=False))
    opened = []
    cli.on_first_run(tmp_path / "config.toml", ui, lambda: opened.append(1))
    assert opened == []  # deferred to the tk thread
    ui.drain()
    assert opened == [1]


def test_configure_hf_env_stays_online_until_the_cleanup_model_is_present(monkeypatch, tmp_path):
    import voiceto.cleanup as cleanup
    import voiceto.engines as engines

    monkeypatch.setattr(engines, "required_models_present", lambda cfg, hf_cache: True)
    monkeypatch.setattr(cleanup, "is_available", lambda: True)
    monkeypatch.setattr(cleanup, "model_path", lambda hf_cache: None)
    assert cli.configure_hf_env(Config()) is False  # first run may still download the clean-up model
    monkeypatch.setattr(cleanup, "model_path", lambda hf_cache: tmp_path / "model.gguf")
    assert cli.configure_hf_env(Config()) is True
    monkeypatch.setattr(cleanup, "model_path", lambda hf_cache: None)
    monkeypatch.setattr(cleanup, "is_available", lambda: False)  # not installed: nothing to wait for
    assert cli.configure_hf_env(Config()) is True


def test_predownload_cleanup_loads_the_model_once(monkeypatch, capsys):
    import voiceto.cleanup as cleanup

    loaded = []

    class StubTidier:
        def __init__(self, *, hf_cache, cpu_threads) -> None:
            pass

        def load(self) -> None:
            loaded.append(True)

    monkeypatch.setattr(cleanup, "Tidier", StubTidier)
    monkeypatch.setattr(cleanup, "model_path", lambda hf_cache: None)
    monkeypatch.setattr(cleanup, "is_available", lambda: True)
    assert cli.predownload_cleanup(Config()) is True and loaded == [True]
    assert "downloading -> loading" in capsys.readouterr().out
    monkeypatch.setattr(cleanup, "is_available", lambda: False)
    assert cli.predownload_cleanup(Config()) is False
    cfg = Config()
    cfg.cleanup.enabled = False
    assert cli.predownload_cleanup(cfg) is True and loaded == [True]


def test_configure_hf_env_silences_progress_bars_without_a_console(monkeypatch):
    import os
    import sys

    import voiceto.engines as engines

    monkeypatch.setattr(engines, "required_models_present", lambda cfg, hf_cache: False)
    os.environ.pop("HF_HUB_DISABLE_PROGRESS_BARS", None)  # conftest restores the environment afterwards
    cli.configure_hf_env(Config())
    assert "HF_HUB_DISABLE_PROGRESS_BARS" not in os.environ  # a console run keeps its progress bars
    monkeypatch.setattr(sys, "stderr", None)  # pythonw.exe
    cli.configure_hf_env(Config())
    assert os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] == "1"


def test_predownload_stays_online_to_fetch_both_precisions(monkeypatch, capsys):
    import os

    import voiceto.cleanup as cleanup
    import voiceto.engines as engines

    monkeypatch.setattr(cli, "predownload_cleanup", lambda cfg: True)
    monkeypatch.setattr(cli, "setup_logging", lambda *a, **k: None)
    # everything the app needs is present, so configure_hf_env WOULD go offline here
    monkeypatch.setattr(engines, "required_models_present", lambda cfg, hf_cache: True)
    monkeypatch.setattr(cleanup, "is_available", lambda: False)
    monkeypatch.setattr(engines, "engines_for_every_precision", lambda cfg, hf_cache: [])
    assert cli.predownload() == 0
    assert "HF_HUB_OFFLINE" not in os.environ  # still online: the other precision can be fetched


def test_missing_models_names_what_install_would_still_download(monkeypatch):
    import voiceto.cleanup as cleanup
    from voiceto.engines.parakeet_engine import repo_cache_dir, required_files

    cache = paths.hf_hub_cache()  # conftest points it at an empty folder
    monkeypatch.setattr(cleanup, "is_available", lambda: True)
    assert cli.missing_models() == ["parakeet (fp32)", "parakeet (int8)", "clean-up (Qwen2.5 1.5B)"]

    snapshot = repo_cache_dir(cache) / "snapshots" / "abc"
    snapshot.mkdir(parents=True)
    for name in required_files("int8"):
        (snapshot / name).write_bytes(b"x")
    assert cli.missing_models() == ["parakeet (fp32)", "clean-up (Qwen2.5 1.5B)"]
    for name in required_files(None):
        (snapshot / name).write_bytes(b"x")
    monkeypatch.setattr(cleanup, "model_path", lambda hf_cache: hf_cache / "model.gguf")
    assert cli.missing_models() == []
    monkeypatch.setattr(cleanup, "is_available", lambda: False)  # model there, runtime not installed
    assert cli.missing_models() == ["clean-up (Qwen2.5 1.5B)"]


def test_missing_models_skips_a_disabled_cleanup(monkeypatch):
    import voiceto.cleanup as cleanup

    monkeypatch.setattr(cleanup, "is_available", lambda: False)
    paths.config_path().parent.mkdir(parents=True, exist_ok=True)
    paths.config_path().write_text("[cleanup]\nenabled = false\n", encoding="utf-8")
    assert cli.missing_models() == ["parakeet (fp32)", "parakeet (int8)"]
