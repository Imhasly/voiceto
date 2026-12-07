"""SPEC section 6 bookkeeping with fake pycaw-shaped sessions."""

from voiceto.config import MusicConfig
from voiceto.mute import SESSION_ACTIVE, NullMuter, SessionMuter, make_muter


class FakeVolume:
    def __init__(self, muted: bool = False, fail_unmute: bool = False) -> None:
        self.muted = muted
        self.fail_unmute = fail_unmute
        self.calls: list[tuple[int, object]] = []

    def GetMute(self) -> int:  # noqa: N802 - pycaw naming
        return int(self.muted)

    def SetMute(self, mute: int, context: object) -> None:  # noqa: N802
        if self.fail_unmute and not mute:
            raise OSError("COM error")
        self.calls.append((mute, context))
        self.muted = bool(mute)


class FakeSession:
    def __init__(self, pid: int, state: int, *, muted: bool = False, fail_unmute: bool = False) -> None:
        self.ProcessId = pid
        self.State = state
        self.SimpleAudioVolume = FakeVolume(muted, fail_unmute)


class BrokenSession:
    ProcessId = 42

    @property
    def State(self) -> int:  # noqa: N802
        raise OSError("session expired")


def test_mutes_only_active_unmuted_foreign_sessions():
    spotify = FakeSession(10, SESSION_ACTIVE)
    chrome_idle = FakeSession(11, 0)
    premuted = FakeSession(12, SESSION_ACTIVE, muted=True)
    own = FakeSession(99, SESSION_ACTIVE)
    system = FakeSession(0, SESSION_ACTIVE)
    sessions = [spotify, chrome_idle, premuted, own, system]
    muter = SessionMuter(lambda: sessions, own_pid=99)

    muter.mute()
    assert muter.held == 1
    assert spotify.SimpleAudioVolume.calls == [(1, None)]
    for untouched in (chrome_idle, premuted, own, system):
        assert untouched.SimpleAudioVolume.calls == []
    assert premuted.SimpleAudioVolume.muted

    muter.unmute()
    assert muter.held == 0
    assert spotify.SimpleAudioVolume.calls == [(1, None), (0, None)]
    assert not spotify.SimpleAudioVolume.muted
    assert premuted.SimpleAudioVolume.muted  # the user's own mute is preserved
    assert chrome_idle.SimpleAudioVolume.calls == []


def test_unmute_restores_exactly_the_sessions_we_muted_even_if_the_list_changed():
    spotify = FakeSession(10, SESSION_ACTIVE)
    sessions = [spotify]
    muter = SessionMuter(lambda: list(sessions), own_pid=99)
    muter.mute()
    newcomer = FakeSession(13, SESSION_ACTIVE)
    sessions.append(newcomer)
    muter.unmute()
    assert spotify.SimpleAudioVolume.calls == [(1, None), (0, None)]
    assert newcomer.SimpleAudioVolume.calls == []


def test_mute_while_held_does_not_re_enumerate():
    calls = []

    def lister():
        calls.append(1)
        return [FakeSession(10, SESSION_ACTIVE)]

    muter = SessionMuter(lister, own_pid=99)
    muter.mute()
    muter.mute()
    assert len(calls) == 1
    muter.unmute()
    muter.unmute()
    muter.mute()
    assert len(calls) == 2


def test_broken_session_is_skipped():
    good = FakeSession(10, SESSION_ACTIVE)
    muter = SessionMuter(lambda: [BrokenSession(), good], own_pid=99)
    muter.mute()
    assert muter.held == 1 and good.SimpleAudioVolume.muted


def test_enumeration_failure_never_raises():
    def lister():
        raise OSError("no audio endpoint")

    muter = SessionMuter(lister, own_pid=99)
    muter.mute()
    assert muter.held == 0
    muter.unmute()


def test_unmute_failure_does_not_stop_the_others():
    bad = FakeSession(10, SESSION_ACTIVE, fail_unmute=True)
    good = FakeSession(11, SESSION_ACTIVE)
    muter = SessionMuter(lambda: [bad, good], own_pid=99)
    muter.mute()
    muter.unmute()
    assert not good.SimpleAudioVolume.muted
    assert muter.held == 0


def test_make_muter_none_mode():
    assert isinstance(make_muter(MusicConfig(music_mode="none")), NullMuter)
