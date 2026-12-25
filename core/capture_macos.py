"""Screen capture on macOS through ScreenCaptureKit.

MacScreenCapture has the interface of NativeScreenCapture:
    start(), grab() -> (rows, cols, 3) uint8 RGB, _recreate(), stop()
    screen_w, screen_h, last_frame, name

The system scales the image and pushes frames; grab() only returns the latest one.
No frames arrive while the screen is still, so a dead session is recognised by the
stop notification of the stream and not by missing frames.
"""

import threading

import cv2
import numpy as np
import CoreMedia
import Quartz
import ScreenCaptureKit as SCK

from core.capture_log import clog
from core.display_macos import find_display, list_displays
from core.sck_macos import (
    CaptureUnavailableError, Stream, require_permission, wait_for,
)

_PIXEL_FORMAT_BGRA = 0x42475241   # 'BGRA'

# pixels; scaling straight to the grid can skip small bright spots and make the LEDs flicker
_CAPTURE_LONG_SIDE = 320


def capture_size(width, height, long_side=_CAPTURE_LONG_SIDE):
    """Return an even (width, height) with the aspect ratio of the monitor."""
    scale = long_side / max(width, height)
    return (max(2, round(width * scale / 2) * 2),
            max(2, round(height * scale / 2) * 2))


def pixel_buffer_to_rgb(pixel_buffer, cols, rows):
    """Convert a BGRA CVPixelBuffer to (rows, cols, 3) uint8 RGB."""
    if Quartz.CVPixelBufferLockBaseAddress(
            pixel_buffer, Quartz.kCVPixelBufferLock_ReadOnly) != 0:
        return None
    try:
        w = Quartz.CVPixelBufferGetWidth(pixel_buffer)
        h = Quartz.CVPixelBufferGetHeight(pixel_buffer)
        stride = Quartz.CVPixelBufferGetBytesPerRow(pixel_buffer)
        base = Quartz.CVPixelBufferGetBaseAddress(pixel_buffer)
        if base is None:
            return None
        # The stride can include padding at the end of each row
        bgra = np.frombuffer(base.as_buffer(stride * h), dtype=np.uint8)
        bgra = bgra.reshape(h, stride)[:, :w * 4].reshape(h, w, 4)
        # resize and cvtColor copy the data, so it stays valid after the unlock
        small = cv2.resize(bgra, (cols, rows), interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(small, cv2.COLOR_BGRA2RGB)
    finally:
        Quartz.CVPixelBufferUnlockBaseAddress(
            pixel_buffer, Quartz.kCVPixelBufferLock_ReadOnly)


class MacScreenCapture:
    name = "ScreenCaptureKit"

    def __init__(self, monitor_id, grid_cols=64, grid_rows=32, stop_event=None):
        """Args:
            monitor_id: result of core.platform.resolve_target_monitor()
            stop_event: threading.Event that aborts a waiting start()
        """
        self.monitor_id = monitor_id
        self.grid_cols = grid_cols
        self.grid_rows = grid_rows
        self.screen_w = 0
        self.screen_h = 0
        self.last_frame = None

        self._lock = threading.Lock()
        self._stop_event = stop_event or threading.Event()
        self._first_frame = threading.Event()
        self._alive = False
        self._closed = False          # stop() was called or the user stopped sharing
        self._target_fps = 60
        self._stream = None

    def start(self, max_wait=30, target_fps=60):
        """Wait for the first frame.

        Raise CaptureUnavailableError without permission or monitor, or on a system error.
        """
        self._target_fps = target_fps
        require_permission()
        self._open(max_wait)
        return True

    def grab(self):
        """Return the latest frame, or None if the stream ended."""
        with self._lock:
            if not self._alive or self.last_frame is None:
                return None
            return self.last_frame.copy()

    def stop(self):
        self._closed = True
        self._close_stream()

    def _recreate(self):
        """Reopen an ended stream. Never raises."""
        if self._closed:
            return
        self._close_stream()
        try:
            self._open(max_wait=3)
            clog("[sck] 화면 recreate 성공")
        except CaptureUnavailableError as e:
            clog("[sck] 화면 recreate 실패: %s", e)

    def _open(self, max_wait):
        display = find_display(list_displays(), self.monitor_id)
        if display is None:
            raise CaptureUnavailableError(
                "캡처할 모니터가 연결되어 있지 않습니다.\n"
                "모니터 전원과 케이블을 확인하거나, LED 설정에서 다른 모니터를 선택해 주세요."
            )

        cap_w, cap_h = capture_size(display.width, display.height)
        stream = Stream(
            display.display_id,
            self._make_config(cap_w, cap_h),
            {SCK.SCStreamOutputTypeScreen: self._on_sample},
            self._on_stopped,
            cancel=self._stop_event,
        )

        self._first_frame.clear()
        with self._lock:
            self._stream = stream
            self._alive = True
        try:
            stream.open()
            if not wait_for(self._first_frame, max_wait, self._stop_event):
                raise CaptureUnavailableError(
                    "화면 캡처가 시작됐지만 화면이 전달되지 않습니다.")
        except CaptureUnavailableError:
            self._close_stream()
            raise

        self.screen_w = display.width
        self.screen_h = display.height
        clog("[sck] 화면 OK: monitor=%s, screen=%dx%d, capture=%dx%d, grid=%dx%d",
             self.monitor_id, self.screen_w, self.screen_h, cap_w, cap_h,
             self.grid_cols, self.grid_rows)

    def _make_config(self, cap_w, cap_h):
        cfg = SCK.SCStreamConfiguration.alloc().init()
        cfg.setWidth_(cap_w)
        cfg.setHeight_(cap_h)
        cfg.setScalesToFit_(True)
        if cfg.respondsToSelector_("setPreservesAspectRatio:"):   # macOS 14+
            # True, the default, can add thin black edges through rounding
            cfg.setPreservesAspectRatio_(False)
        cfg.setPixelFormat_(_PIXEL_FORMAT_BGRA)
        cfg.setColorSpaceName_(Quartz.kCGColorSpaceSRGB)
        cfg.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, max(1, int(self._target_fps))))
        cfg.setQueueDepth_(3)
        cfg.setShowsCursor_(False)
        return cfg

    def _close_stream(self):
        with self._lock:
            stream = self._stream
            self._stream = None
            self._alive = False
            self.last_frame = None
        if stream is not None:
            stream.close()

    def _on_sample(self, sample):
        attachments = CoreMedia.CMSampleBufferGetSampleAttachmentsArray(sample, False)
        if not attachments:
            return
        status = attachments[0].get(SCK.SCStreamFrameInfoStatus)
        if status != SCK.SCFrameStatusComplete:
            return   # the screen did not change
        pixel_buffer = CoreMedia.CMSampleBufferGetImageBuffer(sample)
        if pixel_buffer is None:
            return
        frame = pixel_buffer_to_rgb(pixel_buffer, self.grid_cols, self.grid_rows)
        if frame is None:
            return
        with self._lock:
            if not self._alive:
                return
            self.last_frame = frame
        self._first_frame.set()

    def _on_stopped(self, by_user):
        if by_user:
            self._closed = True
        with self._lock:
            self._alive = False
