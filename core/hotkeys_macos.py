"""Global hotkeys on macOS through Carbon RegisterEventHotKey.

add_hotkey(text, callback) -> handle, remove_hotkey(handle)
key_name(key_code) -> name used in hotkey text, or None

Hotkey text has the same format as on Windows: "ctrl+shift+o", "cmd+alt+up", "f13".
Side effect: a registered combination no longer reaches other apps.
"""

import ctypes

# Carbon constants from HIToolbox/Events.h and CarbonEvents.h
_MODIFIERS = {
    "cmd": 1 << 8, "command": 1 << 8, "windows": 1 << 8,
    "shift": 1 << 9,
    "alt": 1 << 11, "option": 1 << 11,
    "ctrl": 1 << 12, "control": 1 << 12,
}
_SHIFT = _MODIFIERS["shift"]

# Physical key positions, so they do not depend on the input language; macOS has no codes for F21-F24
_KEY_CODES = {
    "a": 0x00, "s": 0x01, "d": 0x02, "f": 0x03, "h": 0x04, "g": 0x05, "z": 0x06,
    "x": 0x07, "c": 0x08, "v": 0x09, "b": 0x0B, "q": 0x0C, "w": 0x0D, "e": 0x0E,
    "r": 0x0F, "y": 0x10, "t": 0x11, "o": 0x1F, "u": 0x20, "i": 0x22, "p": 0x23,
    "l": 0x25, "j": 0x26, "k": 0x28, "n": 0x2D, "m": 0x2E,
    "1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15, "5": 0x17, "6": 0x16, "7": 0x1A,
    "8": 0x1C, "9": 0x19, "0": 0x1D,
    "=": 0x18, "-": 0x1B, "]": 0x1E, "[": 0x21, "'": 0x27, ";": 0x29, "\\": 0x2A,
    ",": 0x2B, "/": 0x2C, ".": 0x2F, "`": 0x32,
    "enter": 0x24, "tab": 0x30, "space": 0x31, "backspace": 0x33, "esc": 0x35,
    "home": 0x73, "page up": 0x74, "delete": 0x75, "end": 0x77, "page down": 0x79,
    "left": 0x7B, "right": 0x7C, "down": 0x7D, "up": 0x7E,
    "f1": 0x7A, "f2": 0x78, "f3": 0x63, "f4": 0x76, "f5": 0x60, "f6": 0x61,
    "f7": 0x62, "f8": 0x64, "f9": 0x65, "f10": 0x6D, "f11": 0x67, "f12": 0x6F,
    "f13": 0x69, "f14": 0x6B, "f15": 0x71, "f16": 0x6A, "f17": 0x40, "f18": 0x4F,
    "f19": 0x50, "f20": 0x5A,
}
_KEY_NAMES = {code: name for name, code in _KEY_CODES.items()}
_FUNCTION_KEYS = {f"f{n}" for n in range(1, 21)}


def _four_char(code):
    return int.from_bytes(code, "big")


_EVENT_CLASS_KEYBOARD = _four_char(b"keyb")
_EVENT_HOTKEY_PRESSED = 5
_PARAM_DIRECT_OBJECT = _four_char(b"----")
_TYPE_HOTKEY_ID = _four_char(b"hkid")
_SIGNATURE = _four_char(b"NLMW")
_NOT_HANDLED = -9874                  # eventNotHandledErr
_ALREADY_EXISTS = -9878               # eventHotKeyExistsErr


class HotkeyError(ValueError):
    """The message is shown to the user as is."""


def key_name(key_code):
    return _KEY_NAMES.get(key_code)


def parse_hotkey(text):
    """Return (key code, modifier bits)."""
    *modifiers, key = [part.strip().lower() for part in text.split("+")]
    mask = 0
    for m in modifiers:
        if m not in _MODIFIERS:
            raise HotkeyError(f"알 수 없는 조합키 '{m}'")
        mask |= _MODIFIERS[m]
    if key not in _KEY_CODES:
        raise HotkeyError("macOS에서 쓸 수 없는 키")
    # A bare letter would become impossible to type in every other app
    if key not in _FUNCTION_KEYS and not mask & ~_SHIFT:
        raise HotkeyError("ctrl, alt, cmd 중 하나와 함께 써야 함")
    return _KEY_CODES[key], mask


class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


class _HotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


_HANDLER = ctypes.CFUNCTYPE(
    ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


def _load_carbon():
    lib = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    p, u32, i32 = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int32
    lib.GetApplicationEventTarget.argtypes = []
    lib.GetApplicationEventTarget.restype = p
    lib.InstallEventHandler.argtypes = [
        p, _HANDLER, ctypes.c_ulong, ctypes.POINTER(_EventTypeSpec), p, ctypes.POINTER(p)]
    lib.InstallEventHandler.restype = i32
    lib.GetEventParameter.argtypes = [p, u32, u32, p, ctypes.c_ulong, p, p]
    lib.GetEventParameter.restype = i32
    lib.RegisterEventHotKey.argtypes = [u32, u32, _HotKeyID, p, u32, ctypes.POINTER(p)]
    lib.RegisterEventHotKey.restype = i32
    lib.UnregisterEventHotKey.argtypes = [p]
    lib.UnregisterEventHotKey.restype = i32
    return lib


_carbon = None
_callbacks = {}            # hotkey id -> callback
_next_id = 1


@_HANDLER
def _on_hotkey(_next_handler, event, _user_data):
    hotkey = _HotKeyID()
    status = _carbon.GetEventParameter(
        event, _PARAM_DIRECT_OBJECT, _TYPE_HOTKEY_ID, None,
        ctypes.sizeof(hotkey), None, ctypes.byref(hotkey))
    callback = _callbacks.get(hotkey.id)
    if status != 0 or hotkey.signature != _SIGNATURE or callback is None:
        return _NOT_HANDLED
    try:
        callback()
    except Exception as e:
        print(f"[hotkey callback failed] {e}")
    return 0


def _ensure_handler():
    global _carbon
    if _carbon is not None:
        return
    lib = _load_carbon()
    spec = _EventTypeSpec(_EVENT_CLASS_KEYBOARD, _EVENT_HOTKEY_PRESSED)
    status = lib.InstallEventHandler(
        lib.GetApplicationEventTarget(), _on_hotkey, 1, ctypes.byref(spec), None, None)
    if status != 0:
        raise HotkeyError(f"시스템 오류 {status}")
    _carbon = lib


def add_hotkey(text, callback):
    """Raise HotkeyError if the combination cannot be registered."""
    global _next_id
    key_code, mask = parse_hotkey(text)
    _ensure_handler()

    ref = ctypes.c_void_p()
    hotkey_id = _next_id
    status = _carbon.RegisterEventHotKey(
        key_code, mask, _HotKeyID(_SIGNATURE, hotkey_id),
        _carbon.GetApplicationEventTarget(), 0, ctypes.byref(ref))
    if status != 0:
        raise HotkeyError("이미 사용 중인 조합" if status == _ALREADY_EXISTS else f"시스템 오류 {status}")
    _next_id += 1
    _callbacks[hotkey_id] = callback
    return (hotkey_id, ref)


def remove_hotkey(handle):
    hotkey_id, ref = handle
    if _callbacks.pop(hotkey_id, None) is not None:
        _carbon.UnregisterEventHotKey(ref)
