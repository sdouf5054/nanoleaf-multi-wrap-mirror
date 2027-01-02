"""MediaSourceDetector: when the LEDs follow the album art and when the screen."""

import unittest

import numpy as np

from core.media_detect import MediaSourceDetector

STILL, MOVING, SMALL_MOTION = 0, 100, 1   # brightness step between two compared frames
LEFT_HALF = (0.0, 0.0, 0.5, 1.0)


class MediaDetectTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.energy = 1.0
        self.step = STILL
        self.outside_step = STILL
        self.level = 0
        self.window = LEFT_HALF
        self.info = self.media("a")
        self.detector = MediaSourceDetector(debug=lambda _msg: None)

    @staticmethod
    def media(title, paused=False):
        return {"title": title, "artist": "x", "paused": paused, "app": ""}

    def _grab(self):
        self.level = not self.level
        frame = np.zeros((2, 4, 3), np.uint8)
        frame[:, :2] = self.level * self.step
        frame[:, 2:] = self.level * self.outside_step
        return frame

    def run_for(self, seconds, step=None):
        if step is not None:
            self.step = step
        end = self.now + seconds
        while self.now < end:
            self.now += 0.05
            source = self.detector.resolve(
                self.now, self.info, self._grab, lambda: self.energy, lambda _info: self.window)
        return source

    def test_no_media_keeps_the_default(self):
        self.info = None
        self.assertEqual(self.run_for(5, MOVING), "media")
        self.assertEqual(self.detector.state, "idle")

    def test_still_picture_selects_album_art(self):
        self.assertEqual(self.run_for(4, STILL), "media")
        self.assertEqual((self.detector.state, self.detector.last_confirmed), ("phase2", "media"))

    def test_moving_picture_selects_the_screen_before_the_time_is_up(self):
        self.assertEqual(self.run_for(2.5, MOVING), "mirror")
        self.assertEqual((self.detector.state, self.detector.last_confirmed), ("phase2", "mirror"))

    def test_video_with_little_motion_keeps_the_screen(self):
        self.assertEqual(self.run_for(4, SMALL_MOTION), "mirror")
        self.assertEqual(self.run_for(60), "mirror")

    def test_video_that_starts_slowly_selects_the_screen(self):
        self.detector.last_confirmed = "mirror"
        self.run_for(1.5, STILL)
        self.run_for(1, MOVING)
        self.assertEqual(self.run_for(1, STILL), "mirror")

    def test_calm_scene_keeps_the_screen_but_a_long_still_picture_does_not(self):
        self.run_for(4, MOVING)
        self.assertEqual(self.run_for(5, STILL), "mirror")
        self.assertEqual(self.run_for(6, STILL), "media")

    def test_short_scroll_keeps_album_art(self):
        self.run_for(4, STILL)
        for _ in range(5):
            self.assertEqual(self.run_for(1, MOVING), "media")
            self.assertEqual(self.run_for(2, STILL), "media")

    def test_hidden_window_selects_album_art_whatever_the_screen_shows(self):
        self.run_for(4, MOVING)
        self.window = None
        self.assertEqual(self.run_for(1), "mirror")
        self.assertEqual(self.run_for(2), "media")
        self.assertEqual(self.run_for(60), "media")
        self.window = LEFT_HALF
        self.assertEqual(self.run_for(4), "mirror")

    def test_motion_outside_the_window_does_not_count(self):
        self.outside_step = MOVING
        self.assertEqual(self.run_for(60, STILL), "media")

    def test_moved_window_is_not_motion(self):
        self.run_for(4, STILL)
        for left in (0.0, 0.25) * 10:
            self.window = (left, 0.0, left + 0.5, 1.0)
            self.assertEqual(self.run_for(0.5), "media")

    def test_silence_selects_the_screen_until_sound_returns(self):
        self.run_for(4, STILL)
        self.energy = 0.0
        self.assertEqual(self.run_for(4), "mirror")
        self.assertEqual(self.detector.state, "audio_idle")
        self.energy = 1.0
        self.assertEqual(self.run_for(6), "media")

    def test_pause_selects_the_screen_while_a_game_makes_sound(self):
        self.window = None
        self.assertEqual(self.run_for(4, MOVING), "media")
        self.info = self.media("a", paused=True)
        self.assertEqual(self.run_for(1), "mirror")
        self.assertEqual(self.run_for(60), "mirror")
        self.info = self.media("a")
        self.assertEqual(self.run_for(5), "media")

    def test_pause_ends_without_known_sound(self):
        self.energy = None
        self.info = self.media("a", paused=True)
        self.assertEqual(self.run_for(4), "mirror")
        self.info = self.media("a")
        self.assertEqual(self.run_for(6), "media")

    def test_still_and_silent_video_keeps_the_screen(self):
        self.run_for(4, MOVING)
        self.energy = 0.0
        self.assertEqual(self.run_for(60, STILL), "mirror")

    def test_unknown_audio_does_not_count_as_silence(self):
        self.energy = None
        self.assertEqual(self.run_for(10, STILL), "media")
        self.assertEqual(self.detector.state, "phase2")

    def test_flip_to_the_screen_lasts_until_the_next_media(self):
        self.run_for(4, STILL)
        self.detector.flip()
        self.assertEqual(self.run_for(60), "mirror")
        self.assertEqual((self.detector.state, self.detector.last_confirmed), ("holding", "media"))
        self.info = self.media("b")
        self.assertEqual(self.run_for(4), "media")
        self.assertEqual(self.detector.state, "phase2")

    def test_flip_to_album_art_lasts_through_motion_and_silence(self):
        self.run_for(4, MOVING)
        self.detector.flip()
        self.assertEqual(self.run_for(60), "media")
        self.energy = 0.0
        self.assertEqual(self.run_for(60, STILL), "media")
        self.energy = 1.0
        self.info = self.media("b")
        self.assertEqual(self.run_for(4, MOVING), "mirror")

    def test_new_media_starts_from_the_last_confirmed_source(self):
        self.detector.last_confirmed = "mirror"
        self.assertEqual(self.run_for(1, STILL), "mirror")
        self.assertEqual(self.detector.state, "phase1")
        self.assertEqual(self.run_for(4), "media")

    def test_detect_again_starts_from_the_shown_source(self):
        self.run_for(4, STILL)
        self.detector.detect_again(self.now, "mirror")
        self.assertEqual((self.detector.state, self.detector.decision), ("phase1", "mirror"))
        self.assertEqual(self.run_for(2.5, STILL), "mirror")
        self.assertEqual(self.run_for(1), "media")
        self.assertEqual(self.detector.state, "phase2")

    def test_restart_and_reset(self):
        self.run_for(4, MOVING)
        self.detector.restart(self.now)
        self.assertEqual((self.detector.state, self.detector.decision), ("phase1", "media"))
        self.detector.reset()
        self.info = None
        self.assertEqual(self.run_for(1), "media")
        self.assertEqual(self.detector.state, "idle")

    def test_changed_grid_size_is_not_motion(self):
        self.run_for(4, STILL)
        before = len(self.detector._motion)
        self.detector.resolve(self.now + 1, self.info, lambda: np.full((3, 1, 3), 255, np.uint8),
                              lambda: 1.0, lambda _info: self.window)
        self.assertEqual(len(self.detector._motion), before)


if __name__ == "__main__":
    unittest.main()
