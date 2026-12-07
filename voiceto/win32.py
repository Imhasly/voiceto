"""Thin ctypes layer over the Win32 keyboard and clipboard APIs.

The virtual-key name table and the `KeyEvent` type at the top are pure data, importable on
any platform.  Everything that touches user32/kernel32 (the WH_KEYBOARD_LL hook, SendInput,
GetKeyState, clipboard format queries, the single-instance mutex) is defined inside the
`sys.platform == "win32"` block below.
"""

from __future__ import annotations

import contextlib
import logging
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

log = logging.getLogger(__name__)

# Virtual-key codes we refer to by name in code.
VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_PAUSE = 0x13
VK_CAPITAL = 0x14
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5

# Marks keyboard input injected by VoiceTo itself (SendInput dwExtraInfo) so our own hook
# lets it through untouched.  "VOIC" in ASCII.
EXTRA_INFO_TAG = 0x564F4943

LLKHF_INJECTED = 0x10
LLKHF_UP = 0x80

VK_NAMES: dict[str, int] = {
    "backspace": VK_BACK,
    "tab": VK_TAB,
    "enter": VK_RETURN,
    "shift": VK_SHIFT,
    "ctrl": VK_CONTROL,
    "alt": VK_MENU,
    "pause": VK_PAUSE,
    "caps lock": VK_CAPITAL,
    "esc": VK_ESCAPE,
    "space": VK_SPACE,
    "page up": 0x21,
    "page down": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "print screen": 0x2C,
    "insert": 0x2D,
    "delete": 0x2E,
    "win": VK_LWIN,
    "right win": VK_RWIN,
    "menu": 0x5D,
    "numpad *": 0x6A,
    "numpad +": 0x6B,
    "numpad -": 0x6D,
    "numpad .": 0x6E,
    "numpad /": 0x6F,
    "num lock": 0x90,
    "scroll lock": 0x91,
    "left shift": VK_LSHIFT,
    "right shift": VK_RSHIFT,
    "left ctrl": VK_LCONTROL,
    "right ctrl": VK_RCONTROL,
    "left alt": VK_LMENU,
    "right alt": VK_RMENU,
    ";": 0xBA,
    "=": 0xBB,
    ",": 0xBC,
    "-": 0xBD,
    ".": 0xBE,
    "/": 0xBF,
    "`": 0xC0,
    "[": 0xDB,
    "\\": 0xDC,
    "]": 0xDD,
    "'": 0xDE,
}
VK_NAMES.update({f"f{n}": 0x70 + n - 1 for n in range(1, 25)})
VK_NAMES.update({f"numpad {n}": 0x60 + n for n in range(10)})
VK_NAMES.update({chr(c): c for c in range(ord("0"), ord("9") + 1)})
VK_NAMES.update({chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)})

ALIASES: dict[str, str] = {
    "capslock": "caps lock",
    "capital": "caps lock",
    "scrolllock": "scroll lock",
    "numlock": "num lock",
    "escape": "esc",
    "return": "enter",
    "control": "ctrl",
    "windows": "win",
    "cmd": "win",
    "super": "win",
    "del": "delete",
    "ins": "insert",
    "pgup": "page up",
    "pgdn": "page down",
    "break": "pause",
    "prtsc": "print screen",
    "printscreen": "print screen",
    "apps": "menu",
}

# Every VK code that counts as a given modifier when held.
MODIFIER_VKS: dict[str, frozenset[int]] = {
    "ctrl": frozenset({VK_CONTROL, VK_LCONTROL, VK_RCONTROL}),
    "shift": frozenset({VK_SHIFT, VK_LSHIFT, VK_RSHIFT}),
    "alt": frozenset({VK_MENU, VK_LMENU, VK_RMENU}),
    "win": frozenset({VK_LWIN, VK_RWIN}),
}
# The VK to inject for a modifier in a chord.
MODIFIER_VK: dict[str, int] = {
    "ctrl": VK_CONTROL,
    "shift": VK_SHIFT,
    "alt": VK_MENU,
    "win": VK_LWIN,
}


def normalise_key_name(name: str) -> str:
    name = " ".join(name.strip().lower().replace("_", " ").replace("-", " ").split())
    return ALIASES.get(name, name)


def vk_for_name(name: str) -> int | None:
    return VK_NAMES.get(normalise_key_name(name))


@dataclass(frozen=True)
class KeyEvent:
    """One low-level keyboard event as seen by the hook."""

    vk: int
    scan: int
    down: bool
    flags: int = 0
    extra: int = 0

    @property
    def injected(self) -> bool:
        return bool(self.flags & LLKHF_INJECTED)

    @property
    def ours(self) -> bool:
        return self.extra == EXTRA_INFO_TAG


HookCallback = Callable[[KeyEvent], bool]  # returns True to suppress the event


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    ULONG_PTR = wintypes.WPARAM  # unsigned pointer-sized integer

    WH_KEYBOARD_LL = 13
    HC_ACTION = 0
    WM_KEYDOWN = 0x0100
    WM_KEYUP = 0x0101
    WM_SYSKEYDOWN = 0x0104
    WM_SYSKEYUP = 0x0105
    WM_QUIT = 0x0012
    PM_NOREMOVE = 0x0000

    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    MAPVK_VK_TO_VSC = 0

    CF_UNICODETEXT = 13
    ERROR_ALREADY_EXISTS = 183
    GMEM_MOVEABLE = 0x0002
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_LAYERED = 0x00080000
    WS_EX_NOACTIVATE = 0x08000000
    HWND_TOPMOST = wintypes.HWND(-1)
    ULW_ALPHA = 0x02
    AC_SRC_OVER = 0x00
    AC_SRC_ALPHA = 0x01
    DIB_RGB_COLORS = 0
    BI_RGB = 0
    DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040
    SW_RESTORE = 9
    WS_EX_TOPMOST = 0x00000008
    GW_HWNDPREV = 3
    DWMWA_CLOAKED = 14  # a window on another virtual desktop is "visible" but cloaked
    # Clipboard formats that keep an entry out of Win+V history, the cloud clipboard and
    # clipboard monitors (each set to a DWORD 0).
    PRIVATE_CLIPBOARD_FORMATS = (
        "CanIncludeInClipboardHistory",
        "CanUploadToCloudClipboard",
        "ExcludeClipboardContentFromMonitorProcessing",
    )
    LOCAL_CLIPBOARD_FORMATS = ("CanUploadToCloudClipboard",)  # Win+V history allowed, never synced

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    HOOKPROC = ctypes.WINFUNCTYPE(wintypes.LPARAM, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)  # LRESULT

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]

    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.CallNextHookEx.restype = wintypes.LPARAM  # LRESULT
    user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    user32.GetKeyState.restype = ctypes.c_short
    user32.GetKeyState.argtypes = [ctypes.c_int]
    user32.MapVirtualKeyW.restype = wintypes.UINT
    user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    user32.SendInput.restype = wintypes.UINT
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT,
    ]
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = wintypes.LPARAM
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.CountClipboardFormats.restype = ctypes.c_int
    user32.CountClipboardFormats.argtypes = []
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.RegisterClipboardFormatW.restype = wintypes.UINT
    user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetParent.restype = wintypes.HWND
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetWindowLongPtrW.restype = ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowLongPtrW.restype = user32.GetWindowLongPtrW.restype
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, user32.GetWindowLongPtrW.restype]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetForegroundWindow.argtypes = []
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.SwitchToThisWindow.restype = None
    user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, wintypes.LPDWORD]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long  # HRESULT
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]

    # ------------------------------------------------------------------ SendInput

    def _key_input(vk: int, *, up: bool = False) -> INPUT:
        scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
        flags = KEYEVENTF_KEYUP if up else 0
        return INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, scan, flags, 0, EXTRA_INFO_TAG))

    def _unicode_input(unit: int, *, up: bool = False) -> INPUT:
        flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0)
        return INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, unit, flags, 0, EXTRA_INFO_TAG))

    def _send(inputs: list[INPUT]) -> None:
        if not inputs:
            return
        array = (INPUT * len(inputs))(*inputs)
        sent = user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT))
        if sent != len(inputs):
            raise ctypes.WinError(ctypes.get_last_error())

    def send_keys(vks: Sequence[int]) -> None:
        """Press the keys in order and release them in reverse (a chord such as Ctrl+V)."""
        presses = [_key_input(vk) for vk in vks]
        releases = [_key_input(vk, up=True) for vk in reversed(vks)]
        _send(presses + releases)

    def send_unicode(text: str, *, chunk: int = 64) -> None:
        """Type `text` with KEYEVENTF_UNICODE events; newlines become Enter presses."""
        inputs: list[INPUT] = []
        for char in text.replace("\r\n", "\n"):
            if char == "\r":
                continue
            if char == "\n":
                inputs += [_key_input(VK_RETURN), _key_input(VK_RETURN, up=True)]
            else:
                units = char.encode("utf-16-le")
                for i in range(0, len(units), 2):
                    unit = units[i] | (units[i + 1] << 8)
                    inputs += [_unicode_input(unit), _unicode_input(unit, up=True)]
            if len(inputs) >= chunk * 2:
                _send(inputs)
                inputs = []
        _send(inputs)

    def caps_lock_on() -> bool:
        """Toggle state of Caps Lock. Only reliable from a thread that pumps messages."""
        return bool(user32.GetKeyState(VK_CAPITAL) & 1)

    def tap_caps_lock() -> None:
        send_keys([VK_CAPITAL])

    def modifiers_down_async() -> set[str]:
        """Modifier names currently held according to GetAsyncKeyState (any thread)."""
        return {
            name for name, vks in MODIFIER_VKS.items()
            if any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in vks)
        }

    # ------------------------------------------------------------------ clipboard

    def clipboard_has_text() -> bool:
        return bool(user32.IsClipboardFormatAvailable(CF_UNICODETEXT))

    def clipboard_is_empty() -> bool:
        return user32.CountClipboardFormats() == 0

    @contextlib.contextmanager
    def _clipboard_open(owner: int | None = None):
        """Open the clipboard (retrying for up to 500 ms while another app holds it)."""
        deadline = time.monotonic() + 0.5
        while not user32.OpenClipboard(owner):
            if time.monotonic() > deadline:
                raise ctypes.WinError(ctypes.get_last_error())
            time.sleep(0.01)
        try:
            yield
        finally:
            user32.CloseClipboard()

    @contextlib.contextmanager
    def _owner_window():
        """A throw-away window so EmptyClipboard/SetClipboardData have a clipboard owner."""
        hwnd = user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, None, None, None, None)
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield hwnd
        finally:
            user32.DestroyWindow(hwnd)

    def _global_copy(data: bytes) -> int:
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            kernel32.GlobalFree(handle)
            raise ctypes.WinError(ctypes.get_last_error())
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(handle)
        return handle

    def _set_clipboard_bytes(fmt: int, data: bytes) -> None:
        handle = _global_copy(data)
        if not user32.SetClipboardData(fmt, handle):
            kernel32.GlobalFree(handle)
            raise ctypes.WinError(ctypes.get_last_error())
        # on success the system owns the memory

    def clipboard_get_text() -> str | None:
        """The clipboard's Unicode text, or None when it holds no text."""
        if not clipboard_has_text():
            return None
        with _clipboard_open():
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                return None
            try:
                return ctypes.wstring_at(pointer)
            finally:
                kernel32.GlobalUnlock(handle)

    def clipboard_set_text(text: str, *, private: bool = True) -> None:
        """Replace the clipboard with `text` ("" empties it).  The entry is never synced by the
        cloud clipboard; with `private` Windows also keeps it out of the Win+V history and
        clipboard monitors ignore it."""
        with _owner_window() as owner, _clipboard_open(owner):
            if not user32.EmptyClipboard():
                raise ctypes.WinError(ctypes.get_last_error())
            if not text:
                return
            _set_clipboard_bytes(CF_UNICODETEXT, text.encode("utf-16-le") + b"\x00\x00")
            zero = (0).to_bytes(4, "little")
            for name in PRIVATE_CLIPBOARD_FORMATS if private else LOCAL_CLIPBOARD_FORMATS:
                fmt = user32.RegisterClipboardFormatW(name)
                if fmt:
                    _set_clipboard_bytes(fmt, zero)

    # ------------------------------------------------------------------ windows (overlay)

    def wrapper_hwnd(tk_window_id: int) -> int:
        """The native top-level HWND of a Tk toplevel (Tk's own id is a child window)."""
        return user32.GetParent(tk_window_id) or 0

    def make_no_activate(hwnd: int, *, layered: bool = False) -> None:
        """Keep the window out of Alt+Tab and off the focus; `layered` also makes it a
        per-pixel-alpha layered window for `update_layered_window`."""
        style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        wanted = style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | (WS_EX_LAYERED if layered else 0)
        if wanted != style:
            user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, wanted)

    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [
            ("BlendOp", wintypes.BYTE),
            ("BlendFlags", wintypes.BYTE),
            ("SourceConstantAlpha", wintypes.BYTE),
            ("AlphaFormat", wintypes.BYTE),
        ]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 1)]

    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    user32.GetDC.restype = wintypes.HDC
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.UpdateLayeredWindow.restype = wintypes.BOOL
    user32.UpdateLayeredWindow.argtypes = [
        wintypes.HWND,
        wintypes.HDC,
        ctypes.POINTER(wintypes.POINT),
        ctypes.POINTER(wintypes.SIZE),
        wintypes.HDC,
        ctypes.POINTER(wintypes.POINT),
        wintypes.COLORREF,
        ctypes.POINTER(BLENDFUNCTION),
        wintypes.DWORD,
    ]
    user32.SetProcessDPIAware.restype = wintypes.BOOL
    user32.SetProcessDPIAware.argtypes = []
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.POINTER(BITMAPINFO),
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]

    def set_dpi_aware() -> bool:
        """Opt the process into per-monitor DPI awareness, so Tk windows are drawn at the
        display's native resolution instead of being bitmap-stretched on a scaled display.
        Must run before the first window exists.  Returns True when it took effect."""
        try:
            fn = user32.SetProcessDpiAwarenessContext
        except AttributeError:  # Windows before 1703
            fn = None
        if fn is not None:
            fn.restype = wintypes.BOOL
            fn.argtypes = [ctypes.c_void_p]
            if fn(ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)):
                return True
        try:
            shcore = ctypes.WinDLL("shcore", use_last_error=True)
            shcore.SetProcessDpiAwareness.restype = ctypes.c_long
            shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
            if shcore.SetProcessDpiAwareness(2) == 0:  # PROCESS_PER_MONITOR_DPI_AWARE
                return True
        except OSError:
            pass
        return bool(user32.SetProcessDPIAware())

    def update_layered_window(hwnd: int, bgra: bytes, width: int, height: int, x: int, y: int) -> bool:
        """Paint a premultiplied 32-bit BGRA bitmap as the whole content of a WS_EX_LAYERED
        window, with per-pixel alpha (clicks pass through fully transparent pixels), and
        place its top-left corner at (x, y).  The window must never use
        SetLayeredWindowAttributes (Tk's -alpha / -transparentcolor) alongside this."""
        if len(bgra) < width * height * 4:
            raise ValueError("bitmap data too short for the window size")
        screen = user32.GetDC(None)
        memory = gdi32.CreateCompatibleDC(screen)
        info = BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        info.bmiHeader.biWidth = width
        info.bmiHeader.biHeight = -height  # top-down rows, like the image
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = BI_RGB
        bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(screen, ctypes.byref(info), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        ok = False
        try:
            if bitmap and bits:
                ctypes.memmove(bits, bgra, width * height * 4)
                previous = gdi32.SelectObject(memory, bitmap)
                blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
                position = wintypes.POINT(x, y)
                size = wintypes.SIZE(width, height)
                origin = wintypes.POINT(0, 0)
                ok = bool(
                    user32.UpdateLayeredWindow(
                        hwnd,
                        screen,
                        ctypes.byref(position),
                        ctypes.byref(size),
                        memory,
                        ctypes.byref(origin),
                        0,
                        ctypes.byref(blend),
                        ULW_ALPHA,
                    )
                )
                if not ok:
                    log.debug("UpdateLayeredWindow failed: error %d", ctypes.get_last_error())
                gdi32.SelectObject(memory, previous)
        finally:
            if bitmap:
                gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(memory)
            user32.ReleaseDC(None, screen)
        return ok

    def show_topmost_no_activate(hwnd: int, x: int, y: int) -> None:
        user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)

    def below_normal_window(hwnd: int) -> bool:
        """True when an ordinary (non-topmost) window is stacked above `hwnd`: Windows can drop
        a window out of the topmost band while its style still says WS_EX_TOPMOST (seen after
        hours of use).  Hidden windows and cloaked ones (other virtual
        desktops) are skipped."""
        cloaked = wintypes.DWORD()
        above = hwnd
        while above := user32.GetWindow(above, GW_HWNDPREV):
            if not user32.IsWindowVisible(above):
                continue
            cloaked.value = 0
            dwmapi.DwmGetWindowAttribute(above, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if cloaked.value:
                continue
            return not user32.GetWindowLongPtrW(above, GWL_EXSTYLE) & WS_EX_TOPMOST
        return False

    def foreground_window() -> int:
        return user32.GetForegroundWindow() or 0

    def set_foreground_window(hwnd: int) -> None:
        user32.SetForegroundWindow(hwnd)

    def window_exists(hwnd: int) -> bool:
        return bool(hwnd) and bool(user32.IsWindow(hwnd))

    def restore_foreground(hwnd: int, *, settle_s: float = 0.08, attempts: int = 3) -> bool:
        """Bring `hwnd` back to the foreground (e.g. after a notification stole it).

        Works from any thread, including the worker: the calling thread is given a message
        queue first (AttachThreadInput needs one), the window is un-minimised, our input
        queue is attached to the thread that owns the current foreground window (the only
        thread SetForegroundWindow honours), then BringWindowToTop + SetForegroundWindow.
        If that is not verified, SwitchToThisWindow (the Alt+Tab primitive) is tried.  Up to
        `attempts` rounds.  Returns True when `hwnd` is the foreground window afterwards.
        """
        if foreground_window() == hwnd:
            return True
        if not window_exists(hwnd):
            log.warning("cannot restore focus: window %#x no longer exists", hwnd)
            return False
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)  # create this thread's queue
        me = kernel32.GetCurrentThreadId()
        for attempt in range(1, attempts + 1):
            if not window_exists(hwnd):
                log.warning("cannot restore focus: window %#x vanished", hwnd)
                return False
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, SW_RESTORE)
            current = foreground_window()
            owner = user32.GetWindowThreadProcessId(current, None) if current else 0
            attached = bool(owner) and owner != me and bool(user32.AttachThreadInput(me, owner, True))
            try:
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(me, owner, False)
            time.sleep(settle_s)
            if foreground_window() == hwnd:
                log.debug("focus restored to %#x via SetForegroundWindow (attempt %d)", hwnd, attempt)
                return True
            user32.SwitchToThisWindow(hwnd, True)
            time.sleep(settle_s)
            if foreground_window() == hwnd:
                log.debug("focus restored to %#x via SwitchToThisWindow (attempt %d)", hwnd, attempt)
                return True
        log.warning(
            "could not restore focus to %#x after %d attempts (foreground %#x, last error %d)",
            hwnd, attempts, foreground_window(), ctypes.get_last_error(),
        )
        return False

    # ------------------------------------------------------------------ single instance

    _mutex_handle: int | None = None

    def acquire_single_instance(name: str = "Local\\VoiceTo.single-instance") -> bool:
        """Create a named mutex; False when another VoiceTo already holds it."""
        global _mutex_handle
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            return False
        _mutex_handle = handle  # keep it alive for the life of the process
        return True

    # ------------------------------------------------------------------ hook

    class KeyboardHook:
        """A WH_KEYBOARD_LL hook on its own message-pumping thread.

        `callback(event) -> bool` runs on the hook thread for every key event; return True
        to suppress the event.  It must return quickly (Windows drops hooks that stall).
        """

        def __init__(self, callback: HookCallback) -> None:
            self._callback = callback
            self._proc = HOOKPROC(self._hook_proc)  # keep a reference for the hook's lifetime
            self._hook: int | None = None
            self._thread: threading.Thread | None = None
            self._thread_id = 0
            self._installed = threading.Event()
            self._error: OSError | None = None

        def start(self) -> None:
            self._thread = threading.Thread(target=self._run, name="voiceto-hook", daemon=True)
            self._thread.start()
            if not self._installed.wait(5.0):
                raise OSError("keyboard hook thread did not start")
            if self._error is not None:
                raise self._error

        def stop(self) -> None:
            if self._thread is None or not self._thread.is_alive():
                return
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread.join(2.0)

        def _hook_proc(self, n_code: int, w_param: int, l_param: int) -> int:
            if n_code == HC_ACTION:
                kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                down = w_param in (WM_KEYDOWN, WM_SYSKEYDOWN)
                event = KeyEvent(kb.vkCode, kb.scanCode, down, kb.flags, kb.dwExtraInfo)
                try:
                    if self._callback(event):
                        return 1
                except Exception:  # noqa: BLE001 - never let an exception escape into user32
                    log.exception("keyboard hook callback failed")
            return user32.CallNextHookEx(None, n_code, w_param, l_param)

        def _run(self) -> None:
            msg = wintypes.MSG()
            # Force creation of this thread's message queue so PostThreadMessageW works.
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
            self._thread_id = kernel32.GetCurrentThreadId()
            hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0)
            if not hook:
                self._error = ctypes.WinError(ctypes.get_last_error())
                self._installed.set()
                return
            self._hook = hook
            self._installed.set()
            try:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
            finally:
                user32.UnhookWindowsHookEx(hook)
                self._hook = None
