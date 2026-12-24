"""ScreenCaptureKit 공통 처리 (macOS) — 권한 확인, 스트림 열기/닫기

화면 캡처(capture_macos)와 시스템 소리 캡처(audio_macos)가 함께 사용합니다.
둘 다 "화면 및 시스템 오디오 녹음" 권한 하나로 동작합니다.
"""

import threading
import time

import objc
import Quartz
import ScreenCaptureKit as SCK
from Foundation import NSObject

from core.capture_log import clog

_CALL_TIMEOUT = 5.0               # 시스템 API 응답 대기 (초)

PERMISSION_MESSAGE = (
    "화면 기록 권한이 필요합니다.\n\n"
    "시스템 설정 → 개인정보 보호 및 보안 → 화면 및 시스템 오디오 녹음에서 "
    "이 앱을 허용해 주세요. 터미널이나 VS Code에서 실행했다면 그 앱을 허용해야 합니다.\n\n"
    "허용한 뒤에는 앱을 완전히 종료하고 다시 실행해 주세요."
)


class CaptureUnavailableError(OSError):
    """캡처를 시작할 수 없음 — 메시지는 사용자에게 그대로 표시됩니다."""


class PermissionDeniedError(CaptureUnavailableError):
    severity = "permission"           # read by BaseEngine.run, which also runs where this module cannot load


def require_permission():
    """화면 기록 권한이 없으면 시스템에 요청하고 PermissionDeniedError를 냄."""
    if Quartz.CGPreflightScreenCaptureAccess():
        return
    # 처음 한 번만 시스템 권한 창이 뜨고, 이후에는 아무 일도 하지 않음
    Quartz.CGRequestScreenCaptureAccess()
    clog("[sck] 화면 기록 권한 없음")
    raise PermissionDeniedError(PERMISSION_MESSAGE)


def describe(error):
    if error is None:
        return "알 수 없는 오류"
    return f"{error.localizedDescription()} (코드 {error.code()})"


def wait_for(event, timeout, cancel):
    """event 대기. cancel이 설정되면 즉시 포기."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if event.wait(0.05):
            return True
        if cancel.is_set():
            return False
    return False


def _call(what, method, cancel, has_result=False):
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
    if not wait_for(done, _CALL_TIMEOUT, cancel):
        raise CaptureUnavailableError(f"{what} 응답이 없습니다.")
    error = box["error"]
    if error is not None:
        if error.code() == SCK.SCStreamErrorUserDeclined:
            raise PermissionDeniedError(PERMISSION_MESSAGE)
        raise CaptureUnavailableError(f"{what} 실패: {describe(error)}")
    return box["result"]


class _StreamHandler(NSObject, protocols=[
    objc.protocolNamed("SCStreamOutput"),
    objc.protocolNamed("SCStreamDelegate"),
]):
    """SCStream 콜백 수신 — 시스템 스레드에서 호출됩니다."""

    def initWithOutputs_onStopped_(self, outputs, on_stopped):
        self = objc.super(_StreamHandler, self).init()
        if self is not None:
            self._outputs = outputs
            self._on_stopped = on_stopped
        return self

    def detach(self):
        """이후 도착하는 콜백을 무시 (재시작 중 이전 스트림의 잔여 콜백)."""
        self._outputs = {}
        self._on_stopped = None

    def stream_didOutputSampleBuffer_ofType_(self, stream, sample, output_type):
        callback = self._outputs.get(output_type)
        if callback is None:
            return
        try:
            callback(sample)
        except Exception as e:
            clog("[sck] 콜백 예외: %s", e)

    def stream_didStopWithError_(self, stream, error):
        callback = self._on_stopped
        if callback is None:
            return
        clog("[sck] 스트림 중단: %s", describe(error))
        # 메뉴 막대에서 사용자가 직접 공유를 중지했다면 되살리면 안 됨
        by_user = error is not None and error.code() == SCK.SCStreamErrorUserStopped
        callback(by_user)


class Stream:
    """SCStream 하나의 수명 — 한 번 열고 닫으면 끝. 재시작은 새로 만듭니다."""

    def __init__(self, display_id, config, outputs, on_stopped, cancel):
        """
        Args:
            display_id: int — CGDirectDisplayID
            config: SCStreamConfiguration
            outputs: dict — {SCStreamOutputType: callback(sample_buffer)}
            on_stopped: callback(by_user: bool) — 시스템이나 사용자가 스트림을 중단함.
                close()로 닫을 때는 호출되지 않음
            cancel: threading.Event — 설정되면 open()의 대기를 즉시 중단
        """
        self._display_id = display_id
        self._config = config
        self._outputs = outputs
        self._on_stopped = on_stopped
        self._cancel = cancel
        self._stream = None
        self._handler = None

    def open(self):
        """스트림 시작. 실패하면 CaptureUnavailableError."""
        content_filter = SCK.SCContentFilter.alloc().initWithDisplay_excludingWindows_(
            self._find_display(), [])
        handler = _StreamHandler.alloc().initWithOutputs_onStopped_(
            dict(self._outputs), self._on_stopped)
        stream = SCK.SCStream.alloc().initWithFilter_configuration_delegate_(
            content_filter, self._config, handler)
        for output_type in self._outputs:
            ok, err = stream.addStreamOutput_type_sampleHandlerQueue_error_(
                handler, output_type, None, None)
            if not ok:
                raise CaptureUnavailableError(f"캡처 설정 실패: {describe(err)}")
        self._stream, self._handler = stream, handler
        try:
            _call("캡처 시작", stream.startCaptureWithCompletionHandler_, self._cancel)
        except CaptureUnavailableError:
            self.close()
            raise

    def close(self):
        """스트림 종료. 이미 중단된 스트림에 호출해도 안전."""
        stream, handler = self._stream, self._handler
        self._stream = self._handler = None
        if handler is not None:
            handler.detach()
        if stream is not None:
            done = threading.Event()
            stream.stopCaptureWithCompletionHandler_(lambda _err: done.set())
            done.wait(2.0)

    def _find_display(self):
        content = _call(
            "디스플레이 목록 조회",
            SCK.SCShareableContent.getShareableContentWithCompletionHandler_,
            self._cancel, has_result=True,
        )
        for d in content.displays():
            if int(d.displayID()) == self._display_id:
                return d
        raise CaptureUnavailableError("시스템의 캡처 목록에서 모니터를 찾지 못했습니다.")
