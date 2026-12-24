"""화면 캡처 (macOS) — ScreenCaptureKit

fast_capture.dll과 같은 방식입니다. 축소는 시스템(GPU)이 하고, Python은
작은 프레임만 받아 grid 크기의 RGB로 바꿉니다.

NativeScreenCapture와 같은 인터페이스를 제공합니다:
    start() / grab() / _recreate() / stop() / screen_w / screen_h / last_frame

[Windows 백엔드와 다른 점]
- 프레임을 직접 가져오지 않고, 시스템이 콜백으로 밀어줍니다.
  grab()은 가장 최근 프레임을 반환할 뿐이므로 거의 비용이 없습니다.
- 화면이 멈춰 있으면 새 프레임이 오지 않는 게 정상입니다. 그래서 연속 None을
  세는 StaleDetectionMixin 대신, 스트림이 끊겼다는 알림으로 세션 사망을 판단합니다.
- "화면 기록" 권한이 없으면 start()가 CaptureUnavailableError를 냅니다.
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

# grid(64×32)로 바로 줄이지 않고 이 크기로 받은 뒤 cv2 INTER_AREA로 평균냅니다.
# 한 번에 줄이면 작은 밝은 점이 샘플링에서 빠졌다 들어왔다 하며 LED가 깜빡일 수 있습니다.
_CAPTURE_LONG_SIDE = 320


def capture_size(width, height, long_side=_CAPTURE_LONG_SIDE):
    """모니터 비율을 유지한 캡처 크기 (짝수)."""
    scale = long_side / max(width, height)
    return (max(2, round(width * scale / 2) * 2),
            max(2, round(height * scale / 2) * 2))


def pixel_buffer_to_rgb(pixel_buffer, cols, rows):
    """BGRA CVPixelBuffer → (rows, cols, 3) uint8 RGB."""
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
        # stride에는 줄 끝 패딩이 포함될 수 있음
        bgra = np.frombuffer(base.as_buffer(stride * h), dtype=np.uint8)
        bgra = bgra.reshape(h, stride)[:, :w * 4].reshape(h, w, 4)
        # resize와 cvtColor가 새 배열을 만들므로 unlock 후에도 안전
        small = cv2.resize(bgra, (cols, rows), interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(small, cv2.COLOR_BGRA2RGB)
    finally:
        Quartz.CVPixelBufferUnlockBaseAddress(
            pixel_buffer, Quartz.kCVPixelBufferLock_ReadOnly)


class MacScreenCapture:
    """ScreenCaptureKit 캡처 — NativeScreenCapture 호환."""

    def __init__(self, monitor_id, grid_cols=64, grid_rows=32, stop_event=None):
        """
        Args:
            monitor_id: str — core.platform.resolve_target_monitor()의 결과
            stop_event: threading.Event — 설정되면 start()의 대기를 즉시 중단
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
        self._closed = False          # stop()했거나 사용자가 공유를 중지함
        self._target_fps = 60
        self._stream = None

    # ══════════════════════════════════════════════════════════════
    #  공개 API
    # ══════════════════════════════════════════════════════════════

    def start(self, max_wait=30, target_fps=60):
        """캡처 시작. 첫 프레임이 도착할 때까지 기다립니다.

        Raises:
            CaptureUnavailableError: 권한 없음, 모니터 없음, 시스템 오류
        """
        self._target_fps = target_fps
        require_permission()
        self._open(max_wait)
        return True

    def grab(self):
        """가장 최근 프레임. 스트림이 끊겼으면 None."""
        with self._lock:
            if not self._alive or self.last_frame is None:
                return None
            return self.last_frame.copy()

    def stop(self):
        self._closed = True
        self._close_stream()

    def _recreate(self):
        """끊긴 스트림 재시작 — 엔진의 stale 처리에서 호출. 예외를 내지 않음."""
        if self._closed:
            return
        self._close_stream()
        try:
            self._open(max_wait=3)
            clog("[sck] 화면 recreate 성공")
        except CaptureUnavailableError as e:
            clog("[sck] 화면 recreate 실패: %s", e)

    # ══════════════════════════════════════════════════════════════
    #  스트림 열기 / 닫기
    # ══════════════════════════════════════════════════════════════

    def _open(self, max_wait):
        display = find_display(list_displays(), self.monitor_id)
        if display is None:
            raise CaptureUnavailableError(
                "캡처할 모니터가 연결되어 있지 않습니다.\n"
                "모니터 전원과 케이블을 확인하거나, 컨트롤 탭에서 다른 모니터를 선택해 주세요."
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
            # 기본값(True)이면 반올림 오차만큼 가장자리에 검은 줄이 생길 수 있음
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

    # ══════════════════════════════════════════════════════════════
    #  시스템 콜백 (별도 스레드)
    # ══════════════════════════════════════════════════════════════

    def _on_sample(self, sample):
        attachments = CoreMedia.CMSampleBufferGetSampleAttachmentsArray(sample, False)
        if not attachments:
            return
        status = attachments[0].get(SCK.SCStreamFrameInfoStatus)
        if status != SCK.SCFrameStatusComplete:
            return   # 화면 변화 없음 등 — 직전 프레임을 계속 사용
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
