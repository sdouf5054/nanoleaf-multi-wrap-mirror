"""Runs the UnifiedEngine loop on a fake clock with a fake capture, LED device and audio input."""

import copy
import itertools
import math
import types
import unittest
from unittest import mock

import numpy as np

import core.base_engine as base_engine
import core.unified_engine as unified_engine
from core.config import DEFAULT_CONFIG
from core.engine_params import EngineParams
from core.unified_engine import UnifiedEngine
from core.vivid_extract import build_led_region_masks


class FakeClock:
    tick = 0.0      # seconds; step of monotonic() and Event.wait(), 1/64 on Windows

    def __init__(self):
        self.now = 1000.0

    def perf_counter(self):
        return self.now

    def monotonic(self):
        return math.floor(self.now / self.tick) * self.tick if self.tick else self.now


class FakeStopEvent:
    """Moves the clock instead of sleeping, and runs scheduled actions on the way."""

    def __init__(self, clock, duration, actions):
        self._clock = clock
        self._end = clock.now + duration
        self._actions = sorted(((clock.now + t, f) for t, f in actions), key=lambda a: a[0])

    def is_set(self):
        return self._clock.now >= self._end

    def wait(self, timeout=None):
        end, tick = self._clock.now + timeout, self._clock.tick
        self.sleep((math.ceil(end / tick) * tick if tick else end) - self._clock.now)
        return self.is_set()

    def sleep(self, seconds):
        self._clock.now += seconds
        while self._actions and self._actions[0][0] <= self._clock.now:
            self._actions.pop(0)[1]()


class FakeCapture:
    name = "fake"

    def __init__(self, cols, rows, size):
        self.cols, self.rows = cols, rows
        self.screen_w, self.screen_h = size
        self.last_frame = None
        self.dead = False
        self.recreates = 0

    def start(self, **_kwargs):
        return True

    def grab(self):
        return None if self.dead else np.full((self.rows, self.cols, 3), 90, np.uint8)

    def _recreate(self):
        self.recreates += 1

    def stop(self):
        pass


class FakeDevice:
    connected = True

    def __init__(self):
        self.frames = 0
        self.turn_offs = 0

    def send_rgb(self, _data):
        self.frames += 1

    def turn_off(self):
        self.turn_offs += 1


class FakeAudio:
    n_bands = 16
    fft_freqs = np.linspace(0, 24000, 1025)
    device_name = "speakers"
    sample_rate = 48000
    created = []
    start_error = None

    def __init__(self, **_kwargs):
        self.changed = self.stopped = self.running = False
        self.created.append(self)

    def start(self):
        if self.start_error:
            raise self.start_error
        self.running = True

    def stop(self):
        self.stopped = True

    def get_band_energies(self):
        return {"bass": 0.3, "mid": 0.3, "high": 0.3}

    def get_spectrum(self):
        return np.full(16, 0.3)

    def device_changed(self):
        return self.changed


class EngineLoopTest(unittest.TestCase):
    def setUp(self):
        self.size = (2560, 1440)
        self.clock = FakeClock()
        self.device = FakeDevice()
        self.statuses = []
        for target, name, value in (
            (base_engine, "get_monitor_resolution", lambda *_a: self.size),
            (base_engine, "count_target_monitors", lambda *_a: 1),
            (base_engine, "resolve_target_monitor", lambda *_a: "monitor"),
            (unified_engine, "AudioCapture", FakeAudio),
            (unified_engine, "time", types.SimpleNamespace(
                monotonic=self.clock.monotonic, perf_counter=self.clock.perf_counter,
                sleep=lambda seconds: self.engine._stop_event.sleep(seconds))),
            (UnifiedEngine, "_start_monitor_watcher", lambda _self: None),
            (UnifiedEngine, "_create_capture",
             lambda _self, cols, rows: FakeCapture(cols, rows, self.size)),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_engine(self, **params):
        self.engine = UnifiedEngine(copy.deepcopy(DEFAULT_CONFIG))
        self.engine.status_changed.connect(self.statuses.append)
        self.engine.update_params(EngineParams(display_enabled=True, **params))
        self.engine._swap_params()
        self.engine._init_mode_resources()
        self.engine._device = self.device
        self.capture = self.engine._capture

    def run_loop(self, duration, *actions):
        """actions: (seconds from the start, callable) pairs."""
        self.engine._stop_event = FakeStopEvent(self.clock, duration, actions)
        self.engine._run_loop()

    def lose_capture(self):
        self.capture.dead = True

    def restore_capture(self):
        self.capture.dead = False


class TestFrameRate(EngineLoopTest):
    def test_target_is_reached_with_the_coarse_timer_of_windows(self):
        def answer_slowly(_data):
            self.device.frames += 1
            self.clock.now += 0.020

        self.device.send_rgb = answer_slowly
        self.clock.tick = 1 / 64
        self.make_engine()
        self.run_loop(10)
        self.assertAlmostEqual(self.device.frames, 10 * DEFAULT_CONFIG["mirror"]["target_fps"], delta=2)

    def test_shown_rate_is_the_present_one(self):
        def slow_down():
            self.device.send_rgb = lambda _data: self.engine._stop_event.sleep(0.1)

        shown = []
        self.make_engine()
        self.engine.fps_updated.connect(lambda fps: shown.append((self.clock.now - 1000, fps)))
        self.run_loop(100, (10, self.engine.pause), (70, self.engine.resume), (90, slow_down))
        after_pause = [fps for t, fps in shown if 70 < t < 90]
        self.assertGreater(len(after_pause), 15)
        for fps in after_pause:
            self.assertAlmostEqual(fps, DEFAULT_CONFIG["mirror"]["target_fps"], delta=1)
        self.assertAlmostEqual(shown[-1][1], 10, delta=1)


class TestUnpluggedMonitor(EngineLoopTest):
    """As on Windows, which counts all monitors and captures the primary one."""

    def setUp(self):
        super().setUp()
        self.monitors = ["main", "second"]      # the first one is the primary
        for target, name, value in (
            (base_engine, "count_target_monitors", lambda *_a: len(self.monitors)),
            (base_engine, "get_primary_monitor_ids", lambda: set(self.monitors[:1])),
            (UnifiedEngine, "_start_monitor_watcher", base_engine.BaseEngine._start_monitor_watcher),
            (UnifiedEngine, "_monitor_watcher_loop", lambda _self: None),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def change_monitors(self, *monitors):
        """Returns an action for run_loop(). The watcher notices the change at once."""
        def change():
            self.monitors = list(monitors)
            self.engine._monitor_watcher_tick()
            self.seen.append((self.device.frames, self.device.turn_offs))
        return change

    def run_with_changes(self, duration, *changes, **params):
        self.seen = []      # (frames, turn_offs) right after each change
        self.device.frames = self.device.turn_offs = 0
        self.monitors = ["main", "second"]
        self.make_engine(**params)
        self.run_loop(duration, *((t, self.change_monitors(*monitors)) for t, monitors in changes))
        self.seen.append((self.device.frames, self.device.turn_offs))

    def test_leds_go_on_without_the_second_monitor(self):
        for audio in (False, True):
            with self.subTest(audio_enabled=audio):
                self.run_with_changes(20, (10, ["main"]), audio_enabled=audio)
                (before, _), (after, turn_offs) = self.seen
                self.assertEqual(turn_offs, 0)
                self.assertAlmostEqual(after - before, 10 * DEFAULT_CONFIG["mirror"]["target_fps"], delta=4)

    def test_leds_are_off_until_the_main_monitor_is_back(self):
        for audio in (False, True):
            for others in ([], ["second"]):
                with self.subTest(audio_enabled=audio, back_together_with=others):
                    self.run_with_changes(
                        30, (5, ["main"]), (8, ["main", "second"]), (10, ["second"]),
                        (20, ["main", *others]), audio_enabled=audio)
                    unplugged, back, end = self.seen[2:]
                    self.assertEqual(back[1], 1)
                    self.assertLessEqual(back[0] - unplugged[0], 1)
                    self.assertEqual(end[1], 1)
                    self.assertGreater(end[0] - back[0], 9 * DEFAULT_CONFIG["mirror"]["target_fps"])

    def test_leds_are_off_while_the_resolution_cannot_be_read(self):
        def lose_resolution():
            self.size = (0, 0)
            self.engine.on_display_changed()
            self.seen.append(self.device.frames)

        for audio in (False, True):
            with self.subTest(audio_enabled=audio):
                self.size, self.seen, self.device.turn_offs = (2560, 1440), [], 0
                self.make_engine(audio_enabled=audio)
                self.run_loop(20, (10, lose_resolution))
                self.assertEqual(self.device.turn_offs, 1)
                self.assertLessEqual(self.device.frames - self.seen[0], 1)

    def test_watcher_leaves_the_device_and_the_capture_to_the_loop(self):
        self.make_engine()
        stopped = []
        self.capture.stop = lambda: stopped.append(self.clock.now)
        self.engine._start_monitor_watcher()
        self.monitors = ["second"]
        self.engine._monitor_watcher_tick()
        self.assertEqual((self.device.turn_offs, stopped), (0, []))
        self.run_loop(5)
        self.assertEqual((self.device.turn_offs, len(stopped), self.device.frames), (1, 1, 0))


class TestLostCapture(EngineLoopTest):
    def test_mirroring_retries_every_three_seconds_and_turns_leds_off_once(self):
        for effect in ("static", "flowing"):
            with self.subTest(color_effect=effect):
                self.device.turn_offs = 0
                self.make_engine(color_effect=effect)
                self.run_loop(21, (1, self.lose_capture))
                self.assertEqual(self.capture.recreates, 6)
                self.assertEqual(self.device.turn_offs, 1)

    def test_hybrid_retries_every_three_seconds_and_keeps_reacting_to_audio(self):
        self.make_engine(audio_enabled=True)
        self.run_loop(21, (1, self.lose_capture))
        self.assertEqual(self.capture.recreates, 6)
        self.assertEqual(self.device.turn_offs, 0)
        self.assertGreater(self.device.frames, 20 * DEFAULT_CONFIG["mirror"]["target_fps"])

    def test_running_status_returns_after_recovery(self):
        for audio in (False, True):
            with self.subTest(audio_enabled=audio):
                self.statuses.clear()
                self.make_engine(audio_enabled=audio)
                self.run_loop(10, (1, self.lose_capture), (5, self.restore_capture))
                self.assertIn("캡처 복구 중...", self.statuses)
                self.assertIn("실행 중", self.statuses[-1])


class TestFlowingPalette(EngineLoopTest):
    def test_small_colour_in_the_middle_of_the_screen_is_in_the_palette(self):
        frame = np.full((32, 64, 3), (220, 40, 40), np.uint8)
        frame[12:20, 24:40] = (100, 226, 233)       # 6 % of the screen, far from every LED
        for params, palette in (
                ({"color_effect": "flowing"}, "_mirror_flow_palette"),
                ({"audio_enabled": True, "audio_mode": "flowing"}, "_flow_palette")):
            with self.subTest(**params):
                self.make_engine(**params)
                self.engine._capture.grab = lambda: frame
                self.run_loop(8)
                colors = np.array([blob.color_current for blob in getattr(self.engine, palette).blobs])
                self.assertLess(np.abs(colors - (100, 226, 233)).max(axis=1).min(), 3)
                self.assertLess(np.abs(colors - (220, 40, 40)).max(axis=1).min(), 3)


    def test_glitter_setting_is_used_with_and_without_sound(self):
        for params in ({"color_effect": "flowing"}, {"audio_enabled": True, "audio_mode": "flowing"}):
            with self.subTest(**params), mock.patch.object(
                    unified_engine, "render_flowing", wraps=unified_engine.render_flowing) as render:
                self.make_engine(flowing_glitter=0.7, **params)
                self.run_loop(1)
                self.assertEqual(render.call_args.kwargs["glitter"], 0.7)

    def use_album_art(self, frame, cover):
        provider = mock.Mock(**{"get_frame.return_value": frame, "get_cover.return_value": cover})
        for name, value in (("HAS_MEDIA_SESSION", True), ("MediaFrameProvider", mock.Mock(return_value=provider))):
            patcher = mock.patch.object(unified_engine, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_tiny_symbol_counts_only_in_album_art(self):
        frame = np.full((32, 64, 3), (188, 27, 68), np.uint8)
        frame[2:4, 30:33] = (43, 213, 242)
        self.use_album_art(frame, frame)
        for params, palette in (
                ({"color_effect": "flowing"}, "_mirror_flow_palette"),
                ({"audio_enabled": True, "audio_mode": "flowing"}, "_flow_palette")):
            for source in ("media", "mirror"):
                with self.subTest(source=source, **params):
                    self.make_engine(media_color_enabled=True, media_source_override=source, **params)
                    self.engine._capture.grab = lambda: frame
                    self.run_loop(8)
                    colors = np.array([blob.color_current for blob in getattr(self.engine, palette).blobs])
                    has_cyan = np.abs(colors - (43, 213, 242)).max(axis=1).min() < 3
                    self.assertEqual(has_cyan, source == "media")

    def test_automatic_source_follows_the_window_of_the_media(self):
        art = np.full((32, 64, 3), (20, 90, 200), np.uint8)
        self.use_album_art(art, art)
        unified_engine.MediaFrameProvider.return_value.get_media_info.return_value = {
            "title": "a", "artist": "x", "paused": False, "app": ""}
        for window, source in ((None, "media"), ((0, 0, 1, 1), "mirror")):
            with self.subTest(source=source), mock.patch.object(
                    unified_engine.MediaWindowFinder, "find", return_value=window):
                self.make_engine(media_color_enabled=True)
                levels = itertools.cycle((90, 110))
                self.engine._capture.grab = lambda: np.full((32, 64, 3), next(levels), np.uint8)
                self.run_loop(5)
                self.assertEqual(self.engine.media_detector.decision, source)

    def test_side_bars_of_album_art_count_only_outside_flowing(self):
        bar, cover = (20, 90, 200), (230, 120, 20)
        frame = np.full((32, 64, 3), bar, np.uint8)
        frame[:, 14:50] = cover
        self.use_album_art(frame, np.full((32, 64, 3), cover, np.uint8))
        media = {"media_color_enabled": True, "media_source_override": "media"}
        for params, palette in (
                ({"color_effect": "flowing"}, "_mirror_flow_palette"),
                ({"audio_enabled": True, "audio_mode": "flowing"}, "_flow_palette")):
            with self.subTest(**params):
                self.make_engine(**media, **params)
                self.run_loop(8)
                for blob in getattr(self.engine, palette).blobs:
                    np.testing.assert_allclose(blob.color_current, cover, atol=3)
        self.make_engine(**media)
        np.testing.assert_array_equal(self.engine._grab_frame(self.engine._current_params), frame)


class TestSmoothing(EngineLoopTest):
    def brightness_after_a_cut(self, **params):
        """The screen turns from dark to bright. Returns the level of each later frame, 1 = final level."""
        screen, levels, before = [20], [], []

        def cut():
            screen[0] = 200
            before.extend(levels)

        self.make_engine(**params)
        self.engine._capture.grab = lambda: np.full((32, 64, 3), screen[0], np.uint8)
        self.device.send_rgb = lambda data: levels.append(np.frombuffer(data, np.uint8).mean())
        self.run_loop(8, (3, cut))
        return np.array(levels[len(before):]) / levels[-1]

    def test_every_mode_follows_the_slider(self):
        for name, params in (
                ("per LED", {}),
                ("zones", {"mirror_n_zones": 4}),
                ("vivid zones", {"mirror_n_zones": 4, "color_extract_mode": "distinctive"}),
                ("zones with gradient", {"mirror_n_zones": 4, "color_effect": "gradient_cw"}),
                ("audio", {"audio_enabled": True}),
                ("audio and zones", {"audio_enabled": True, "mirror_n_zones": 4})):
            with self.subTest(name):
                slow = self.brightness_after_a_cut(smoothing_factor=0.9, **params)
                self.assertLess(slow[5], 0.7)
                self.assertGreater(slow[60], 0.9)
                self.assertLess(np.abs(np.diff(slow)).max(), 0.15)

    def test_zero_turns_it_off(self):
        for params in ({"mirror_n_zones": 4}, {"audio_enabled": True}):
            with self.subTest(**params):
                self.assertGreater(self.brightness_after_a_cut(smoothing_factor=0.0, **params)[3], 0.98)


class TestBlackBars(EngineLoopTest):
    def test_film_reaches_the_edge_in_every_mode(self):
        for name, params in (("LED", {}), ("vivid", {"color_extract_mode": "distinctive"}),
                             ("zones", {"mirror_n_zones": 4}), ("sound", {"audio_enabled": True})):
            for ignore in (True, False):
                with self.subTest(name, ignore=ignore):
                    self.make_engine(ignore_black_bars=ignore, **params)
                    film = self.capture.grab()
                    film[:4] = film[-4:] = 0
                    self.capture.grab = lambda: film
                    self.run_loop(5)
                    used = self.engine._grab_frame(self.engine._current_params)
                    self.assertEqual(bool(used[0].any()), ignore)
                    self.assertIn("검은 띠 (4, 4, 0, 0)" if ignore else "검은 띠 무시 꺼짐", self.engine.describe()[1])


class TestAudioDeviceChange(EngineLoopTest):
    def setUp(self):
        super().setUp()
        FakeAudio.created = []
        self.errors = []
        self.make_engine(audio_enabled=True)
        self.engine.error.connect(lambda *args: self.errors.append(args))

    def change(self):
        FakeAudio.created[-1].changed = True

    def test_new_device_is_opened_once_and_the_leds_go_on(self):
        self.run_loop(10, (5, self.change))
        old, new = FakeAudio.created
        self.assertTrue(old.stopped)
        self.assertIs(self.engine._audio_engine, new)
        self.assertGreater(self.device.frames, 9 * DEFAULT_CONFIG["mirror"]["target_fps"])
        self.assertEqual(self.errors, [])

    def test_device_that_cannot_be_opened_is_reported_and_the_leds_go_on(self):
        with mock.patch.object(FakeAudio, "start_error", OSError("in use")):
            self.run_loop(10, (5, self.change))
        self.assertEqual([severity for _, severity in self.errors], ["warning"])
        self.assertGreater(self.device.frames, 9 * DEFAULT_CONFIG["mirror"]["target_fps"])


class TestAudioMonitor(EngineLoopTest):
    """Sound that only helps to choose between the album art and the screen."""

    def setUp(self):
        super().setUp()
        for target, name, value in (
            (FakeAudio, "created", []),
            (FakeAudio, "start_error", OSError("in use")),
            (unified_engine, "MediaFrameProvider", mock.Mock()),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_device_that_could_not_be_opened_is_closed_and_tried_again(self):
        self.make_engine(media_color_enabled=True)
        failed = self.engine._audio_engine
        self.assertIsNone(self.engine._get_audio_energy_total())      # unknown, not silent
        FakeAudio.start_error = None
        failed.changed = True
        self.engine._reopen_audio(self.engine._current_params)
        self.assertTrue(failed.stopped)
        self.assertEqual(len(FakeAudio.created), 2)
        self.assertAlmostEqual(self.engine._get_audio_energy_total(), 0.9)

    def test_failure_after_a_device_change_is_tried_again(self):
        FakeAudio.start_error = None
        self.make_engine(media_color_enabled=True)
        FakeAudio.start_error = OSError("in use")
        self.engine._reopen_audio(self.engine._current_params)
        self.assertIs(self.engine._audio_engine, FakeAudio.created[1])


class TestVividRegions(EngineLoopTest):
    def assert_regions_match_layout(self):
        weights = self.engine._weight_matrix
        np.testing.assert_array_equal(self.engine._vivid_weights, weights * build_led_region_masks(weights, top_pct=0.10))

    def rotate(self):
        self.size = (1440, 2560)
        self.engine.on_display_changed()

    def test_masks_follow_a_screen_rotation(self):
        for audio in (False, True):
            with self.subTest(audio_enabled=audio):
                self.size = (2560, 1440)
                self.make_engine(audio_enabled=audio, color_extract_mode="distinctive")
                self.run_loop(1, (0.5, self.rotate))
                self.assertEqual(self.engine._active_grid_rows, 64)
                self.assert_regions_match_layout()

    def test_masks_follow_a_layout_change(self):
        self.make_engine(color_extract_mode="distinctive")
        self.run_loop(1, (0.5, lambda: self.engine.update_layout_params(
            decay_radius=0.9, parallel_penalty=1.0)))
        self.assert_regions_match_layout()


if __name__ == "__main__":
    unittest.main()
