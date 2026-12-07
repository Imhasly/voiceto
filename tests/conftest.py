"""Shared fixtures: keep every test away from the real %APPDATA% / %LOCALAPPDATA% / HF cache."""

from __future__ import annotations

import os

import numpy as np
import pytest

from voiceto.audio import SAMPLE_RATE, Clip, make_clip


@pytest.fixture(autouse=True)
def restore_environ():
    """Code under test (configure_hf_env, hf_privacy_env) writes os.environ directly."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch, restore_environ):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hfcache"))
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("HF_HOME", raising=False)
    return tmp_path


def speech_clip(seconds: float = 1.0, amplitude: float = 0.1, freq: float = 220.0) -> Clip:
    t = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    return make_clip(np.sin(2 * np.pi * freq * t).astype(np.float32) * amplitude)


def silent_clip(seconds: float = 1.0, amplitude: float = 0.0) -> Clip:
    rng = np.random.default_rng(0)
    return make_clip(rng.uniform(-1, 1, int(SAMPLE_RATE * seconds)).astype(np.float32) * amplitude)
