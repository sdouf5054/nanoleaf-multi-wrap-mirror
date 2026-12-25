"""Main window: sidebar with pages and presets, engine control, tray, mini window, lock and sleep handling.

MainWindow(config, start_hidden)
    start_engine(), stop_engine(), allow_close(), show_warning(text, stays)

Side effects: registers global hotkeys through the tray icon, saves config when it closes, and quits
the application after that.
"""

import ctypes
import ctypes.wintypes
import os
import uuid

import psutil
from PySide6.QtCore import QAbstractNativeEventFilter, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
    QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from core import diagnostics
from core.audio_engine import HAS_AUDIO
from core.config import DEFAULT_CONFIG, save_config
from core.device_manager import DeviceManager
from core.engine_controller import EngineController
from core.platform import IS_MACOS
from core.preset import list_presets
from styles.palette import current as current_colors
from ui.compact_bridge import CompactBridge
from ui.compact_window import CompactWindow
from ui.tab_color import ColorTab
from ui.tab_control import ControlTab
from ui.tab_options import OptionsTab
from ui.tab_setup import SetupTab
from ui.tray import SystemTray
from ui.widgets.form import button, set_role

if IS_MACOS:
    from core.app_macos import set_dock_icon

_PERMISSION_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture")

WM_WTSSESSION_CHANGE = 0x02B1
WM_DISPLAYCHANGE = 0x007E
WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8
WM_POWERBROADCAST = 0x0218
PBT_APMRESUMEAUTOMATIC = 0x0012
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMSUSPEND = 0x0004
PBT_POWERSETTINGCHANGE = 0x8013
GUID_SESSION_DISPLAY_STATUS = uuid.UUID("2B84C20E-AD23-4DDF-93DB-05FFBD7EFCA5").bytes_le
WM_SHOW_WINDOW = 0x8001      # WM_APP + 1, sent by a second instance

_SIDEBAR_WIDTH = 188


class PowerSetting(ctypes.Structure):
    """POWERBROADCAST_SETTING of a setting with a DWORD value"""
    _fields_ = [("guid", ctypes.c_ubyte * 16), ("size", ctypes.wintypes.DWORD), ("value", ctypes.wintypes.DWORD)]


class SessionEventFilter(QAbstractNativeEventFilter):
    """Calls callback(event) with the events of core/session_macos.py and "display_change"."""

    def __init__(self, callback):
        super().__init__()
        self._callback = callback
        self._away_reasons = set()      # locked, asleep, display_off; these overlap

    def nativeEventFilter(self, eventType, message):
        if eventType == b"windows_generic_MSG":
            try:
                msg = ctypes.wintypes.MSG.from_address(int(message))
                if msg.message == WM_WTSSESSION_CHANGE:
                    if msg.wParam == WTS_SESSION_LOCK:
                        self._away("locked")
                    elif msg.wParam == WTS_SESSION_UNLOCK:
                        self._back("locked", "asleep", "display_off")
                elif msg.message == WM_DISPLAYCHANGE:
                    self._callback("display_change")
                elif msg.message == WM_POWERBROADCAST:
                    if msg.wParam in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND):
                        self._callback("session_resume")
                        self._back("asleep")
                    elif msg.wParam == PBT_APMSUSPEND:
                        self._away("asleep")
                    elif msg.wParam == PBT_POWERSETTINGCHANGE:
                        setting = PowerSetting.from_address(msg.lParam)
                        if bytes(setting.guid) == GUID_SESSION_DISPLAY_STATUS:
                            if setting.value == 0:      # 1 is on, 2 is dimmed
                                self._away("display_off")
                            else:
                                self._back("display_off")
            except Exception:
                pass
        return False, 0

    def _away(self, reason):
        self._away_reasons.add(reason)
        self._callback("lock")

    def _back(self, *reasons):
        self._away_reasons.difference_update(reasons)
        if not self._away_reasons:
            self._callback("unlock")


class MainWindow(QMainWindow):
    def __init__(self, config, start_hidden=False):
        super().__init__()
        self.config = config
        self._force_quit = False
        self._start_hidden = start_hidden

        self.setWindowTitle("Nanoleaf Screen Mirror")
        self.setMinimumSize(940, 620)

        self.device_manager = DeviceManager(config, parent=self)
        self.engine_ctrl = EngineController(config, parent=self)
        self.tray = SystemTray(config, parent=self)

        self.tab_control = ControlTab(config, engine_ctrl=self.engine_ctrl)
        self.tab_color = ColorTab(config, device_manager=self.device_manager)
        self.tab_setup = SetupTab(config, device_manager=self.device_manager)
        self.tab_options = OptionsTab(config, tray=self.tray, engine_ctrl=self.engine_ctrl)
        self._build_ui()

        self.compact_window = CompactWindow(config)
        self._compact_bridge = CompactBridge(self.compact_window, self.tab_control, self.engine_ctrl)
        self.compact_window.expand_requested.connect(self._show_window)

        self._connect_signals()
        if QSystemTrayIcon.isSystemTrayAvailable() and config.get("options", {}).get("tray_enabled", True):
            self.tray.show()
        self._refresh_preset_menus()

        self._was_running_before_lock = False
        self._session_filter = SessionEventFilter(self._on_session_event)
        QApplication.instance().installNativeEventFilter(self._session_filter)
        try:
            wtsapi32 = ctypes.windll.wtsapi32      # not on macOS, where an early winId() undoes later resizes
            hwnd = int(self.winId())
            wtsapi32.WTSRegisterSessionNotification(hwnd, 0)
            ctypes.windll.user32.RegisterPowerSettingNotification(
                ctypes.wintypes.HWND(hwnd), GUID_SESSION_DISPLAY_STATUS, 0)
            if self._start_hidden:
                ctypes.windll.user32.ShowWindow(hwnd, 0)
        except Exception:
            pass

        self._session_monitor = None
        if IS_MACOS:
            from core.session_macos import SessionMonitor
            self._session_monitor = SessionMonitor(self._on_session_event)

        # Cmd+Q and logout on macOS quit without a closeEvent
        self._shutdown_done = False
        QApplication.instance().aboutToQuit.connect(self._shutdown)

        self._unlock_restart_timer = self._single_shot_timer(3000, self.start_engine)
        self._display_change_timer = self._single_shot_timer(1500, self._on_display_change_settled)
        self._session_resume_timer = self._single_shot_timer(3000, self._on_session_resume_settled)
        self._warning_timer = self._single_shot_timer(5000, self._hide_warning)

        self._process = psutil.Process(os.getpid())
        self._process.cpu_percent()      # the first call only starts the measurement
        self._resource_timer = QTimer(self)
        self._resource_timer.timeout.connect(self._show_resource_usage)
        self._resource_timer.start(2000)

    def _single_shot_timer(self, interval, callback):
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(interval)
        timer.timeout.connect(callback)
        return timer

    # ── Build ──

    def _build_ui(self):
        root = QWidget()
        columns = QHBoxLayout(root)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(0)
        self.setCentralWidget(root)

        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        sidebar.setFixedWidth(_SIDEBAR_WIDTH)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(10, 14, 10, 14)
        side.setSpacing(2)
        columns.addWidget(sidebar)

        content = QVBoxLayout()
        content.setSpacing(0)
        columns.addLayout(content, 1)
        # Status messages are replaced as soon as the engine ends, so the reason is shown here
        self.lbl_permission = set_role(QLabel(), "notice")
        self.lbl_permission.setOpenExternalLinks(True)
        self.lbl_permission.setWordWrap(True)
        self.lbl_permission.hide()
        content.addWidget(self.lbl_permission)
        self.lbl_warning = set_role(QLabel(), "notice")
        self.lbl_warning.setWordWrap(True)
        self.lbl_warning.hide()
        content.addWidget(self.lbl_warning)
        self.lbl_setup = set_role(QLabel(
            "LED 배치를 아직 설정하지 않아 색이 엉뚱한 위치에 나옵니다. LED 설정에서 이 순서로 설정하세요.\n"
            "1. LED 스트립의 값 맞추기   2. 자동 스캔으로 코너 기록   3. 배치 확인   4. 저장"), "notice")
        self.lbl_setup.setWordWrap(True)
        content.addWidget(self.lbl_setup)

        self.pages = QStackedWidget()
        content.addWidget(self.pages, 1)
        self._nav = QButtonGroup(self)
        for name, page in (("조명", self.tab_control), ("색상 보정", self.tab_color),
                           ("LED 설정", self.tab_setup), ("옵션", self.tab_options)):
            item = button(name, "nav")
            item.setCheckable(True)
            self._nav.addButton(item, self.pages.addWidget(page))
            side.addWidget(item)
        self._nav.button(0).setChecked(True)
        self._nav.idClicked.connect(self.pages.setCurrentIndex)

        side.addSpacing(16)
        self.tab_control.preset_list.selected.connect(lambda _name: self.show_page(self.tab_control))
        side.addWidget(self.tab_control.preset_list, 1)
        self.btn_mini = button("미니 모드", on_click=self.toggle_compact_view)
        side.addWidget(self.btn_mini)
        self.lbl_resources = set_role(QLabel(), "hint")
        self.lbl_resources.setContentsMargins(10, 6, 0, 0)
        side.addWidget(self.lbl_resources)

        self._update_setup_notice()
        if not self.lbl_setup.isHidden():
            self.show_page(self.tab_setup)

    def _update_setup_notice(self):
        # The default has about as many LEDs on every side, which fits no real monitor
        is_default = self.config["layout"]["segments"] == DEFAULT_CONFIG["layout"]["segments"]
        self.lbl_setup.setVisible(is_default)

    def show_page(self, page):
        self.pages.setCurrentWidget(page)
        self._nav.button(self.pages.indexOf(page)).setChecked(True)

    def _connect_signals(self):
        tab, ctrl, tray = self.tab_control, self.engine_ctrl, self.tray

        ctrl.status_changed.connect(self._on_status_changed)
        ctrl.error.connect(self._on_error)
        ctrl.running_changed.connect(self._on_running_changed)
        ctrl.engine_stopped.connect(lambda: self.tray.update_status("대기 중"))
        ctrl.fps_updated.connect(tab.update_fps)
        ctrl.spectrum_updated.connect(tab.update_spectrum)
        ctrl.screen_colors_updated.connect(tab.update_preview_colors)
        ctrl.screen_colors_updated.connect(self.compact_window.update_preview_colors)

        tab.request_engine_start.connect(self.start_engine)
        tab.request_engine_stop.connect(self.stop_engine)
        tab.request_engine_pause.connect(self._toggle_pause)
        tab.request_engine_restart.connect(self.start_engine)
        tab.config_applied.connect(self._save_config)
        tab.presets_changed.connect(self._refresh_preset_menus)

        for page in (self.tab_color, self.tab_setup):
            page.request_mirror_stop.connect(self._stop_engine_for_tab)
            page.saved.connect(self._on_settings_saved)
        self.tab_options.engine_settings_changed.connect(self._on_settings_saved)

        tray.toggle_requested.connect(tab.toggle_engine)
        tray.brightness_delta.connect(self._change_brightness)
        tray.brightness_set.connect(tab.slider_master_brightness.setValue)
        tray.audio_cycle_requested.connect(self._on_audio_cycle)
        tray.preset_selected.connect(self._on_tray_preset_selected)
        tray.show_window_requested.connect(self._show_window)
        tray.quit_requested.connect(self._quit)
        tray.compact_view_requested.connect(self.toggle_compact_view)

    def _show_resource_usage(self):
        if not self.lbl_resources.isVisible():
            return
        try:
            cpu = self._process.cpu_percent() / (psutil.cpu_count() or 1)
            memory = self._process.memory_full_info()
        except psutil.Error:
            return
        used = getattr(memory, "uss", memory.rss) / (1024 * 1024)
        self.lbl_resources.setText(f"CPU {cpu:.0f}% · 메모리 {used:.0f} MB")

    # ── Mini window ──

    def toggle_compact_view(self):
        if self.compact_window.isVisible():
            self.compact_window.hide()
        else:
            self.compact_window.adjustSize()
            self._place_compact_window()
            self.compact_window.show()

    def _place_compact_window(self):
        """To the right of this window, or in the lower right corner while this window is hidden."""
        compact = self.compact_window
        area = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        if self.isVisible():
            x, y = self.geometry().right() + 10, self.geometry().top() - 30
        else:
            x, y = area.right() - compact.width() - 20, area.bottom() - compact.height() - 60
        x = max(area.left(), min(x, area.right() - compact.width()))
        y = max(area.top(), min(y, area.bottom() - compact.height()))
        compact.move(x, y)

    # ── Engine ──

    def start_engine(self):
        """Also restarts a running engine."""
        self.device_manager.force_release()
        self.engine_ctrl.set_audio_device(self.config.get("options", {}).get("audio_device"))
        self.engine_ctrl.start_engine(initial_params=self.tab_control.build_engine_params())
        last = self.tab_control.last_media_confirmed
        if last and self.engine_ctrl.engine:
            self.engine_ctrl.engine.media_detector.last_confirmed = last

    def stop_engine(self):
        self.engine_ctrl.stop_engine()

    def _stop_engine_for_tab(self):
        """Frees the USB device for a settings page."""
        if self.engine_ctrl.is_running:
            self.engine_ctrl.stop_engine_sync()
            self._show_status("중지 (LED 설정 중)")

    def _on_settings_saved(self):
        self._update_setup_notice()
        self.tab_control.monitor_preview.reload()
        self.compact_window.monitor_preview.reload()
        self.tab_control.restart_engine()

    def _toggle_pause(self):
        self.tab_control.set_paused(self.engine_ctrl.toggle_pause())

    def _change_brightness(self, delta):
        slider = self.tab_control.slider_master_brightness
        slider.setValue(slider.value() + delta)

    def _on_audio_cycle(self):
        if not HAS_AUDIO:
            return
        self.tab_control.cycle_audio_mode()
        if not self.engine_ctrl.is_running:
            self.start_engine()

    def _on_tray_preset_selected(self, name):
        if self.tab_control.select_preset_by_name(name):
            if not self.engine_ctrl.is_running:
                self.start_engine()

    def _refresh_preset_menus(self):
        self.tray.update_preset_menu(list_presets(), self.tab_control.current_preset_name)

    def _save_config(self):
        self.tab_control.sync_config()
        save_config(self.config)

    # ── Messages ──

    def _show_status(self, text):
        self.tab_control.update_status(text)

    def _on_status_changed(self, text):
        diagnostics.remember(text)
        self._show_status(text)
        self.tray.update_status(text)

    def show_warning(self, text, stays=False):
        self.lbl_warning.setText(text)
        self.lbl_warning.show()
        if stays:
            self._warning_timer.stop()
        else:
            self._warning_timer.start()

    def _hide_warning(self):
        self.lbl_warning.hide()

    def _on_error(self, msg, severity="critical"):
        diagnostics.remember(f"[{severity}] {msg}")
        if severity == "permission":
            link = f'<a style="color:{current_colors()["warning"]}" href="{_PERMISSION_SETTINGS_URL}">시스템 설정</a>'
            self.lbl_permission.setText(
                f"화면 기록 권한이 필요합니다. {link}에서 허용한 뒤 앱을 다시 실행하세요.")
            self.lbl_permission.setToolTip(msg)
            self.lbl_permission.show()
        if severity not in ("critical", "permission"):
            self.show_warning(msg)
            self.tray.update_status(f"⚠ {msg}")
        elif self.isVisible() and not self._start_hidden:
            # A dialog would cover the permission prompt that macOS shows at the same time
            if severity == "critical":
                QMessageBox.warning(self, "오류", msg)
        else:
            if self.tray.isVisible():
                self.tray.showMessage(
                    "Nanoleaf Mirror — 오류", msg, QSystemTrayIcon.MessageIcon.Warning, 5000)
            if severity == "critical":
                self.show_warning(msg, stays=True)
            self.tray.update_status(f"⚠ {msg}")

    def _on_running_changed(self, running):
        if running:
            self.lbl_permission.hide()
            self._hide_warning()
        self.tray.set_engine_running(running)
        self.tab_control.set_running_state(running)

    # ── Lock, sleep, monitors ──

    def _on_session_event(self, event):
        if event == "display_change":
            self._display_change_timer.start()
            return

        if event == "session_resume":
            # A pending restart reopens USB and capture anyway
            if not self._session_resume_timer.isActive() and not self._unlock_restart_timer.isActive():
                self._session_resume_timer.start()
            return

        turn_off_enabled = self.config.get("options", {}).get("turn_off_on_lock", True)

        if event == "lock":
            if turn_off_enabled and self._unlock_restart_timer.isActive():
                self._unlock_restart_timer.stop()
                self._was_running_before_lock = True
            elif turn_off_enabled and self.engine_ctrl.is_running:
                self._was_running_before_lock = True
                # Sleep is delayed until this handler returns (on Windows for up to 2 s), so the LEDs are off by then
                self.engine_ctrl.stop_engine(wait_ms=3000)

        elif event == "unlock":
            if self._was_running_before_lock:
                self._was_running_before_lock = False
                self._session_resume_timer.stop()
                self._unlock_restart_timer.start()
                self._show_status("3초 후 다시 켜집니다")

    def _on_display_change_settled(self):
        self.engine_ctrl.on_display_changed()

    def _on_session_resume_settled(self):
        self.engine_ctrl.on_session_resume()

    # ── Window ──

    def nativeEvent(self, eventType, message):
        # On macOS the message is an NSEvent pointer, which must not be read as MSG
        if eventType != b"windows_generic_MSG":
            return super().nativeEvent(eventType, message)
        try:
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == WM_SHOW_WINDOW:
                self._show_window()
                return True, 0
        except Exception:
            pass
        return super().nativeEvent(eventType, message)

    def _show_window(self):
        self._start_hidden = False
        self.show()
        self.showNormal()
        self.activateWindow()
        self.raise_()

    def showEvent(self, event):
        super().showEvent(event)
        if IS_MACOS and not event.spontaneous():
            set_dock_icon(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        if IS_MACOS and not event.spontaneous():      # minimizing is spontaneous
            set_dock_icon(False)

    def allow_close(self):
        self._force_quit = True

    def _quit(self):
        self.allow_close()
        self.close()

    def closeEvent(self, event):
        if self._force_quit:
            self._shutdown()
            event.accept()
            return

        opts = self.config.get("options", {})
        minimize = (opts.get("minimize_to_tray", True)
                    and opts.get("tray_enabled", True))

        if minimize and QSystemTrayIcon.isSystemTrayAvailable():
            event.ignore()
            self.hide()
        else:
            self._shutdown()
            event.accept()

    def _shutdown(self):
        if self._shutdown_done:
            return
        self._shutdown_done = True
        for timer in (self._unlock_restart_timer, self._display_change_timer, self._session_resume_timer,
                      self._warning_timer, self._resource_timer):
            timer.stop()
        if self._session_monitor is not None:
            self._session_monitor.stop()
        self.engine_ctrl.cleanup()
        for page in (self.tab_control, self.tab_color, self.tab_setup, self.tab_options):
            page.cleanup()
        self.device_manager.cleanup()
        self.tray.cleanup()
        self.tray.hide()
        self.compact_window.close()

        try:
            ctypes.windll.wtsapi32.WTSUnRegisterSessionNotification(int(self.winId()))
        except Exception:
            pass

        self.tab_control.sync_config()
        opts = self.config.setdefault("options", {})
        opts["last_preset"] = self.tab_control.current_preset_name
        for old_key in ("default_mode", "auto_start_mirror"):
            opts.pop(old_key, None)
        save_config(self.config)
        QApplication.instance().quit()
