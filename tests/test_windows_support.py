"""Capture, primary monitor, engine shutdown, silence, sound devices, damaged and imported settings, lock and sleep,
launch at login and hotkeys on Windows.

Only the classes marked "Windows only" need it; the others use fakes for the DLL, the LED strip, the sound and
the messages.
"""

import copy
import ctypes
import ctypes.wintypes
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

_app = QApplication.instance() or QApplication(sys.argv)

import core.config
import native_capture
from core.config import DEFAULT_CONFIG

IS_WINDOWS = sys.platform == "win32"
FRAME = np.full((32, 64, 3), 90, np.uint8)


class FakeBackends:
    """Stands in for FastCapture and MssCapture. The desktop is readable while the flags are True."""

    def __init__(self):
        self.dll_works = self.mss_works = True
        self.dll_opened = 0
        self.frames = []           # new frames that the DLL delivers next

    def open_dll(self, *_args):
        if not self.dll_works:
            raise RuntimeError("capture_init failed")
        self.dll_opened += 1
        self.frames = [FRAME]      # a new session starts with the whole screen
        return mock.Mock(screen_w=2560, screen_h=1440, grab_rgb=self._grab_dll)

    def _grab_dll(self):
        if not self.dll_works:
            raise native_capture.CaptureLost("access lost")
        return self.frames.pop(0) if self.frames else None

    def open_mss(self, *_args):
        def grab():
            if not self.mss_works:
                raise OSError("BitBlt failed")
            return FRAME
        return mock.Mock(screen_w=2560, screen_h=1440, grab_rgb=grab)


class TestScreenCapture(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.desktop = FakeBackends()
        stop_event = mock.Mock()
        stop_event.wait.side_effect = self._wait
        for target, value in (
            ("native_capture.FastCapture", self.desktop.open_dll),
            ("native_capture.time", mock.Mock(monotonic=lambda: self.now)),
        ):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.dict(sys.modules, {"core.capture": mock.Mock(MssCapture=self.desktop.open_mss)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.capture = native_capture.NativeScreenCapture(stop_event=stop_event)

    def _wait(self, seconds):
        self.now += seconds
        return False

    def grab_for(self, seconds):
        """Return the results of grab() at 36 fps."""
        results = []
        for _ in range(int(seconds * 36)):
            self.now += 1 / 36
            results.append(self.capture.grab())
        return results

    def test_still_screen_keeps_the_session_and_the_last_frame(self):
        self.assertTrue(self.capture.start())
        for frame in self.grab_for(120):
            self.assertIs(frame, FRAME)
        self.assertEqual(self.desktop.dll_opened, 1)

    def test_lost_desktop_returns_none_until_it_is_back(self):
        self.capture.start()
        self.desktop.dll_works = False
        self.assertEqual({id(f) for f in self.grab_for(20)}, {id(None)})
        self.desktop.dll_works = True
        self.assertIs(self.grab_for(1.1)[-1], FRAME)

    def test_start_on_the_lock_screen_recovers_with_the_dll(self):
        self.desktop.dll_works = self.desktop.mss_works = False
        self.assertFalse(self.capture.start())
        self.capture._recreate()
        self.assertIsNone(self.capture.grab())
        self.desktop.dll_works = self.desktop.mss_works = True
        self.assertIs(self.grab_for(1.1)[-1], FRAME)
        self.assertTrue(self.capture._uses_dll)

    def test_mss_is_replaced_by_the_dll_when_that_works_again(self):
        self.desktop.dll_works = False
        self.assertTrue(self.capture.start())
        self.assertIs(self.capture.grab(), FRAME)
        self.assertFalse(self.capture._uses_dll)
        self.desktop.dll_works = True
        self.assertTrue(all(f is FRAME for f in self.grab_for(native_capture._DLL_RETRY_INTERVAL + 1)))
        self.assertTrue(self.capture._uses_dll)

    def test_stop_is_final(self):
        self.capture.start()
        self.capture.stop()
        self.capture._recreate()
        self.assertEqual(set(self.grab_for(5)), {None})
        self.assertEqual(self.desktop.dll_opened, 1)


@unittest.skipUnless(IS_WINDOWS, "Windows only")
class TestGdiCapture(unittest.TestCase):
    def test_cells_are_the_average_of_the_primary_monitor(self):
        from mss.screenshot import ScreenShot
        from core import capture
        primary = {"left": 0, "top": 0, "width": 640, "height": 320}
        bgra = np.zeros((320, 640, 4), np.uint8)
        bgra[:, :320] = 10, 20, 200, 0
        bgra[::2, 320:] = 100, 0, 0, 0
        screen = mock.Mock(monitors=[{}, {**primary, "left": -640}, primary])
        screen.grab.side_effect = lambda monitor: ScreenShot(bytearray(bgra.tobytes()), monitor)
        with mock.patch.object(capture.mss, "mss", return_value=screen):
            frame = capture.MssCapture(64, 32).grab_rgb()
        screen.grab.assert_called_once_with(primary)
        self.assertEqual((frame.shape, frame.dtype), ((32, 64, 3), np.uint8))
        self.assertTrue((frame[:, :32] == (200, 20, 10)).all())
        self.assertTrue((frame[:, 32:] == (0, 0, 50)).all())


class TestEngineShutdown(unittest.TestCase):
    def test_stop_aborts_a_reconnection(self):
        import core.device
        hid = mock.Mock()
        hid.device.return_value.open.side_effect = OSError("open failed")
        stop_event = threading.Event()
        with mock.patch.object(core.device, "hid", hid):
            device = core.device.NanoleafDevice(stop_event=stop_event)
            device.connected = True
            threading.Timer(0.2, stop_event.set).start()
            started = time.monotonic()
            device.force_reconnect()
        self.assertLess(time.monotonic() - started, 2)
        self.assertFalse(device.connected)

    def test_engine_that_ends_late_is_kept_and_blocks_a_second_one(self):
        from core import engine_controller
        engines = []

        def create(*_args, **_kwargs):
            engine = mock.Mock()
            engine.isRunning.return_value = True
            engine.wait.return_value = False
            engines.append(engine)
            return engine

        errors = []
        with mock.patch.object(engine_controller, "UnifiedEngine", create), \
                mock.patch.object(engine_controller.EngineController, "_connect_signals"):
            controller = engine_controller.EngineController(copy.deepcopy(DEFAULT_CONFIG))
            controller.error.connect(lambda *args: errors.append(args))
            controller.start_engine()
            controller.start_engine()
            self.assertEqual((len(engines), len(errors)), (1, 1))
            self.assertIn(engines[0], controller._unfinished)

            engines[0].isRunning.return_value = False
            controller.start_engine()
            self.assertEqual((len(engines), len(errors)), (2, 1))


class TestSilence(unittest.TestCase):
    def test_levels_drop_when_no_blocks_arrive(self):
        from core import audio_engine
        clock = mock.Mock(monotonic=lambda: self.now)
        self.now = 1000.0
        with mock.patch.object(audio_engine, "_create_source", return_value=mock.Mock(sample_rate=48000)), \
                mock.patch.object(audio_engine, "time", clock):
            engine = audio_engine.AudioEngine()
            engine._process_block(np.sin(np.arange(2048) * 2 * np.pi * 100 / 48000).astype(np.float32))
            self.assertGreater(engine.get_band_energies()["bass"], 0.5)
            self.now += 0.1
            self.assertGreater(engine.get_band_energies()["bass"], 0.5)
            self.now += 0.3
            self.assertEqual(engine.get_band_energies()["bass"], 0)
            self.assertFalse(engine.get_spectrum().any() or engine.get_raw_fft().any())


class TestAudioDevices(unittest.TestCase):
    """_LoopbackSource with a fake PortAudio."""

    def setUp(self):
        from core import audio_engine
        self.module, self.now = audio_engine, 1000.0
        self.outputs = ("a", "a", "b")          # default, then all
        self.names = ["Speakers", "Headset"]    # the first one is the default output
        self.active = True
        for patcher in (
            mock.patch.object(audio_engine, "pyaudio", mock.Mock(PyAudio=self._portaudio), create=True),
            mock.patch.object(audio_engine, "HAS_PYAUDIO", True),
            mock.patch.object(audio_engine, "time", mock.Mock(monotonic=lambda: self.now)),
            mock.patch.dict(sys.modules, {
                "core.audio_devices_windows": mock.Mock(output_devices=lambda: self.outputs)}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _portaudio(self):
        loopbacks = [{"index": 10 + i, "name": f"{name} [Loopback]", "isLoopbackDevice": True,
                      "defaultSampleRate": 96000.0, "maxInputChannels": 2} for i, name in enumerate(self.names)]
        pa = mock.Mock()
        pa.get_loopback_device_info_generator.side_effect = lambda: iter(loopbacks)
        pa.get_device_count.return_value = len(loopbacks)
        pa.get_host_api_info_by_type.return_value = {"defaultOutputDevice": "default"}
        pa.get_device_info_by_index.side_effect = lambda i: {"name": self.names[0]} if i == "default" else loopbacks[i]
        pa.open.return_value.is_active.side_effect = lambda: self.active
        return pa

    def open(self, name=None):
        source = self.module._LoopbackSource(name, 2048, mock.Mock())
        source.start()
        return source

    def changes(self, source, seconds):
        """Seconds after which has_changed() is True for the first time, or None."""
        for i in range(seconds * 10):
            if source.has_changed():
                return i / 10
            self.now += 0.1
        return None

    def test_chosen_device_or_else_the_default(self):
        self.assertEqual(self.open().name, "Speakers [Loopback]")
        self.assertEqual(self.open("Headset [Loopback]").name, "Headset [Loopback]")
        self.assertEqual(self.open("Unplugged [Loopback]").name, "Speakers [Loopback]")
        self.assertEqual(self.open().sample_rate, 96000)

    def test_no_output_is_silent_until_one_is_connected(self):
        self.names, self.outputs = [], (None,)
        source = self.open()
        self.assertIsNone(source.name)
        self.assertIsNone(self.changes(source, 20))
        self.outputs = ("a", "a")
        self.assertIsNotNone(self.changes(source, 3))

    def test_other_default_is_noticed_after_it_settles(self):
        source = self.open()
        self.assertIsNone(self.changes(source, 20))
        self.outputs = ("b", "a", "b")
        self.assertGreaterEqual(self.changes(source, 5), 1)

    def test_ended_stream_is_reopened(self):
        source = self.open()
        self.active = False
        self.assertLessEqual(self.changes(source, 5), 1.1)

    def test_device_that_could_not_be_opened_is_tried_again_later(self):
        source = self.module._LoopbackSource(None, 2048, mock.Mock())
        source._pa.open.side_effect = OSError("in use")
        with self.assertRaises(OSError):
            source.start()
        self.assertGreaterEqual(self.changes(source, 20), self.module.DEVICE_RETRY_INTERVAL - 0.1)


@unittest.skipUnless(IS_WINDOWS, "Windows only")
class TestPrimaryMonitor(unittest.TestCase):
    def test_id_names_the_monitor_and_not_the_output(self):
        from core.platform import get_primary_monitor_ids
        ids = get_primary_monitor_ids()
        self.assertTrue(ids)
        for monitor_id in ids:
            self.assertTrue(monitor_id.startswith("\\\\?\\DISPLAY#"), monitor_id)


@unittest.skipUnless(IS_WINDOWS, "Windows only")
class TestOutputDevices(unittest.TestCase):
    def test_query_works_in_every_com_mode_of_the_thread(self):
        from core.audio_devices_windows import output_devices
        ole32, results = ctypes.WinDLL("ole32"), {}

        def query(mode):
            if mode is not None:
                ole32.CoInitializeEx(None, mode)
            results[mode] = output_devices()
            if mode is not None:
                ole32.CoUninitialize()

        for mode in (None, 0, 2):      # not initialised, multithreaded, apartment as after PyAudio()
            thread = threading.Thread(target=query, args=(mode,))
            thread.start()
            thread.join()
        self.assertEqual(list(results), [None, 0, 2])
        self.assertEqual(results[2], results[None])


class TestLateStrip(unittest.TestCase):
    def setUp(self):
        from core import base_engine, device
        self.be, self.hid = base_engine, mock.Mock()
        self.hid.device.return_value.open.side_effect = OSError("open failed")
        self.hid.enumerate.return_value = []
        self.messages = []
        self.engine = base_engine.BaseEngine(copy.deepcopy(DEFAULT_CONFIG))
        self.engine.status_changed.connect(self.messages.append)
        patcher = mock.patch.object(device, "hid", self.hid)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.stop = mock.patch.object(self.engine, "_stop_event").start()
        self.addCleanup(mock.patch.stopall)
        self.stop.wait.return_value = False

    def test_engine_waits_for_the_strip(self):
        self.hid.device.return_value.open.side_effect = [OSError("open failed")] * 3 + [None]
        self.engine._init_usb()
        self.assertTrue(self.engine._device.connected)
        self.assertIn("찾을 수 없습니다", self.messages[1])

    def test_missing_and_occupied_strip_have_different_messages(self):
        with mock.patch.object(self.be, "_USB_WAIT", 0):
            with self.assertRaisesRegex(ConnectionError, "USB 케이블"):
                self.engine._init_usb()
            self.hid.enumerate.return_value = [{}]
            with self.assertRaisesRegex(ConnectionError, "다른 앱"):
                self.engine._init_usb()

    def test_stop_ends_the_waiting(self):
        self.stop.wait.return_value = True
        self.engine._init_usb()
        self.assertEqual(self.hid.device.return_value.open.call_count, 1)

    def test_engine_stopped_while_waiting_does_not_run(self):
        self.stop.wait.return_value = self.stop.is_set.return_value = True
        with mock.patch.multiple(self.engine, _init_mode_resources=mock.DEFAULT, _run_loop=mock.DEFAULT) as parts:
            self.engine.run()
        parts["_init_mode_resources"].assert_called_once()
        parts["_run_loop"].assert_not_called()


class TestSettingsFile(unittest.TestCase):
    def test_damaged_file_is_kept_and_reported(self):
        path = core.config._config_path()
        for text in ("", '{"device": {', "\0" * 100):
            with self.subTest(text[:10]):
                with open(path, "w") as f:
                    f.write(text)
                damaged = []
                self.assertEqual(core.config.load_config(damaged.append), DEFAULT_CONFIG)
                with open(damaged[0]) as f:
                    self.assertEqual(f.read(), text)

    def test_interrupted_save_keeps_the_previous_file(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config["device"]["led_count"] = 42
        core.config.save_config(config)
        with mock.patch("core.config.json.dump", side_effect=OSError("disk full")):
            core.config.save_config(DEFAULT_CONFIG)
        self.assertEqual(core.config.load_config()["device"]["led_count"], 42)


class TestImportOfAnOlderVersion(unittest.TestCase):
    def setUp(self):
        from core.preset import list_presets
        self.list_presets = list_presets
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.old = folder.name
        # Keys of version 1.0.x
        self._write({"device": {"led_count": 42}, "layout": {"segments": []}, "options": {"auto_start_mirror": True}})
        os.mkdir(os.path.join(self.old, "presets"))
        with open(os.path.join(self.old, "presets", "영화.json"), "w") as f:
            f.write("{}")

    def _write(self, settings):
        with open(os.path.join(self.old, "config.json"), "w") as f:
            json.dump(settings, f)

    def _offer(self, answers, folders):
        """Returns: the number of warnings"""
        with mock.patch("ui.first_start.msg_question", side_effect=answers), \
                mock.patch("ui.first_start.msg_warning") as warning, \
                mock.patch("ui.first_start.QFileDialog.getExistingDirectory", side_effect=folders):
            from ui.first_start import offer_import
            offer_import()
        return warning.call_count

    def test_settings_and_presets_are_copied_and_converted(self):
        self.assertTrue(core.config.is_first_start())
        self.assertEqual(self._offer([True], [self.old]), 0)
        self.assertFalse(core.config.is_first_start())
        config = core.config.load_config()
        self.assertEqual((config["device"]["led_count"], config["options"]["auto_start_engine"]), (42, True))
        self.assertEqual(self.list_presets(), ["영화"])
        self.assertTrue(os.path.exists(os.path.join(self.old, "config.json")))

    def test_only_unchanged_hotkeys_get_the_new_defaults(self):
        self._write({"layout": {}, "options": {
            "hotkey_enabled": False, "hotkey_toggle": "ctrl+shift+o", "hotkey_compact_view": "ctrl+shift+x"}})
        self._offer([True], [self.old])
        options = core.config.load_config()["options"]
        self.assertEqual(options["hotkey_toggle"], DEFAULT_CONFIG["options"]["hotkey_toggle"])
        self.assertEqual(options["hotkey_compact_view"], "ctrl+shift+x")
        self.assertFalse(options["hotkey_enabled"])

    def test_question_comes_back_after_a_cancelled_or_wrong_choice(self):
        wrong = os.path.join(self.old, "presets")
        self.assertEqual(self._offer([True, True, False], ["", wrong]), 1)
        self.assertTrue(core.config.is_first_start())

    def test_config_of_another_program_is_refused(self):
        for settings in ([], {"name": "other"}):
            with self.subTest(settings):
                self._write(settings)
                self.assertEqual(self._offer([True, False], [self.old]), 1)
                self.assertTrue(core.config.is_first_start())
                self.assertEqual(self.list_presets(), [])


class TestSessionMessages(unittest.TestCase):
    def setUp(self):
        from ui import main_window
        self.mw = main_window
        self.events = []
        self.filter = main_window.SessionEventFilter(self.events.append)

    def send(self, message, w_param, l_param=0):
        """Returns the events that the message causes."""
        self.events.clear()
        msg = ctypes.wintypes.MSG(message=message, wParam=w_param, lParam=l_param)
        self.filter.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg))
        return list(self.events)

    def lock(self, locked):
        return self.send(self.mw.WM_WTSSESSION_CHANGE,
                         self.mw.WTS_SESSION_LOCK if locked else self.mw.WTS_SESSION_UNLOCK)

    def display(self, value, guid=None):
        setting = self.mw.PowerSetting((ctypes.c_ubyte * 16)(*(guid or self.mw.GUID_SESSION_DISPLAY_STATUS)), 4, value)
        return self.send(self.mw.WM_POWERBROADCAST, self.mw.PBT_POWERSETTINGCHANGE, ctypes.addressof(setting))

    def power(self, event):
        return self.send(self.mw.WM_POWERBROADCAST, event)

    def test_display_off_and_on(self):
        self.assertEqual(self.display(0), ["lock"])
        self.assertEqual(self.display(1), ["unlock"])

    def test_dimmed_display_counts_as_on(self):
        self.assertNotIn("lock", self.display(2))

    def test_other_power_settings_are_ignored(self):
        self.assertEqual(self.display(0, guid=bytes(16)), [])

    def test_display_on_does_not_end_a_lock(self):
        self.lock(True)
        self.display(0)
        self.assertEqual(self.display(1), [])
        self.assertEqual(self.lock(False), ["unlock"])

    def test_waking_up_with_a_dark_display_keeps_the_leds_off(self):
        self.display(0)
        self.assertEqual(self.power(self.mw.PBT_APMSUSPEND), ["lock"])
        self.assertEqual(self.power(self.mw.PBT_APMRESUMEAUTOMATIC), ["session_resume"])
        self.assertEqual(self.display(1), ["unlock"])

    def test_unlock_ends_everything(self):
        self.display(0)
        self.power(self.mw.PBT_APMSUSPEND)
        self.assertEqual(self.lock(False), ["unlock"])


class TestLockAndSleep(unittest.TestCase):
    def setUp(self):
        from ui.main_window import MainWindow
        self.win = MainWindow(copy.deepcopy(DEFAULT_CONFIG))
        self.addCleanup(self.win._shutdown)
        self.engine = mock.Mock()
        self.engine.isRunning.return_value = True
        self.win.engine_ctrl._engine = self.engine
        self.win.start_engine = mock.Mock()

    def test_leds_are_off_before_the_pc_sleeps(self):
        self.win._on_session_event("lock")
        self.assertEqual(self.engine.method_calls[-2:], [mock.call.stop_engine(), mock.call.wait(3000)])

    def test_late_resume_message_does_not_reconnect_the_restarted_engine(self):
        self.win._on_session_event("lock")
        self.engine.isRunning.return_value = False
        for event in ("session_resume", "unlock", "session_resume"):
            self.win._on_session_event(event)
        self.assertTrue(self.win._unlock_restart_timer.isActive())
        self.assertFalse(self.win._session_resume_timer.isActive())


@unittest.skipUnless(IS_WINDOWS, "Windows only")
class TestStartup(unittest.TestCase):
    """Uses its own registry keys instead of the real ones."""

    ROOT = r"Software\NanoleafMirrorTest"
    ENABLED, DISABLED = b"\x02" + bytes(11), b"\x03" + bytes(11)

    def setUp(self):
        import winreg
        from ui import tab_options
        self.winreg, self.options = winreg, tab_options
        self.run, self.approved = self.ROOT + r"\Run", self.ROOT + r"\Approved"
        for path in (self.run, self.approved):
            winreg.CreateKey(winreg.HKEY_CURRENT_USER, path)
        for path in (self.ROOT, self.approved, self.run):
            self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, path)
        for name, path in (("_REG_KEY", self.run), ("_REG_APPROVED_KEY", self.approved)):
            patcher = mock.patch.object(tab_options, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, path, value):
        kind = self.winreg.REG_BINARY if isinstance(value, bytes) else self.winreg.REG_SZ
        with self.winreg.OpenKey(self.winreg.HKEY_CURRENT_USER, path, 0, self.winreg.KEY_SET_VALUE) as key:
            self.winreg.SetValueEx(key, self.options._REG_NAME, 0, kind, value)

    def test_entry_turned_off_in_task_manager_counts_as_off_and_can_be_turned_on(self):
        self.assertFalse(self.options._is_startup_registered())
        self.assertTrue(self.options._register_startup())
        self.assertTrue(self.options._is_startup_registered())
        self.write(self.approved, self.ENABLED)
        self.assertTrue(self.options._is_startup_registered())
        self.write(self.approved, self.DISABLED)
        self.assertFalse(self.options._is_startup_registered())
        self.options._register_startup()
        self.assertTrue(self.options._is_startup_registered())
        self.options._unregister_startup()
        self.assertFalse(self.options._is_startup_registered())

    def test_source_run_only_replaces_a_missing_program(self):
        installed = f'"{sys.executable}" --startup'      # any existing file
        self.write(self.run, installed)
        self.options.verify_startup_path()
        self.assertEqual(self.options._read_registry(self.run), installed)
        self.write(self.run, r'"C:\gone\NanoleafMirror.exe" --startup')
        self.options.verify_startup_path()
        self.assertEqual(self.options._read_registry(self.run), self.options._startup_command())

    def test_installed_app_takes_over_but_stays_off(self):
        self.write(self.run, f'"{__file__}" --startup')
        self.write(self.approved, self.DISABLED)
        with mock.patch.object(sys, "frozen", True, create=True):
            self.options.verify_startup_path()
            self.assertEqual(self.options._read_registry(self.run), self.options._startup_command())
        self.assertFalse(self.options._is_startup_registered())


@unittest.skipUnless(IS_WINDOWS, "Windows only")
class TestHotkeys(unittest.TestCase):
    COMBO = "ctrl+shift+alt+windows+f20"      # unlikely to be typed while the tests run

    def setUp(self):
        from core import hotkeys_windows
        self.hk = hotkeys_windows

    def press(self, hotkey_id):
        """Posts the message that Windows sends, without a real key press."""
        thread = ctypes.windll.kernel32.GetCurrentThreadId()
        ctypes.windll.user32.PostThreadMessageW(thread, self.hk._WM_HOTKEY, hotkey_id, 0)
        _app.processEvents()

    def test_parse(self):
        self.assertEqual(self.hk.parse_hotkey("ctrl+shift+o"), ([0x4F], 0x6))
        self.assertEqual(self.hk.parse_hotkey("Alt + Windows + Page Up"), ([0x21], 0x9))
        self.assertEqual(self.hk.parse_hotkey("f21"), ([0x84], 0))
        self.assertEqual(self.hk.parse_hotkey("ctrl+1"), ([0x31, 0x61], 0x2))      # also on the keypad

    def test_unusable_keys_are_refused(self):
        for text in ("a", "shift+a", "f25", "hyper+a", "ctrl+", "ctrl++", "ctrl+가", ""):
            with self.subTest(text), self.assertRaises(self.hk.HotkeyError):
                self.hk.parse_hotkey(text)

    def test_default_hotkeys_are_usable(self):
        texts = [text for name, text in DEFAULT_CONFIG["options"].items()
                 if name.startswith("hotkey_") and isinstance(text, str)]
        self.assertEqual(len(texts), 5)
        for text in texts:
            with self.subTest(text):
                self.assertEqual(self.hk.parse_hotkey(text)[1], 0x3)      # ctrl and alt

    def test_every_key_of_the_input_field_is_usable(self):
        from ui.widgets.hotkey_edit import _NAMED_KEYS
        for name in (*_NAMED_KEYS.values(), "o", "7", ";"):
            with self.subTest(name):
                self.hk.parse_hotkey(f"ctrl+{name}")

    def test_press_calls_only_the_registered_callback(self):
        first, second = mock.Mock(), mock.Mock()
        a = self.hk.add_hotkey(self.COMBO, first)
        b = self.hk.add_hotkey("ctrl+shift+alt+windows+1", second)
        try:
            for hotkey_id in b:
                self.press(hotkey_id)
            first.assert_not_called()
            self.assertEqual(second.call_count, 2)
        finally:
            self.hk.remove_hotkey(a)
            self.hk.remove_hotkey(b)
        self.press(b[0])
        self.assertEqual(second.call_count, 2)

    def test_duplicate_is_reported_and_can_be_reused_after_removal(self):
        handle = self.hk.add_hotkey(self.COMBO, mock.Mock())
        with self.assertRaisesRegex(self.hk.HotkeyError, "이미 사용 중"):
            self.hk.add_hotkey(self.COMBO, mock.Mock())
        self.hk.remove_hotkey(handle)
        self.hk.remove_hotkey(self.hk.add_hotkey(self.COMBO, mock.Mock()))


if __name__ == "__main__":
    unittest.main()
