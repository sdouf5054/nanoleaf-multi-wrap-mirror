"""macOS 지원 테스트

모니터 선택 규칙과 엔진의 모니터 분리/복귀 처리는 가짜 디스플레이로 검증합니다.
화면 기록 권한이나 실제 LED 스트립은 필요 없습니다.
"""

import asyncio
import base64
import copy
import io
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import Qt

from core.config import DEFAULT_CONFIG

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IS_MACOS = sys.platform == "darwin"


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestChooseTarget(unittest.TestCase):
    def setUp(self):
        from core.display_macos import Display
        self.builtin = Display(1, "builtin", 1470, 956, True, True)
        self.ext = Display(2, "05e3-2701", 2560, 1440, False, False)
        self.ext2 = Display(3, "10ac-a0b1", 1920, 1080, False, False)

    def choose(self, displays, configured="auto", current=None):
        from core.display_macos import choose_target
        return choose_target(displays, configured, current)

    def test_auto_prefers_external_over_main_builtin(self):
        self.assertEqual(self.choose([self.builtin, self.ext]), "05e3-2701")

    def test_auto_falls_back_to_builtin(self):
        self.assertEqual(self.choose([self.builtin]), "builtin")

    def test_auto_with_no_display(self):
        self.assertIsNone(self.choose([]))

    def test_auto_waits_when_external_unplugged(self):
        """외장이 빠져도 내장 화면으로 옮겨가지 않음."""
        self.assertEqual(
            self.choose([self.builtin], current="05e3-2701"), "05e3-2701")

    def test_auto_moves_to_external_when_connected_later(self):
        self.assertEqual(
            self.choose([self.builtin, self.ext], current="builtin"), "05e3-2701")

    def test_auto_does_not_jump_between_externals(self):
        self.assertEqual(
            self.choose([self.ext2, self.ext], current="05e3-2701"), "05e3-2701")

    def test_explicit_choice_is_kept_even_if_missing(self):
        self.assertEqual(
            self.choose([self.builtin], configured="05e3-2701"), "05e3-2701")


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestPixelBuffer(unittest.TestCase):
    def test_bgra_buffer_becomes_rgb_grid(self):
        import Quartz
        from core.capture_macos import pixel_buffer_to_rgb

        # 줄 끝 패딩이 생기도록 64의 배수가 아닌 너비를 사용
        w, h = 322, 180
        err, pb = Quartz.CVPixelBufferCreate(None, w, h, 0x42475241, None, None)
        self.assertEqual(err, 0)
        stride = Quartz.CVPixelBufferGetBytesPerRow(pb)
        Quartz.CVPixelBufferLockBaseAddress(pb, 0)
        raw = np.frombuffer(
            Quartz.CVPixelBufferGetBaseAddress(pb).as_buffer(stride * h), np.uint8
        ).reshape(h, stride)
        raw[:] = 77                                     # 패딩에 섞이면 안 되는 값
        px = raw[:, :w * 4].reshape(h, w, 4)
        px[:, :w // 2] = (0, 0, 255, 255)               # 왼쪽 빨강 (BGRA)
        px[:, w // 2:] = (255, 0, 0, 255)               # 오른쪽 파랑
        Quartz.CVPixelBufferUnlockBaseAddress(pb, 0)

        frame = pixel_buffer_to_rgb(pb, 64, 32)
        self.assertEqual(frame.shape, (32, 64, 3))
        self.assertEqual(frame.dtype, np.uint8)
        self.assertEqual(frame[10, 0].tolist(), [255, 0, 0])
        self.assertEqual(frame[10, 63].tolist(), [0, 0, 255])

    def test_capture_size_keeps_aspect(self):
        from core.capture_macos import capture_size
        self.assertEqual(capture_size(2560, 1440), (320, 180))
        self.assertEqual(capture_size(1440, 2560), (180, 320))


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestCaptureErrors(unittest.TestCase):
    def _capture(self, monitor_id="없는-모니터"):
        from core.capture_macos import MacScreenCapture
        return MacScreenCapture(monitor_id)

    def test_missing_permission_is_reported(self):
        from core import capture_macos as cm
        with mock.patch.object(cm.Quartz, "CGPreflightScreenCaptureAccess", return_value=False), \
             mock.patch.object(cm.Quartz, "CGRequestScreenCaptureAccess") as request:
            with self.assertRaises(cm.CaptureUnavailableError) as ctx:
                self._capture().start()
        request.assert_called_once()
        self.assertIn("화면 기록 권한", str(ctx.exception))

    def test_missing_monitor_is_reported(self):
        from core import capture_macos as cm
        with mock.patch.object(cm.Quartz, "CGPreflightScreenCaptureAccess", return_value=True):
            with self.assertRaises(cm.CaptureUnavailableError) as ctx:
                self._capture().start()
        self.assertIn("연결되어 있지 않습니다", str(ctx.exception))

    def test_recreate_never_raises(self):
        cap = self._capture()
        cap._recreate()
        self.assertIsNone(cap.grab())

    def test_dead_stream_returns_none(self):
        cap = self._capture()
        cap._alive = True
        cap.last_frame = np.zeros((32, 64, 3), np.uint8)
        self.assertIsNotNone(cap.grab())
        cap._on_stopped(False)
        self.assertIsNone(cap.grab())


def _sample_buffer(bgra, status):
    """단색 화면이 담긴 실제 CMSampleBuffer."""
    import CoreMedia
    import Quartz
    import ScreenCaptureKit as SCK

    w, h = 320, 180
    _, pb = Quartz.CVPixelBufferCreate(None, w, h, 0x42475241, None, None)
    stride = Quartz.CVPixelBufferGetBytesPerRow(pb)
    Quartz.CVPixelBufferLockBaseAddress(pb, 0)
    raw = np.frombuffer(
        Quartz.CVPixelBufferGetBaseAddress(pb).as_buffer(stride * h), np.uint8
    ).reshape(h, stride)
    raw[:, :w * 4].reshape(h, w, 4)[:] = bgra
    Quartz.CVPixelBufferUnlockBaseAddress(pb, 0)

    _, fmt = CoreMedia.CMVideoFormatDescriptionCreateForImageBuffer(None, pb, None)
    timing = (CoreMedia.CMTimeMake(1, 36), CoreMedia.CMTimeMake(0, 36),
              CoreMedia.kCMTimeInvalid)
    err, sample = CoreMedia.CMSampleBufferCreateReadyWithImageBuffer(
        None, pb, fmt, timing, None)
    assert err == 0, err
    attachments = CoreMedia.CMSampleBufferGetSampleAttachmentsArray(sample, True)
    attachments[0][SCK.SCStreamFrameInfoStatus] = status
    return sample


class FakeStream:
    """SCStream 대역 — 열릴 때마다 instances에 기록."""

    instances = []

    @classmethod
    def alloc(cls):
        return cls()

    def initWithFilter_configuration_delegate_(self, _filter, cfg, handler):
        self.cfg, self.handler, self.stopped = cfg, handler, False
        self.output_types = []
        FakeStream.instances.append(self)
        return self

    def addStreamOutput_type_sampleHandlerQueue_error_(self, _handler, kind, _queue, _err):
        self.output_types.append(kind)
        return True, None

    def startCaptureWithCompletionHandler_(self, done):
        import ScreenCaptureKit as SCK
        done(None)
        if not self.cfg.capturesAudio():
            self.push((0, 0, 255, 255), SCK.SCFrameStatusComplete)

    def stopCaptureWithCompletionHandler_(self, done):
        self.stopped = True
        done(None)

    def push(self, bgra, status=0):
        self.handler.stream_didOutputSampleBuffer_ofType_(
            None, _sample_buffer(bgra, status), 0)

    def push_audio(self, stereo, planar=True):
        self.handler.stream_didOutputSampleBuffer_ofType_(
            None, _audio_buffer(stereo, planar), 1)

    def die(self, error=None):
        self.handler.stream_didStopWithError_(None, error)


def _audio_buffer(stereo, planar):
    """(frames, 2) float32 → 실제 PCM CMSampleBuffer."""
    import CoreMedia as CM
    stereo = np.ascontiguousarray(stereo, dtype=np.float32)
    frames, channels = stereo.shape
    data = (stereo.T if planar else stereo).tobytes()
    frame_bytes = 4 if planar else 4 * channels
    flags = 1 | 8 | (32 if planar else 0)          # float | packed | non-interleaved
    asbd = (48000.0, int.from_bytes(b"lpcm", "big"), flags,
            frame_bytes, 1, frame_bytes, channels, 32, 0)
    _, fmt = CM.CMAudioFormatDescriptionCreate(None, asbd, 0, None, 0, None, None, None)
    _, block = CM.CMBlockBufferCreateWithMemoryBlock(
        None, None, len(data), None, None, 0, len(data), 1, None)
    CM.CMBlockBufferReplaceDataBytes(data, block, 0, len(data))
    err, sample = CM.CMAudioSampleBufferCreateReadyWithPacketDescriptions(
        None, block, fmt, frames, CM.CMTimeMake(0, 48000), None, None)
    assert err == 0, err
    return sample


def _user_stopped_error():
    import ScreenCaptureKit as SCK
    from Foundation import NSError
    return NSError.errorWithDomain_code_userInfo_(
        SCK.SCStreamErrorDomain, SCK.SCStreamErrorUserStopped, None)


class _FakeStreamCase(unittest.TestCase):
    """OS의 SCStream만 가짜로 바꾸고 나머지는 실제 코드를 사용."""

    def setUp(self):
        from core import audio_macos, capture_macos, sck_macos
        from core.display_macos import Display
        self.streams = FakeStream.instances = []
        display = Display(2, "05e3-2701", 2560, 1440, False, False)
        for target, name, value in (
            (sck_macos.SCK, "SCStream", FakeStream),
            (sck_macos.SCK, "SCContentFilter", mock.MagicMock()),
            (sck_macos.Stream, "_find_display", lambda _self: object()),
            (sck_macos.Quartz, "CGPreflightScreenCaptureAccess", lambda: True),
            (capture_macos, "list_displays", lambda: [display]),
            (audio_macos, "list_displays", lambda: [display]),
            (audio_macos, "_RESTART_DELAYS", (0.01,)),
        ):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def wait_until(self, condition, timeout=3.0):
        deadline = time.monotonic() + timeout
        while not condition():
            self.assertLess(time.monotonic(), deadline, "시간 초과")
            time.sleep(0.01)


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestStreamFlow(_FakeStreamCase):
    """콜백 → 프레임 → 복구 경로."""

    def setUp(self):
        super().setUp()
        import ScreenCaptureKit as SCK
        from core.capture_macos import MacScreenCapture
        self.SCK = SCK
        self.cap = MacScreenCapture("05e3-2701", 64, 32)
        self.assertTrue(self.cap.start(target_fps=36))
        self.addCleanup(self.cap.stop)

    def pixel(self):
        return self.cap.grab()[16, 32].tolist()

    def test_configuration(self):
        cfg = self.streams[0].cfg
        self.assertEqual((cfg.width(), cfg.height()), (320, 180))
        self.assertFalse(cfg.showsCursor())
        self.assertEqual(cfg.minimumFrameInterval().timescale, 36)
        self.assertEqual((self.cap.screen_w, self.cap.screen_h), (2560, 1440))

    def test_frames_reach_grab(self):
        self.assertEqual(self.pixel(), [255, 0, 0])
        self.streams[0].push((0, 255, 0, 255))
        self.assertEqual(self.pixel(), [0, 255, 0])

    def test_idle_keeps_last_frame(self):
        self.streams[0].push((0, 255, 0, 255), self.SCK.SCFrameStatusIdle)
        self.assertEqual(self.pixel(), [255, 0, 0])

    def test_recovers_after_stream_dies(self):
        old = self.streams[0]
        old.die()
        self.assertIsNone(self.cap.grab())

        self.cap._recreate()
        self.assertEqual(len(self.streams), 2)
        self.assertEqual(self.pixel(), [255, 0, 0])

        # 이전 스트림의 늦은 콜백이 새 스트림을 건드리지 않음
        old.push((255, 255, 255, 255))
        old.die()
        self.assertEqual(self.pixel(), [255, 0, 0])

    def test_user_stop_is_respected(self):
        """메뉴 막대에서 공유를 중지하면 되살리지 않음."""
        self.streams[0].die(_user_stopped_error())
        self.cap._recreate()
        self.assertEqual(len(self.streams), 1)
        self.assertIsNone(self.cap.grab())

    def test_stop_ends_stream(self):
        self.cap.stop()
        self.assertTrue(self.streams[0].stopped)
        self.assertIsNone(self.cap.grab())
        self.cap._recreate()                    # 정지 후에는 되살아나지 않음
        self.assertEqual(len(self.streams), 1)


def _tone(freq, frames, start=0, amplitude=0.5):
    t = (np.arange(frames) + start) / 48000
    return np.repeat((amplitude * np.sin(2 * np.pi * freq * t))[:, None], 2, axis=1)


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestMacAudio(_FakeStreamCase):
    def test_both_channel_layouts_become_mono(self):
        from core.audio_macos import sample_buffer_to_mono
        stereo = np.stack([np.linspace(-1, 1, 960), np.zeros(960)], axis=1)
        for planar in (True, False):
            mono = sample_buffer_to_mono(_audio_buffer(stereo, planar))
            np.testing.assert_allclose(mono, stereo.mean(axis=1), atol=1e-6)

    def test_small_buffers_are_joined_without_gaps(self):
        from core.audio_macos import MacAudioSource
        blocks = []
        source = MacAudioSource(2048, blocks.append)
        source.start()
        self.addCleanup(source.stop)
        signal = np.arange(9600, dtype=np.float32) / 9600
        for i in range(0, 9600, 960):
            self.streams[0].push_audio(np.repeat(signal[i:i + 960, None], 2, axis=1))
        self.assertEqual([len(b) for b in blocks], [2048] * 4)
        np.testing.assert_allclose(np.concatenate(blocks), signal[:8192], atol=1e-6)

    def _engine(self):
        from core.audio_engine import AudioEngine
        engine = AudioEngine(device_index=7)       # Windows에서 저장된 장치 번호는 무시
        engine.start()
        self.addCleanup(engine.stop)
        return engine

    def _play(self, freq, seconds=0.5):
        for i in range(0, int(48000 * seconds), 960):
            self.streams[-1].push_audio(_tone(freq, 960, i))

    def test_tones_land_in_the_right_band(self):
        for freq, band in ((100, 0), (1000, 1), (6000, 2)):
            engine = self._engine()
            self._play(freq)
            raw = engine.get_raw_fft()
            peak = engine.fft_freqs[int(np.argmax(raw))]
            self.assertAlmostEqual(peak, freq, delta=24)
            masks = (engine._bass_mask, engine._mid_mask, engine._high_mask)
            energy = [float(np.sum(raw[m] ** 2)) for m in masks]
            self.assertEqual(int(np.argmax(energy)), band)
            engine.stop()

    def test_silence_is_zero(self):
        engine = self._engine()
        self.streams[-1].push_audio(np.zeros((4096, 2)))
        self.assertEqual(max(engine.get_band_energies().values()), 0.0)

    def test_restarts_after_stream_dies(self):
        engine = self._engine()
        self._play(100)
        self.assertGreater(engine.get_band_energies()["bass"], 0.5)
        self.streams[0].die()
        self.assertLess(engine.get_band_energies()["bass"], 0.5)   # 마지막 세기로 굳지 않음
        self.wait_until(lambda: len(self.streams) == 2)
        self._play(100)
        self.assertGreater(engine.get_band_energies()["bass"], 0.5)

    def test_user_stop_is_respected(self):
        self._engine()
        self.streams[0].die(_user_stopped_error())
        time.sleep(0.15)
        self.assertEqual(len(self.streams), 1)

    def test_stop_during_restart_leaves_nothing_running(self):
        engine = self._engine()
        self.streams[0].die()
        engine.stop()
        time.sleep(0.15)
        self.assertTrue(all(s.stopped for s in self.streams))

    def test_ui_enables_audio(self):
        from core.audio_engine import HAS_AUDIO
        self.assertTrue(HAS_AUDIO)


class TestMonitorLossRecovery(unittest.TestCase):
    """모니터가 빠졌다 돌아와도 엔진이 죽지 않고 복구되는지."""

    def setUp(self):
        import core.base_engine as be
        self.be = be
        self.resolution = (2560, 1440)
        self.count = 1
        self.target = "05e3-2701"
        for name, fn in {
            "get_monitor_resolution": lambda _id: self.resolution,
            "count_target_monitors": lambda _id: self.count,
            "resolve_target_monitor": lambda _cfg, cur=None: self.target,
        }.items():
            p = mock.patch.object(be, name, fn)
            p.start()
            self.addCleanup(p.stop)

        self.engine = be.BaseEngine(copy.deepcopy(DEFAULT_CONFIG))
        self.engine._target_monitor = self.target
        self.engine._device = mock.Mock()
        self.engine._capture = mock.Mock()
        self.engine._expected_monitors = 1
        self.engine._expected_resolution = self.resolution

    def test_unavailable_resolution_waits_instead_of_crashing(self):
        self.resolution = (0, 0)
        self.engine._handle_display_change()
        self.assertTrue(self.engine._monitor_disconnected)
        self.engine._device.turn_off.assert_called_once()

        # 워처가 모니터를 다시 찾으면 재초기화를 예약
        self.resolution = (2560, 1440)
        self.engine._monitor_watcher_tick()
        self.assertFalse(self.engine._monitor_disconnected)
        self.assertTrue(self.engine._display_change_flag.is_set())

    def test_unplug_turns_off_leds(self):
        self.count = 0
        self.resolution = (0, 0)
        self.engine._monitor_watcher_tick()
        self.assertTrue(self.engine._monitor_disconnected)
        self.engine._device.turn_off.assert_called_once()

    def test_start_waits_for_late_monitor(self):
        self.count = 0
        messages = []

        def on_status(text):
            messages.append(text)
            if len(messages) == 2:
                self.count, self.target = 1, "10ac-a0b1"

        self.engine.status_changed.connect(on_status)
        with mock.patch.object(self.engine, "_stop_event") as stop:
            stop.wait.return_value = False
            self.engine._find_target_monitor()
        self.assertEqual(messages, ["모니터 연결 대기 중..."] * 2)
        self.assertEqual(self.engine._target_monitor, "10ac-a0b1")

    def test_waiting_for_monitor_ends_on_stop_and_timeout(self):
        self.count = 0
        self.engine._find_target_monitor(timeout=0)
        self.engine._stop_event.set()
        started = time.monotonic()
        self.engine._find_target_monitor()
        self.assertLess(time.monotonic() - started, 1)

    def test_new_external_monitor_becomes_target(self):
        self.engine._target_monitor = "builtin"
        self.engine._monitor_watcher_tick()
        self.assertEqual(self.engine._target_monitor, "05e3-2701")
        self.assertTrue(self.engine._display_change_flag.is_set())


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestMacImports(unittest.TestCase):
    def test_app_never_imports_keyboard(self):
        """keyboard는 macOS에서 import만 해도 프로세스를 죽이므로 끌어오면 안 됨."""
        code = "import sys, ui.main_window; sys.exit('keyboard' in sys.modules)"
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestHotkeys(unittest.TestCase):
    COMBO = "ctrl+shift+alt+cmd+f20"   # unlikely to be typed while the tests run

    def setUp(self):
        from core import hotkeys_macos
        self.hk = hotkeys_macos

    def _press(self, handle):
        """Send the Carbon event straight to the handler, without a real key press."""
        import ctypes
        hk, lib = self.hk, self.hk._carbon
        p, u32 = ctypes.c_void_p, ctypes.c_uint32
        lib.CreateEvent.argtypes = [p, u32, u32, ctypes.c_double, u32, ctypes.POINTER(p)]
        lib.SetEventParameter.argtypes = [p, u32, u32, ctypes.c_ulong, p]
        lib.SendEventToEventTarget.argtypes = [p, p]
        lib.ReleaseEvent.argtypes = [p]
        event = p()
        self.assertEqual(lib.CreateEvent(
            None, hk._EVENT_CLASS_KEYBOARD, hk._EVENT_HOTKEY_PRESSED, 0.0, 0,
            ctypes.byref(event)), 0)
        ident = hk._HotKeyID(hk._SIGNATURE, handle[0])
        self.assertEqual(lib.SetEventParameter(
            event, hk._PARAM_DIRECT_OBJECT, hk._TYPE_HOTKEY_ID,
            ctypes.sizeof(ident), ctypes.byref(ident)), 0)
        status = lib.SendEventToEventTarget(event, lib.GetApplicationEventTarget())
        lib.ReleaseEvent(event)
        return status

    def test_parse(self):
        self.assertEqual(self.hk.parse_hotkey("ctrl+shift+o"), (0x1F, 0x1200))
        self.assertEqual(self.hk.parse_hotkey("Cmd + Alt + Up"), (0x7E, 0x900))
        self.assertEqual(self.hk.parse_hotkey("f13"), (0x69, 0))

    def test_unusable_keys_are_refused(self):
        for text in ("a", "shift+a", "f21", "hyper+a", "ctrl+", ""):
            with self.subTest(text), self.assertRaises(self.hk.HotkeyError):
                self.hk.parse_hotkey(text)

    def test_default_hotkeys_are_usable(self):
        for name, text in DEFAULT_CONFIG["options"].items():
            if name.startswith("hotkey_") and isinstance(text, str) and text:
                with self.subTest(name):
                    self.hk.parse_hotkey(text)

    def test_press_calls_only_the_registered_callback(self):
        first, second = mock.Mock(), mock.Mock()
        a = self.hk.add_hotkey(self.COMBO, first)
        b = self.hk.add_hotkey("ctrl+shift+alt+cmd+f19", second)
        try:
            self.assertEqual(self._press(b), 0)
            first.assert_not_called()
            second.assert_called_once_with()
        finally:
            self.hk.remove_hotkey(a)
            self.hk.remove_hotkey(b)
        self._press(b)
        second.assert_called_once_with()

    def test_duplicate_is_reported_and_can_be_reused_after_removal(self):
        handle = self.hk.add_hotkey(self.COMBO, mock.Mock())
        with self.assertRaisesRegex(self.hk.HotkeyError, "이미 사용 중"):
            self.hk.add_hotkey(self.COMBO, mock.Mock())
        self.hk.remove_hotkey(handle)
        self.hk.remove_hotkey(self.hk.add_hotkey(self.COMBO, mock.Mock()))

    def test_captured_text_uses_mac_modifiers_and_key_position(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from ui.tab_options import _qt_key_to_str
        mods = Qt.KeyboardModifier
        # Control+Command+O while Korean input is active
        event = QKeyEvent(QEvent.Type.KeyPress, 0x3150,
                          mods.MetaModifier | mods.ControlModifier, 0, 0x1F, 0, "ㅐ")
        self.assertEqual(_qt_key_to_str(event), "ctrl+cmd+o")


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestSessionMonitor(unittest.TestCase):
    def setUp(self):
        from core.session_macos import SessionMonitor
        self.events = []
        self.monitor = SessionMonitor(self.events.append)
        self.addCleanup(self.monitor.stop)

    def send(self, *names):
        for name in names:
            getattr(self.monitor._observer, name + "_")(None)
        events, self.events[:] = list(self.events), []
        return events

    def test_lock_and_unlock(self):
        self.assertEqual(self.send("screenLocked"), ["lock"])
        self.assertEqual(self.send("screenUnlocked"), ["unlock"])

    def test_locked_sleep_waits_for_unlock(self):
        self.assertEqual(
            self.send("screenLocked", "displaysOff", "willSleep"), ["lock"])
        self.assertEqual(self.send("didWake", "displaysOn"), ["session_resume"])
        self.assertEqual(self.send("screenUnlocked"), ["unlock"])

    def test_sleep_without_lock(self):
        self.assertEqual(self.send("willSleep", "displaysOff"), ["lock"])
        self.assertEqual(self.send("displaysOn"), [])
        self.assertEqual(self.send("didWake"), ["session_resume", "unlock"])

    def test_display_off_only(self):
        self.assertEqual(self.send("displaysOff", "displaysOn"), ["lock", "unlock"])

    def test_missed_notification_does_not_stick(self):
        self.send("willSleep", "displaysOff", "screenLocked")
        self.assertEqual(self.send("screenUnlocked"), ["unlock"])
        self.assertEqual(self.send("screenLocked"), ["lock"])

    def test_notification_center_delivers(self):
        """The workspace center only delivers within this process."""
        import AppKit
        center = AppKit.NSWorkspace.sharedWorkspace().notificationCenter()
        center.postNotificationName_object_(
            AppKit.NSWorkspaceScreensDidSleepNotification, None)
        self.assertEqual(self.events, ["lock"])
        self.monitor.stop()
        center.postNotificationName_object_(
            AppKit.NSWorkspaceScreensDidWakeNotification, None)
        self.assertEqual(self.events, ["lock"])


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestStartup(unittest.TestCase):
    def setUp(self):
        from core import startup_macos
        self.startup = startup_macos
        self.assertNotIn("LaunchAgents", startup_macos.PLIST_PATH)   # redirected by conftest

    def test_register_and_unregister(self):
        self.assertFalse(self.startup.is_registered())
        self.assertTrue(self.startup.register())
        self.assertTrue(self.startup.is_registered())
        self.assertEqual(
            self.startup._registered_command(),
            [sys.executable, os.path.join(ROOT, "main.py"), "--startup"])
        subprocess.run(["/usr/bin/plutil", "-lint", self.startup.PLIST_PATH],
                       check=True, capture_output=True)
        self.startup.unregister()
        self.assertFalse(self.startup.is_registered())
        self.startup.unregister()

    def test_app_bundle_is_opened_through_launch_services(self):
        exe = "/Applications/NanoleafMirror.app/Contents/MacOS/NanoleafMirror"
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "executable", exe):
            self.assertEqual(self.startup._launch_command(), [
                "/usr/bin/open", "-a", "/Applications/NanoleafMirror.app",
                "--args", "--startup"])

    def test_verify_updates_only_when_old_path_is_gone(self):
        def registered_with(command):
            with mock.patch.object(self.startup, "_launch_command", return_value=command):
                self.startup.register()
            self.startup.verify()
            return self.startup._registered_command()

        existing = ["/usr/bin/true", "--startup"]
        self.assertEqual(registered_with(existing), existing)
        self.assertEqual(registered_with(["/nonexistent/app", "--startup"]),
                         self.startup._launch_command())

    def test_verify_does_not_register_by_itself(self):
        self.startup.verify()
        self.assertFalse(self.startup.is_registered())

    def test_damaged_file_counts_as_unregistered(self):
        with open(self.startup.PLIST_PATH, "w") as f:
            f.write("broken")
        self.assertFalse(self.startup.is_registered())
        self.startup.verify()


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestConfigLocation(unittest.TestCase):
    def test_app_bundle_uses_application_support(self):
        import core.config as cfg
        with mock.patch.object(cfg, "_resolved_config_dir", None), \
                mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(cfg.os, "makedirs") as makedirs:
            expected = os.path.expanduser("~/Library/Application Support/NanoleafMirror")
            self.assertEqual(cfg.get_config_dir(), expected)
            self.assertEqual(cfg.get_log_dir("/somewhere"), expected)
            makedirs.assert_called_once_with(expected, exist_ok=True)

    def test_source_run_keeps_logs_in_place(self):
        import core.config as cfg
        self.assertEqual(cfg.get_log_dir("/somewhere"), "/somewhere")


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestSingleInstance(unittest.TestCase):
    def test_second_launch_shows_the_first(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from core.single_instance import SingleInstance
        app = QApplication.instance() or QApplication([])
        name = f"nanoleaf-test-{os.getpid()}"
        first = SingleInstance(name)
        shown = mock.Mock()
        first.show_requested.connect(shown)
        self.addCleanup(lambda: first._server.close())
        self.assertTrue(first.acquire())
        self.assertFalse(SingleInstance(name).acquire())
        QTest.qWait(100)
        shown.assert_called_once()
        self.assertIsNotNone(app)


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestReopen(unittest.TestCase):
    def test_apple_event_reaches_the_callback(self):
        from Foundation import NSAppleEventDescriptor, NSAppleEventManager
        from core import app_macos
        reopened = mock.Mock()
        app_macos.on_reopen(reopened)
        self.addCleanup(
            NSAppleEventManager.sharedAppleEventManager().removeEventHandlerForEventClass_andEventID_,
            app_macos._CORE_EVENT_CLASS, app_macos._REOPEN_APPLICATION)
        event = NSAppleEventDescriptor.appleEventWithEventClass_eventID_targetDescriptor_returnID_transactionID_(
            app_macos._CORE_EVENT_CLASS, app_macos._REOPEN_APPLICATION,
            NSAppleEventDescriptor.currentProcessDescriptor(), -1, 0)
        event.sendEventWithOptions_timeout_error_(0x03, 2, None)      # wait for the reply
        reopened.assert_called_once_with()


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestWindowSession(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        from ui.main_window import MainWindow
        self.win = MainWindow(copy.deepcopy(DEFAULT_CONFIG))
        self.engine = mock.Mock()
        self.engine.isRunning.return_value = True
        self.win.engine_ctrl._engine = self.engine
        self.win.start_engine = mock.Mock()
        self.addCleanup(self._close)

    def _close(self):
        self.win._shutdown()
        self.win.close()

    def _lock(self):
        self.win._on_session_event("lock")
        self.engine.isRunning.return_value = False

    def test_lock_waits_until_leds_are_off(self):
        self._lock()
        self.assertEqual(self.engine.method_calls[-2:],
                         [mock.call.stop_engine(), mock.call.wait(3000)])

    def test_unlock_restarts_once(self):
        self._lock()
        self.win._on_session_event("session_resume")
        self.win._on_session_event("unlock")
        self.assertTrue(self.win._unlock_restart_timer.isActive())
        self.assertFalse(self.win._session_resume_timer.isActive())
        self.win._unlock_restart_timer.timeout.emit()
        self.win.start_engine.assert_called_once()

    def test_relock_before_restart_keeps_engine_off_until_next_unlock(self):
        self._lock()
        self.win._on_session_event("unlock")
        self.win._on_session_event("lock")
        self.assertFalse(self.win._unlock_restart_timer.isActive())
        self.win._on_session_event("unlock")
        self.assertTrue(self.win._unlock_restart_timer.isActive())

    def test_stopped_engine_is_not_started_by_unlock(self):
        self.engine.isRunning.return_value = False
        self.win._on_session_event("lock")
        self.win._on_session_event("unlock")
        self.assertFalse(self.win._unlock_restart_timer.isActive())

    def test_quit_cleans_up_once(self):
        self.win.engine_ctrl.cleanup = mock.Mock()
        tray = self.win.tray
        with mock.patch.object(tray, "cleanup", wraps=tray.cleanup) as cleanup:
            self.win._quit()
            self.win._shutdown()
            cleanup.assert_called_once()
        self.win.engine_ctrl.cleanup.assert_called_once()

    def test_saving_with_hotkeys_off_keeps_tray_menu(self):
        tray, options = self.win.tray, self.win.tab_options
        with mock.patch("ui.tab_options.msg_info"):
            options.chk_hotkey.setChecked(False)
            options._save()
            self.assertEqual(tray._hotkey_handles, [])
            self.assertIsNotNone(tray.contextMenu())
            options.chk_hotkey.setChecked(True)
            options._save()
        self.assertEqual(tray.hotkey_errors, [])
        self.assertTrue(tray._hotkey_handles)

    def test_dock_icon_follows_the_window(self):
        from PySide6.QtGui import QHideEvent, QShowEvent
        with mock.patch("ui.main_window.set_dock_icon") as dock:
            self.win.showEvent(QShowEvent())
            self.win.hideEvent(QHideEvent())
        self.assertEqual(dock.call_args_list, [mock.call(True), mock.call(False)])

    def test_quit_request_closes_the_window_instead_of_hiding_it(self):
        from PySide6.QtGui import QCloseEvent
        with mock.patch("ui.main_window.QSystemTrayIcon.isSystemTrayAvailable", return_value=True):
            event = QCloseEvent()
            self.win.closeEvent(event)
            self.assertFalse(event.isAccepted())
            self.win.allow_close()
            event = QCloseEvent()
            self.win.closeEvent(event)
            self.assertTrue(event.isAccepted())

    def test_compact_window_does_not_block_quitting(self):
        from PySide6.QtGui import QCloseEvent
        event, closed = QCloseEvent(), mock.Mock()
        self.win.compact_window.close_requested.connect(closed)
        self.win.compact_window.closeEvent(event)
        self.assertTrue(event.isAccepted())
        closed.assert_called_once()

    def test_new_window_keeps_a_size_set_before_showing(self):
        self.assertFalse(self.win.testAttribute(Qt.WidgetAttribute.WA_WState_Created))

    def test_unusable_hotkey_is_shown_in_options(self):
        self.win.config["options"]["hotkey_toggle"] = "f21"
        self.win.tray.setup_hotkeys()
        self.win.tab_options._update_hotkey_errors()
        self.assertIn("f21", self.win.tab_options.lbl_hotkey_errors.text())
        self.assertFalse(self.win.tab_options.lbl_hotkey_errors.isHidden())


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestMissingPermission(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        from core import base_engine, sck_macos
        from ui import main_window
        for target, name, value in (
            (sck_macos.Quartz, "CGPreflightScreenCaptureAccess", mock.Mock(return_value=False)),
            (sck_macos.Quartz, "CGRequestScreenCaptureAccess", mock.Mock()),
            (base_engine, "NanoleafDevice", mock.Mock()),
            (base_engine, "count_target_monitors", mock.Mock(return_value=1)),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(main_window.QMessageBox, "warning")
        self.dialog = patcher.start()
        self.addCleanup(patcher.stop)
        self.win = main_window.MainWindow(copy.deepcopy(DEFAULT_CONFIG))
        self.addCleanup(self._close)

    def _close(self):
        self.win._shutdown()
        self.win.close()

    def _start(self, display=True, audio=False):
        tab = self.win.tab_control
        tab._display_on, tab._audio_on, tab._media_on = display, audio, False
        self.win.start_engine()
        self.assertTrue(self.win.lbl_permission.isHidden())
        deadline = time.monotonic() + 5
        while self.win.engine_ctrl.is_running and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()

    def test_notice_stays_after_the_engine_ends_and_no_dialog_opens(self):
        self.win.show()
        for display, audio in ((True, False), (False, True)):
            with self.subTest(display=display, audio=audio):
                self._start(display, audio)
                self.assertFalse(self.win.engine_ctrl.is_running)
                self.assertTrue(self.win.lbl_permission.isVisible())
        self.dialog.assert_not_called()

    def test_hidden_window_uses_a_tray_notification(self):
        with mock.patch.object(self.win.tray, "isVisible", return_value=True), \
             mock.patch.object(self.win.tray, "showMessage") as notification:
            self._start()
        notification.assert_called_once()
        self.assertFalse(self.win.isVisible())
        self.dialog.assert_not_called()

    def test_other_critical_errors_still_open_a_dialog(self):
        self.win.show()
        self.win._on_error("USB 연결 실패", "critical")
        self.dialog.assert_called_once()
        self.assertTrue(self.win.lbl_permission.isHidden())


def _cover(color):
    """Uncompressed TIFF, as browsers send it."""
    from PIL import Image
    data = io.BytesIO()
    Image.new("RGB", (50, 50), color).save(data, "TIFF")
    return data.getvalue()


@unittest.skipUnless(IS_MACOS, "macOS 전용")
class TestMedia(unittest.TestCase):
    RED, BLUE = _cover((255, 0, 0)), _cover((0, 0, 255))

    def setUp(self):
        from core import media_macos, media_session
        self.media = media_macos
        self.provider = media_session.MediaFrameProvider(grid_cols=64, grid_rows=32)
        media_macos._last_error = None

    def poll(self, title="", artwork=None, state=1, **run):
        """One poll of the provider with osascript replaced by the given answer."""
        answer = title and {
            "title": title, "artist": "가수", "state": state,
            "artwork": artwork and base64.b64encode(artwork).decode()}
        run = run or {"return_value": mock.Mock(stdout=json.dumps(answer or None).encode())}
        with mock.patch.object(self.media.subprocess, "run", **run):
            asyncio.run(self.provider._poll_once())

    def color(self):
        frame = self.provider.get_frame()
        return None if frame is None else tuple(int(v) for v in frame[16, 32])

    def test_artwork_becomes_a_frame(self):
        self.poll("노래", self.RED)
        self.assertEqual(self.provider.get_frame().shape, (32, 64, 3))
        self.assertEqual(self.color(), (255, 0, 0))
        self.assertEqual(self.provider.get_thumbnail().shape, (50, 50, 3))
        info = self.provider.get_media_info()
        self.assertEqual((info["title"], info["artist"]), ("노래", "가수"))

    def test_late_artwork_of_equal_size_replaces_the_old_one(self):
        self.assertEqual(len(self.RED), len(self.BLUE))
        self.poll("first", self.RED)
        self.poll("second", self.RED)
        self.poll("second", self.BLUE)
        self.assertEqual(self.color(), (0, 0, 255))

    def test_artwork_missing_at_first(self):
        self.poll("song", None)
        self.assertIsNone(self.color())
        self.poll("song", self.BLUE)
        self.assertEqual(self.color(), (0, 0, 255))

    def test_pause_keeps_artwork_and_stop_clears_it(self):
        self.poll("song", self.RED)
        self.poll("song", self.RED, state=2)
        self.assertEqual(self.color(), (255, 0, 0))
        self.poll("song", self.RED, state=3)
        self.assertIsNone(self.color())

    def test_no_media_clears_artwork(self):
        self.poll("song", self.RED)
        self.poll()
        self.assertIsNone(self.color())
        self.assertIsNone(self.provider.get_media_info())

    def test_failure_is_reported_once(self):
        error = subprocess.CalledProcessError(1, "osascript", stderr=b"no answer")
        with mock.patch("builtins.print") as printed:
            self.poll(side_effect=error)
            self.poll(side_effect=error)
            printed.assert_called_once()
            self.assertIn("no answer", printed.call_args.args[0])
        self.poll(side_effect=subprocess.TimeoutExpired("osascript", 4))
        self.assertIsNone(self.color())

    def test_real_query_runs(self):
        """Nothing may be playing, so only the shape of the answer is checked."""
        answer = self.media._query()
        if answer is not None:
            self.assertEqual(set(answer), {"title", "artist", "state", "artwork"})

    def test_ui_enables_media(self):
        from core.media_session import HAS_MEDIA_SESSION
        self.assertTrue(HAS_MEDIA_SESSION)


class TestNativeEventType(unittest.TestCase):
    def test_qbytearray_compares_with_bytes(self):
        """MainWindow.nativeEvent의 이벤트 종류 비교가 성립하는지."""
        from PySide6.QtCore import QByteArray
        self.assertFalse(QByteArray(b"windows_generic_MSG") != b"windows_generic_MSG")
        self.assertTrue(QByteArray(b"mac_generic_NSEvent") != b"windows_generic_MSG")


if __name__ == "__main__":
    unittest.main()
