"""Phase 3 UI Shell Unit Tests

PySide6 MainWindow/Tray 구조 테스트.
QT_QPA_PLATFORM=offscreen 환경에서 실행.
"""

import copy
import tempfile
import unittest
import sys
import os
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMainWindow
from PySide6.QtCore import QObject

_app = QApplication.instance() or QApplication(sys.argv)

from core.config import DEFAULT_CONFIG
from core.platform import IS_MACOS


# ══════════════════════════════════════════════════════════════════
#  MainWindow 구조
# ══════════════════════════════════════════════════════════════════

class TestMainWindowStructure(unittest.TestCase):
    def setUp(self):
        from ui.main_window import MainWindow
        self.config = copy.deepcopy(DEFAULT_CONFIG)
        self.win = MainWindow(self.config)

    def tearDown(self):
        self.win.tray.cleanup()
        self.win.tray.hide()
        self.win.close()

    def test_is_qmainwindow(self):
        self.assertIsInstance(self.win, QMainWindow)

    def test_sidebar_opens_every_page(self):
        pages = (self.win.tab_control, self.win.tab_color, self.win.tab_setup, self.win.tab_options)
        names = [item.text() for item in self.win._nav.buttons()]
        self.assertEqual(names, ["조명", "색상 보정", "LED 설정", "옵션"])
        for item, page in zip(self.win._nav.buttons(), pages):
            item.click()
            self.assertIs(self.win.pages.currentWidget(), page)

    def test_window_title(self):
        self.assertEqual(self.win.windowTitle(), "Nanoleaf Screen Mirror")

    def test_has_engine_controller(self):
        from core.engine_controller import EngineController
        self.assertIsInstance(self.win.engine_ctrl, EngineController)

    def test_has_device_manager(self):
        from core.device_manager import DeviceManager
        self.assertIsInstance(self.win.device_manager, DeviceManager)

    def test_has_tray(self):
        from ui.tray import SystemTray
        self.assertIsInstance(self.win.tray, SystemTray)


# ══════════════════════════════════════════════════════════════════
#  SystemTray 구조
# ══════════════════════════════════════════════════════════════════

class TestSystemTray(unittest.TestCase):
    def setUp(self):
        from ui.tray import SystemTray
        self.config = copy.deepcopy(DEFAULT_CONFIG)
        self.tray = SystemTray(self.config)

    def tearDown(self):
        self.tray.cleanup()
        self.tray.hide()

    def test_has_required_signals(self):
        for sig in ("toggle_requested", "brightness_delta",
                     "brightness_set", "show_window_requested",
                     "quit_requested"):
            self.assertTrue(hasattr(self.tray, sig))

    def test_has_context_menu(self):
        self.assertIsNotNone(self.tray.contextMenu())

    def test_update_status(self):
        self.tray.update_status("테스트 상태")
        self.assertEqual(self.tray.status_action.text(), "테스트 상태")

    def test_set_engine_running(self):
        self.tray.set_engine_running(True)
        self.assertIn("중지", self.tray.onoff_action.text())
        self.tray.set_engine_running(False)
        self.assertIn("시작", self.tray.onoff_action.text())

    def test_cleanup_no_error(self):
        self.tray.cleanup()  # 에러 없이 완료


# ══════════════════════════════════════════════════════════════════
#  ADR-039: 트레이 밝기 시그널 분리
# ══════════════════════════════════════════════════════════════════

class TestTraySignalDecoupling(unittest.TestCase):
    """트레이가 MainWindow 내부 위젯에 직접 접근하지 않는지 확인."""

    def test_tray_has_no_main_window_reference(self):
        """SystemTray가 main_window 속성을 갖지 않음."""
        from ui.tray import SystemTray
        config = copy.deepcopy(DEFAULT_CONFIG)
        tray = SystemTray(config)
        self.assertFalse(hasattr(tray, 'main_window'))
        tray.cleanup()

    def test_brightness_signals_exist(self):
        from ui.tray import SystemTray
        config = copy.deepcopy(DEFAULT_CONFIG)
        tray = SystemTray(config)
        # 시그널 연결 테스트
        received = []
        tray.brightness_delta.connect(lambda v: received.append(('delta', v)))
        tray.brightness_set.connect(lambda v: received.append(('set', v)))
        tray.cleanup()


# ══════════════════════════════════════════════════════════════════
#  ADR-029: DPI 수동 코드 제거 확인
# ══════════════════════════════════════════════════════════════════

class TestDPISimplification(unittest.TestCase):
    """ADR-029: MainWindow에 수동 DPI 조정 코드가 없는지 확인."""

    def test_no_manual_dpi_attributes(self):
        from ui.main_window import MainWindow
        config = copy.deepcopy(DEFAULT_CONFIG)
        win = MainWindow(config)
        # 원본에 있던 수동 DPI 속성들이 없어야 함
        self.assertFalse(hasattr(win, '_base_font_size'))
        self.assertFalse(hasattr(win, '_current_dpi_ratio'))
        self.assertFalse(hasattr(win, '_dpi_connected'))
        self.assertFalse(hasattr(win, '_apply_dpi_adjustment'))
        win.tray.cleanup()
        win.close()


# ══════════════════════════════════════════════════════════════════
#  ADR-030/031: 세션 이벤트 + 디스플레이 변경 구조
# ══════════════════════════════════════════════════════════════════

class TestSessionAndDisplay(unittest.TestCase):
    def setUp(self):
        from ui.main_window import MainWindow
        self.config = copy.deepcopy(DEFAULT_CONFIG)
        self.win = MainWindow(self.config)

    def tearDown(self):
        self.win.tray.cleanup()
        self.win.tray.hide()
        self.win.close()

    def test_has_display_change_timer(self):
        self.assertIsNotNone(self.win._display_change_timer)
        self.assertTrue(self.win._display_change_timer.isSingleShot())
        self.assertEqual(self.win._display_change_timer.interval(), 1500)

    def test_lock_state_initial(self):
        self.assertFalse(self.win._was_running_before_lock)

    def test_session_filter_exists(self):
        self.assertIsNotNone(self.win._session_filter)


# ══════════════════════════════════════════════════════════════════
#  엔진 제어 통합 (EngineController 경유)
# ══════════════════════════════════════════════════════════════════

class TestMainWindowEngineControl(unittest.TestCase):
    def setUp(self):
        from ui.main_window import MainWindow
        self.config = copy.deepcopy(DEFAULT_CONFIG)
        self.win = MainWindow(self.config)

    def tearDown(self):
        self.win.tray.cleanup()
        self.win.tray.hide()
        self.win.close()

    def test_start_engine_method_exists(self):
        self.assertTrue(callable(getattr(self.win, 'start_engine', None)))

    def test_stop_engine_method_exists(self):
        self.assertTrue(callable(getattr(self.win, 'stop_engine', None)))

    def test_stop_engine_when_not_running(self):
        """엔진 미실행 시 stop 호출해도 에러 없음."""
        self.win.stop_engine()  # 에러 없이 완료

    def test_engine_controller_initial_state(self):
        self.assertFalse(self.win.engine_ctrl.is_running)

    def test_back_to_automatic_source_shows_a_new_detection(self):
        from PySide6.QtTest import QTest
        from core.unified_engine import UnifiedEngine
        tab, mirror = self.win.tab_control, self.win.tab_control.section_mirror
        engine = UnifiedEngine(self.config)
        engine._media_provider = mock.MagicMock()
        engine._media_provider.get_thumbnail.return_value = None
        engine._media_provider.get_media_info.return_value = {"title": "a", "artist": "x"}
        engine._prev_media_enabled = True
        engine.media_detector.state = "phase2"
        self.win.engine_ctrl._engine = engine
        tab.display_enabled = tab.media_enabled = tab.is_running = True
        mirror.set_media_active(True)

        def next_frame():
            params = tab.build_engine_params()
            engine._handle_runtime_param_changes(params, params.mirror_n_zones, params.zone_weights, None)

        with (mock.patch.object(self.win.engine_ctrl, "set_params"),
              mock.patch.object(engine, "_maybe_rebuild_base_colors")):
            for source, text in (("mirror", "화면 사용 중 (고정)"), ("auto", "화면 (판별 중)"),
                                 ("media", "앨범아트 사용 중 (고정)"), ("auto", "앨범아트 (판별 중)")):
                mirror.set_media_source(source)
                next_frame()
                QTest.qWait(200)
                self.assertEqual(mirror.lbl_source.text(), text)
        self.assertLess(tab._media_timer.interval(), 1000)
        self.win.engine_ctrl._engine = None  # its signals were never connected

    def test_media_detection_is_shown_restarted_and_carried_over(self):
        from core.unified_engine import UnifiedEngine
        tab, compact = self.win.tab_control, self.win.compact_window
        engine = UnifiedEngine(self.config)
        engine._media_provider = mock.MagicMock()
        engine._media_provider.get_thumbnail.return_value = None
        engine._media_provider.get_media_info.return_value = {"title": "a", "artist": "x"}
        engine.media_detector.decision = engine.media_detector.last_confirmed = "mirror"
        engine.media_detector.state = "audio_idle"
        self.win.engine_ctrl._engine = engine
        tab.display_enabled = tab.media_enabled = tab.is_running = True

        with mock.patch.object(compact, "isVisible", return_value=True):
            tab.update_media()
        for label in (tab.section_mirror.lbl_source, compact.lbl_source):
            self.assertEqual(label.text(), "화면 사용 중 (무음)")
        self.assertTrue(compact.btn_source.isEnabled())

        tab.refresh_media()
        self.assertEqual((engine.media_detector.state, engine.media_detector.decision),
                         ("phase1", "media"))

        def start_new_engine(**_kwargs):
            self.win.engine_ctrl._engine = UnifiedEngine(self.config)

        with mock.patch.object(self.win.engine_ctrl, "start_engine", start_new_engine):
            tab.audio_enabled = False
            tab._on_audio_toggled(True)
        self.assertIsNot(self.win.engine_ctrl.engine, engine)
        self.assertEqual(self.win.engine_ctrl.engine.media_detector.last_confirmed, "mirror")
        self.win.engine_ctrl._engine = None  # its signals were never connected


# ══════════════════════════════════════════════════════════════════
#  조명 화면
# ══════════════════════════════════════════════════════════════════

class TestLightingPage(unittest.TestCase):
    def setUp(self):
        from ui.tab_control import ControlTab
        self.config = copy.deepcopy(DEFAULT_CONFIG)
        self.config["options"].update(default_display_enabled=True, default_audio_enabled=True)
        self.config["mirror"]["color_effect"] = "flowing"
        self.config["options"]["audio_state"]["sub_mode"] = "flowing"
        patcher = mock.patch("ui.tab_control.HAS_AUDIO", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tab = ControlTab(self.config)

    def test_flowing_mode_survives_a_restart(self):
        self.assertEqual(self.tab.section_audio.mode, "flowing")

    def test_preset_without_screen_keeps_its_own_screen_effect(self):
        from core.preset import collect_preset_data
        data = {**collect_preset_data(self.tab), "display_enabled": False, "media_color_enabled": False,
                "audio_mode": "wave", "mirror_color_effect": "flowing"}
        self.tab._apply_preset(data)
        self.assertEqual(collect_preset_data(self.tab), data)

    def test_black_bars_switch_reaches_the_engine_and_the_config_but_no_preset(self):
        section = self.tab.section_mirror
        changes = mock.Mock()
        section.params_changed.connect(changes)
        self.assertTrue(self.tab.build_engine_params().ignore_black_bars)
        section.toggle_black_bars.switch.click()
        changes.assert_called_once()
        self.assertFalse(self.tab.build_engine_params().ignore_black_bars)
        section.apply_to_config()
        self.assertFalse(self.config["mirror"]["ignore_black_bars"])
        self.assertNotIn("ignore_black_bars", section.collect_for_preset())

    def test_glitter_reaches_the_engine_the_config_and_presets(self):
        section = self.tab.section_mirror
        changes = mock.Mock()
        section.params_changed.connect(changes)
        self.assertEqual(self.tab.build_engine_params().flowing_glitter, 0)
        section.slider_flow_glitter.slider.setValue(40)
        changes.assert_called_once()
        self.assertEqual(self.tab.build_engine_params().flowing_glitter, 0.4)
        preset = section.collect_for_preset()
        section.apply_to_config()
        section.slider_flow_glitter.slider.setValue(0)
        section.load_from_config()
        self.assertEqual(section.slider_flow_glitter.value(), 40)
        section.slider_flow_glitter.slider.setValue(0)
        section.apply_from_preset(preset)
        self.assertEqual(section.slider_flow_glitter.value(), 40)

    def test_older_preset_turns_glitter_off_and_is_not_shown_as_changed(self):
        from core import preset
        data = preset.collect_preset_data(self.tab)
        del data["flowing_glitter"]
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(preset, "_presets_dir", return_value=folder):
            preset.save_preset("old", data)
            loaded = preset.load_preset("old")
        self.tab.section_mirror.slider_flow_glitter.slider.setValue(40)
        self.tab._apply_preset(loaded)
        self.assertEqual(self.tab.section_mirror.slider_flow_glitter.value(), 0)
        self.assertFalse(preset.preset_differs(preset.collect_preset_data(self.tab), loaded))

    def test_leaving_flowing_changes_both_sections(self):
        self.tab.set_audio_mode("wave")
        self.assertEqual(self.tab.section_mirror.effects.effect(), "static")
        self.tab.set_mirror_effect("flowing")
        self.assertEqual(self.tab.section_audio.mode, "flowing")


class TestMiniWindow(unittest.TestCase):
    def setUp(self):
        from ui.main_window import MainWindow
        self.win = MainWindow(copy.deepcopy(DEFAULT_CONFIG))
        self.addCleanup(self.win._shutdown)
        self.tab, self.mini = self.win.tab_control, self.win.compact_window
        self.mini.show()

    def _choose(self, combo, data):
        index = combo.findData(data)
        combo.setCurrentIndex(index)
        combo.activated.emit(index)

    def test_changes_go_both_ways(self):
        self.mini.toggle_display.setChecked(True)
        self.assertTrue(self.tab.display_enabled)
        self._choose(self.mini.combo_mirror_effect, "gradient_ccw")
        self.assertEqual(self.tab.section_mirror.effects.effect(), "gradient_ccw")
        self.mini.slider_brightness.setValue(40)
        self.assertEqual(self.tab.slider_master_brightness.value(), 40)

        self.tab.slider_master_brightness.setValue(70)
        self.tab.toggle_display.setChecked(False)
        self.tab.section_color.choose_color((255, 30, 0))
        self.assertEqual(self.mini.slider_brightness.value(), 70)
        self.assertFalse(self.mini.toggle_display.isChecked())
        self.assertEqual(self.mini.combo_color.currentText(), "빨강")


# ══════════════════════════════════════════════════════════════════
#  색상 보정 화면
# ══════════════════════════════════════════════════════════════════

class TestColorPage(unittest.TestCase):
    def test_values_are_written_only_by_saving(self):
        from ui.tab_color import ColorTab
        config = copy.deepcopy(DEFAULT_CONFIG)
        tab, saved = ColorTab(config), mock.Mock()
        tab.saved.connect(saved)
        self.assertFalse(tab.btn_save.isEnabled())
        tab._sliders["wb_r"].setValue(0.75)
        self.assertEqual(config["color"], DEFAULT_CONFIG["color"])
        tab.btn_save.click()
        self.assertEqual(config["color"], {**DEFAULT_CONFIG["color"], "wb_r": 0.75})
        saved.assert_called_once_with()
        self.assertFalse(tab.btn_save.isEnabled())


# ══════════════════════════════════════════════════════════════════
#  옵션 화면
# ══════════════════════════════════════════════════════════════════

class TestOptionsPage(unittest.TestCase):
    def setUp(self):
        from styles import load_theme
        from ui.main_window import MainWindow
        load_theme(_app, "light")
        self.addCleanup(_app.setStyleSheet, "")
        self.config = copy.deepcopy(DEFAULT_CONFIG)
        self.win = MainWindow(self.config)
        self.addCleanup(self.win._shutdown)
        self.tab = self.win.tab_options
        self.fields = list(self.tab.hotkey_edits.values())

    def test_hotkey_rows_do_not_overlap_in_smallest_window(self):
        self.win.tray.hotkey_errors = [f"f{n}: macOS에서 쓸 수 없는 키" for n in range(20, 25)]
        self.win.resize(self.win.minimumSize())
        self.win.show_page(self.tab)
        self.win.show()
        _app.processEvents()
        self.assertTrue(self.tab.lbl_hotkey_errors.isVisible())
        for upper, lower in zip(self.fields, self.fields[1:]):
            self.assertLess(upper.geometry().bottom(), lower.geometry().top())

    def test_wheel_over_a_slider_keeps_its_value(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        slider = self.tab.slider_fps.slider
        pos = QPointF(slider.rect().center())
        event = QWheelEvent(
            pos, QPointF(slider.mapToGlobal(pos.toPoint())), QPoint(), QPoint(0, -120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False)
        _app.sendEvent(slider, event)
        self.assertEqual(slider.value(), DEFAULT_CONFIG["mirror"]["target_fps"])

    def test_reset_restores_default_hotkeys(self):
        for key, field in self.tab.hotkey_edits.items():
            field.set_hotkey("f13")
            field.hotkey_changed.emit("f13")
            self.assertEqual(self.config["options"][key], "f13")
        self.tab._reset_hotkeys()
        for key, field in self.tab.hotkey_edits.items():
            self.assertEqual(field.hotkey, DEFAULT_CONFIG["options"][key])
            self.assertEqual(self.config["options"][key], DEFAULT_CONFIG["options"][key])

    def test_changes_are_saved_at_once(self):
        from core.config import load_config
        self.tab.toggle_lock_stop.setChecked(False)
        self.tab.toggle_tray.setChecked(False)
        options = load_config()["options"]
        self.assertFalse(options["turn_off_on_lock"])
        self.assertFalse(options["tray_enabled"])
        self.assertFalse(options["minimize_to_tray"])

    def test_sound_device_is_remembered_by_name(self):
        if IS_MACOS:
            self.skipTest("no choice of a device")
        options = self.config["options"]
        with mock.patch("ui.tab_options.list_loopback_devices",
                        return_value=[(37, "Speakers", 48000, 2), (38, "Headset", 96000, 2)]):
            options["audio_device_index"] = 38      # from version 1.0.2
            self.tab._list_audio_devices()
        self.assertEqual(options["audio_device"], "Headset")
        self.assertNotIn("audio_device_index", options)
        with mock.patch("ui.tab_options.list_loopback_devices", return_value=[(37, "Speakers", 48000, 2)]):
            self.tab._list_audio_devices()
        self.assertEqual(options["audio_device"], "Headset")
        self.assertEqual(self.tab.combo_audio_device.currentData(), "Headset")
        self.assertIn("연결 안 됨", self.tab.combo_audio_device.currentText())

    def test_diagnostics_contain_the_problem_but_no_personal_names(self):
        self.config["options"]["audio_device"] = "Kim's AirPods"
        self.win._on_error(f"cannot read {os.path.expanduser('~')}{os.sep}file", "warning")
        with mock.patch("ui.tab_options.QApplication.clipboard") as clipboard:
            self.tab._copy_diagnostics()
        text = clipboard.return_value.setText.call_args.args[0]
        self.assertIn(f"[warning] cannot read ~{os.sep}file", text)
        self.assertIn("엔진: 꺼짐", text)
        for private in ("AirPods", os.path.expanduser("~")):
            self.assertNotIn(private, text)


# ══════════════════════════════════════════════════════════════════
#  LED 설정 화면
# ══════════════════════════════════════════════════════════════════

class TestMissingLayout(unittest.TestCase):
    def _open(self, config):
        from ui.main_window import MainWindow
        win = MainWindow(config)
        self.addCleanup(win.close)
        self.addCleanup(win.tray.hide)
        self.addCleanup(win.tray.cleanup)
        return win

    def test_setup_page_and_notice_until_the_layout_is_saved(self):
        win = self._open(copy.deepcopy(DEFAULT_CONFIG))
        self.assertIs(win.pages.currentWidget(), win.tab_setup)
        win.tab_options.engine_settings_changed.emit()
        self.assertFalse(win.lbl_setup.isHidden())
        win.tab_setup.diagram.set_values([74, 60, 37, 23, 0])
        win.tab_setup._save()
        self.assertTrue(win.lbl_setup.isHidden())

    def test_finished_layout_opens_the_lighting_page(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config["layout"]["segments"][0]["end"] = config["layout"]["segments"][1]["start"] = 60
        win = self._open(config)
        self.assertIs(win.pages.currentWidget(), win.tab_control)
        self.assertTrue(win.lbl_setup.isHidden())


class TestSetupPage(unittest.TestCase):
    def setUp(self):
        from ui.tab_setup import SetupTab
        patcher = mock.patch("ui.tab_setup.msg_warning")
        self.msg_warning = patcher.start()
        self.addCleanup(patcher.stop)
        self.config = copy.deepcopy(DEFAULT_CONFIG)
        self.tab = SetupTab(self.config)

    def _choose(self, start, direction):
        self.tab.combo_start.setCurrentIndex(self.tab.combo_start.findData(start))
        self.tab.choice_direction.setCurrentIndex(["cw", "ccw"].index(direction))

    def _sides(self):
        return [s["side"] for s in self.config["layout"]["segments"]]

    def test_saving_applies_new_start_and_direction(self):
        self._choose("tr", "ccw")
        self.tab._save()
        layout = self.config["layout"]
        self.assertEqual(self._sides(), ["top", "left", "bottom", "right"])
        self.assertEqual((layout["start_position"], layout["wrap_direction"]), ("우상", "ccw"))
        self.assertEqual(layout["corners"], {"w1_tr": 74, "w1_tl": 56, "w1_bl": 37, "w1_br": 19, "w1_end": 0})

    def test_saving_only_the_led_count_keeps_segments(self):
        segments = [{"start": 74, "end": 0, "side": "top"}]
        self.config["layout"]["segments"] = segments
        self.tab.spin_led_count.setValue(60)
        self.tab._save()
        self.assertEqual(self.config["device"]["led_count"], 60)
        self.assertIs(self.config["layout"]["segments"], segments)

    def test_missing_corner_blocks_saving(self):
        self.tab.diagram.set_values([74, 56, None, 19, 0])
        self._choose("tr", "ccw")
        self.tab._save()
        self.msg_warning.assert_called_once()
        self.assertEqual(self.config, DEFAULT_CONFIG)

    def test_numbers_must_run_in_one_direction(self):
        self.tab.diagram.set_values([74, 56, 60, 19, 0])
        self.tab._save()
        self.msg_warning.assert_called_once()
        self.assertEqual(self.config, DEFAULT_CONFIG)

    def test_wrap_count_keeps_the_entered_numbers(self):
        self.tab.spin_wraps.setValue(2)
        self.assertEqual(self.tab.diagram.values(), [74, 56, 37, 19, None, None, None, None, 0])
        self.tab.diagram.set_values([74, 66, 52, 44, 29, 21, 8, 0, 0])
        self.tab._save()
        corners = self.config["layout"]["corners"]
        self.assertEqual((corners["w1_end"], corners["w2_bl"], corners["w2_end"]), (29, 29, 0))
        self.assertEqual(self._sides(), ["left", "top", "right", "bottom"] * 2)

    def test_scan_fills_the_corners_in_order(self):
        self.tab.diagram.set_values([None] * 5)
        self.tab.dm = mock.Mock(is_connected=True, owner="setup_tab")
        self.tab._start_scan(paused=True)
        self.addCleanup(self.tab.scan_thread.wait)
        for led in (74, 56):
            self.tab.spin_current_led.setValue(led)
            self.tab._mark_corner()
        self.tab._stop_scan()
        self.tab.scan_thread.wait()
        self.assertEqual(self.tab.diagram.values(), [74, 56, None, None, None])
        _app.processEvents()
        self.assertFalse(self.tab._scan_idle.isHidden())
        self.tab.dm.device.turn_off.assert_called_once()

    def test_check_lights_each_side_and_follows_changes(self):
        self.tab.dm = mock.Mock(is_connected=True, owner="setup_tab")
        send = self.tab.dm.device.send_rgb

        def colors():
            """R, G, B of the LEDs in the middle of the four segments 74-56-37-19-0."""
            grb = send.call_args.args[0]
            self.assertEqual(len(grb), 75 * 3)
            return [(grb[i * 3 + 1], grb[i * 3], grb[i * 3 + 2]) for i in (65, 46, 28, 9)]

        top, right, bottom, left = (160, 0, 0), (120, 120, 120), (0, 0, 160), (0, 160, 0)
        self.tab._toggle_check()
        self.assertEqual(colors(), [left, top, right, bottom])
        self._choose("tr", "ccw")
        self.assertEqual(colors(), [top, left, bottom, right])
        self.assertTrue(self.tab.btn_save.isEnabled())

        self.tab.diagram.set_values([74, 56, None, 19, 0])
        self.tab._on_changed()
        self.assertIn("비어 있습니다", self.tab.lbl_check.text())
        self.tab._toggle_check()
        self.tab.dm.device.turn_off.assert_called_once()
        self.assertTrue(self.tab.lbl_check.isHidden())


if __name__ == "__main__":
    unittest.main()
