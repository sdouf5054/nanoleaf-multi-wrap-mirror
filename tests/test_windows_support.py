"""Windows support: silence, damaged settings, launch at login."""

import copy
import ctypes
import os
import sys
import threading
import time
import unittest
from unittest import mock

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

_app = QApplication.instance() or QApplication(sys.argv)

import core.config
from core.config import DEFAULT_CONFIG

IS_WINDOWS = sys.platform == "win32"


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


if __name__ == "__main__":
    unittest.main()
