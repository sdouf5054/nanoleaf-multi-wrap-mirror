"""Decides whether the LEDs follow the album art or the screen while media is playing.

The screen is used while the user watches a video: the window of the media is seen and its picture moves.

Public interface:
  MediaSourceDetector.resolve(now, media_info, grab_screen, get_audio_energy, find_window) -> "media" | "mirror"
  MediaSourceDetector.reset() / restart(now) / flip() / detect_again(now, shown)
  state, decision, last_confirmed: read by the UI; last_confirmed carries over to the next engine

States:
  idle        no media seen yet
  phase1      new media, or its window came back: decides after DETECT_DURATION, or earlier with much motion
  phase2      a hidden window or a still picture selects "media", a moving one "mirror"
  holding     the user flipped the decision; kept until the next media
  audio_idle  silence or a pause selected "mirror"; sound restarts phase1

Side effects: none besides the callbacks.
"""

import math
from collections import deque

import numpy as np

DETECT_INTERVAL = 0.1   # seconds between screen comparisons
DETECT_DURATION = 3.0   # seconds
WINDOW_INTERVAL = 0.5   # seconds between searches for the window; one takes about 1 ms

# Mean squared difference between two compared grids (0-255 values) of the window.
# On YouTube a still cover stayed below 0.025, and a looped drawing was above 0.03 in 76 % of the comparisons.
MOTION_MSE = 0.03

# All counts are in comparisons, except that hidden counts searches and resume counts frames
MOVING_WINDOW = 20
MOVING_COUNT = 16       # lower counts let a short scroll select "mirror"
PHASE1_MOVING_COUNT = 5
STILL_WINDOW = 80
STILL_COUNT = 8         # at most this many with motion
HIDDEN_COUNT = 4

# Energy: bass + mid + high
AUDIO_IDLE_THRESHOLD = 0.02
AUDIO_IDLE_COUNT = 25
AUDIO_RESUME_THRESHOLD = 0.05
AUDIO_RESUME_COUNT = 32

_LABELS = {"media": "앨범아트", "mirror": "미러링"}


def _crop(frame, region):
    """region: (left, top, right, bottom) as fractions of the frame. Leaves out cells on its border."""
    rows, cols = frame.shape[:2]
    left = min(math.ceil(region[0] * cols), cols - 1)
    top = min(math.ceil(region[1] * rows), rows - 1)
    return frame[top:max(top + 1, math.floor(region[3] * rows)), left:max(left + 1, math.floor(region[2] * cols))]


class MediaSourceDetector:

    def __init__(self, debug):
        """debug: called with progress messages."""
        self.state = "idle"
        self.decision = "media"
        self.last_confirmed = None
        self._debug = debug
        self._start_time = 0.0
        self._last_check = 0.0
        self._last_window_check = 0.0
        self._media_hash = 0
        self._window = None            # region of the media window, None while it is hidden
        self._hidden_hits = 0
        self._audio_idle_hits = 0
        self._audio_resume_hits = 0
        self._motion = deque(maxlen=STILL_WINDOW)
        self._prev_frame = None
        self._prev_window = None

    def reset(self):
        self.state = "idle"
        self._media_hash = 0

    def restart(self, now):
        self._enter_phase1(now)
        self.decision = "media"
        self._media_hash = 0

    def detect_again(self, now, shown):
        """shown: the source of the LEDs until there is a result"""
        self.last_confirmed = shown
        self._enter_phase1(now)

    def flip(self):
        self.decision = "mirror" if self.decision == "media" else "media"
        self.state = "holding"
        self._debug(f"[미디어] 수동 전환 → {_LABELS[self.decision]} (다음 미디어까지 유지)")

    def resolve(self, now, media_info, grab_screen, get_audio_energy, find_window):
        """media_info: dict or None; grab_screen and get_audio_energy return None when nothing is available.

        find_window(media_info) -> region as fractions of the screen, or None if the media is not seen
        """
        media_hash = (
            hash((media_info.get("title", ""), media_info.get("artist", "")))
            if media_info else 0
        )
        if media_hash != self._media_hash and media_hash != 0:
            self._media_hash = media_hash
            self._enter_phase1(now)
            self._debug("[미디어] 새 미디어 감지, 판별 시작")

        if self.state == "idle":
            return "media"

        if self.state == "holding" or media_info is None:
            return self.decision

        if self.state == "audio_idle":
            self._check_audio_resume(now, media_info["paused"], get_audio_energy())
            return self.decision

        if now - self._last_check < DETECT_INTERVAL:
            return self.decision
        self._last_check = now

        if self._is_silent(get_audio_energy()) or media_info["paused"]:
            if self.decision == "media" or self.state == "phase1":
                self._confirm("mirror", "무음 또는 일시정지")
                self.state = "audio_idle"
            return self.decision

        if now - self._last_window_check >= WINDOW_INTERVAL:
            self._last_window_check = now
            self._window = find_window(media_info)
            if self._window is None:
                self._hidden_hits += 1
            else:
                if self._hidden_hits >= HIDDEN_COUNT:
                    self.state = "phase1"
                    self._start_time = now
                self._hidden_hits = 0

        if self._window is None:
            self._forget_motion()
            if self._hidden_hits >= HIDDEN_COUNT:
                self._confirm("media", "재생 화면이 보이지 않음")
            return self.decision

        mse = self._compare_screen(grab_screen())
        if mse is not None:
            self._motion.append(mse >= MOTION_MSE)
            self._judge_motion(now - self._start_time)
        return self.decision

    def _enter_phase1(self, now):
        self.state = "phase1"
        self.decision = self.last_confirmed or "media"
        self._start_time = now
        self._last_check = 0.0
        self._last_window_check = 0.0
        self._window = None
        self._hidden_hits = 0
        self._audio_idle_hits = 0
        self._audio_resume_hits = 0
        self._forget_motion()

    def _forget_motion(self):
        self._motion.clear()
        self._prev_frame = None

    def _confirm(self, decision, reason):
        if self.state == "phase1" or decision != self.decision:
            self._debug(f"[미디어] {_LABELS[decision]} 선택 ({reason})")
        self.state = "phase2"
        self.decision = decision
        self.last_confirmed = decision

    def _compare_screen(self, frame):
        """Returns the MSE against the previous frame, or None if there is nothing to compare."""
        if frame is None:
            return None
        prev, prev_window = self._prev_frame, self._prev_window
        self._prev_frame, self._prev_window = frame.copy(), self._window
        if prev is None or prev.shape != frame.shape or prev_window != self._window:
            return None
        difference = _crop(frame, self._window).astype(np.float32) - _crop(prev, self._window)
        return float(np.mean(difference ** 2))

    def _judge_motion(self, elapsed):
        recent = sum(list(self._motion)[-MOVING_WINDOW:])
        is_due = self.state == "phase1" and elapsed >= DETECT_DURATION and len(self._motion) >= MOVING_WINDOW
        if recent >= MOVING_COUNT or is_due and recent >= PHASE1_MOVING_COUNT:
            self._confirm("mirror", "재생 화면이 움직임")
        elif self.state == "phase1":
            if is_due:
                self._confirm("media", "재생 화면이 정지")
        elif len(self._motion) == STILL_WINDOW and sum(self._motion) <= STILL_COUNT:
            self._confirm("media", "재생 화면이 정지")

    def _is_silent(self, energy):
        if energy is None or energy >= AUDIO_IDLE_THRESHOLD:
            self._audio_idle_hits = 0
            return False
        self._audio_idle_hits += 1
        return self._audio_idle_hits >= AUDIO_IDLE_COUNT

    def _check_audio_resume(self, now, paused, energy):
        if paused or (energy is not None and energy < AUDIO_RESUME_THRESHOLD):
            self._audio_resume_hits = 0
            return
        self._audio_resume_hits += 1
        if self._audio_resume_hits >= AUDIO_RESUME_COUNT:
            self._enter_phase1(now)
            self._debug("[미디어] 재생 재개 감지, 다시 판별")
