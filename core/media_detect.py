"""Decides whether the LEDs follow the album art or the screen while media is playing.

Public interface:
  MediaSourceDetector.resolve(now, media_info, grab_screen, get_audio_energy) -> "media" | "mirror"
  MediaSourceDetector.reset() / restart(now) / flip(now) / detect_again(now, shown)
  state, decision, last_confirmed: read by the UI; last_confirmed carries over to the next engine

States:
  idle        no media seen yet
  phase1      new media: a moving screen selects "mirror", a still one "media" after DETECT_DURATION
  phase2      watches for the screen starting or stopping to move, and for silence
  holding     the user flipped the decision; kept for DETECT_DURATION, then phase2
  audio_idle  silence selected "mirror"; sound restarts phase1

Side effects: none besides the grab_screen, get_audio_energy and debug callbacks.
"""

import numpy as np

DETECT_INTERVAL = 0.1   # seconds between screen comparisons
DETECT_DURATION = 3.0   # seconds

# MSE: mean squared difference between two compared screen grids (0-255 values)
PHASE1_MSE_THRESHOLD = 8.0
PHASE1_DYNAMIC_COUNT = 8

PHASE2_MSE_THRESHOLD = 50.0
PHASE2_DYNAMIC_COUNT = 20
PHASE2_STATIC_COUNT = 25

# Energy: bass + mid + high; the resume count is in frames, all other counts are in comparisons
AUDIO_IDLE_THRESHOLD = 0.02
AUDIO_IDLE_COUNT = 25
AUDIO_RESUME_THRESHOLD = 0.05
AUDIO_RESUME_COUNT = 32

_LABELS = {"media": "앨범아트", "mirror": "미러링"}


class MediaSourceDetector:

    def __init__(self, debug):
        """debug: called with progress messages."""
        self.state = "idle"
        self.decision = "media"
        self.last_confirmed = None
        self._debug = debug
        self._start_time = 0.0
        self._last_check = 0.0
        self._media_hash = 0
        self._prev_frame = None
        self._audio_resume_hits = 0
        self._phase1_dynamic_hits = 0
        self._clear_phase2_hits()

    def reset(self):
        self.state = "idle"
        self._media_hash = 0

    def restart(self, now):
        self.state = "phase1"
        self.decision = "media"
        self._start_time = now
        self._media_hash = 0
        self._phase1_dynamic_hits = 0
        self._prev_frame = None

    def detect_again(self, now, shown):
        """shown: the source of the LEDs until there is a result"""
        self.last_confirmed = shown
        self._enter_phase1(now)

    def flip(self, now):
        self.decision = "mirror" if self.decision == "media" else "media"
        self.state = "holding"
        self._start_time = now
        self._phase1_dynamic_hits = 0
        self._clear_phase2_hits()
        self._prev_frame = None
        self._debug(
            f"[미디어] 수동 전환 → {_LABELS[self.decision]} "
            f"({DETECT_DURATION:.0f}초 유지 후 Phase 2 진입)"
        )

    def resolve(self, now, media_info, grab_screen, get_audio_energy):
        """media_info: dict or None; the callbacks return None when nothing is available."""
        media_hash = (
            hash((media_info.get("title", ""), media_info.get("artist", "")))
            if media_info else 0
        )
        if media_hash != self._media_hash and media_hash != 0:
            self._media_hash = media_hash
            self._enter_phase1(now)
            self._debug(
                f"[미디어] 새 미디어 감지 — Phase 1 판별 시작 ({DETECT_DURATION:.0f}초)..."
            )

        if self.state == "idle":
            return "media"

        if self.state == "audio_idle":
            self._check_audio_resume(now, get_audio_energy())
            return self.decision

        if now - self._last_check < DETECT_INTERVAL:
            return self.decision
        self._last_check = now

        mse = self._compare_screen(grab_screen())
        if mse is None:
            return self.decision

        if self.state == "holding":
            if now - self._start_time >= DETECT_DURATION:
                self._enter_phase2()
                self._debug(f"[미디어] 유지 완료 → Phase 2 진입 ({_LABELS[self.decision]})")
        elif self.state == "phase1":
            self._run_phase1(now - self._start_time, mse)
        elif self.decision == "media":
            self._run_phase2_media(mse, get_audio_energy())
        else:
            self._run_phase2_mirror(mse, get_audio_energy)
        return self.decision

    def _clear_phase2_hits(self):
        self._phase2_dynamic_hits = 0
        self._phase2_static_hits = 0
        self._audio_idle_hits = 0

    def _enter_phase1(self, now):
        self.state = "phase1"
        self.decision = self.last_confirmed or "media"
        self._start_time = now
        self._last_check = 0.0
        self._phase1_dynamic_hits = 0
        self._clear_phase2_hits()
        self._prev_frame = None

    def _enter_phase2(self):
        self.state = "phase2"
        self._clear_phase2_hits()

    def _confirm(self, decision):
        self.decision = decision
        self.last_confirmed = decision

    def _compare_screen(self, frame):
        """Returns the MSE against the previous frame, or None if there is nothing to compare."""
        if frame is None:
            return None
        prev = self._prev_frame
        self._prev_frame = frame.copy()
        if prev is None or prev.shape != frame.shape:
            return None
        return float(np.mean((frame.astype(np.float32) - prev.astype(np.float32)) ** 2))

    def _check_audio_resume(self, now, energy):
        if energy is None or energy < AUDIO_RESUME_THRESHOLD:
            self._audio_resume_hits = 0
            return
        self._audio_resume_hits += 1
        if self._audio_resume_hits >= AUDIO_RESUME_COUNT:
            self._audio_resume_hits = 0
            self._enter_phase1(now)
            self._debug("[미디어] 오디오 복귀 감지 → Phase 1 재진입")

    def _run_phase1(self, elapsed, mse):
        if mse >= PHASE1_MSE_THRESHOLD:
            self._phase1_dynamic_hits += 1
            self._debug(
                f"[미디어] Phase 1: MSE={mse:.1f} "
                f"(dynamic {self._phase1_dynamic_hits}/{PHASE1_DYNAMIC_COUNT}) "
                f"[{elapsed:.1f}/{DETECT_DURATION:.0f}s]"
            )
            if self._phase1_dynamic_hits >= PHASE1_DYNAMIC_COUNT:
                self._confirm("mirror")
                self._enter_phase2()
                self._debug("[미디어] Phase 1 완료 → 미러링 확정, Phase 2 진입")
                return
        else:
            self._phase1_dynamic_hits = 0

        if elapsed >= DETECT_DURATION:
            self._confirm("media")
            self._enter_phase2()
            self._debug("[미디어] Phase 1 완료 → 앨범아트 확정, Phase 2 진입")

    def _run_phase2_media(self, mse, energy):
        if mse >= PHASE2_MSE_THRESHOLD:
            self._phase2_dynamic_hits += 1
            self._phase2_static_hits = 0
            self._debug(
                f"[미디어] Phase 2 (앨범아트): MSE={mse:.1f} "
                f"(dynamic {self._phase2_dynamic_hits}/{PHASE2_DYNAMIC_COUNT})"
            )
            if self._phase2_dynamic_hits >= PHASE2_DYNAMIC_COUNT:
                self._confirm("mirror")
                self._clear_phase2_hits()
                self._debug("[미디어] Phase 2 → 화면 활동 감지, 미러링으로 전환")
        else:
            self._phase2_dynamic_hits = 0

        if energy is None:
            return
        if energy >= AUDIO_IDLE_THRESHOLD:
            self._audio_idle_hits = 0
            return
        self._audio_idle_hits += 1
        if self._audio_idle_hits % 20 == 0:
            self._debug(
                f"[미디어] Phase 2: 오디오 idle ({self._audio_idle_hits}/{AUDIO_IDLE_COUNT})"
            )
        if self._audio_idle_hits >= AUDIO_IDLE_COUNT:
            self._confirm("mirror")
            self.state = "audio_idle"
            self._debug("[미디어] 오디오 무음 감지 → 미러링으로 복귀 (audio_idle)")

    def _run_phase2_mirror(self, mse, get_audio_energy):
        if mse >= PHASE2_MSE_THRESHOLD:
            self._phase2_static_hits = 0
            return
        self._phase2_static_hits += 1
        self._phase2_dynamic_hits = 0
        self._debug(
            f"[미디어] Phase 2 (미러링): MSE={mse:.1f} "
            f"(static {self._phase2_static_hits}/{PHASE2_STATIC_COUNT})"
        )
        if self._phase2_static_hits < PHASE2_STATIC_COUNT:
            return
        energy = get_audio_energy()
        if energy is not None and energy < AUDIO_IDLE_THRESHOLD:
            self._phase2_static_hits = 0
            self._debug("[미디어] Phase 2 → 정적 + 무음, 미러링 유지")
        else:
            self._confirm("media")
            self._clear_phase2_hits()
            self._debug("[미디어] Phase 2 → 화면 정적 감지, 앨범아트로 전환")
