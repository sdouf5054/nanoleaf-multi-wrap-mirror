"""Windows support: silence, damaged settings."""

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


if __name__ == "__main__":
    unittest.main()
