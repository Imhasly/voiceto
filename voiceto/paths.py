"""Well-known directories and files (SPEC sections 5, 9, 12, 13).

Windows layout: config in %APPDATA%\\VoiceTo, data (log, debug WAVs, sounds) in
%LOCALAPPDATA%\\VoiceTo; the Parakeet model lives in the Hugging Face cache (see
`hf_hub_cache`).  On other platforms the XDG-style equivalents are used so the pure-logic
modules and tests work there too.
"""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "VoiceTo"
PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent


def config_dir() -> Path:
    base = os.environ.get("APPDATA")
    if base:
        return Path(base) / APP_NAME
    return Path.home() / ".config" / APP_NAME


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / APP_NAME
    return Path.home() / ".local" / "share" / APP_NAME


def config_path() -> Path:
    return config_dir() / "config.toml"


def default_config_path() -> Path:
    return REPO_DIR / "config.default.toml"


def asset(name: str) -> Path:
    """A file shipped in the repository's assets folder (icons, the logo artwork)."""
    return REPO_DIR / "assets" / name


def icon_path() -> Path:
    """The application icon (window title bars of the Settings window)."""
    return asset("voiceto.ico")


def debug_dir() -> Path:
    return data_dir() / "debug"


def log_path() -> Path:
    return data_dir() / "voiceto.log"


def hf_hub_cache() -> Path:
    """The standard huggingface_hub cache (used by onnx-asr for the Parakeet model)."""
    cache = os.environ.get("HF_HUB_CACHE") or os.environ.get("HUGGINGFACE_HUB_CACHE")
    if cache:
        return Path(cache)
    home = os.environ.get("HF_HOME")
    if home:
        return Path(home) / "hub"
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "huggingface" / "hub"
