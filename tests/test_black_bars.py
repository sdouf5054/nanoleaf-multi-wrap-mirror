"""Black bars around films: when they are removed, and when the frame has to stay as it is."""

import unittest
from unittest import mock

import numpy as np

from core.black_bars import BlackBars, find_bars

ROWS, COLS = 32, 64
FULL = (0, 0, 0, 0)
FILM = (4, 4, 0, 0)      # 2.39:1 on a 16:9 monitor


def picture(top=0, bottom=0, left=0, right=0, value=120, shape=(ROWS, COLS)):
    frame = np.zeros((*shape, 3), np.uint8)
    frame[top:shape[0] - bottom, left:shape[1] - right] = value
    return frame


class TestBlackBars(unittest.TestCase):
    def setUp(self):
        self.bars, self.now = BlackBars(), 100.0

    def show(self, frame, seconds):
        """Returns: the last frame that the engine gets"""
        for _ in range(round(seconds * 20)):
            result = self.bars.crop(frame, self.now)
            self.now += 0.05
        return result

    def test_film_fills_the_frame_after_three_seconds(self):
        for name, bars in (("2.39:1", FILM), ("4:3", (0, 0, 8, 8)), ("upright phone video", (0, 0, 22, 22)),
                           ("both", (4, 4, 8, 8)), ("odd number of pixels", (4, 5, 0, 0))):
            with self.subTest(name):
                self.setUp()
                film = picture(*bars)
                np.testing.assert_array_equal(self.show(film, 2.9), film)
                filled = self.show(film, 0.3)
                self.assertEqual(self.bars.bars, bars)
                np.testing.assert_array_equal(filled, picture())

    def test_picture_without_bars_stays_as_it_is(self):
        rng = np.random.default_rng(0)
        moon = picture(value=0)
        moon[12:18, 28:36] = 200
        black_app = picture(top=9)
        subtitles_only = picture(value=0)
        subtitles_only[28, 20:44] = 230
        for name, frame in (("bright", picture()), ("black", picture(value=0)), ("moon in the night", moon),
                            ("black app above the taskbar", black_app), ("text on black", subtitles_only),
                            ("noise", (rng.random((ROWS, COLS, 1)) < 0.15) * np.full(3, 90, np.uint8))):
            with self.subTest(name):
                self.setUp()
                self.assertIs(self.show(frame, 20), frame)

    def test_subtitles_and_noise_in_the_bars_do_not_matter(self):
        film = picture(*FILM)
        film[:4] = film[28:] = 10
        film[29, 26:38] = 230
        self.show(film, 3.2)
        self.assertEqual(self.bars.bars, FILM)

    def test_dark_scenes_keep_the_bars_and_the_end_of_the_film_removes_them(self):
        self.show(picture(*FILM), 4)
        for scene in (picture(value=0), picture(10, 6, 20, 30)):
            self.show(scene, 60)
            self.assertEqual(self.bars.bars, FILM)
        self.show(picture(top=9), 3.2)      # a black app above the taskbar
        self.assertEqual(self.bars.bars, FULL)

    def test_short_changes_are_ignored(self):
        self.show(picture(*FILM), 4)
        self.show(picture(), 2)      # the controls of the player
        self.show(picture(*FILM), 1)
        self.show(picture(), 2)
        self.assertEqual(self.bars.bars, FILM)

    def test_only_some_frames_are_examined(self):
        with mock.patch("core.black_bars.find_bars", wraps=find_bars) as examined:
            self.show(picture(), 4)      # 80 frames
        self.assertLessEqual(examined.call_count, 20)

    def test_turned_monitor_starts_again(self):
        self.show(picture(left=22, right=22), 4)
        turned = picture(shape=(COLS, ROWS))
        self.assertIs(self.show(turned, 0.1), turned)
