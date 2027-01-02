"""MediaWindowFinder: which window shows the media. The windows are fakes, except in the class marked "Windows only"."""

import ctypes
import sys
import threading
import unittest
from unittest import mock

from core import media_window
from core.media_window import MediaWindowFinder

SCREEN = (0, 0, 2000, 1000)
FULL = (0, 0, 2000, 1000)
LEFT, RIGHT = (0, 0, 1000, 1000), (1000, 0, 2000, 1000)


class FakeWindowList:
    """windows: [(id, title, rect)], topmost first"""
    windows = []
    fullscreen = {}      # id: name of the app
    screen = SCREEN

    def __init__(self, _monitor_id):
        pass

    def at(self, x, y):
        return next((i for i, _, (l, t, r, b) in self.windows if l <= x < r and t <= y < b), None)

    def is_fullscreen(self, window_id, _rect, app):
        return self.fullscreen.get(window_id) == app


class MediaWindowTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(media_window, "WindowList", FakeWindowList)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.finder = MediaWindowFinder()

    def find(self, *windows, title="Calm Lake", app="whale.exe", fullscreen=None):
        with mock.patch.multiple(FakeWindowList, windows=list(windows), fullscreen=fullscreen or {}):
            return self.finder.find({"title": title, "artist": "", "paused": False, "app": app}, None)

    def test_title_of_the_tab_contains_the_title_of_the_media(self):
        self.assertEqual(self.find((1, "(3) Calm  lake - YouTube - Whale", LEFT)), (0, 0, 0.5, 1))
        self.assertIsNone(self.find((1, "News - Whale", LEFT)))

    def test_only_whole_words_match(self):
        self.assertIsNone(self.find((1, "Discord", FULL), title="D"))
        self.assertIsNotNone(self.find((1, "D - YouTube", FULL), title="D"))
        self.assertIsNotNone(self.find((1, "(여자)아이들 [MV] - YouTube", FULL), title="(여자)아이들 [MV]"))

    def test_media_without_a_title_matches_nothing(self):
        self.assertIsNone(self.find((1, "News - Whale", FULL), title=""))

    def test_window_must_be_seen(self):
        video = (1, "Calm Lake - YouTube", FULL)
        self.assertIsNone(self.find((2, "Game", FULL), video))
        self.assertIsNotNone(self.find((2, "Chat", (1500, 500, 2000, 1000)), video))
        self.assertIsNotNone(self.find((2, "Editor", RIGHT), (1, "Calm Lake - YouTube", LEFT)))

    def test_window_must_be_on_the_captured_monitor(self):
        self.assertIsNone(self.find((1, "Calm Lake", (2000, 0, 4000, 1000))))
        self.assertIsNone(self.find((1, "Calm Lake", (-32000, -32000, -31800, -31960))))      # minimized
        self.assertEqual(self.find((1, "Calm Lake", (1500, -100, 2100, 900))), (0.75, 0, 1, 0.9))

    def test_advertisement_keeps_the_window_until_its_title_changes(self):
        video = (1, "Calm Lake - YouTube", FULL)
        self.assertIsNone(self.find(video, title="Buy this"))
        self.find(video)
        self.assertIsNotNone(self.find(video, title="Buy this"))
        self.assertIsNone(self.find((1, "News", FULL), title="Buy this"))

    def test_fullscreen_window_of_the_player_needs_no_title(self):
        window = (1, "Streaming service", FULL)
        self.assertIsNotNone(self.find(window, fullscreen={1: "whale.exe"}))
        self.assertIsNone(self.find(window, fullscreen={1: "game.exe"}))
        self.assertIsNone(self.find(window, app=""))


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class RealWindowListTest(unittest.TestCase):
    def test_topmost_window_is_one_of_the_list(self):
        windows = media_window.WindowList(None)
        left, top, right, bottom = windows.screen
        self.assertEqual((left, top), (0, 0))
        self.assertGreater(min(right, bottom), 0)
        for window_id, title, rect in windows.windows:
            self.assertTrue(title)
            self.assertEqual(len(rect), 4)
            self.assertFalse(windows.is_fullscreen(window_id, rect, "no such app"))

    def test_list_does_not_wait_for_the_ui_thread(self):
        """The UI thread waits for the engine thread when the engine stops, and answers no messages meanwhile."""
        user32 = ctypes.WinDLL("user32")
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        no_activate, popup_visible = 0x08000000, 0x90000000
        window = user32.CreateWindowExW(no_activate, "STATIC", "own window", popup_visible, -32000, -32000, 1, 1,
                                        None, None, None, None)
        try:
            titles = []
            thread = threading.Thread(
                target=lambda: titles.extend(title for _, title, _ in media_window.WindowList(None).windows), daemon=True)
            thread.start()
            thread.join(3)
            self.assertIn("own window", titles)
        finally:
            user32.DestroyWindow(window)


if __name__ == "__main__":
    unittest.main()
