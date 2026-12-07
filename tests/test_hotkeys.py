import pytest

from voiceto import hotkeys, win32
from voiceto.config import HotkeysConfig
from voiceto.hotkeys import (
    Dispatch,
    HotkeyDispatcher,
    HotkeyManager,
    KeySpec,
    bindings_from_config,
    chord_vks,
    parse_key,
)


def test_parse_key_names():
    assert parse_key("caps lock") == KeySpec(vk=0x14)
    assert parse_key("CapsLock") == KeySpec(vk=0x14)
    assert parse_key(" caps_lock ") == KeySpec(vk=0x14)
    assert parse_key("f13") == KeySpec(vk=0x7C)
    assert parse_key("F24") == KeySpec(vk=0x87)
    assert parse_key("scroll lock") == KeySpec(vk=0x91)
    assert parse_key("pause") == KeySpec(vk=0x13)
    assert parse_key("v") == KeySpec(vk=0x56)
    assert parse_key("5") == KeySpec(vk=0x35)
    assert parse_key("numpad 7") == KeySpec(vk=0x67)
    assert parse_key("enter") == KeySpec(vk=0x0D)


def test_parse_raw_forms():
    assert parse_key("vk:0x7C") == KeySpec(vk=0x7C)
    assert parse_key("VK:124") == KeySpec(vk=0x7C)
    assert parse_key("scancode:58") == KeySpec(vk=None, scan=58)


def test_parse_combos():
    assert parse_key("ctrl+alt+v") == KeySpec(vk=0x56, modifiers=frozenset({"ctrl", "alt"}))
    assert parse_key("Control + Shift + F13") == KeySpec(vk=0x7C, modifiers=frozenset({"ctrl", "shift"}))
    assert parse_key("win+scancode:58") == KeySpec(vk=None, scan=58, modifiers=frozenset({"win"}))


@pytest.mark.parametrize(
    "bad", ["", "   ", "+", "ctrl+", "+v", "nosuchkey", "vk:0", "vk:300", "vk:zz", "scancode:-1", "hyper+a"]
)
def test_parse_errors(bad):
    with pytest.raises(ValueError):
        parse_key(bad)


def test_chord_vks():
    assert chord_vks(parse_key("ctrl+v")) == [win32.VK_CONTROL, 0x56]
    assert chord_vks(parse_key("ctrl+shift+v")) == [win32.VK_CONTROL, win32.VK_SHIFT, 0x56]
    assert chord_vks(parse_key("enter")) == [win32.VK_RETURN]
    with pytest.raises(ValueError):
        chord_vks(parse_key("scancode:58"))


def test_bindings_from_config():
    assert set(bindings_from_config(HotkeysConfig())) == {"transcribe", "transcribe_and_send", "send", "toggle_enabled"}
    partial = HotkeysConfig(send="", toggle_enabled=" ")
    assert set(bindings_from_config(partial)) == {"transcribe", "transcribe_and_send"}


def ev(vk: int, down: bool, *, scan: int = 0, flags: int = 0, extra: int = 0) -> win32.KeyEvent:
    return win32.KeyEvent(vk=vk, scan=scan, down=down, flags=flags, extra=extra)


def test_hold_sequence_with_auto_repeat():
    d = HotkeyDispatcher(HotkeysConfig())
    assert d.feed(ev(0x14, True)) == Dispatch("transcribe", True, True)
    assert d.feed(ev(0x14, True)) == Dispatch(None, True, True)  # auto-repeat: swallowed, still suppressed
    assert d.feed(ev(0x14, True)) == Dispatch(None, True, True)
    assert d.feed(ev(0x14, False)) == Dispatch("transcribe", False, True)
    assert d.feed(ev(0x14, True)) == Dispatch("transcribe", True, True)


def test_unrelated_keys_pass_through():
    d = HotkeyDispatcher(HotkeysConfig())
    assert d.feed(ev(0x41, True)) == Dispatch(None, True, False)
    assert d.feed(ev(0x41, False)) == Dispatch(None, False, False)


def test_our_own_injected_input_is_ignored():
    d = HotkeyDispatcher(HotkeysConfig())
    tagged = ev(0x14, True, flags=win32.LLKHF_INJECTED, extra=win32.EXTRA_INFO_TAG)
    assert d.feed(tagged) == Dispatch(None, True, False)
    assert d.feed(ev(0x14, True)) == Dispatch("transcribe", True, True)  # not marked held by the tagged event


def test_foreign_injected_input_is_handled():
    """`keyboard.send('f13')` from another process arrives with LLKHF_INJECTED but no tag."""
    d = HotkeyDispatcher(HotkeysConfig())
    assert d.feed(ev(0x7C, True, flags=win32.LLKHF_INJECTED)) == Dispatch("send", True, True)
    assert d.feed(ev(0x7C, False, flags=win32.LLKHF_INJECTED | win32.LLKHF_UP)) == Dispatch("send", False, True)


def test_scancode_binding_matches_scan_not_vk():
    d = HotkeyDispatcher(HotkeysConfig(transcribe="scancode:58"))
    assert d.feed(ev(0x14, True, scan=58)).action == "transcribe"
    assert d.feed(ev(0x14, False, scan=58)).action == "transcribe"
    assert d.feed(ev(0xFF, True, scan=58)).action == "transcribe"
    assert d.feed(ev(0xFF, False, scan=58)).action == "transcribe"
    assert d.feed(ev(0x14, True, scan=59)) == Dispatch(None, True, False)


def test_combo_requires_modifiers():
    d = HotkeyDispatcher(HotkeysConfig())
    assert d.feed(ev(0x56, True)) == Dispatch(None, True, False)  # plain "v"
    assert d.feed(ev(0x56, False)) == Dispatch(None, False, False)
    assert d.feed(ev(win32.VK_LCONTROL, True)).suppress is False
    assert d.feed(ev(win32.VK_LMENU, True)).suppress is False
    assert d.feed(ev(0x56, True)) == Dispatch("toggle_enabled", True, True)
    assert d.feed(ev(0x56, False)) == Dispatch("toggle_enabled", False, True)
    d.feed(ev(win32.VK_LCONTROL, False))
    d.feed(ev(win32.VK_LMENU, False))
    assert d.feed(ev(0x56, True)) == Dispatch(None, True, False)


def test_combo_modifiers_can_come_from_the_os_probe():
    """Modifiers pressed before VoiceTo started never produced a key-down in our stream."""
    held = {"ctrl", "alt"}
    d = HotkeyDispatcher(HotkeysConfig(), probe_modifiers=lambda: held)
    assert d.feed(ev(0x56, True)) == Dispatch("toggle_enabled", True, True)
    assert d.feed(ev(0x56, False)) == Dispatch("toggle_enabled", False, True)
    held.clear()
    assert d.feed(ev(0x56, True)) == Dispatch(None, True, False)


def test_key_up_without_down_is_suppressed_without_action():
    d = HotkeyDispatcher(HotkeysConfig())
    assert d.feed(ev(0x14, False)) == Dispatch(None, False, True)


def test_second_record_key_is_independent():
    d = HotkeyDispatcher(HotkeysConfig())
    assert d.feed(ev(0x7D, True)) == Dispatch("transcribe_and_send", True, True)
    assert d.feed(ev(0x14, True)) == Dispatch("transcribe", True, True)
    assert d.feed(ev(0x7D, False)) == Dispatch("transcribe_and_send", False, True)
    assert d.feed(ev(0x14, False)) == Dispatch("transcribe", False, True)


def test_reload_carries_held_keys_so_the_key_up_still_stops():
    old = HotkeyDispatcher(HotkeysConfig())
    assert old.feed(ev(0x14, True)).action == "transcribe"
    old.feed(ev(win32.VK_LCONTROL, True))
    new = HotkeyDispatcher(HotkeysConfig(send="f15"), carry_from=old)
    assert new.feed(ev(0x14, False)) == Dispatch("transcribe", False, True)
    assert new.modifiers_down() == {"ctrl"}
    # a held action that no longer exists in the new config is dropped
    old2 = HotkeyDispatcher(HotkeysConfig())
    old2.feed(ev(0x7C, True))
    new2 = HotkeyDispatcher(HotkeysConfig(send=""), carry_from=old2)
    assert new2.feed(ev(0x7C, False)) == Dispatch(None, False, False)


# ---------------------------------------------------------------- HotkeyManager (hook-thread logic)


@pytest.fixture
def caps(monkeypatch):
    state = {"on": False, "taps": 0}
    monkeypatch.setattr(win32, "caps_lock_on", lambda: state["on"], raising=False)
    monkeypatch.setattr(win32, "tap_caps_lock", lambda: state.__setitem__("taps", state["taps"] + 1), raising=False)

    class ImmediateThread:
        def __init__(self, target=None, **kwargs):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(hotkeys.threading, "Thread", ImmediateThread)
    return state


def test_manager_posts_actions_and_reload_keeps_the_hold(caps):
    posted = []
    manager = HotkeyManager(HotkeysConfig(), lambda action, down: posted.append((action, down)), probe_modifiers=set)
    assert manager._on_event(ev(0x14, True)) is True
    manager.reload(HotkeysConfig(send="f15"))
    assert manager._on_event(ev(0x14, False)) is True
    assert posted == [("transcribe", True), ("transcribe", False)]
    assert "transcribe=vk:0x14" in manager.describe() and "send=vk:0x7E" in manager.describe()


def test_manager_restores_caps_lock_when_it_flipped(caps):
    posted = []
    manager = HotkeyManager(HotkeysConfig(), lambda action, down: posted.append(action), probe_modifiers=set)
    manager._on_event(ev(0x14, True))
    manager._on_event(ev(0x14, False))
    assert caps["taps"] == 0
    manager._on_event(ev(0x14, True))
    caps["on"] = True  # the hook was dropped / bypassed and Windows toggled Caps Lock
    manager._on_event(ev(0x14, False))
    assert caps["taps"] == 1
    # while the restore tap is in flight the next key-down keeps the wanted (off) baseline
    manager._on_event(ev(0x14, True))
    caps["on"] = False
    manager._on_event(ev(0x14, False))
    assert caps["taps"] == 1


def test_caps_lock_as_the_record_key_is_kept_off(caps):
    """After a restart the key works normally until VoiceTo starts; a lock switched on then
    could not be switched off any more.  Now the start and every dictation clear it."""
    manager = HotkeyManager(HotkeysConfig(), lambda action, down: None, probe_modifiers=set)
    caps["on"] = True
    manager.clear_caps_lock()  # at start
    assert caps["taps"] == 1
    caps["on"] = True  # still on (say the tap was lost): the next dictation turns it off
    manager._on_event(ev(0x14, True))
    manager._restore_pending_until = 0.0
    manager._on_event(ev(0x14, False))
    assert caps["taps"] == 2
    caps["on"] = False
    manager.clear_caps_lock()
    assert caps["taps"] == 2  # already off: nothing sent


def test_caps_lock_is_left_alone_when_it_is_not_a_record_key(caps):
    other_keys = HotkeysConfig(transcribe="f15", transcribe_and_send="f14")
    for cfg in (other_keys, HotkeysConfig(transcribe="shift+caps lock")):
        manager = HotkeyManager(cfg, lambda action, down: None, probe_modifiers=set)
        caps["on"] = True  # the user switched it on deliberately
        manager.clear_caps_lock()
        manager._on_event(ev(0x7E, True))
        manager._on_event(ev(0x7E, False))
        assert caps["taps"] == 0


def test_manager_still_suppresses_when_the_callback_raises(caps):
    def post(action, down):
        raise RuntimeError("queue gone")

    manager = HotkeyManager(HotkeysConfig(), post, probe_modifiers=set)
    assert manager._on_event(ev(0x14, True)) is True
    assert manager._on_event(ev(0x41, True)) is False


def test_reload_drops_a_held_action_whose_key_changed():
    """Rebinding the record key while it is held: the new key's first down is a real press,
    not an auto-repeat of the old one."""
    old = HotkeyDispatcher(HotkeysConfig())
    assert old.feed(ev(0x14, True)).action == "transcribe"
    new = HotkeyDispatcher(HotkeysConfig(transcribe="f15"), carry_from=old)
    assert new.feed(ev(0x7E, True)) == Dispatch("transcribe", True, True)
    assert new.feed(ev(0x7E, False)) == Dispatch("transcribe", False, True)
    assert new.feed(ev(0x14, False)) == Dispatch(None, False, False)  # the old key is not ours any more


# ---------------------------------------------------------------- Settings window helpers


def test_friendly_key_names():
    from voiceto.hotkeys import friendly_key_name

    assert friendly_key_name("caps lock") == "Caps Lock"
    assert friendly_key_name("CapsLock") == "Caps Lock"
    assert friendly_key_name("f13") == "F13"
    assert friendly_key_name("ctrl+alt+v") == "Ctrl + Alt + V"
    assert friendly_key_name("shift + ctrl + numpad 7") == "Ctrl + Shift + Numpad 7"
    assert friendly_key_name("vk:0x7C") == "F13"  # a known code is shown by name
    assert friendly_key_name("vk:0xE9") == "vk:0xE9"  # an unnamed macro-keypad code stays raw
    assert friendly_key_name("scancode:58") == "scancode:58"
    assert friendly_key_name("") == "(none)" and friendly_key_name("  ") == "(none)"
    assert friendly_key_name("nosuchkey") == "nosuchkey"


def test_key_spec_for_event_round_trips_through_parse_key():
    from voiceto.hotkeys import key_spec_for_event

    assert key_spec_for_event(0x14) == "caps lock"
    assert key_spec_for_event(0x7C) == "f13"
    assert key_spec_for_event(0x56, {"alt", "ctrl"}) == "ctrl+alt+v"
    assert key_spec_for_event(0xE9) == "vk:0xE9"
    assert key_spec_for_event(0xE9, {"win"}) == "win+vk:0xE9"
    for vk in (0x14, 0x7C, 0x56, 0xE9, 0x67, 0xBA):
        assert parse_key(key_spec_for_event(vk)).vk == vk


def test_manager_capture_next_routes_one_key_and_swallows_it(caps):
    posted, captured = [], []
    manager = HotkeyManager(HotkeysConfig(), lambda action, down: posted.append((action, down)), probe_modifiers=set)
    manager.capture_next(captured.append)
    assert manager._on_event(ev(win32.VK_LCONTROL, True)) is False  # modifiers are not captured
    assert manager._on_event(ev(0x7C, True)) is True  # F13 (bound to send): captured, suppressed, not dispatched
    assert captured == ["ctrl+f13"] and posted == []
    manager._on_event(ev(win32.VK_LCONTROL, False))
    assert manager._on_event(ev(0x7C, False)) is True  # its key-up: suppressed without an action
    assert posted == []
    assert manager._on_event(ev(0x14, True)) is True  # back to normal afterwards
    assert posted == [("transcribe", True)]


def test_manager_capture_next_unnamed_key_injected_from_another_process(caps):
    captured = []
    manager = HotkeyManager(HotkeysConfig(), lambda action, down: None, probe_modifiers=set)
    manager.capture_next(captured.append)
    assert manager._on_event(ev(0xE9, True, flags=win32.LLKHF_INJECTED)) is True
    assert captured == ["vk:0xE9"]


def test_manager_capture_next_ignores_our_own_input_and_can_be_cancelled(caps):
    posted, captured = [], []
    manager = HotkeyManager(HotkeysConfig(), lambda action, down: posted.append(action), probe_modifiers=set)
    manager.capture_next(captured.append)
    ours = ev(0x14, True, flags=win32.LLKHF_INJECTED, extra=win32.EXTRA_INFO_TAG)
    assert manager._on_event(ours) is False and captured == []
    manager.capture_next(None)  # cancelled
    assert manager._on_event(ev(0x14, True)) is True
    assert captured == [] and posted == ["transcribe"]


def test_manager_capture_callback_failure_does_not_break_the_hook(caps):
    def boom(spec):
        raise RuntimeError("window gone")

    manager = HotkeyManager(HotkeysConfig(), lambda action, down: None, probe_modifiers=set)
    manager.capture_next(boom)
    assert manager._on_event(ev(0x41, True)) is True
    assert manager._on_event(ev(0x41, True)) is False  # capture consumed; "a" passes through again
