"""MediaSourceDetector: when the LEDs follow the album art and when the screen."""

import unittest

import numpy as np

from core.media_detect import MediaSourceDetector

STILL, MOVING, SMALL_MOTION = 0, 100, 5   # brightness step between two compared frames


class MediaDetectTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.energy = 1.0
        self.step = STILL
        self.level = 0
        self.info = {"title": "a", "artist": "x"}
        self.detector = MediaSourceDetector(debug=lambda _msg: None)

    def _grab(self):
        self.level = 0 if self.level else self.step
        return np.full((2, 2, 3), self.level, np.uint8)

    def run_for(self, seconds, step=None):
        if step is not None:
            self.step = step
        end = self.now + seconds
        while self.now < end:
            self.now += 0.05
            source = self.detector.resolve(self.now, self.info, self._grab, lambda: self.energy)
        return source

    def test_no_media_keeps_the_default(self):
        self.info = None
        self.assertEqual(self.run_for(5, MOVING), "media")
        self.assertEqual(self.detector.state, "idle")

    def test_still_screen_selects_album_art(self):
        self.assertEqual(self.run_for(4, STILL), "media")
        self.assertEqual((self.detector.state, self.detector.last_confirmed), ("phase2", "media"))

    def test_moving_screen_selects_mirroring_before_the_time_is_up(self):
        self.assertEqual(self.run_for(2, MOVING), "mirror")
        self.assertEqual((self.detector.state, self.detector.last_confirmed), ("phase2", "mirror"))

    def test_phase2_follows_the_screen(self):
        self.run_for(4, STILL)
        self.assertEqual(self.run_for(4, SMALL_MOTION), "media")
        self.assertEqual(self.run_for(4, MOVING), "mirror")
        self.assertEqual(self.run_for(4, STILL), "media")

    def test_silence_selects_mirroring_until_sound_returns(self):
        self.run_for(4, STILL)
        self.energy = 0.0
        self.assertEqual(self.run_for(4), "mirror")
        self.assertEqual(self.detector.state, "audio_idle")
        self.energy = 1.0
        self.assertEqual(self.run_for(6), "media")

    def test_still_and_silent_screen_keeps_mirroring(self):
        self.run_for(4, MOVING)
        self.energy = 0.0
        self.assertEqual(self.run_for(10, STILL), "mirror")

    def test_unknown_audio_does_not_count_as_silence(self):
        self.energy = None
        self.assertEqual(self.run_for(10, STILL), "media")
        self.assertEqual(self.detector.state, "phase2")

    def test_flip_to_the_screen_lasts_until_the_next_media(self):
        self.run_for(4, STILL)
        self.detector.flip()
        self.assertEqual(self.run_for(60), "mirror")
        self.assertEqual((self.detector.state, self.detector.last_confirmed), ("holding", "media"))
        self.info = {"title": "b", "artist": "x"}
        self.assertEqual(self.run_for(4), "media")
        self.assertEqual(self.detector.state, "phase2")

    def test_flip_to_album_art_lasts_through_motion_and_silence(self):
        self.run_for(4, MOVING)
        self.detector.flip()
        self.assertEqual(self.run_for(60), "media")
        self.energy = 0.0
        self.assertEqual(self.run_for(60, STILL), "media")
        self.energy = 1.0
        self.info = {"title": "b", "artist": "x"}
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
        self.detector.resolve(self.now + 1, self.info,
                              lambda: np.full((3, 1, 3), 255, np.uint8), lambda: 1.0)
        self.assertEqual(self.detector.decision, "media")


if __name__ == "__main__":
    unittest.main()
