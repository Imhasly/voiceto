"""Command-line entry point (SPEC section 13) and the production wiring of every part."""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from . import __version__, paths, textproc
from .config import Config, ConfigError, dump_config, ensure_user_config, load_config
from .log import setup_logging

log = logging.getLogger("voiceto")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="voiceto", description="Local push-to-talk dictation for Windows 11."
    )
    parser.add_argument("--debug", action="store_true", help="verbose logging, also to the console")
    parser.add_argument("--list-devices", action="store_true", help="list audio input devices and exit")
    parser.add_argument("--transcribe", metavar="FILE", type=Path, help="transcribe a WAV file and exit")
    parser.add_argument("--benchmark", metavar="FILE", type=Path, help="time the engine on a WAV file")
    parser.add_argument(
        "--config", metavar="PATH", type=Path, help="config file (default: %%APPDATA%%\\VoiceTo\\config.toml)"
    )
    parser.add_argument("--no-tray", action="store_true", help="run without the tray icon")
    parser.add_argument("--no-overlay", action="store_true", help="run without the overlay pill")
    parser.add_argument(
        "--keytest", action="store_true", help="print raw key events for 15 s to identify keys (no suppression)"
    )
    parser.add_argument("--version", action="version", version=f"voiceto {__version__}")
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    return build_parser().parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.list_devices:
        return list_devices()
    if args.keytest:
        return keytest()

    cfg_path: Path = args.config or paths.config_path()
    first_run = False
    offline_tool = bool(args.transcribe or args.benchmark)
    # Logging first: the config loader's warnings (e.g. obsolete keys) must reach the log file.
    setup_logging(paths.log_path(), debug=args.debug, console=True if offline_tool else None)
    try:
        if args.config is None and not offline_tool:
            first_run = ensure_user_config(cfg_path, paths.default_config_path())
        cfg = load_config(cfg_path)
    except (ConfigError, OSError) as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    if args.transcribe:
        return transcribe_file(cfg, args.transcribe)
    if args.benchmark:
        return benchmark(cfg, args.benchmark)
    return run_app(cfg, cfg_path, args, first_run=first_run)


# --------------------------------------------------------------------------- helpers


def hf_privacy_env() -> None:
    """Privacy settings for huggingface_hub (must run before it is imported)."""
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"  # never send a stored HF token
    os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    os.environ["DO_NOT_TRACK"] = "1"
    if sys.stderr is None:  # pythonw.exe: huggingface_hub's progress bars would write to None and crash
        os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"


def configure_hf_env(cfg: Config) -> bool:
    """Privacy settings, then offline mode once the models this configuration needs are on
    disk (must run before huggingface_hub is imported).  Returns True when forced offline."""
    from . import cleanup
    from .engines import required_models_present

    hf_privacy_env()
    cache = paths.hf_hub_cache()
    cleanup_ready = (
        not cfg.cleanup.enabled or not cleanup.is_available() or cleanup.model_path(cache) is not None
    )
    offline = cfg.privacy.offline or (required_models_present(cfg.engine, hf_cache=cache) and cleanup_ready)
    if offline:
        os.environ["HF_HUB_OFFLINE"] = "1"
    log.info("huggingface offline mode: %s", "on" if offline else "off (a missing model may be downloaded)")
    return offline


def make_loader(cfg: Config):
    from .engines import EngineLoader

    return EngineLoader(cfg.engine, hf_cache=paths.hf_hub_cache())


def open_in_notepad(path: Path) -> None:
    try:
        subprocess.Popen(["notepad.exe", str(path)])
    except OSError:
        log.warning("could not open %s in Notepad", path, exc_info=True)


def on_first_run(cfg_path: Path, ui, open_settings: Callable[[], None]) -> None:
    """The first start opens the Settings window (on the tk thread, once the loop runs)
    instead of the config file in Notepad."""
    log.info("first run: created %s; opening the Settings window", cfg_path)
    ui.run_on_main(open_settings)


def predownload() -> int:
    """Used by install.ps1: download the model in both precisions (and load each once), so
    the app and a later precision switch run offline."""
    from . import engines

    setup_logging(paths.log_path(), console=True)
    cfg = load_config(paths.config_path())
    hf_privacy_env()  # this is the download step: online unless the user forbade all network use
    if cfg.privacy.offline:
        os.environ["HF_HUB_OFFLINE"] = "1"
    failures = 0
    for engine in engines.engines_for_every_precision(cfg.engine, hf_cache=paths.hf_hub_cache()):
        label = f"{engine.name} ({getattr(engine, 'quantization', None) or 'fp32'})"
        if not engine.is_available():
            print(f"{label}: package not installed")
            return 1
        print(f"{label}: {'already present' if engine.is_downloaded() else 'downloading'} -> loading")
        try:
            engine.load()
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"{label}: FAILED: {exc}")
            continue
        print(f"{label}: ok")
    if not predownload_cleanup(cfg):
        failures += 1
    return 1 if failures else 0


def predownload_cleanup(cfg: Config) -> bool:
    """install.ps1: download the AI tidy-up model (if enabled) and load it once."""
    from . import cleanup
    from .engines import physical_cores

    label = f"clean-up ({cleanup.NAME})"
    if not cfg.cleanup.enabled:
        print(f"{label}: disabled in config, skipped")
        return True
    if not cleanup.is_available():
        print(f"{label}: package not installed (pip install -e .[cleanup])")
        return False
    present = cleanup.model_path(paths.hf_hub_cache()) is not None
    print(f"{label}: {'already present' if present else 'downloading'} -> loading")
    try:
        cleanup.Tidier(hf_cache=paths.hf_hub_cache(), cpu_threads=cfg.engine.cpu_threads or physical_cores()).load()
    except Exception as exc:  # noqa: BLE001
        print(f"{label}: FAILED: {exc}")
        return False
    print(f"{label}: ok")
    return True


def missing_models() -> list[str]:
    """The models install.ps1 would still have to download (the clean-up model also when its
    runtime is not installed), named as predownload() prints them; empty when everything is
    in place.  The suite's setup.ps1 asks this to tell a finished install from one that
    stopped part-way."""
    from . import cleanup, engines

    cfg = load_config(paths.config_path())
    cache = paths.hf_hub_cache()
    missing = [
        f"{engine.name} ({getattr(engine, 'quantization', None) or 'fp32'})"
        for engine in engines.engines_for_every_precision(cfg.engine, hf_cache=cache)
        if not engine.is_downloaded()
    ]
    if cfg.cleanup.enabled and (not cleanup.is_available() or cleanup.model_path(cache) is None):
        missing.append(f"clean-up ({cleanup.NAME})")
    return missing


# --------------------------------------------------------------------------- CLI tools


def list_devices() -> int:
    import sounddevice as sd

    print(sd.query_devices())
    try:
        default = sd.query_devices(None, "input")
        print(f"\nDefault input: [{default['index']}] {default['name']}")
    except Exception as exc:  # noqa: BLE001
        print(f"\nNo default input device: {exc}")
    return 0


def keytest(duration_s: float = 15.0) -> int:
    if sys.platform != "win32":
        print("--keytest needs Windows", file=sys.stderr)
        return 2
    from . import win32

    names = {vk: name for name, vk in win32.VK_NAMES.items()}

    def on_event(event: win32.KeyEvent) -> bool:
        name = names.get(event.vk, "?")
        print(
            f"{'down' if event.down else 'up  '}  vk=0x{event.vk:02X} ({event.vk:3d}) "
            f"scan={event.scan:<4d} flags=0x{event.flags:02X}{' injected' if event.injected else ''}"
            f"  name={name!r}  -> use \"vk:0x{event.vk:02X}\" or \"scancode:{event.scan}\"",
            flush=True,
        )
        return False

    hook = win32.KeyboardHook(on_event)
    hook.start()
    print(
        f"Press keys now; listening for {duration_s:.0f} s (nothing is suppressed).\n"
        "Every key code is printed: do not type passwords while this runs.",
        flush=True,
    )
    try:
        time.sleep(duration_s)
    finally:
        hook.stop()
    return 0


def transcribe_file(cfg: Config, path: Path) -> int:
    from .audio import SAMPLE_RATE, load_wav

    audio = load_wav(path)
    configure_hf_env(cfg)
    engine = make_loader(cfg).get()
    if not engine.is_available():
        print(f"{engine.name} is not installed", file=sys.stderr)
        return 2
    started = time.perf_counter()
    engine.load()
    loaded = time.perf_counter()
    raw = engine.transcribe(audio)
    done = time.perf_counter()
    print(textproc.process(raw, cfg.text))
    print(
        f"[{engine.name}: load {loaded - started:.1f}s, {len(audio) / SAMPLE_RATE:.1f}s of audio "
        f"transcribed in {done - loaded:.2f}s]",
        file=sys.stderr,
    )
    return 0


def benchmark(cfg: Config, path: Path) -> int:
    from .audio import SAMPLE_RATE, load_wav

    audio = load_wav(path)
    seconds = len(audio) / SAMPLE_RATE
    configure_hf_env(cfg)
    rows: list[tuple[str, str, str, str, str]] = []
    texts: list[tuple[str, str]] = []
    for engine in (make_loader(cfg).get(),):
        if not engine.is_available():
            rows.append((engine.name, "-", "-", "-", "not installed"))
            continue
        try:
            t0 = time.perf_counter()
            engine.load()
            engine.warm_up()
            t1 = time.perf_counter()
            text = engine.transcribe(audio)
            t2 = time.perf_counter()
            engine.transcribe(audio)
            t3 = time.perf_counter()
            best = min(t2 - t1, t3 - t2)
            rows.append((engine.name, f"{t1 - t0:.1f}", f"{best:.2f}", f"{best / seconds:.3f}", "ok"))
            texts.append((engine.name, textproc.process(text, cfg.text)))
        except Exception as exc:  # noqa: BLE001
            log.exception("benchmark of %s failed", engine.name)
            rows.append((engine.name, "-", "-", "-", f"failed: {exc}"))
    print(f"\nClip: {path} ({seconds:.1f}s)\n")
    header = ("engine", "load s", "transcribe s", "RTF", "status")
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(5)]
    for row in [header, *rows]:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))
    for name, text in texts:
        print(f"\n[{name}]\n{text}")
    return 0


# --------------------------------------------------------------------------- the app


def run_app(cfg: Config, cfg_path: Path, args: argparse.Namespace, *, first_run: bool = False) -> int:
    log.info("VoiceTo %s starting (config %s)", __version__, cfg_path)
    if sys.platform != "win32":
        print("VoiceTo's hotkeys, muting and output need Windows.", file=sys.stderr)
        return 2

    from . import win32
    from .app import (
        App,
        EngineFailed,
        EngineLoading,
        EngineReady,
        HotkeyEvent,
        MicChanged,
        Quit,
        Reconfigure,
        ToggleEnabled,
    )
    from .audio import DefaultInputWatcher, MicRecorder, list_input_device_choices
    from .hotkeys import HotkeyManager
    from .mute import make_muter
    from .output import KeyOutput
    from .ui.bridge import UiBridge
    from .ui.overlay import Overlay
    from .ui.settings import SettingsWindow
    from .ui.sounds import Sounds
    from .ui.tray import Tray, TrayCallbacks

    if not win32.acquire_single_instance():
        log.warning("another VoiceTo instance is running; exiting")
        print("VoiceTo is already running (see the tray icon).", file=sys.stderr)
        return 1

    configure_hf_env(cfg)
    loader = make_loader(cfg)
    sounds = Sounds(cfg.ui.sounds)
    # Draw at native resolution on scaled displays (must precede the first window).
    log.info("DPI awareness: %s", "per-monitor" if win32.set_dpi_aware() else "not set")
    # The tk root always exists (hidden): it hosts the Settings window even with --no-overlay.
    overlay = Overlay(enabled=cfg.ui.overlay and not args.no_overlay, icon=paths.icon_path())
    ui = UiBridge(overlay=overlay, sounds=sounds)
    recorder = MicRecorder(cfg.audio, on_level=ui.set_level)
    app = App(cfg, recorder=recorder, muter=make_muter(cfg.music), output=KeyOutput(cfg.output), ui=ui)
    app.debug_dir = paths.debug_dir() if cfg.privacy.save_audio_debug else None
    hotkeys = HotkeyManager(cfg.hotkeys, post=lambda action, down: app.post(HotkeyEvent(action, down)))
    live = {"cfg": cfg}

    def load_engine() -> None:
        engine = loader.get()
        offline = os.environ.get("HF_HUB_OFFLINE") == "1"  # then a missing model fails, it is not fetched
        app.post(EngineLoading(engine.name, downloading=not offline and not engine.is_downloaded()))
        loader.load_async(
            on_ready=lambda loaded: app.post(EngineReady(loaded)),
            on_error=lambda message: app.post(EngineFailed(message)),
        )

    tidier_loading = threading.Event()

    def load_tidier() -> None:
        """Load the AI tidy-up model in the background once it is enabled; until it is ready,
        dictations are typed as heard."""
        from . import cleanup
        from .engines import physical_cores

        current = live["cfg"]
        if not current.cleanup.enabled or app.tidier is not None or tidier_loading.is_set():
            return
        if not cleanup.is_available():
            log.warning("text clean-up is on but llama-cpp-python is not installed (run install.ps1)")
            return
        tidier_loading.set()

        def work() -> None:
            tidier = cleanup.Tidier(
                hf_cache=paths.hf_hub_cache(), cpu_threads=current.engine.cpu_threads or physical_cores()
            )
            try:
                tidier.load()
                app.tidier = tidier
            except Exception as exc:  # noqa: BLE001
                log.exception("could not load the text clean-up model")
                ui.error(f"clean-up model: {exc}")
            finally:
                tidier_loading.clear()

        threading.Thread(target=work, name="voiceto-cleanup-load", daemon=True).start()

    def reload_config() -> str | None:
        """The tray "Reload config" path; returns the error text when the file is invalid."""
        try:
            new = load_config(cfg_path)
        except ConfigError as exc:
            log.error("config reload failed: %s", exc)
            ui.error(f"config: {exc}")
            ui.sound("error")
            return f"config: {exc}"
        old = live["cfg"]
        live["cfg"] = new
        hotkeys.reload(new.hotkeys)
        loader.reconfigure(new.engine)
        muter = make_muter(new.music) if new.music.music_mode != old.music.music_mode else None
        app.post(Reconfigure(new, output=KeyOutput(new.output), muter=muter))
        app.debug_dir = paths.debug_dir() if new.privacy.save_audio_debug else None
        sounds.enabled = new.ui.sounds
        overlay.enabled = new.ui.overlay and not args.no_overlay
        if not recorder.is_open or new.audio != old.audio:
            recorder.close()
            recorder.cfg = new.audio
            try:
                recorder.open()
            except Exception as exc:  # noqa: BLE001
                log.exception("microphone open failed")
                ui.error(f"microphone: {exc}")
            ui.refresh_menu()  # the tray's "Microphone: …" line
        if not loader.is_loaded():  # threads or precision changed: load the rebuilt engine
            load_engine()
        load_tidier()  # clean-up just switched on
        return None

    def save_settings(new: Config) -> str | None:
        cfg_path.write_text(dump_config(new), encoding="utf-8")
        log.info("settings saved to %s", cfg_path)
        return reload_config()

    def copy_transcript(text: str) -> None:
        """Tray "Copy recent transcript": back on the clipboard, kept out of the Win+V history."""
        win32.clipboard_set_text(text, private=True)
        ui.notify("Copied – press Ctrl+V to paste")

    settings = SettingsWindow(
        overlay.root,
        current=lambda: live["cfg"],
        save=save_settings,
        capture_key=hotkeys.capture_next,
        list_devices=list_input_device_choices,
    )
    if first_run:
        on_first_run(cfg_path, ui, settings.show)

    tray = None
    if not args.no_tray:
        tray = Tray(
            TrayCallbacks(
                is_enabled=lambda: app.enabled,
                microphone=lambda: recorder.device_name,
                on_toggle_enabled=lambda: app.post(ToggleEnabled()),
                on_open_settings=lambda: ui.run_on_main(settings.show),
                on_open_config=lambda: open_in_notepad(cfg_path),
                on_open_log=lambda: open_in_notepad(paths.log_path()),
                on_reload_config=reload_config,
                on_quit=lambda: app.post(Quit()),
                recent=lambda: list(app.recent),
                on_copy=copy_transcript,
            ),
        )
        ui.tray = tray

    app.on_quit = ui.quit
    threads = [
        threading.Thread(target=app.run_events, name="voiceto-events", daemon=True),
        threading.Thread(target=app.run_worker, name="voiceto-worker", daemon=True),
    ]
    for thread in threads:
        thread.start()
    ui.set_state(app.state)
    try:
        recorder.open()
    except Exception as exc:  # noqa: BLE001
        log.exception("microphone open failed")
        ui.error(f"microphone: {exc}")
    mic_watcher = DefaultInputWatcher(on_change=lambda: app.post(MicChanged()))  # dock / undock
    mic_watcher.start()
    load_engine()
    load_tidier()
    try:
        hotkeys.start()
    except OSError as exc:
        log.exception("keyboard hook failed")
        ui.error(f"hotkeys: {exc}")
    if tray is not None:
        tray.start()

    try:
        overlay.run(ui.drain)
    except KeyboardInterrupt:
        log.info("interrupted")
    finally:
        # Each step on its own: a failure must not leave the tray icon, the hook or a muted app behind.
        steps = [
            ("tray", lambda: tray.stop() if tray is not None else None),  # non-daemon threads first
            ("quit", lambda: app.post(Quit())),
            ("events", lambda: threads[0].join(2.0)),
            ("worker", lambda: threads[1].join(15.0)),  # lets a paste in flight restore the clipboard
            ("hook", hotkeys.stop),
            ("mic watch", mic_watcher.stop),
            ("mic", recorder.close),
        ]
        for name, step in steps:
            try:
                step()
            except Exception:  # noqa: BLE001
                log.exception("shutdown step %s failed", name)
        log.info("VoiceTo stopped")
    return 0
