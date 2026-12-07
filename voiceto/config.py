"""Configuration: dataclasses with built-in defaults, TOML loading, validation, and the
small TOML writer the Settings window uses.

The dataclass defaults mirror `config.default.toml` exactly (a test enforces this), so a
missing or partial user file always yields a complete, valid configuration.
"""

import logging
import shutil
import tomllib
import types
import typing
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from . import hotkeys

log = logging.getLogger(__name__)


class ConfigError(ValueError):
    """Raised for an unreadable, malformed or invalid configuration."""


QUANTIZATIONS = ("", "int8")
HOTKEY_MODES = ("hold", "toggle")
MUSIC_MODES = ("mute", "pause", "none")
RESTORE_MODES = ("on_release", "after_typing")
OUTPUT_MODES = ("paste", "type")


@dataclass
class HotkeysConfig:
    transcribe: str = "caps lock"
    send: str = "f13"
    transcribe_and_send: str = "f14"
    toggle_enabled: str = "ctrl+alt+v"
    mode: str = "hold"
    min_hold_ms: int = 250
    lock_on_double_tap: bool = True
    double_tap_ms: int = 400


@dataclass
class AudioConfig:
    input_device: str | int = ""
    preroll_ms: int = 300
    max_record_s: float = 600
    silence_rms: float = 0.01
    silence_peak: float = 0.03


@dataclass
class EngineConfig:
    cpu_threads: int = 0
    parakeet_quantization: str = ""


# Keys of earlier builds (the Whisper engine and its vocabulary hint) that an existing
# config.toml may still carry: ignored with a warning instead of failing the load.
OBSOLETE_KEYS: dict[str, frozenset[str]] = {
    "engine": frozenset({"engine", "model", "language", "beam_size", "choices"}),
    "text": frozenset({"vocabulary"}),
}


@dataclass
class MusicConfig:
    music_mode: str = "mute"
    restore_audio: str = "on_release"


@dataclass
class TextConfig:
    remove_fillers: bool = True
    voice_commands: bool = True
    auto_capitalise: bool = True
    append_space: bool = True
    end_marks: list[str] = field(default_factory=lambda: ["full stop", "question mark"])
    replacements: dict[str, str] = field(
        default_factory=lambda: {
            "Clawed Code": "Claude Code",
            "Cloud Code": "Claude Code",
            "Clod Code": "Claude Code",
            "Claude code": "Claude Code",
            "Clawed Desktop": "Claude Desktop",
            "Cloud Desktop": "Claude Desktop",
            "Claude desktop": "Claude Desktop",
            "Clawed": "Claude",
            "Clod": "Claude",
            "WhatsAup": "WhatsApp",
            "Chat GPT": "ChatGPT",
            "GPT-40": "GPT-4o",
            "Groc": "Grok",
            "Grock": "Grok",
            "XAI": "xAI",
            "Git Hub": "GitHub",
            "GitHub co-pilot": "GitHub Copilot",
            "Deep Seek": "DeepSeek",
            "Quen": "Qwen",
            "Kwen": "Qwen",
            "Notebook LM": "NotebookLM",
            "Whisper Flow": "Wispr Flow",
            "Whisperflow": "Wispr Flow",
            "Olama": "Ollama",
            "Lang Chain": "LangChain",
            "Langchain": "LangChain",
            "Envidia": "NVIDIA",
            "Stable diffusion": "Stable Diffusion",
            "gonna": "going to",
        }
    )


@dataclass
class CleanupConfig:
    enabled: bool = True


@dataclass
class OutputConfig:
    output_mode: str = "paste"
    paste_shortcut: str = "ctrl+v"
    keep_on_clipboard: bool = True
    paste_restore_ms: int = 400
    send_delay_ms: int = 150
    restore_focus: bool = True


@dataclass
class UiConfig:
    overlay: bool = True
    sounds: bool = True


@dataclass
class PrivacyConfig:
    offline: bool = False
    save_audio_debug: bool = False
    log_transcripts: bool = False


@dataclass
class Config:
    hotkeys: HotkeysConfig = field(default_factory=HotkeysConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    engine: EngineConfig = field(default_factory=EngineConfig)
    music: MusicConfig = field(default_factory=MusicConfig)
    text: TextConfig = field(default_factory=TextConfig)
    cleanup: CleanupConfig = field(default_factory=CleanupConfig)
    output: OutputConfig = field(default_factory=OutputConfig)
    ui: UiConfig = field(default_factory=UiConfig)
    privacy: PrivacyConfig = field(default_factory=PrivacyConfig)


# --------------------------------------------------------------------------- loading


def load_config(path: Path | None) -> Config:
    """Load `path` (missing file -> all defaults), merge over the defaults and validate."""
    cfg = Config()
    if path is not None and path.exists():
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError(f"cannot read {path}: {exc}") from exc
        cfg = config_from_dict(data)
    validate(cfg)
    return cfg


def config_from_dict(data: dict[str, Any]) -> Config:
    cfg = Config()
    known = {f.name for f in fields(cfg)}
    for section, values in data.items():
        if section not in known:
            raise ConfigError(f"unknown section [{section}]")
        if not isinstance(values, dict):
            raise ConfigError(f"[{section}] must be a table")
        _merge(getattr(cfg, section), section, values)
    return cfg


def _merge(target: Any, section: str, values: dict[str, Any]) -> None:
    hints = typing.get_type_hints(type(target))
    names = {f.name for f in fields(target)}
    for key, value in values.items():
        if key in OBSOLETE_KEYS.get(section, ()):
            log.warning("[%s] %s is no longer used (VoiceTo runs Parakeet only); ignored", section, key)
            continue
        if key not in names:
            raise ConfigError(f"unknown key '{key}' in [{section}]")
        setattr(target, key, _coerce(f"[{section}] {key}", value, hints[key]))


def _coerce(label: str, value: Any, typ: Any) -> Any:
    origin = typing.get_origin(typ)
    if origin is types.UnionType:
        for member in typing.get_args(typ):
            try:
                return _coerce(label, value, member)
            except ConfigError:
                continue
        raise ConfigError(f"{label}: expected {typ}, got {value!r}")
    if typ is bool:
        if isinstance(value, bool):
            return value
    elif typ is int:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    elif typ is float:
        if isinstance(value, int | float) and not isinstance(value, bool):
            return float(value)
    elif typ is str:
        if isinstance(value, str):
            return value
    elif origin is list:
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            return list(value)
    elif origin is dict:
        if isinstance(value, dict) and all(
            isinstance(k, str) and isinstance(v, str) for k, v in value.items()
        ):
            return dict(value)
    raise ConfigError(f"{label}: expected {typ}, got {value!r}")


# --------------------------------------------------------------------------- validation


def validate(cfg: Config) -> None:
    hk = cfg.hotkeys
    _choice("[hotkeys] mode", hk.mode, HOTKEY_MODES)
    _non_negative("[hotkeys] min_hold_ms", hk.min_hold_ms)
    if hk.double_tap_ms <= 0:
        raise ConfigError("[hotkeys] double_tap_ms must be > 0")
    if not hk.transcribe.strip():
        raise ConfigError("[hotkeys] transcribe must be set")
    seen: dict[hotkeys.KeySpec, str] = {}
    for action in hotkeys.ACTIONS:
        spec = getattr(hk, action)
        if not spec.strip():
            continue
        try:
            key = hotkeys.parse_key(spec)
        except ValueError as exc:
            raise ConfigError(f"[hotkeys] {action} = {spec!r}: {exc}") from exc
        if key in seen:
            raise ConfigError(f"[hotkeys] {action} and {seen[key]} both use {spec!r}")
        seen[key] = action

    au = cfg.audio
    _non_negative("[audio] preroll_ms", au.preroll_ms)
    if au.max_record_s <= 0:
        raise ConfigError("[audio] max_record_s must be > 0")
    _non_negative("[audio] silence_rms", au.silence_rms)
    _non_negative("[audio] silence_peak", au.silence_peak)

    en = cfg.engine
    _non_negative("[engine] cpu_threads", en.cpu_threads)
    _choice("[engine] parakeet_quantization", en.parakeet_quantization, QUANTIZATIONS)

    from . import textproc  # (textproc imports this module; resolved at call time)

    for phrase in cfg.text.end_marks:
        _choice("[text] end_marks entry", phrase, tuple(textproc.END_MARKS))

    _choice("[music] music_mode", cfg.music.music_mode, MUSIC_MODES)
    _choice("[music] restore_audio", cfg.music.restore_audio, RESTORE_MODES)

    out = cfg.output
    _choice("[output] output_mode", out.output_mode, OUTPUT_MODES)
    try:
        shortcut = hotkeys.parse_key(out.paste_shortcut)
    except ValueError as exc:
        raise ConfigError(f"[output] paste_shortcut = {out.paste_shortcut!r}: {exc}") from exc
    if shortcut.vk is None:
        raise ConfigError("[output] paste_shortcut must name a key, not a scan code")
    _non_negative("[output] paste_restore_ms", out.paste_restore_ms)
    _non_negative("[output] send_delay_ms", out.send_delay_ms)


def _choice(label: str, value: str, allowed: tuple[str, ...]) -> None:
    if value not in allowed:
        raise ConfigError(f"{label} must be one of {', '.join(allowed)} (got {value!r})")


def _non_negative(label: str, value: float) -> None:
    if value < 0:
        raise ConfigError(f"{label} must be >= 0")


# --------------------------------------------------------------------------- writing


SECTION_COMMENTS: dict[str, str] = {
    "hotkeys": 'Key names like "caps lock", "f13", "ctrl+alt+v"; raw forms "vk:0x7C" / "scancode:58".',
    "audio": 'Microphone ("" = Windows default, else a name substring or index) and silence detection.',
    "engine": 'NVIDIA Parakeet TDT 0.6B v3 on the CPU: threads (0 = auto), precision ("" = fp32, "int8" = faster).',
    "music": "Other applications' audio while the record key is held.",
    "text": "Transcript clean-up: fillers, voice commands, capitalisation, trailing space.",
    "text.replacements": 'Case-insensitive whole-word replacements: "what it hears" = "what you meant".',
    "cleanup": "AI tidy-up with a local Qwen2.5 1.5B model: lists, greetings, self-corrections (about +1 s).",
    "output": "How the text reaches the focused application.",
    "ui": "Overlay pill and start/stop sounds.",
    "privacy": "Network use and on-disk traces (off = nothing but the log leaves RAM).",
}


def dump_config(cfg: Config) -> str:
    """Serialise `cfg` as TOML (stdlib only; the known schema needs just scalars, lists of
    strings and the str -> str replacements table).  `load` of the result equals `cfg`."""
    lines = ["# VoiceTo configuration (written by the Settings window; README.md explains every key).", ""]
    for section in fields(cfg):
        values = asdict(getattr(cfg, section.name))
        tables = {k: v for k, v in values.items() if isinstance(v, dict)}
        lines += [f"[{section.name}]", f"# {SECTION_COMMENTS[section.name]}"]
        lines += [f"{key} = {_toml_value(value)}" for key, value in values.items() if key not in tables]
        lines.append("")
        for key, table in tables.items():
            name = f"{section.name}.{key}"
            lines += [f"[{name}]", f"# {SECTION_COMMENTS[name]}"]
            lines += [f"{_toml_string(k)} = {_toml_string(v)}" for k, v in table.items()]
            lines.append("")
    return "\n".join(lines)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)  # "120.0", "0.01", "1e-05": all valid TOML floats
    if isinstance(value, str):
        return _toml_string(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_string(v) for v in value) + "]"
    raise TypeError(f"cannot write {value!r} as TOML")


def _toml_string(text: str) -> str:
    out = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 0x20 or ch == "\x7f":
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


# --------------------------------------------------------------------------- first run


def ensure_user_config(path: Path, default_path: Path) -> bool:
    """Copy the shipped defaults to `path` if it does not exist. Returns True when created."""
    if path.exists():
        return False
    if not default_path.exists():
        raise ConfigError(f"default config not found at {default_path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(default_path, path)
    return True
