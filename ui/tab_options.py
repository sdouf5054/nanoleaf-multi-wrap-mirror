"""옵션 탭 — 시스템 트레이, 글로벌 핫키, 시작프로그램 설정 (PySide6)

[ADR-032] PowerShell .lnk 대신 winreg Registry Run key 사용 (RETHINK→C)

[Phase 8 변경]
- "미러링" 표현 → 모드 중립적 표현으로 전면 교체
- auto_start_mirror → auto_start_engine 키 이름 변경

[★ 오디오 모드 순환 핫키 추가]
- hotkey_audio_cycle: 편집 행 추가
- 기본값 없음 (사용자가 명시적으로 설정)
- 동작 설명 라벨 추가

[QSS 테마] 인라인 setStyleSheet → palette 참조 + property 기반으로 전환.
  - HotkeyEdit: idle/listening 동적 스타일은 인라인 유지 (palette 참조)
  - 힌트 라벨: setProperty("role", "hint")

[exe 배포]
- ★ verify_startup_path(): 등록된 경로가 현재 exe와 다르면 자동 갱신
  - _save()에서 호출 + main.py 초기화에서 호출 권장
"""

import os
import sys
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QGroupBox, QCheckBox, QLabel,
    QPushButton, QMessageBox, QHBoxLayout, QLineEdit, QFormLayout, QFrame,
    QComboBox, QScrollArea,
)
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence

from core import startup_macos
from core.config import save_config
from core.platform import IS_MACOS
from ui.dialogs import msg_info, msg_warning
from ui.widgets.no_scroll_filter import NoScrollFilter
from styles.palette import current as _pal_current

# ── F13~F24 가상 키 매핑 ──
_FKEY_MAP = {getattr(Qt.Key, f"Key_F{n}", None): f"f{n}" for n in range(13, 25)}
_MOD_MAP = {Qt.Key.Key_Control: "ctrl", Qt.Key.Key_Shift: "shift", Qt.Key.Key_Alt: "alt", Qt.Key.Key_Meta: "windows"}
_NAMED_KEYS = {
    Qt.Key.Key_Up: "up", Qt.Key.Key_Down: "down", Qt.Key.Key_Left: "left", Qt.Key.Key_Right: "right",
    Qt.Key.Key_Space: "space", Qt.Key.Key_Return: "enter", Qt.Key.Key_Escape: "esc",
    Qt.Key.Key_Tab: "tab", Qt.Key.Key_Delete: "delete", Qt.Key.Key_Home: "home",
    Qt.Key.Key_End: "end", Qt.Key.Key_PageUp: "page up", Qt.Key.Key_PageDown: "page down",
}


def _qt_key_to_str(event):
    key = event.key()
    mods = event.modifiers()
    if key in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta): return None
    if IS_MACOS: return _mac_key_to_str(event)
    parts = []
    if mods & Qt.KeyboardModifier.ControlModifier: parts.append("ctrl")
    if mods & Qt.KeyboardModifier.ShiftModifier: parts.append("shift")
    if mods & Qt.KeyboardModifier.AltModifier: parts.append("alt")
    if mods & Qt.KeyboardModifier.MetaModifier: parts.append("windows")
    if key in _FKEY_MAP: parts.append(_FKEY_MAP[key])
    elif key in _NAMED_KEYS: parts.append(_NAMED_KEYS[key])
    else:
        ch = chr(key).lower() if 32 <= key < 127 else None
        if ch is None: return None
        parts.append(ch)
    return "+".join(parts)


def _mac_key_to_str(event):
    from core.hotkeys_macos import key_name
    name = key_name(event.nativeVirtualKey())   # event.key() varies with Korean input and Option
    if name is None: return None
    mods = event.modifiers()
    parts = []
    # On macOS Qt reports Command as Control and Control as Meta
    if mods & Qt.KeyboardModifier.MetaModifier: parts.append("ctrl")
    if mods & Qt.KeyboardModifier.ShiftModifier: parts.append("shift")
    if mods & Qt.KeyboardModifier.AltModifier: parts.append("alt")
    if mods & Qt.KeyboardModifier.ControlModifier: parts.append("cmd")
    return "+".join(parts + [name])


class HotkeyEdit(QLineEdit):
    def __init__(self, placeholder="예: ctrl+shift+o  또는  f13", parent=None):
        super().__init__(parent)
        self._listening = False; self._original_text = ""
        self.setPlaceholderText(placeholder); self.setReadOnly(True); self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("hotkeyEdit")
        self.setMinimumHeight(28)

    def _set_idle_style(self):
        self.setProperty("editState", "idle")
        self.style().unpolish(self)
        self.style().polish(self)

    def _set_listening_style(self):
        self.setProperty("editState", "listening")
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton: self._start_listening()
        super().mousePressEvent(event)

    def _start_listening(self):
        self._original_text = self.text(); self._listening = True; self.setText("키를 누르세요…"); self._set_listening_style(); self.setFocus()

    def keyPressEvent(self, event):
        if not self._listening: return
        if event.key() == Qt.Key.Key_Escape:
            self.setText(self._original_text); self._listening = False; self._set_idle_style(); return
        hotkey = _qt_key_to_str(event)
        if hotkey: self.setText(hotkey); self._listening = False; self._set_idle_style()

    def focusOutEvent(self, event):
        if self._listening: self.setText(self._original_text); self._listening = False; self._set_idle_style()
        super().focusOutEvent(event)


# ── ADR-032: Registry Run key ──

_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_REG_NAME = "NanoleafMirror"


def _is_startup_registered():
    if IS_MACOS: return startup_macos.is_registered()
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_KEY, 0, winreg.KEY_READ)
        winreg.QueryValueEx(key, _REG_NAME); winreg.CloseKey(key); return True
    except Exception: return False


def _register_startup():
    if IS_MACOS: return startup_macos.register()
    try:
        import winreg
        if getattr(sys, 'frozen', False):
            cmd = f'"{sys.executable}" --startup'
        else:
            pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
            if not os.path.exists(pythonw):
                pythonw = sys.executable
            project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            main_py = os.path.join(project_root, "main.py")
            cmd = f'"{pythonw}" "{main_py}" --startup'
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_KEY, 0, winreg.KEY_SET_VALUE)
        winreg.SetValueEx(key, _REG_NAME, 0, winreg.REG_SZ, cmd)
        winreg.CloseKey(key)
        return True
    except Exception:
        return False


def _unregister_startup():
    if IS_MACOS: return startup_macos.unregister()
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_KEY, 0, winreg.KEY_SET_VALUE)
        winreg.DeleteValue(key, _REG_NAME); winreg.CloseKey(key)
    except Exception: pass


def verify_startup_path():
    """★ 시작프로그램에 등록된 경로가 현재 exe와 다르면 자동 갱신.

    exe를 이동하거나 업데이트한 뒤에도 시작프로그램이 정상 동작하도록 보장.
    앱 초기화 시(main.py 또는 OptionsTab.__init__) 한 번 호출.

    비-frozen 환경(스크립트 실행)에서도 동작하지만,
    frozen 환경에서 가장 유의미함.
    """
    if IS_MACOS: return startup_macos.verify()
    if not _is_startup_registered():
        return  # 등록 안 되어 있으면 할 일 없음

    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_KEY, 0, winreg.KEY_READ)
        registered_cmd, _ = winreg.QueryValueEx(key, _REG_NAME)
        winreg.CloseKey(key)
    except Exception:
        return  # 읽기 실패 → 무시

    # 현재 환경의 올바른 커맨드 계산
    if getattr(sys, 'frozen', False):
        expected_cmd = f'"{sys.executable}" --startup'
    else:
        pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.exists(pythonw):
            pythonw = sys.executable
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        main_py = os.path.join(project_root, "main.py")
        expected_cmd = f'"{pythonw}" "{main_py}" --startup'

    if registered_cmd.strip('"').lower() != expected_cmd.strip('"').lower():
        _register_startup()


class OptionsTab(QWidget):
    def __init__(self, config, main_window=None, parent=None):
        super().__init__(parent)
        self.config = config; self.main_window = main_window
        if "options" not in self.config: self.config["options"] = {}
        self.opt = self.config["options"]
        self._saved_theme = self.opt.get("theme", "light")  # ★ 저장된 테마 추적
        self._build_ui()

        # ★ 앱 시작 시 시작프로그램 경로 자동 검증
        verify_startup_path()

    def _build_ui(self):
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        layout = QVBoxLayout(container); layout.setSpacing(14)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        scroll.setWidget(container)

        # 테마
        theme_group = QGroupBox("테마")
        theme_layout = QHBoxLayout(theme_group)
        theme_layout.addWidget(QLabel("UI 테마:"))
        self.combo_theme = QComboBox()
        self.combo_theme.addItem("라이트", "light")
        self.combo_theme.addItem("다크", "dark")
        saved_theme = self.opt.get("theme", "light")
        self.combo_theme.setCurrentIndex(0 if saved_theme == "light" else 1)
        self.combo_theme.currentIndexChanged.connect(self._on_theme_changed)
        self.combo_theme.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.combo_theme.installEventFilter(NoScrollFilter(self))
        theme_layout.addWidget(self.combo_theme)
        theme_hint = QLabel("옵션 저장해야 유지됩니다.")
        theme_hint.setProperty("role", "hint")
        theme_layout.addWidget(theme_hint)
        theme_layout.addStretch()
        layout.addWidget(theme_group)

        # 시스템 트레이
        tray_group = QGroupBox("시스템 트레이"); tray_layout = QVBoxLayout(tray_group)
        self.chk_tray = QCheckBox("시스템 트레이 아이콘 표시"); self.chk_tray.setChecked(self.opt.get("tray_enabled", True))
        self.chk_tray.stateChanged.connect(self._on_tray_changed); tray_layout.addWidget(self.chk_tray)
        self.chk_minimize = QCheckBox("실행 중 창 닫기 시 트레이로 최소화"); self.chk_minimize.setChecked(self.opt.get("minimize_to_tray", True))
        tray_layout.addWidget(self.chk_minimize); layout.addWidget(tray_group)

        # 글로벌 핫키
        hotkey_group = QGroupBox("글로벌 핫키"); hotkey_layout = QVBoxLayout(hotkey_group)
        self.chk_hotkey = QCheckBox("글로벌 핫키 사용"); self.chk_hotkey.setChecked(self.opt.get("hotkey_enabled", True))
        self.chk_hotkey.stateChanged.connect(self._on_hotkey_enabled_changed); hotkey_layout.addWidget(self.chk_hotkey)
        hint = QLabel("버튼을 클릭한 뒤 원하는 키를 누르면 자동으로 입력됩니다.")
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        hotkey_layout.addWidget(hint)
        line = QFrame(); line.setFrameShape(QFrame.Shape.HLine); line.setFrameShadow(QFrame.Shadow.Sunken); hotkey_layout.addWidget(line)
        form = QFormLayout(); form.setLabelAlignment(Qt.AlignmentFlag.AlignRight); form.setSpacing(8)
        self.edit_toggle = HotkeyEdit(); self.edit_toggle.setText(self.opt.get("hotkey_toggle", "ctrl+shift+o")); form.addRow("엔진 On/Off :", self.edit_toggle)
        self.edit_bright_up = HotkeyEdit(); self.edit_bright_up.setText(self.opt.get("hotkey_bright_up", "ctrl+shift+up")); form.addRow("밝기 +10% :", self.edit_bright_up)
        self.edit_bright_down = HotkeyEdit(); self.edit_bright_down.setText(self.opt.get("hotkey_bright_down", "ctrl+shift+down")); form.addRow("밝기 -10% :", self.edit_bright_down)
        self.edit_audio_cycle = HotkeyEdit()
        self.edit_audio_cycle.setText(self.opt.get("hotkey_audio_cycle", ""))
        form.addRow("오디오 모드 순환 :", self.edit_audio_cycle)
        hotkey_layout.addLayout(form)

        audio_cycle_hint = QLabel(
            "OFF → 기본 모드로 ON · ON → 다음 모드 순환 · 한 바퀴 후 OFF\n"
            "Pulse부터 시작하여 전체를 한 바퀴 돕니다"
        )
        audio_cycle_hint.setProperty("role", "hint")
        audio_cycle_hint.setWordWrap(True)
        hotkey_layout.addWidget(audio_cycle_hint)

        self.edit_compact_view = HotkeyEdit()
        self.edit_compact_view.setText(self.opt.get("hotkey_compact_view", ""))
        form.addRow("컴팩트 뷰 토글 :", self.edit_compact_view)

        self.lbl_hotkey_errors = QLabel()
        self.lbl_hotkey_errors.setWordWrap(True)
        self.lbl_hotkey_errors.hide()
        hotkey_layout.addWidget(self.lbl_hotkey_errors)

        btn_reset_hk = QPushButton("↩ 핫키 기본값 복원"); btn_reset_hk.setFixedWidth(160); btn_reset_hk.clicked.connect(self._reset_hotkeys); hotkey_layout.addWidget(btn_reset_hk)
        layout.addWidget(hotkey_group)

        # 잠금 화면
        lock_group = QGroupBox("잠금 화면 동작"); lock_layout = QVBoxLayout(lock_group)
        self.chk_lock_stop = QCheckBox("잠금 화면(Win+L) 시 엔진 자동 중지 및 LED 소등"); self.chk_lock_stop.setChecked(self.opt.get("turn_off_on_lock", True))
        lock_layout.addWidget(self.chk_lock_stop)
        lock_note = QLabel("• 체크 시: 잠금 화면 진입 시 LED가 꺼지고, 잠금 해제 후 자동으로 재시작됩니다.")
        lock_note.setProperty("role", "hint")
        lock_note.setWordWrap(True)
        lock_layout.addWidget(lock_note); layout.addWidget(lock_group)

        # 시작프로그램
        startup_group = QGroupBox("Windows 시작프로그램"); startup_layout = QVBoxLayout(startup_group)
        self.chk_startup = QCheckBox("Windows 시작 시 자동 실행"); self.chk_startup.setChecked(_is_startup_registered())
        startup_layout.addWidget(self.chk_startup)
        self.chk_auto_engine = QCheckBox("실행 시 기본값 설정으로 엔진 자동 시작")
        self.chk_auto_engine.setChecked(self.opt.get("auto_start_engine", self.opt.get("auto_start_mirror", False)))
        startup_layout.addWidget(self.chk_auto_engine)
        startup_note = QLabel(
            "※ 시작프로그램 등록 시 창 없이 트레이로 바로 실행됩니다.\n"
            "※ 엔진 자동 시작 시 컨트롤 탭의 기본값 토글 설정을 사용합니다."
        )
        startup_note.setProperty("role", "hint")
        startup_note.setWordWrap(True)
        startup_layout.addWidget(startup_note); layout.addWidget(startup_group)

        if IS_MACOS:
            hint.setText(
                "버튼을 클릭한 뒤 원하는 키를 누르면 자동으로 입력됩니다.\n"
                "F1~F20은 단독으로, 다른 키는 ctrl, alt, cmd 중 하나와 함께 쓸 수 있습니다."
            )
            lock_group.setTitle("화면 잠금·잠자기 동작")
            self.chk_lock_stop.setText("화면이 잠기거나 꺼지면 엔진 자동 중지 및 LED 소등")
            lock_note.setText("• 체크 시: 잠금, 잠자기, 화면 끄기 시 LED가 꺼지고, 돌아오면 자동으로 재시작됩니다.")
            startup_group.setTitle("시작 설정")
            self.chk_startup.setText("로그인 시 자동 실행")
            startup_text = (
                "※ 다음 로그인부터 창 없이 메뉴 막대로 바로 실행됩니다.\n"
                "※ 엔진 자동 시작 시 컨트롤 탭의 기본값 토글 설정을 사용합니다."
            )
            if not getattr(sys, 'frozen', False):
                startup_text += (
                    "\n※ 소스에서 실행 중입니다. 자동 실행된 앱은 터미널과 별개이므로 "
                    "화면 기록 권한을 python에 따로 허용해야 합니다."
                )
            startup_note.setText(startup_text)

        # 저장
        btn_layout = QHBoxLayout()
        btn_layout.setContentsMargins(10, 6, 10, 6)
        btn_save = QPushButton("옵션 저장"); btn_save.clicked.connect(self._save); btn_layout.addWidget(btn_save); btn_layout.addStretch()
        layout.addStretch()
        outer.addLayout(btn_layout)
        self._on_hotkey_enabled_changed(self.chk_hotkey.checkState())

    def showEvent(self, event):
        super().showEvent(event)
        self._update_hotkey_errors()

    def _update_hotkey_errors(self):
        tray = getattr(self.main_window, "tray", None)
        errors = tray.hotkey_errors if tray is not None else []
        self.lbl_hotkey_errors.setText("⚠ 등록하지 못한 핫키\n" + "\n".join(errors))
        self.lbl_hotkey_errors.setVisible(bool(errors))

    def _on_tray_changed(self, state):
        if not bool(state):
            # ★ 트레이 해제 → 최소화도 같이 해제 + 비활성화
            self.chk_minimize.setChecked(False)
            self.chk_minimize.setEnabled(False)
        else:
            # ★ 트레이 활성 → 최소화 체크박스 활성화 (수동으로 켜야 함)
            self.chk_minimize.setEnabled(True)
    def _on_hotkey_enabled_changed(self, state):
        enabled = bool(state)
        self.edit_toggle.setEnabled(enabled); self.edit_bright_up.setEnabled(enabled); self.edit_bright_down.setEnabled(enabled)
        self.edit_audio_cycle.setEnabled(enabled)
        self.edit_compact_view.setEnabled(enabled)
    def _reset_hotkeys(self):
        self.edit_toggle.setText("ctrl+shift+o"); self.edit_bright_up.setText("ctrl+shift+up"); self.edit_bright_down.setText("ctrl+shift+down")
        self.edit_audio_cycle.setText("ctrl+shift+a")
        self.edit_compact_view.setText("ctrl+shift+s")

    def _on_theme_changed(self, _index):
        """★ 테마 콤보 변경 시 즉시 미리보기 적용."""
        new_theme = self.combo_theme.currentData()
        from PySide6.QtWidgets import QApplication
        from styles import load_theme
        load_theme(QApplication.instance(), new_theme)

    def revert_theme(self):
        """★ 저장 없이 옵션 탭을 떠날 때 원래 테마로 복귀."""
        current_combo = self.combo_theme.currentData()
        if current_combo != self._saved_theme:
            from PySide6.QtWidgets import QApplication
            from styles import load_theme
            load_theme(QApplication.instance(), self._saved_theme)
            self.combo_theme.blockSignals(True)
            self.combo_theme.setCurrentIndex(
                0 if self._saved_theme == "light" else 1
            )
            self.combo_theme.blockSignals(False)

    def _save(self):
        # ★ 테마
        self.opt["theme"] = self.combo_theme.currentData()
        self._saved_theme = self.opt["theme"]

        self.opt["tray_enabled"] = self.chk_tray.isChecked()
        self.opt["hotkey_enabled"] = self.chk_hotkey.isChecked()
        self.opt["minimize_to_tray"] = self.chk_minimize.isChecked()
        self.opt["auto_start_engine"] = self.chk_auto_engine.isChecked()
        self.opt["turn_off_on_lock"] = self.chk_lock_stop.isChecked()
        self.opt["hotkey_toggle"] = self.edit_toggle.text().strip()
        self.opt["hotkey_bright_up"] = self.edit_bright_up.text().strip()
        self.opt["hotkey_bright_down"] = self.edit_bright_down.text().strip()
        self.opt["hotkey_audio_cycle"] = self.edit_audio_cycle.text().strip()
        self.opt["hotkey_compact_view"] = self.edit_compact_view.text().strip()

        self.opt.pop("auto_start_mirror", None)

        save_config(self.config)

        if self.chk_startup.isChecked():
            # On macOS verify() keeps a path that still exists, so saving is what updates it
            if IS_MACOS or not _is_startup_registered():
                if not _register_startup(): msg_warning(self, "오류", "시작프로그램 등록에 실패했습니다.")
        else:
            if _is_startup_registered(): _unregister_startup()

        # ★ 시작프로그램 경로 검증 (저장 시마다)
        verify_startup_path()

        if self.main_window and hasattr(self.main_window, "tray"):
            if self.opt["tray_enabled"]: self.main_window.tray.show()
            else: self.main_window.tray.hide()
            self.main_window.tray.setup_hotkeys()
            self._update_hotkey_errors()

        msg_info(self, "저장", "옵션이 저장되었습니다.")
