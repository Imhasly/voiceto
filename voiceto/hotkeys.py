"""Hotkeys (SPEC section 3): key-spec parsing and event dispatch (pure logic) plus the
Windows wiring onto the low-level keyboard hook."""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import win32

if TYPE_CHECKING:
    from .config import HotkeysConfig

log = logging.getLogger(__name__)

ACTIONS = ("transcribe", "transcribe_and_send", "send", "toggle_enabled")
RECORD_ACTIONS = ("transcribe", "transcribe_and_send")
MODIFIERS = ("ctrl", "alt", "shift", "win")
_ALL_MODIFIER_VKS = frozenset().union(*win32.MODIFIER_VKS.values())
# The first name listed for a vk in VK_NAMES is the one shown back to the user.
NAME_FOR_VK: dict[int, str] = {}
for _name, _vk in win32.VK_NAMES.items():
    NAME_FOR_VK.setdefault(_vk, _name)


@dataclass(frozen=True)
class KeySpec:
    """A parsed key: either a virtual-key code or a raw scan code, plus modifier names."""

    vk: int | None
    scan: int | None = None
    modifiers: frozenset[str] = frozenset()

    def matches(self, vk: int, scan: int) -> bool:
        if self.vk is not None:
            return vk == self.vk
        return scan == self.scan


def parse_key(spec: str) -> KeySpec:
    """Parse "caps lock", "f13", "ctrl+alt+v", "vk:0x7C", "scancode:58"."""
    parts = [p.strip() for p in spec.split("+")]
    if not spec.strip() or any(not p for p in parts):
        raise ValueError(f"empty key in {spec!r}")
    *mods, key = parts
    modifiers = set()
    for mod in mods:
        name = win32.normalise_key_name(mod)
        if name not in MODIFIERS:
            raise ValueError(f"unknown modifier {mod!r} (expected one of {', '.join(MODIFIERS)})")
        modifiers.add(name)
    key = key.strip().lower()
    if key.startswith("vk:"):
        vk = _parse_int(key[3:], "vk")
        if not 1 <= vk <= 0xFE:
            raise ValueError(f"vk code out of range in {spec!r}")
        return KeySpec(vk=vk, modifiers=frozenset(modifiers))
    if key.startswith("scancode:"):
        scan = _parse_int(key[9:], "scancode")
        if scan < 0:
            raise ValueError(f"scan code out of range in {spec!r}")
        return KeySpec(vk=None, scan=scan, modifiers=frozenset(modifiers))
    vk = win32.vk_for_name(key)
    if vk is None:
        raise ValueError(f"unknown key name {key!r} (try `voiceto --keytest` to find its vk code)")
    return KeySpec(vk=vk, modifiers=frozenset(modifiers))


def _parse_int(text: str, label: str) -> int:
    try:
        return int(text, 0)
    except ValueError as exc:
        raise ValueError(f"bad {label} number {text!r}") from exc


def key_spec_for_event(vk: int, modifiers: set[str] = frozenset()) -> str:
    """The config spelling of a pressed key: "caps lock", "ctrl+alt+v", "vk:0xE9" when unnamed."""
    name = NAME_FOR_VK.get(vk) or f"vk:0x{vk:02X}"
    return "+".join([m for m in MODIFIERS if m in modifiers] + [name])


def friendly_key_name(spec: str) -> str:
    """"caps lock" -> "Caps Lock", "ctrl+alt+v" -> "Ctrl + Alt + V", "vk:0x7C" -> "F13",
    "" -> "(none)"; an unparsable spec is shown as it is."""
    if not spec.strip():
        return "(none)"
    try:
        key = parse_key(spec)
    except ValueError:
        return spec
    if key.vk is None:
        name = f"scancode:{key.scan}"
    else:
        name = NAME_FOR_VK.get(key.vk)
        name = name.title() if name else f"vk:0x{key.vk:02X}"
    return " + ".join([m.title() for m in MODIFIERS if m in key.modifiers] + [name])


def chord_vks(spec: KeySpec) -> list[int]:
    """Virtual keys to inject for a shortcut such as ctrl+v, modifiers first."""
    if spec.vk is None:
        raise ValueError("a shortcut must name a key, not a scan code")
    return [win32.MODIFIER_VK[m] for m in MODIFIERS if m in spec.modifiers] + [spec.vk]


def bindings_from_config(cfg: HotkeysConfig) -> dict[str, KeySpec]:
    """action -> KeySpec for every configured (non-empty) action."""
    return {
        action: parse_key(getattr(cfg, action))
        for action in ACTIONS
        if getattr(cfg, action).strip()
    }


@dataclass(frozen=True)
class Dispatch:
    action: str | None  # None when the event is not one of ours
    down: bool
    suppress: bool


class HotkeyDispatcher:
    """Turns raw key events into (action, down) decisions.

    Pure logic: ignores input VoiceTo injected itself, tracks modifier keys from the event
    stream for combos, swallows auto-repeat key-downs and says whether to suppress the event.
    """

    def __init__(
        self,
        cfg: HotkeysConfig,
        *,
        carry_from: HotkeyDispatcher | None = None,
        probe_modifiers: Callable[[], set[str]] | None = None,
    ) -> None:
        self.bindings = bindings_from_config(cfg)
        # Keys that are physically down survive a config reload, so their key-up still stops.
        # An action rebound to another key is dropped: its new key's first down is a real press.
        self._mods_down: set[int] = set(carry_from._mods_down) if carry_from else set()
        self._held: set[str] = (
            {a for a in carry_from._held if self.bindings.get(a) == carry_from.bindings[a]} if carry_from else set()
        )
        self._probe_modifiers = probe_modifiers

    def feed(self, event: win32.KeyEvent) -> Dispatch:
        if event.ours:
            return Dispatch(None, event.down, False)
        self._track_modifier(event)
        for action, spec in self.bindings.items():
            if not spec.matches(event.vk, event.scan):
                continue
            if event.down:
                if action in self._held:
                    return Dispatch(None, True, True)  # auto-repeat while held
                if spec.modifiers and not spec.modifiers <= self.modifiers_down(probe=True):
                    continue  # combo not satisfied: not ours
                self._held.add(action)
                return Dispatch(action, True, True)
            if action in self._held:
                self._held.discard(action)
                return Dispatch(action, False, True)
            if not spec.modifiers:
                return Dispatch(None, False, True)  # key-up of a bound key we never saw go down
        return Dispatch(None, event.down, False)

    def modifiers_down(self, *, probe: bool = False) -> set[str]:
        """Modifiers held according to the event stream, plus (when asked) the OS key state,
        which covers modifiers pressed before VoiceTo started."""
        down = {name for name, vks in win32.MODIFIER_VKS.items() if self._mods_down & vks}
        if probe and self._probe_modifiers is not None:
            down |= self._probe_modifiers()
        return down

    def _track_modifier(self, event: win32.KeyEvent) -> None:
        for vks in win32.MODIFIER_VKS.values():
            if event.vk in vks:
                if event.down:
                    self._mods_down.add(event.vk)
                else:
                    self._mods_down.discard(event.vk)


class HotkeyManager:
    """Windows: installs the hook and posts (action, down) to the app. Hook-thread callbacks
    only dispatch and enqueue; the Caps Lock state check runs here because GetKeyState is
    only trustworthy from the message-pumping thread."""

    def __init__(
        self,
        cfg: HotkeysConfig,
        post: Callable[[str, bool], None],
        *,
        probe_modifiers: Callable[[], set[str]] | None = None,
    ) -> None:
        if probe_modifiers is None and sys.platform == "win32":
            probe_modifiers = win32.modifiers_down_async
        self._probe_modifiers = probe_modifiers
        self._dispatcher = HotkeyDispatcher(cfg, probe_modifiers=probe_modifiers)
        self._post = post
        self._hook: win32.KeyboardHook | None = None
        self._caps_wanted = False
        self._restore_pending_until = 0.0
        self._capture: Callable[[str], None] | None = None

    def start(self) -> None:
        if sys.platform != "win32":
            raise OSError("global hotkeys need Windows")
        self._hook = win32.KeyboardHook(self._on_event)
        self._hook.start()
        log.info("keyboard hook installed: %s", self.describe())
        self.clear_caps_lock()

    def clear_caps_lock(self) -> None:
        """At start: with Caps Lock as a record key nobody can switch the lock off any more
        (VoiceTo takes every press), so one switched on before VoiceTo started (after a restart
        the key works normally until then) is turned off now."""
        if self._caps_is_a_record_key() and win32.caps_lock_on():
            log.info("Caps Lock was on at start; turned it off (it is the record key)")
            win32.tap_caps_lock()

    def stop(self) -> None:
        if self._hook is not None:
            self._hook.stop()
            self._hook = None

    def reload(self, cfg: HotkeysConfig) -> None:
        self._dispatcher = HotkeyDispatcher(cfg, carry_from=self._dispatcher, probe_modifiers=self._probe_modifiers)
        log.info("hotkeys reloaded: %s", self.describe())

    def capture_next(self, callback: Callable[[str], None] | None) -> None:
        """Route the next non-modifier key-down (from any thread: the Settings window's
        "Press a key…") to `callback` as a config key spec instead of dispatching it.  The
        captured key-down is swallowed so that pressing Caps Lock to bind it does not toggle
        the lock or start a recording; held modifiers become part of the spec.  `None` cancels."""
        self._capture = callback

    def describe(self) -> str:
        parts = []
        for action, spec in self._dispatcher.bindings.items():
            key = f"vk:0x{spec.vk:02X}" if spec.vk is not None else f"scancode:{spec.scan}"
            parts.append(f"{action}={key}")
        return ", ".join(parts)

    def _on_event(self, event: win32.KeyEvent) -> bool:
        capture = self._capture
        if capture is not None and event.down and not event.ours and event.vk not in _ALL_MODIFIER_VKS:
            self._capture = None
            try:
                capture(key_spec_for_event(event.vk, self._dispatcher.modifiers_down(probe=True)))
            except Exception:  # noqa: BLE001
                log.exception("key capture callback failed")
            return True
        decision = self._dispatcher.feed(event)
        try:
            if decision.action in RECORD_ACTIONS:
                if decision.down:
                    self._note_caps_baseline()
                else:
                    self._restore_caps_if_flipped()
            if decision.action is not None:
                self._post(decision.action, decision.down)
        except Exception:  # noqa: BLE001 - a matched key is still suppressed
            log.exception("hotkey handling failed")
        return decision.suppress

    def _caps_is_a_record_key(self) -> bool:
        return any(
            spec.vk == win32.VK_CAPITAL and not spec.modifiers
            for action, spec in self._dispatcher.bindings.items()
            if action in RECORD_ACTIONS
        )

    def _note_caps_baseline(self) -> None:
        # While a restore tap is in flight the OS state is transient; keep the wanted state.
        if time.monotonic() < self._restore_pending_until:
            return
        # Caps Lock as a record key is kept off (the user cannot toggle it); otherwise the
        # dictation must leave the lock as the user had it.
        self._caps_wanted = False if self._caps_is_a_record_key() else win32.caps_lock_on()

    def _restore_caps_if_flipped(self) -> None:
        if win32.caps_lock_on() == self._caps_wanted:
            return
        log.warning("Caps Lock is %s; sending a tap", "off, should be on" if self._caps_wanted else "on, should be off")
        self._restore_pending_until = time.monotonic() + 0.5
        threading.Thread(target=win32.tap_caps_lock, name="voiceto-caps-restore", daemon=True).start()
