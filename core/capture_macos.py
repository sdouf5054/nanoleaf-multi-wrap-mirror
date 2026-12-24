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
import time
import weakref

import cv2
import numpy as np
import objc
import CoreMedia
import Quartz
import ScreenCaptureKit as SCK
from Foundation import NSObject

from core.capture_log import clog
from core.display_macos import find_display, list_displays

_PIXEL_FORMAT_BGRA = 0x42475241   # 'BGRA'

# grid(64×32)로 바로 줄이지 않고 이 크기로 받은 뒤 cv2 INTER_AREA로 평균냅니다.
# 한 번에 줄이면 작은 밝은 점이 샘플링에서 빠졌다 들어왔다 하며 LED가 깜빡일 수 있습니다.
_CAPTURE_LONG_SIDE = 320

_CALL_TIMEOUT = 5.0               # 시스템 API 응답 대기 (초)

PERMISSION_MESSAGE = (
    "화면 기록 권한이 필요합니다.\n\n"
    "시스템 설정 → 개인정보 보호 및 보안 → 화면 및 시스템 오디오 녹음에서 "
    "이 앱을 허용해 주세요. 터미널이나 VS Code에서 실행했다면 그 앱을 허용해야 합니다.\n\n"
    "허용한 뒤에는 앱을 완전히 종료하고 다시 실행해 주세요."
)


class CaptureUnavailableError(OSError):
    """캡처를 시작할 수 없음 — 메시지는 사용자에게 그대로 표시됩니다."""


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


class _StreamHandler(NSObject, protocols=[
    objc.protocolNamed("SCStreamOutput"),
    objc.protocolNamed("SCStreamDelegate"),
]):
    """SCStream 콜백 수신 — 시스템 스레드에서 호출됩니다."""

    def initWithOwner_(self, owner):
        self = objc.super(_StreamHandler, self).init()
        if self is not None:
            self._owner = weakref.ref(owner)
        return self

    def detach(self):
        """이후 도착하는 콜백을 무시 (재시작 중 이전 스트림의 잔여 콜백)."""
        self._owner = lambda: None

    def stream_didOutputSampleBuffer_ofType_(self, stream, sample, output_type):
        owner = self._owner()
        if owner is not None and output_type == SCK.SCStreamOutputTypeScreen:
            owner._on_sample(sample)

    def stream_didStopWithError_(self, stream, error):
        owner = self._owner()
        if owner is not None:
            owner._on_stopped(error)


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
        self._closed = False
        self._target_fps = 60
        self._stream = None
        self._handler = None

    # ══════════════════════════════════════════════════════════════
    #  공개 API
    # ══════════════════════════════════════════════════════════════

    def start(self, max_wait=30, target_fps=60):
        """캡처 시작. 첫 프레임이 도착할 때까지 기다립니다.

        Raises:
            CaptureUnavailableError: 권한 없음, 모니터 없음, 시스템 오류
        """
        self._target_fps = target_fps
        if not Quartz.CGPreflightScreenCaptureAccess():
            # 처음 한 번만 시스템 권한 창이 뜨고, 이후에는 아무 일도 하지 않음
            Quartz.CGRequestScreenCaptureAccess()
            clog("[sck] 화면 기록 권한 없음")
            raise CaptureUnavailableError(PERMISSION_MESSAGE)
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
            clog("[sck] recreate 성공")
        except CaptureUnavailableError as e:
            clog("[sck] recreate 실패: %s", e)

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

        sc_display = self._find_sc_display(display.display_id)
        cap_w, cap_h = capture_size(display.width, display.height)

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

        content_filter = SCK.SCContentFilter.alloc().initWithDisplay_excludingWindows_(
            sc_display, [])
        handler = _StreamHandler.alloc().initWithOwner_(self)
        stream = SCK.SCStream.alloc().initWithFilter_configuration_delegate_(
            content_filter, cfg, handler)
        ok, err = stream.addStreamOutput_type_sampleHandlerQueue_error_(
            handler, SCK.SCStreamOutputTypeScreen, None, None)
        if not ok:
            raise CaptureUnavailableError(f"화면 캡처 설정 실패: {_describe(err)}")

        self._first_frame.clear()
        with self._lock:
            self._stream = stream
            self._handler = handler
            self._alive = True

        try:
            self._call("화면 캡처 시작", stream.startCaptureWithCompletionHandler_)
            if not self._wait(self._first_frame, max_wait):
                raise CaptureUnavailableError("화면 캡처가 시작됐지만 화면이 전달되지 않습니다.")
        except CaptureUnavailableError:
            self._close_stream()
            raise

        self.screen_w = display.width
        self.screen_h = display.height
        clog("[sck] OK: monitor=%s, screen=%dx%d, capture=%dx%d, grid=%dx%d",
             self.monitor_id, self.screen_w, self.screen_h, cap_w, cap_h,
             self.grid_cols, self.grid_rows)

    def _find_sc_display(self, display_id):
        content = self._call(
            "디스플레이 목록 조회",
            SCK.SCShareableContent.getShareableContentWithCompletionHandler_,
            has_result=True,
        )
        for d in content.displays():
            if int(d.displayID()) == display_id:
                return d
        raise CaptureUnavailableError("시스템의 캡처 목록에서 모니터를 찾지 못했습니다.")

    def _close_stream(self):
        with self._lock:
            stream, handler = self._stream, self._handler
            self._stream = None
            self._handler = None
            was_alive = self._alive
            self._alive = False
            self.last_frame = None
        if handler is not None:
            handler.detach()
        if stream is not None and was_alive:
            done = threading.Event()
            stream.stopCaptureWithCompletionHandler_(lambda _err: done.set())
            done.wait(2.0)

    # ══════════════════════════════════════════════════════════════
    #  시스템 콜백 (별도 스레드)
    # ══════════════════════════════════════════════════════════════

    def _on_sample(self, sample):
        try:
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
        except Exception as e:
            clog("[sck] 프레임 처리 예외: %s", e)
            return
        if frame is None:
            return
        with self._lock:
            if not self._alive:
                return
            self.last_frame = frame
        self._first_frame.set()

    def _on_stopped(self, error):
        clog("[sck] 스트림 중단: %s", _describe(error))
        with self._lock:
            self._alive = False

    # ══════════════════════════════════════════════════════════════
    #  대기 헬퍼
    # ══════════════════════════════════════════════════════════════

    def _wait(self, event, timeout):
        """event 대기. 엔진 중지 요청이 오면 즉시 포기."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if event.wait(0.05):
                return True
            if self._stop_event.is_set():
                return False
        return False

    def _call(self, what, method, has_result=False):
        """완료 핸들러 방식 API를 호출하고 결과를 기다림."""
        done = threading.Event()
        box = {"result": None, "error": None}

        if has_result:
            def handler(result, error):
                box["result"], box["error"] = result, error
                done.set()
        else:
            def handler(error):
                box["error"] = error
                done.set()

        method(handler)
        if not self._wait(done, _CALL_TIMEOUT):
            raise CaptureUnavailableError(f"{what} 응답이 없습니다.")
        if box["error"] is not None:
            if box["error"].code() == SCK.SCStreamErrorUserDeclined:
                raise CaptureUnavailableError(PERMISSION_MESSAGE)
            raise CaptureUnavailableError(f"{what} 실패: {_describe(box['error'])}")
        return box["result"]


def _describe(error):
    if error is None:
        return "알 수 없는 오류"
    return f"{error.localizedDescription()} (코드 {error.code()})"
