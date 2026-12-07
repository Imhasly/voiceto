"""Output path with the Win32 layer stubbed out (runs on any OS)."""

import pytest

from voiceto import output, win32
from voiceto.config import OutputConfig
from voiceto.output import FocusLost


class FakeWin:
    def __init__(self) -> None:
        self.keys: list[list[int]] = []
        self.typed: list[str] = []
        self.clipboard: str | None = "previous"  # None models non-text content
        self.empty = False
        self.writes: list[tuple[str, bool]] = []
        self.foreground = 100
        self.restorable = True
        self.restores: list[int] = []


@pytest.fixture
def fake(monkeypatch):
    state = FakeWin()

    def set_text(text, *, private=True):
        state.writes.append((text, private))
        state.clipboard = text
        state.empty = not text

    def has_text():
        return state.clipboard is not None and not state.empty

    def restore(hwnd):
        state.restores.append(hwnd)
        if state.restorable:
            state.foreground = hwnd
        return state.foreground == hwnd

    monkeypatch.setattr(win32, "send_keys", lambda vks: state.keys.append(list(vks)), raising=False)
    monkeypatch.setattr(win32, "send_unicode", lambda text: state.typed.append(text), raising=False)
    monkeypatch.setattr(win32, "clipboard_has_text", has_text, raising=False)
    monkeypatch.setattr(win32, "clipboard_is_empty", lambda: state.empty, raising=False)
    monkeypatch.setattr(win32, "clipboard_get_text", lambda: state.clipboard, raising=False)
    monkeypatch.setattr(win32, "clipboard_set_text", set_text, raising=False)
    monkeypatch.setattr(win32, "foreground_window", lambda: state.foreground, raising=False)
    monkeypatch.setattr(win32, "restore_foreground", restore, raising=False)
    return state


RESTORE = OutputConfig(keep_on_clipboard=False)


def test_paste_mode_keeps_the_transcript_on_the_clipboard_by_default(fake):
    sleeps = []
    out = output.KeyOutput(OutputConfig(), sleep=sleeps.append)
    out.insert("Hello ")
    assert fake.writes == [("Hello ", False)]  # Win+V history allowed (never the cloud); nothing restored
    assert fake.keys == [[win32.VK_CONTROL, 0x56]]
    assert sleeps == [0.4]  # the same pause before an Enter can follow
    assert fake.clipboard == "Hello "  # a paste that landed nowhere is one Ctrl+V away


def test_paste_mode_sets_clipboard_pastes_and_restores(fake):
    sleeps = []
    out = output.KeyOutput(RESTORE, sleep=sleeps.append)
    out.insert("Hello ")
    assert fake.writes == [("Hello ", True), ("previous", True)]  # transcript kept out of Win+V history
    assert fake.keys == [[win32.VK_CONTROL, 0x56]]
    assert sleeps == [0.4]
    assert fake.clipboard == "previous"


def test_paste_mode_does_not_restore_non_text_clipboard(fake):
    fake.clipboard = None  # e.g. an image
    out = output.KeyOutput(RESTORE, sleep=lambda s: None)
    out.insert("Hello ")
    assert fake.writes == [("Hello ", True)]
    assert fake.clipboard == "Hello "


def test_paste_mode_restores_an_empty_clipboard(fake):
    fake.clipboard = ""
    fake.empty = True
    out = output.KeyOutput(RESTORE, sleep=lambda s: None)
    out.insert("Hello ")
    assert fake.writes == [("Hello ", True), ("", True)]
    assert fake.empty


def test_restore_failure_is_logged_not_raised(fake, monkeypatch, caplog):
    calls = {"n": 0}

    def flaky(text, *, private=True):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("clipboard busy")

    monkeypatch.setattr(win32, "clipboard_set_text", flaky, raising=False)
    output.KeyOutput(RESTORE, sleep=lambda s: None).insert("x")
    assert "could not restore the clipboard" in caplog.text


def test_custom_paste_shortcut(fake):
    out = output.KeyOutput(OutputConfig(paste_shortcut="ctrl+shift+v", paste_restore_ms=0), sleep=lambda s: None)
    out.insert("x")
    assert fake.keys == [[win32.VK_CONTROL, win32.VK_SHIFT, 0x56]]


def test_type_mode_never_touches_the_clipboard(fake):
    out = output.KeyOutput(OutputConfig(output_mode="type"))
    out.insert("Hello\nworld ")
    assert fake.typed == ["Hello\nworld "]
    assert fake.keys == [] and fake.writes == []


def test_empty_text_is_a_no_op(fake):
    output.KeyOutput(OutputConfig()).insert("")
    assert fake.keys == [] and fake.writes == []


def test_send_enter(fake):
    output.KeyOutput(OutputConfig()).send_enter()
    assert fake.keys == [[win32.VK_RETURN]]


def test_configure_rebuilds_shortcut(fake):
    out = output.KeyOutput(OutputConfig())
    out.configure(OutputConfig(output_mode="type"))
    out.insert("a")
    assert fake.typed == ["a"]


# ---------------------------------------------------------------- focus handling


def test_target_still_focused_needs_no_restore(fake):
    out = output.KeyOutput(OutputConfig(), sleep=lambda s: None)
    out.insert("Hello ", target=100)
    assert fake.restores == []
    assert fake.keys == [[win32.VK_CONTROL, 0x56]]


def test_focus_is_restored_before_pasting(fake):
    fake.foreground = 200  # a notification took the foreground during the hold
    out = output.KeyOutput(OutputConfig(), sleep=lambda s: None)
    out.insert("Hello ", target=100)
    assert fake.restores == [100]
    assert fake.foreground == 100
    assert fake.keys == [[win32.VK_CONTROL, 0x56]]
    assert fake.writes[0] == ("Hello ", False)


@pytest.mark.parametrize("keep", [True, False])
def test_unrestorable_focus_leaves_the_text_on_the_clipboard_and_raises(fake, keep):
    fake.foreground = 200
    fake.restorable = False
    out = output.KeyOutput(OutputConfig(keep_on_clipboard=keep), sleep=lambda s: None)
    with pytest.raises(FocusLost):
        out.insert("Hello ", target=100)
    assert fake.keys == []  # nothing pasted into the wrong window
    assert fake.writes == [("Hello ", not keep)]  # but the transcript is available to paste by hand
    assert fake.clipboard == "Hello "


def test_type_mode_also_checks_focus(fake):
    fake.foreground = 200
    fake.restorable = False
    out = output.KeyOutput(OutputConfig(output_mode="type"))
    with pytest.raises(FocusLost):
        out.insert("Hello ", target=100)
    assert fake.typed == [] and fake.clipboard == "Hello "


def test_send_enter_checks_focus_and_never_sends_to_the_wrong_window(fake):
    fake.foreground = 200
    out = output.KeyOutput(OutputConfig())
    out.send_enter(target=100)
    assert fake.restores == [100] and fake.keys == [[win32.VK_RETURN]]
    fake.foreground = 300
    fake.restorable = False
    with pytest.raises(FocusLost):
        out.send_enter(target=100)
    assert fake.keys == [[win32.VK_RETURN]]


def test_unknown_target_or_disabled_option_skips_the_check(fake):
    fake.foreground = 200
    fake.restorable = False
    output.KeyOutput(OutputConfig(), sleep=lambda s: None).insert("a", target=0)
    output.KeyOutput(OutputConfig(restore_focus=False), sleep=lambda s: None).insert("b", target=100)
    assert fake.restores == []
    assert len(fake.keys) == 2
