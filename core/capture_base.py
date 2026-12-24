"""Detection and recovery of dead capture sessions, shared by ScreenCapture and NativeScreenCapture.

StaleDetectionMixin, for a subclass that
    calls _init_stale_detection() in __init__
    implements _do_grab() -> frame or None, and _do_recreate()
    returns _grab_with_stale_detection() from grab() while holding _lock
"""

import time
import threading

from core.constants import STALE_NONE_THRESHOLD, RECREATE_COOLDOWN


class StaleDetectionMixin:
    def _init_stale_detection(self):
        self.last_frame = None
        self._lock = threading.Lock()
        self._consecutive_nones = 0
        self._last_recreate_time = 0.0

    def _grab_with_stale_detection(self):
        """Return a new frame, the last frame, or None if the session seems dead.

        After STALE_NONE_THRESHOLD calls without a frame, _do_recreate() runs at most once per RECREATE_COOLDOWN.
        """
        try:
            frame = self._do_grab()
        except Exception:
            frame = None

        if frame is not None:
            self.last_frame = frame
            self._consecutive_nones = 0
            return frame

        self._consecutive_nones += 1

        if self._consecutive_nones <= STALE_NONE_THRESHOLD:
            # normal while the screen is still
            return self.last_frame

        now = time.monotonic()
        if now - self._last_recreate_time >= RECREATE_COOLDOWN:
            self._last_recreate_time = now
            try:
                self._do_recreate()
            except Exception:
                pass
            self._consecutive_nones = 0

        # None makes the engine count the time without a frame
        return None
