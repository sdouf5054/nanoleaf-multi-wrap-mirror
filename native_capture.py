"""Screen capture on Windows: fast_capture.dll (DXGI Desktop Duplication), or mss (GDI) while the DLL cannot capture.

NativeScreenCapture(monitor_index, grid_cols, grid_rows, stop_event)
    start(max_wait, target_fps) -> bool
    grab() -> (rows, cols, 3) uint8 RGB: a new frame, or the last one while the screen is still;
        None while the capture is lost, which it tries to reopen by itself
    _recreate(), stop()
    screen_w, screen_h, last_frame, name

FastCapture(monitor_index, out_width, out_height): the DLL alone. It keeps its state in globals,
    so only one instance can be open at a time.
"""

import ctypes
import os
import sys
import threading
import time

import numpy as np

from core.capture_log import clog

# seconds
_START_WAIT = 3.0            # a change of the display mode can block the DLL for a moment
_REOPEN_INTERVAL = 1.0
_DLL_RETRY_INTERVAL = 30.0   # each failed attempt delays one frame while mss is used

_INIT_ERRORS = {
    -1: "D3D11 device",
    -6: "desktop duplication",   # also the lock screen, UAC prompts and unsupported GPUs
    -8: "staging texture",
}


def _find_dll():
    candidates = []
    here = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.join(here, "fast_capture.dll"))
    project_root = os.path.dirname(here)
    candidates.append(os.path.join(project_root, "native", "fast_capture.dll"))
    candidates.append(os.path.join(project_root, "fast_capture.dll"))
    if getattr(sys, 'frozen', False):
        candidates.append(os.path.join(sys._MEIPASS, "fast_capture.dll"))
    for path in candidates:
        if os.path.exists(path):
            return path
    raise FileNotFoundError(
        "fast_capture.dll을 찾을 수 없습니다.\n"
        + "\n".join(f"  - {p}" for p in candidates)
    )


class CaptureLost(Exception):
    """The desktop can no longer be read and the capture has to be opened again."""


class FastCapture:
    def __init__(self, monitor_index=0, out_width=64, out_height=32):
        """Raises RuntimeError if the desktop cannot be captured, e.g. on the lock screen."""
        self._closed = True
        self.out_width = out_width
        self.out_height = out_height

        self._dll = ctypes.CDLL(_find_dll())
        self._dll.capture_init.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        self._dll.capture_init.restype = ctypes.c_int
        self._dll.capture_grab.argtypes = [ctypes.c_char_p, ctypes.c_int]
        self._dll.capture_grab.restype = ctypes.c_int
        self._dll.capture_get_width.argtypes = []
        self._dll.capture_get_width.restype = ctypes.c_int
        self._dll.capture_get_height.argtypes = []
        self._dll.capture_get_height.restype = ctypes.c_int
        self._dll.capture_cleanup.argtypes = []
        self._dll.capture_cleanup.restype = None

        result = self._dll.capture_init(monitor_index, out_width, out_height)
        if result != 0:
            self._dll.capture_cleanup()      # a failed init leaves the D3D11 device open
            raise RuntimeError(
                f"capture_init failed with {result} ({_INIT_ERRORS.get(result, 'unknown')})")

        self._closed = False
        self._buf_size = out_width * out_height * 4
        self._buffer = ctypes.create_string_buffer(self._buf_size)
        self.screen_w = self._dll.capture_get_width()
        self.screen_h = self._dll.capture_get_height()

    def grab(self):
        """Return (rows, cols, 4) BGRA that the next call overwrites, or None if the screen did not change."""
        if self._closed:
            return None
        result = self._dll.capture_grab(self._buffer, self._buf_size)
        if result == 0:
            return None
        if result != 1:
            raise CaptureLost(f"capture_grab returned {result}")
        return np.frombuffer(self._buffer, dtype=np.uint8).reshape(
            self.out_height, self.out_width, 4)

    def grab_rgb(self):
        bgra = self.grab()
        return bgra[:, :, [2, 1, 0]] if bgra is not None else None

    def close(self):
        if not self._closed:
            self._dll.capture_cleanup()
            self._closed = True

    def __del__(self):
        self.close()


class NativeScreenCapture:
    def __init__(self, monitor_index=0, grid_cols=64, grid_rows=32, stop_event=None):
        """stop_event: threading.Event that aborts a waiting start()"""
        self.monitor_index = monitor_index
        self.grid_cols = grid_cols
        self.grid_rows = grid_rows
        self.screen_w = 0
        self.screen_h = 0
        self.last_frame = None

        self._lock = threading.Lock()
        self._stop_event = stop_event or threading.Event()
        self._closed = False
        self._backend = None         # FastCapture, MssCapture, or None while the capture is lost
        self._uses_dll = False
        self._last_dll_attempt = 0.0

    @property
    def name(self):
        """Capture method that is in use, for bug reports."""
        return "끊김" if self._backend is None else "DXGI" if self._uses_dll else "GDI"

    def start(self, max_wait=30, target_fps=60):
        """Return False if nothing can capture yet; grab() and _recreate() keep trying."""
        deadline = time.monotonic() + min(max_wait, _START_WAIT)
        while True:
            with self._lock:
                if self._closed:
                    return False
                if self._backend is None:
                    self._open_dll()
                if self._read_frame() is not None:
                    return True
                if time.monotonic() >= deadline:
                    return self._open_mss()
            if self._stop_event.wait(0.1):
                return False

    def grab(self):
        with self._lock:
            if self._closed:
                return None
            interval = _REOPEN_INTERVAL if self._backend is None else _DLL_RETRY_INTERVAL
            if not self._uses_dll and time.monotonic() - self._last_dll_attempt >= interval:
                self._open_dll()
            return self._read_frame()

    def _recreate(self):
        with self._lock:
            if not self._closed and not self._open_dll():
                self._open_mss()

    def stop(self):
        with self._lock:
            self._closed = True
            self._close_backend()

    # The methods below are called while holding _lock

    def _read_frame(self):
        if self._backend is None:
            return None
        try:
            frame = self._backend.grab_rgb()
        except Exception as e:
            clog("[capture] lost: %s", e)
            self._close_backend()
            return None
        if frame is not None:
            self.last_frame = frame
        return self.last_frame

    def _open_dll(self):
        """Keeps using mss if this fails."""
        if self._uses_dll:
            self._close_backend()
        try:
            backend = FastCapture(self.monitor_index, self.grid_cols, self.grid_rows)
        except (OSError, RuntimeError) as e:
            clog("[capture] DLL: %s", e)
            return False
        finally:
            self._last_dll_attempt = time.monotonic()
        self._use(backend, uses_dll=True)
        return True

    def _open_mss(self):
        self._close_backend()
        try:
            from core.capture import MssCapture
            backend = MssCapture(self.grid_cols, self.grid_rows)
            frame = backend.grab_rgb()
        except Exception as e:
            clog("[capture] mss: %s", e)
            return False
        if not frame.any():      # GDI returns black instead of an error if the desktop is not readable
            clog("[capture] mss: black frame")
            backend.close()
            return False
        self._use(backend, uses_dll=False)
        self.last_frame = frame
        return True

    def _use(self, backend, uses_dll):
        self._close_backend()
        self._backend = backend
        self._uses_dll = uses_dll
        self.screen_w, self.screen_h = backend.screen_w, backend.screen_h
        clog("[capture] using %s: %dx%d", "DLL" if uses_dll else "mss", self.screen_w, self.screen_h)

    def _close_backend(self):
        if self._backend is not None:
            self._backend.close()
        self._backend = None
        self._uses_dll = False
        self.last_frame = None
