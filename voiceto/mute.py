"""Muting other applications while recording (SPEC section 6).

`SessionMuter` is pure bookkeeping over pycaw-shaped session objects (`.ProcessId`,
`.State`, `.SimpleAudioVolume.GetMute()` / `.SetMute(mute, None)`); the session lister is
injected so tests use fakes and Windows uses pycaw.  Every COM call is wrapped: a failure
must never block recording.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from collections.abc import Callable, Iterable
from typing import Any

from .config import MusicConfig

log = logging.getLogger(__name__)

SESSION_ACTIVE = 1  # pycaw.constants.AudioSessionState.Active


class SessionMuter:
    def __init__(self, list_sessions: Callable[[], Iterable[Any]], own_pid: int) -> None:
        self._list_sessions = list_sessions
        self._own_pid = own_pid
        self._muted: list[Any] = []
        self._lock = threading.Lock()

    @property
    def held(self) -> int:
        """Number of sessions we are currently keeping muted."""
        return len(self._muted)

    def mute(self) -> None:
        with self._lock:
            if self._muted:
                return
            try:
                sessions = list(self._list_sessions())
            except Exception:  # noqa: BLE001
                log.warning("could not enumerate audio sessions", exc_info=True)
                return
            for session in sessions:
                try:
                    pid = session.ProcessId
                    if pid in (0, self._own_pid):
                        continue
                    if session.State != SESSION_ACTIVE:
                        continue
                    volume = session.SimpleAudioVolume
                    if volume.GetMute():
                        continue
                    volume.SetMute(1, None)
                    self._muted.append(session)
                except Exception:  # noqa: BLE001
                    log.debug("skipping audio session", exc_info=True)
            log.debug("muted %d audio session(s)", len(self._muted))

    def unmute(self) -> None:
        with self._lock:
            sessions, self._muted = self._muted, []
            for session in sessions:
                try:
                    session.SimpleAudioVolume.SetMute(0, None)
                except Exception:  # noqa: BLE001
                    log.warning("could not unmute an audio session", exc_info=True)


class NullMuter:
    def mute(self) -> None:
        pass

    def unmute(self) -> None:
        pass


# --------------------------------------------------------------------------- Windows


_com = threading.local()


def com_initialize() -> None:
    """CoInitializeEx(MTA) the calling thread once (no-op off Windows).

    Called at the top of the app's events thread and worker thread: the events thread mutes
    and the worker may unmute (restore_audio = "after_typing"), so both join the single
    multi-threaded apartment and can share the pycaw session pointers.  `sys.coinit_flags`
    must be set before comtypes is first imported, because comtypes initialises the importing
    thread at import time.  The main thread (tkinter, sounddevice) is left as an STA and must
    never import comtypes.
    """
    if sys.platform != "win32" or getattr(_com, "done", False):
        return
    if not hasattr(sys, "coinit_flags"):
        sys.coinit_flags = 0  # COINIT_MULTITHREADED
    try:
        import comtypes

        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except (ImportError, OSError):
        log.warning("COM initialisation failed on thread %s", threading.current_thread().name, exc_info=True)
    _com.done = True


def pycaw_sessions() -> list[Any]:
    com_initialize()
    from pycaw.utils import AudioUtilities

    return AudioUtilities.GetAllSessions()


class MediaPauser:
    """`music_mode = "pause"`: pause playing media sessions via the Windows media session API
    (winsdk, optional extra) and resume exactly those afterwards."""

    def __init__(self) -> None:
        self._paused: list[Any] = []
        self._lock = threading.Lock()

    def mute(self) -> None:
        import asyncio

        with self._lock:
            if self._paused:
                return
            try:
                self._paused = asyncio.run(self._pause_all())
            except Exception:  # noqa: BLE001
                log.warning("could not pause media sessions", exc_info=True)

    def unmute(self) -> None:
        import asyncio

        with self._lock:
            sessions, self._paused = self._paused, []
            if not sessions:
                return
            try:
                asyncio.run(self._resume(sessions))
            except Exception:  # noqa: BLE001
                log.warning("could not resume media sessions", exc_info=True)

    @staticmethod
    async def _pause_all() -> list[Any]:
        from winsdk.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )
        from winsdk.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
        )

        manager = await Manager.request_async()
        paused = []
        for session in manager.get_sessions():
            info = session.get_playback_info()
            if info is not None and info.playback_status == Status.PLAYING:
                if await session.try_pause_async():
                    paused.append(session)
        return paused

    @staticmethod
    async def _resume(sessions: list[Any]) -> None:
        for session in sessions:
            try:
                await session.try_play_async()
            except Exception:  # noqa: BLE001
                log.warning("could not resume a media session", exc_info=True)


def make_muter(cfg: MusicConfig) -> SessionMuter | MediaPauser | NullMuter:
    if cfg.music_mode == "none" or sys.platform != "win32":
        if cfg.music_mode != "none":
            log.warning("music_mode=%r needs Windows; audio will not be muted", cfg.music_mode)
        return NullMuter()
    if cfg.music_mode == "pause":
        return MediaPauser()
    return SessionMuter(pycaw_sessions, os.getpid())
