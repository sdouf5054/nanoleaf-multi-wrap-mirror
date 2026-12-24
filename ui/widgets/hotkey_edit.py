"""Button that shows a keyboard shortcut and takes a new one after a click.

HotkeyEdit(hotkey)
    hotkey, set_hotkey(text): text as in config.json, e.g. "ctrl+shift+o"; without signals
    Signal: hotkey_changed(text), only for a shortcut entered by the user
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QPushButton

from core.platform import IS_MACOS
from ui.widgets.form import set_property

_MODIFIER_KEYS = (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta)
_NAMED_KEYS = {
    Qt.Key.Key_Up: "up", Qt.Key.Key_Down: "down", Qt.Key.Key_Left: "left", Qt.Key.Key_Right: "right",
    Qt.Key.Key_Space: "space", Qt.Key.Key_Return: "enter", Qt.Key.Key_Escape: "esc",
    Qt.Key.Key_Tab: "tab", Qt.Key.Key_Delete: "delete", Qt.Key.Key_Home: "home",
    Qt.Key.Key_End: "end", Qt.Key.Key_PageUp: "page up", Qt.Key.Key_PageDown: "page down",
    **{getattr(Qt.Key, f"Key_F{n}"): f"f{n}" for n in range(13, 25)},
}
_SYMBOLS = {"up": "↑", "down": "↓", "left": "←", "right": "→"}
if IS_MACOS:
    _SYMBOLS.update({"ctrl": "⌃", "shift": "⇧", "alt": "⌥", "cmd": "⌘"})


def hotkey_from_event(event):
    """None while only modifiers are pressed, and for keys that cannot be used."""
    if event.key() in _MODIFIER_KEYS:
        return None
    if IS_MACOS:
        from core.hotkeys_macos import key_name
        name = key_name(event.nativeVirtualKey())   # event.key() varies with Korean input and Option
        # On macOS Qt reports Command as Control and Control as Meta
        control, meta = "cmd", "ctrl"
    else:
        name = _NAMED_KEYS.get(event.key()) or (chr(event.key()).lower() if 32 <= event.key() < 127 else None)
        control, meta = "ctrl", "windows"
    if name is None:
        return None
    pressed = {
        control: event.modifiers() & Qt.KeyboardModifier.ControlModifier,
        meta: event.modifiers() & Qt.KeyboardModifier.MetaModifier,
        "shift": event.modifiers() & Qt.KeyboardModifier.ShiftModifier,
        "alt": event.modifiers() & Qt.KeyboardModifier.AltModifier,
    }
    return "+".join([m for m in ("ctrl", "shift", "alt", "cmd", "windows") if pressed.get(m)] + [name])


class HotkeyEdit(QPushButton):
    hotkey_changed = Signal(str)

    def __init__(self, hotkey="", parent=None):
        super().__init__(parent)
        self.setProperty("kind", "hotkey")
        self.setMinimumWidth(104)
        self._listening = False
        self.set_hotkey(hotkey)
        self.clicked.connect(lambda: self._listen(True))

    def set_hotkey(self, hotkey):
        self.hotkey = hotkey
        self._listen(False)

    def _listen(self, listening):
        self._listening = listening
        set_property(self, "listening", "true" if listening else "false")
        keys = [_SYMBOLS.get(key, key.capitalize()) for key in self.hotkey.split("+") if key]
        self.setText("키를 누르세요…" if listening else (" " if IS_MACOS else " + ").join(keys) or "없음")

    def keyPressEvent(self, event):
        if not self._listening:
            super().keyPressEvent(event)
        elif event.key() == Qt.Key.Key_Escape:
            self._listen(False)
        else:
            hotkey = hotkey_from_event(event)
            if hotkey:
                self.set_hotkey(hotkey)
                self.hotkey_changed.emit(hotkey)

    def focusOutEvent(self, event):
        self._listen(False)
        super().focusOutEvent(event)
