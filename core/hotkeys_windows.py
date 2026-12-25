"""Global hotkeys on Windows through RegisterHotKey. UI thread only.

add_hotkey(text, callback) -> handle, remove_hotkey(handle)

Hotkey text: "ctrl+shift+o", "alt+windows+up", "f13".
Side effect: a registered combination no longer reaches other apps.
"""

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
_user32.VkKeyScanW.restype = ctypes.c_short

_WM_HOTKEY = 0x0312
_ERROR_HOTKEY_ALREADY_REGISTERED = 1409

_MODIFIERS = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "windows": 0x8}
_FUNCTION_KEYS = {f"f{n}": 0x6F + n for n in range(1, 25)}
_NAMED_KEYS = {
    **_FUNCTION_KEYS,
    "tab": 0x09, "enter": 0x0D, "esc": 0x1B, "space": 0x20, "page up": 0x21, "page down": 0x22,
    "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "delete": 0x2E,
}
# The hotkey text does not tell the keypad from the other keys, so both are registered
_KEYPAD = {**{str(n): 0x60 + n for n in range(10)}, "*": 0x6A, "-": 0x6D, ".": 0x6E, "/": 0x6F}


class HotkeyError(ValueError):
    """The message is shown to the user as is."""


def _virtual_keys(key):
    if key in _NAMED_KEYS:
        return [_NAMED_KEYS[key]]
    if len(key) != 1 or not key.isascii():
        raise HotkeyError("쓸 수 없는 키")
    if key.isalnum():
        code = ord(key.upper())
    else:
        code = _user32.VkKeyScanW(key) & 0xFF      # 0xFF if the keyboard layout lacks the character
        if code == 0xFF:
            raise HotkeyError("쓸 수 없는 키")
    return [code, _KEYPAD[key]] if key in _KEYPAD else [code]


def parse_hotkey(text):
    """Return (virtual key codes, modifier bits)."""
    *modifiers, key = [part.strip().lower() for part in text.split("+")]
    mask = 0
    for m in modifiers:
        if m not in _MODIFIERS:
            raise HotkeyError(f"알 수 없는 조합키 '{m}'")
        mask |= _MODIFIERS[m]
    codes = _virtual_keys(key)
    # A bare letter would become impossible to type in every other app
    if key not in _FUNCTION_KEYS and not mask & ~_MODIFIERS["shift"]:
        raise HotkeyError("ctrl, alt, windows 중 하나와 함께 써야 함")
    return codes, mask


class _HotkeyFilter(QAbstractNativeEventFilter):
    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_dispatcher_MSG" or event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == _WM_HOTKEY and msg.wParam in _callbacks:
                _callbacks[msg.wParam]()
                return True, 0
        return False, 0


_filter = None
_callbacks = {}            # hotkey id -> callback
_next_id = 1


def add_hotkey(text, callback):
    """Raise HotkeyError if the combination cannot be registered."""
    global _filter, _next_id
    codes, mask = parse_hotkey(text)
    if _filter is None:
        _filter = _HotkeyFilter()
        QCoreApplication.instance().installNativeEventFilter(_filter)

    handle = []
    for code in codes:
        if not _user32.RegisterHotKey(None, _next_id, mask, code):
            error = ctypes.get_last_error()
            remove_hotkey(handle)
            raise HotkeyError(
                "이미 사용 중인 조합" if error == _ERROR_HOTKEY_ALREADY_REGISTERED else f"시스템 오류 {error}")
        _callbacks[_next_id] = callback
        handle.append(_next_id)
        _next_id += 1
    return handle


def remove_hotkey(handle):
    for hotkey_id in handle:
        if _callbacks.pop(hotkey_id, None) is not None:
            _user32.UnregisterHotKey(None, hotkey_id)
