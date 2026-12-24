"""Phase 2 Engine Layer Unit Tests

PySide6 QThread 기반 엔진 구조 테스트.
실제 USB/캡처/오디오 디바이스 없이 구조와 인터페이스를 검증합니다.
"""

import copy
import unittest
import sys

import numpy as np

# PySide6 QApplication은 테스트에서 한 번만 생성
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QThread

_app = QApplication.instance() or QApplication(sys.argv)


# ══════════════════════════════════════════════════════════════════
#  engine_params (ADR-003)
# ══════════════════════════════════════════════════════════════════

class TestEngineParams(unittest.TestCase):
    def test_engine_params_frozen(self):
        from core.engine_params import EngineParams
        ep = EngineParams(master_brightness=0.8, rainbow=False)
        self.assertEqual(ep.brightness, 0.8)
        self.assertFalse(ep.rainbow)
        with self.assertRaises(AttributeError):
            ep.master_brightness = 0.5

    def test_layout_params_mutable(self):
        from core.engine_params import LayoutParams
        lp = LayoutParams()
        lp.dirty = True
        self.assertTrue(lp.dirty)
        lp.decay_radius = 0.5
        self.assertEqual(lp.decay_radius, 0.5)

    def test_engine_params_defaults(self):
        from core.engine_params import EngineParams
        ep = EngineParams()
        self.assertEqual(ep.brightness, 1.0)
        self.assertTrue(ep.smoothing_enabled)
        self.assertEqual(ep.n_zones, -1)
        self.assertEqual(ep.audio_mode, "pulse")
        self.assertTrue(ep.rainbow)
        self.assertEqual(ep.zone_weights, (33, 33, 34))

    def test_color_source(self):
        from core.engine_params import EngineParams
        for display, media, source in (
            (False, False, "solid"), (False, True, "solid"),
            (True, False, "screen"), (True, True, "media"),
        ):
            with self.subTest(display=display, media=media):
                ep = EngineParams(display_enabled=display, media_color_enabled=media)
                self.assertEqual(ep.color_source, source)
                self.assertEqual(ep.use_media_frame, source == "media")


# ══════════════════════════════════════════════════════════════════
#  base_engine 구조
# ══════════════════════════════════════════════════════════════════

class TestBaseEngineStructure(unittest.TestCase):
    def test_base_engine_is_qthread(self):
        from core.base_engine import BaseEngine
        self.assertTrue(issubclass(BaseEngine, QThread))

    def test_base_engine_has_signals(self):
        from core.base_engine import BaseEngine
        # Signal 속성이 존재하는지 확인
        for sig in ("fps_updated", "error", "status_changed",
                     "energy_updated", "spectrum_updated",
                     "screen_colors_updated"):
            self.assertTrue(hasattr(BaseEngine, sig))

    def test_base_engine_abstract_methods(self):
        """서브클래스가 필수 메서드를 구현하지 않으면 NotImplementedError."""
        from core.base_engine import BaseEngine
        from core.config import DEFAULT_CONFIG

        class IncompleteEngine(BaseEngine):
            mode = "test"

        engine = IncompleteEngine(DEFAULT_CONFIG)
        with self.assertRaises(NotImplementedError):
            engine._init_mode_resources()
        with self.assertRaises(NotImplementedError):
            engine._run_loop()


# ══════════════════════════════════════════════════════════════════
#  ADR-003: 파라미터 스냅샷 교체
# ══════════════════════════════════════════════════════════════════

class TestParamSwap(unittest.TestCase):
    def test_swap_params(self):
        from core.base_engine import BaseEngine
        from core.engine_params import EngineParams
        from core.config import DEFAULT_CONFIG

        class DummyEngine(BaseEngine):
            mode = "test"
            def _init_mode_resources(self): pass
            def _run_loop(self): pass

        engine = DummyEngine(DEFAULT_CONFIG)
        original = engine._current_params
        new_params = EngineParams(master_brightness=0.42)
        engine.update_params(new_params)
        self.assertIs(engine._current_params, original)

        engine._swap_params()
        self.assertIs(engine._current_params, new_params)
        self.assertIsNone(engine._pending_params)

    def test_swap_without_pending_is_noop(self):
        from core.base_engine import BaseEngine
        from core.config import DEFAULT_CONFIG

        class DummyEngine(BaseEngine):
            mode = "test"
            def _init_mode_resources(self): pass
            def _run_loop(self): pass

        engine = DummyEngine(DEFAULT_CONFIG)
        original = engine._current_params
        engine._swap_params()
        self.assertIs(engine._current_params, original)


# ══════════════════════════════════════════════════════════════════
#  ADR-004: Layout dirty flag
# ══════════════════════════════════════════════════════════════════

class TestLayoutDirty(unittest.TestCase):
    def test_update_layout_sets_dirty(self):
        from core.base_engine import BaseEngine
        from core.config import DEFAULT_CONFIG

        class DummyEngine(BaseEngine):
            mode = "test"
            def _init_mode_resources(self): pass
            def _run_loop(self): pass

        engine = DummyEngine(DEFAULT_CONFIG)
        self.assertFalse(engine._layout_params.dirty)

        engine.update_layout_params(decay_radius=0.5)
        self.assertTrue(engine._layout_params.dirty)
        self.assertEqual(engine._layout_params.decay_radius, 0.5)


# ══════════════════════════════════════════════════════════════════
#  UnifiedEngine 구조
# ══════════════════════════════════════════════════════════════════

class TestUnifiedEngine(unittest.TestCase):
    def test_implements_the_base_engine_interface(self):
        from core.base_engine import BaseEngine
        from core.unified_engine import UnifiedEngine
        self.assertTrue(issubclass(UnifiedEngine, BaseEngine))
        self.assertEqual(UnifiedEngine.mode, "unified")
        for name in ("_init_mode_resources", "_run_loop", "_cleanup_mode"):
            self.assertIsNot(getattr(UnifiedEngine, name), getattr(BaseEngine, name))


# ══════════════════════════════════════════════════════════════════
#  device_manager (PySide6 포팅)
# ══════════════════════════════════════════════════════════════════

class TestDeviceManager(unittest.TestCase):
    def test_device_manager_is_qobject(self):
        from core.device_manager import DeviceManager
        from PySide6.QtCore import QObject
        self.assertTrue(issubclass(DeviceManager, QObject))

    def test_device_manager_has_signals(self):
        from core.device_manager import DeviceManager
        self.assertTrue(hasattr(DeviceManager, 'connection_changed'))
        self.assertTrue(hasattr(DeviceManager, 'force_released'))

    def test_initial_state(self):
        from core.device_manager import DeviceManager
        from core.config import DEFAULT_CONFIG
        dm = DeviceManager(DEFAULT_CONFIG)
        self.assertFalse(dm.is_connected)
        self.assertEqual(dm.owner, "")
        self.assertIsNone(dm.device)


# ══════════════════════════════════════════════════════════════════
#  engine_controller (ADR-019)
# ══════════════════════════════════════════════════════════════════

class TestEngineController(unittest.TestCase):
    def test_controller_has_proxy_signals(self):
        from core.engine_controller import EngineController
        for sig in ("fps_updated", "status_changed", "error",
                     "energy_updated", "spectrum_updated",
                     "screen_colors_updated",
                     "engine_started", "engine_stopped", "running_changed"):
            self.assertTrue(hasattr(EngineController, sig))

    def test_initial_state(self):
        from core.engine_controller import EngineController
        from core.config import DEFAULT_CONFIG
        ctrl = EngineController(DEFAULT_CONFIG)
        self.assertFalse(ctrl.is_running)
        self.assertEqual(ctrl.current_mode, "unified")

    def test_set_audio_device_index(self):
        from core.engine_controller import EngineController
        from core.config import DEFAULT_CONFIG
        ctrl = EngineController(DEFAULT_CONFIG)
        ctrl.set_audio_device_index(3)
        self.assertEqual(ctrl._audio_device_index, 3)

    def test_stop_engine_sync_when_no_engine(self):
        """엔진 없을 때 stop_engine_sync는 에러 없이 완료."""
        from core.engine_controller import EngineController
        from core.config import DEFAULT_CONFIG
        ctrl = EngineController(DEFAULT_CONFIG)
        ctrl.stop_engine_sync()  # 에러 없이 완료되어야 함
        self.assertFalse(ctrl.is_running)

    def test_cleanup(self):
        from core.engine_controller import EngineController
        from core.config import DEFAULT_CONFIG
        ctrl = EngineController(DEFAULT_CONFIG)
        ctrl.cleanup()
        self.assertIsNone(ctrl._engine)

    def test_switch_mode_updates_current_mode(self):
        from core.engine_controller import EngineController
        from core.config import DEFAULT_CONFIG
        ctrl = EngineController(DEFAULT_CONFIG)
        ctrl.switch_mode("audio")
        self.assertEqual(ctrl.current_mode, "audio")

    def test_param_passthrough_without_engine(self):
        """엔진 없을 때 파라미터 전달은 에러 없이 무시."""
        from core.engine_controller import EngineController
        from core.engine_params import EngineParams
        from core.config import DEFAULT_CONFIG
        ctrl = EngineController(DEFAULT_CONFIG)
        ctrl.set_params(EngineParams(master_brightness=0.5))
        ctrl.update_layout_params(decay_radius=0.4)
        # 에러 없이 완료


# ══════════════════════════════════════════════════════════════════
#  ADR-005: 모니터 워처 구조
# ══════════════════════════════════════════════════════════════════

class TestMonitorWatcher(unittest.TestCase):
    def test_monitor_watcher_stop_event(self):
        from core.base_engine import BaseEngine
        from core.config import DEFAULT_CONFIG

        class DummyEngine(BaseEngine):
            mode = "test"
            def _init_mode_resources(self): pass
            def _run_loop(self): pass

        engine = DummyEngine(DEFAULT_CONFIG)
        # stop 이벤트가 있고 초기 상태 확인
        self.assertFalse(engine._monitor_watcher_stop.is_set())
        engine.stop_engine()
        self.assertTrue(engine._stop_event.is_set())
        self.assertTrue(engine._monitor_watcher_stop.is_set())


if __name__ == "__main__":
    unittest.main()
