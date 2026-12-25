"""Options page; every change is saved and applied at once.

OptionsTab(config, tray)
    Signal: engine_settings_changed(): a running engine needs a restart to use them

verify_startup_path(): corrects the launch at login after the app was moved

Side effects: writes config["options"], config["mirror"]["target_fps"] and config.json, the
registry key or LaunchAgent for the launch at login, and registers the hotkeys again.
"""

import os
import re
import sys

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QApplication, QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from core import startup_macos
from core import diagnostics
from core.audio_engine import list_loopback_devices
from core.config import DEFAULT_CONFIG, save_config
from core.platform import IS_MACOS
from core.version import VERSION
from styles import load_theme
from ui.dialogs import msg_warning
from ui.widgets.form import Card, ChoiceRow, SliderRow, ToggleRow, button, hint, rule, scroll_page, set_role
from ui.widgets.hotkey_edit import HotkeyEdit
from ui.widgets.toggle_switch import ToggleSwitch

_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_REG_APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
_REG_NAME = "NanoleafMirror"
_MAX_FPS = 36

_TRAY = "메뉴 막대" if IS_MACOS else "트레이"


def _startup_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --startup'
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pythonw):
        pythonw = sys.executable
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return f'"{pythonw}" "{os.path.join(root, "main.py")}" --startup'


def _read_registry(path):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ) as key:
            return winreg.QueryValueEx(key, _REG_NAME)[0]
    except Exception:
        return None


def _delete_registry(path):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, _REG_NAME)
    except Exception:
        pass


def _is_startup_registered():
    if IS_MACOS:
        return startup_macos.is_registered()
    # Task Manager turns an entry off with an odd first byte here and leaves the Run key as it is
    approval = _read_registry(_REG_APPROVED_KEY)
    return _read_registry(_REG_KEY) is not None and not (approval and approval[0] & 1)


def _write_startup_command():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, _REG_NAME, 0, winreg.REG_SZ, _startup_command())
        return True
    except Exception:
        return False


def _register_startup():
    if IS_MACOS:
        return startup_macos.register()
    _delete_registry(_REG_APPROVED_KEY)      # it would keep an entry off that was turned off in Task Manager
    return _write_startup_command()


def _unregister_startup():
    if IS_MACOS:
        startup_macos.unregister()
    else:
        _delete_registry(_REG_KEY)


def verify_startup_path():
    if IS_MACOS:
        startup_macos.verify()
        return
    registered = _read_registry(_REG_KEY)
    if registered is None or registered.lower() == _startup_command().lower():
        return
    # A run from source leaves the entry of an installed app alone
    is_missing = not all(os.path.exists(path) for path in re.findall(r'"([^"]+)"', registered))
    if getattr(sys, "frozen", False) or is_missing:
        _write_startup_command()


class OptionsTab(QWidget):
    engine_settings_changed = Signal()

    def __init__(self, config, tray=None, engine_ctrl=None, parent=None):
        super().__init__(parent)
        self.config = config
        self.opt = config.setdefault("options", {})
        self.tray = tray
        self._engine_ctrl = engine_ctrl
        self._fps_timer = QTimer(self)
        self._fps_timer.setSingleShot(True)
        self._fps_timer.setInterval(500)
        self._fps_timer.timeout.connect(self._save_engine_settings)
        self._build_ui()
        verify_startup_path()

    # ── Build ──

    def _build_ui(self):
        content = QWidget()
        columns = QHBoxLayout(content)
        columns.setContentsMargins(16, 16, 16, 16)
        columns.setSpacing(12)
        left, right = QVBoxLayout(), QVBoxLayout()
        for column in (left, right):
            column.setSpacing(12)
            columns.addLayout(column, 1)
        left.addWidget(self._build_window_card())
        left.addWidget(self._build_start_card())
        left.addWidget(self._build_performance_card())
        if not IS_MACOS:
            left.addWidget(self._build_audio_card())
        left.addStretch()
        right.addWidget(self._build_hotkey_card())
        right.addWidget(self._build_info_card())
        right.addStretch()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll_page(content))

    def _build_window_card(self):
        card = Card("일반")
        self.choice_theme = ChoiceRow([("라이트", "light"), ("다크", "dark")])
        self.choice_theme.set_data(self.opt.get("theme", "light"))
        self.choice_theme.currentIndexChanged.connect(self._on_theme_changed)
        theme = QHBoxLayout()
        theme.addWidget(QLabel("테마"), 1)
        theme.addWidget(self.choice_theme)
        card.body.addLayout(theme)
        self.toggle_tray = self._add_toggle(card, f"{_TRAY} 아이콘", "", self.opt.get("tray_enabled", True))
        self.toggle_tray.toggled.connect(self._on_tray_toggled)
        self.toggle_minimize = self._add_toggle(
            card, f"창을 닫으면 {_TRAY}로 최소화", "", self.opt.get("minimize_to_tray", True))
        self.toggle_minimize.setEnabled(self.toggle_tray.isChecked())
        self.toggle_minimize.toggled.connect(lambda on: self._save_option("minimize_to_tray", on))
        return card

    def _build_start_card(self):
        card = Card("자동 실행")
        text = f"창 없이 {_TRAY}로 실행됩니다"
        if IS_MACOS and not getattr(sys, "frozen", False):
            text += "\n소스에서 실행 중이라 python에 화면 기록 권한이 따로 필요합니다"
        self.toggle_startup = self._add_toggle(
            card, "로그인 시 자동 실행" if IS_MACOS else "Windows 시작 시 자동 실행", text,
            _is_startup_registered(), divider=False)
        self.toggle_startup.toggled.connect(self._on_startup_toggled)
        self.toggle_auto_engine = self._add_toggle(
            card, "앱 실행 시 LED 자동 켜기", "",
            self.opt.get("auto_start_engine", False))
        self.toggle_auto_engine.toggled.connect(lambda on: self._save_option("auto_start_engine", on))
        self.toggle_lock_stop = self._add_toggle(
            card, "화면 잠금 시 LED 끄기", "화면 꺼짐·잠자기 포함, 돌아오면 다시 켜집니다",
            self.opt.get("turn_off_on_lock", True))
        self.toggle_lock_stop.toggled.connect(lambda on: self._save_option("turn_off_on_lock", on))
        return card

    def _build_performance_card(self):
        card = Card("성능")
        fps = self.config.get("mirror", {}).get("target_fps", _MAX_FPS)
        self.slider_fps = SliderRow("FPS", 2, _MAX_FPS, min(fps, _MAX_FPS), "{}")
        self.slider_fps.valueChanged.connect(self._on_fps_changed)
        card.body.addWidget(self.slider_fps)
        card.body.addWidget(hint("낮추면 CPU 사용량이 줄어듭니다"))
        return card

    def _build_audio_card(self):
        card = Card("오디오 장치")
        card.header.addWidget(button("새로고침", "link", self._list_audio_devices))
        self.combo_audio_device = QComboBox()
        self.combo_audio_device.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._list_audio_devices()
        self.combo_audio_device.activated.connect(self._on_audio_device_chosen)
        card.body.addWidget(self.combo_audio_device)
        return card

    def _build_hotkey_card(self):
        card = Card("단축키")
        self.toggle_hotkeys = ToggleSwitch()
        self.toggle_hotkeys.setAccessibleName("단축키 사용")
        self.toggle_hotkeys.setChecked(self.opt.get("hotkey_enabled", True))
        self.toggle_hotkeys.toggled.connect(self._on_hotkeys_toggled)
        card.header.addWidget(self.toggle_hotkeys)

        self.hotkey_edits = {}
        for key, name, text in (
                ("hotkey_toggle", "시작 / 중지", ""),
                ("hotkey_bright_up", "밝기 +10%", ""),
                ("hotkey_bright_down", "밝기 -10%", ""),
                ("hotkey_audio_cycle", "오디오 모드 전환", "꺼짐 → Pulse → … → 꺼짐"),
                ("hotkey_compact_view", "미니 모드", "")):
            if self.hotkey_edits:
                card.body.addWidget(rule())
            row = QHBoxLayout()
            lines = QVBoxLayout()
            lines.setSpacing(1)
            lines.addWidget(QLabel(name))
            if text:
                lines.addWidget(hint(text))
            row.addLayout(lines, 1)
            edit = HotkeyEdit(self.opt.get(key, DEFAULT_CONFIG["options"][key]))
            edit.setAccessibleName(name)
            edit.setEnabled(self.toggle_hotkeys.isChecked())
            edit.hotkey_changed.connect(lambda hotkey, k=key: self._on_hotkey_changed(k, hotkey))
            row.addWidget(edit)
            card.body.addLayout(row)
            self.hotkey_edits[key] = edit

        self.lbl_hotkey_errors = set_role(QLabel(), "warning")
        self.lbl_hotkey_errors.setWordWrap(True)
        self.lbl_hotkey_errors.hide()
        card.body.addWidget(self.lbl_hotkey_errors)
        foot = QHBoxLayout()
        text = "버튼을 누른 뒤 원하는 키를 입력하세요."
        if IS_MACOS:
            text += " F1~F20은 단독으로, 다른 키는 ⌃ ⌥ ⌘ 중 하나와 함께 쓸 수 있습니다."
        else:
            text += " F13~F24는 단독으로, 다른 키는 Ctrl, Alt, Windows 중 하나와 함께 쓸 수 있습니다."
        foot.addWidget(hint(text), 1)
        foot.addSpacing(12)
        foot.addWidget(button("기본값 복원", "link", self._reset_hotkeys))
        card.body.addLayout(foot)
        return card

    def _build_info_card(self):
        card = Card("정보", f"버전 {VERSION}")
        row = QHBoxLayout()
        self.lbl_diagnostics = hint("문의할 때 붙여 넣을 내용입니다. 사용자 이름과 곡 제목은 들어가지 않습니다.")
        row.addWidget(self.lbl_diagnostics, 1)
        row.addSpacing(12)
        row.addWidget(button("진단 정보 복사", on_click=self._copy_diagnostics))
        card.body.addLayout(row)
        return card

    @staticmethod
    def _add_toggle(card, title, text, checked, divider=True):
        if divider:
            card.body.addWidget(rule())
        row = ToggleRow(title, text, checked)
        row.layout().setContentsMargins(0, 0, 0, 0)
        card.body.addWidget(row)
        return row.switch

    # ── Changes ──

    def _save_option(self, key, value):
        self.opt[key] = value
        save_config(self.config)

    def _on_theme_changed(self, _index):
        theme = self.choice_theme.currentData()
        load_theme(QApplication.instance(), theme)
        self._save_option("theme", theme)

    def _on_tray_toggled(self, enabled):
        self._save_option("tray_enabled", enabled)
        if not enabled:
            self.toggle_minimize.setChecked(False)
        self.toggle_minimize.setEnabled(enabled)
        if self.tray is not None:
            self.tray.setVisible(enabled)

    def _on_startup_toggled(self, enabled):
        if not enabled:
            _unregister_startup()
        elif not _register_startup():
            msg_warning(self, "자동 실행", "자동 실행을 등록하지 못했습니다.")
            self.toggle_startup.setChecked(False)

    def _on_fps_changed(self, fps):
        self.config.setdefault("mirror", {})["target_fps"] = fps
        self._fps_timer.start()

    def _save_engine_settings(self):
        save_config(self.config)
        self.engine_settings_changed.emit()

    def _list_audio_devices(self):
        devices = list_loopback_devices()
        old_index = self.opt.pop("audio_device_index", None)      # saved up to version 1.0.2
        if old_index is not None:
            self.opt["audio_device"] = next((name for index, name, *_ in devices if index == old_index), None)
        chosen = self.opt.get("audio_device")
        self.combo_audio_device.clear()
        self.combo_audio_device.addItem("자동 (기본 출력 장치)", None)
        for _index, name, sample_rate, channels in devices:
            self.combo_audio_device.addItem(f"{name} ({sample_rate}Hz, {channels}ch)", name)
        if chosen is not None and self.combo_audio_device.findData(chosen) < 0:
            self.combo_audio_device.addItem(f"{chosen} (연결 안 됨, 지금은 자동)", chosen)
        self.combo_audio_device.setCurrentIndex(max(0, self.combo_audio_device.findData(chosen)))

    def _on_audio_device_chosen(self, _index):
        self.opt["audio_device"] = self.combo_audio_device.currentData()
        self._save_engine_settings()

    # ── Diagnostics ──

    def _copy_diagnostics(self):
        engine = self._engine_ctrl.engine if self._engine_ctrl is not None else None
        QApplication.clipboard().setText(diagnostics.report(self.config, engine))
        self.lbl_diagnostics.setText("복사했습니다. 메시지나 이슈에 붙여 넣으세요.")

    # ── Hotkeys ──

    def _on_hotkeys_toggled(self, enabled):
        for edit in self.hotkey_edits.values():
            edit.setEnabled(enabled)
        self._save_option("hotkey_enabled", enabled)
        self._register_hotkeys()

    def _on_hotkey_changed(self, key, hotkey):
        self._save_option(key, hotkey)
        self._register_hotkeys()

    def _reset_hotkeys(self):
        for key, edit in self.hotkey_edits.items():
            self.opt[key] = DEFAULT_CONFIG["options"][key]
            edit.set_hotkey(self.opt[key])
        save_config(self.config)
        self._register_hotkeys()

    def _register_hotkeys(self):
        if self.tray is not None:
            self.tray.setup_hotkeys()
        self._update_hotkey_errors()

    def _update_hotkey_errors(self):
        errors = self.tray.hotkey_errors if self.tray is not None else []
        self.lbl_hotkey_errors.setText("등록하지 못한 단축키\n" + "\n".join(errors))
        self.lbl_hotkey_errors.setVisible(bool(errors))

    def showEvent(self, event):
        super().showEvent(event)
        self._update_hotkey_errors()

    def cleanup(self):
        self._fps_timer.stop()
