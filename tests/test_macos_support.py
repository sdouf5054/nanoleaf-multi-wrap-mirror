"""macOS 지원 테스트

모니터 선택 규칙과 엔진의 모니터 분리/복귀 처리는 가짜 디스플레이로 검증합니다.
화면 기록 권한이나 실제 LED 스트립은 필요 없습니다.
"""

import copy
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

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


class TestNativeEventType(unittest.TestCase):
    def test_qbytearray_compares_with_bytes(self):
        """MainWindow.nativeEvent의 이벤트 종류 비교가 성립하는지."""
        from PySide6.QtCore import QByteArray
        self.assertFalse(QByteArray(b"windows_generic_MSG") != b"windows_generic_MSG")
        self.assertTrue(QByteArray(b"mac_generic_NSEvent") != b"windows_generic_MSG")


if __name__ == "__main__":
    unittest.main()
