"""Tray or menu bar icon with its menu, and the global hotkeys.

SystemTray(config)
    setup_hotkeys(): registers the hotkeys of config["options"] again
    hotkey_errors: "<hotkey>: <reason>" for each one that could not be registered
    update_status(text), set_engine_running(running), update_preset_menu(names, current_name)
    cleanup()
    Signals: toggle_requested(), brightness_delta(percent), brightness_set(percent),
        audio_cycle_requested(), preset_selected(name), compact_view_requested(),
        show_window_requested(), quit_requested()

Side effect: the hotkeys work system-wide until cleanup().
"""

import os
import sys

from PySide6.QtCore import Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from core.config import DEFAULT_CONFIG
from core.platform import IS_MACOS

# Importing keyboard on macOS kills the process with a CoreFoundation assertion
_add_hotkey = _remove_hotkey = None
try:
    if IS_MACOS:
        from core.hotkeys_macos import add_hotkey as _add_hotkey, remove_hotkey as _remove_hotkey
    else:
        import keyboard

        def _add_hotkey(text, callback):
            return keyboard.add_hotkey(text, callback, suppress=False)

        _remove_hotkey = keyboard.remove_hotkey
except ImportError:
    pass
HAS_HOTKEYS = _add_hotkey is not None


class SystemTray(QSystemTrayIcon):
    toggle_requested = Signal()
    brightness_delta = Signal(int)
    brightness_set = Signal(int)
    audio_cycle_requested = Signal()
    preset_selected = Signal(str)
    show_window_requested = Signal()
    quit_requested = Signal()
    compact_view_requested = Signal()

    def __init__(self, config, parent=None):
        base = sys._MEIPASS if getattr(sys, "frozen", False) else os.path.dirname(os.path.dirname(__file__))
        super().__init__(QIcon(os.path.join(base, "assets", "icon.ico")), parent)
        self._config = config
        self._hotkey_handles = []
        self.hotkey_errors = []
        self.setToolTip("Nanoleaf Screen Mirror")
        self._build_menu()
        self.setup_hotkeys()
        self.activated.connect(self._on_activated)

    def _build_menu(self):
        # setContextMenu does not take ownership of the menu
        self._menu = menu = QMenu()
        self.status_action = menu.addAction("대기 중")
        self.status_action.setEnabled(False)
        menu.addSeparator()
        self.onoff_action = menu.addAction("시작", self.toggle_requested.emit)
        menu.addAction("소리 모드 바꾸기", self.audio_cycle_requested.emit)
        self._preset_menu = menu.addMenu("프리셋")
        brightness = menu.addMenu("밝기")
        for percent in (25, 50, 75, 100):
            brightness.addAction(f"{percent}%", lambda p=percent: self.brightness_set.emit(p))
        menu.addSeparator()
        menu.addAction("미니 창", self.compact_view_requested.emit)
        menu.addAction("창 열기", self.show_window_requested.emit)
        menu.addSeparator()
        menu.addAction("종료", self.quit_requested.emit)
        self.update_preset_menu([])
        self.setContextMenu(menu)

    def update_preset_menu(self, names, current_name=None):
        if self._preset_menu is None:
            return
        self._preset_menu.clear()
        for name in names:
            action = self._preset_menu.addAction(name.replace("&", "&&"))
            action.setCheckable(True)
            action.setChecked(name == current_name)
            action.triggered.connect(lambda _checked, n=name: self.preset_selected.emit(n))
        if not names:
            self._preset_menu.addAction("저장한 프리셋 없음").setEnabled(False)

    # ── Hotkeys ──

    def setup_hotkeys(self):
        if not HAS_HOTKEYS:
            return
        self._clear_hotkeys()
        self.hotkey_errors = []
        options = self._config.get("options", {})
        if not options.get("hotkey_enabled", True):
            return
        for key, callback in (
                ("hotkey_toggle", self.toggle_requested.emit),
                ("hotkey_bright_up", lambda: self.brightness_delta.emit(10)),
                ("hotkey_bright_down", lambda: self.brightness_delta.emit(-10)),
                ("hotkey_audio_cycle", self.audio_cycle_requested.emit),
                ("hotkey_compact_view", self.compact_view_requested.emit)):
            hotkey = options.get(key, DEFAULT_CONFIG["options"][key]).strip()
            if not hotkey:
                continue
            try:
                self._hotkey_handles.append(_add_hotkey(hotkey, callback))
            except Exception as e:
                self.hotkey_errors.append(f"{hotkey}: {e}")
                print(f"[hotkey] '{hotkey}': {e}")

    def _clear_hotkeys(self):
        for handle in self._hotkey_handles:
            try:
                _remove_hotkey(handle)
            except (ValueError, KeyError):
                pass
        self._hotkey_handles.clear()

    # ── State ──

    def update_status(self, text):
        self.status_action.setText(text)
        self.setToolTip(f"Nanoleaf Screen Mirror - {text}")

    def set_engine_running(self, running):
        self.onoff_action.setText("중지" if running else "시작")

    def _on_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_window_requested.emit()

    def cleanup(self):
        self._clear_hotkeys()
        if self._menu is not None:
            self._menu.deleteLater()
            self._menu = self._preset_menu = None
