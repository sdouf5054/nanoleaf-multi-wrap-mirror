"""Permission check and stream handling shared by capture_macos and audio_macos.

require_permission(), wait_for(event, timeout, cancel), Stream
Screen and sound capture both need only the "Screen & System Audio Recording" permission.
"""

import threading
import time

import objc
import Quartz
import ScreenCaptureKit as SCK
from Foundation import NSObject

from core.capture_log import clog

_CALL_TIMEOUT = 5.0               # seconds

PERMISSION_MESSAGE = (
    "화면 기록 권한이 필요합니다.\n\n"
    "시스템 설정 → 개인정보 보호 및 보안 → 화면 및 시스템 오디오 녹음에서 "
    "이 앱을 허용해 주세요. 터미널이나 VS Code에서 실행했다면 그 앱을 허용해야 합니다.\n\n"
    "허용한 뒤에는 앱을 완전히 종료하고 다시 실행해 주세요."
)


class CaptureUnavailableError(OSError):
    """The message is shown to the user as is."""


class PermissionDeniedError(CaptureUnavailableError):
    severity = "permission"           # read by BaseEngine.run, which also runs where this module cannot load


def require_permission():
    """Ask the system for the permission and raise PermissionDeniedError if it is missing."""
    if Quartz.CGPreflightScreenCaptureAccess():
        return
    # The system shows its dialog only for the first request; later calls do nothing
    Quartz.CGRequestScreenCaptureAccess()
    clog("[sck] 화면 기록 권한 없음")
    raise PermissionDeniedError(PERMISSION_MESSAGE)


def describe(error):
    if error is None:
        return "알 수 없는 오류"
    return f"{error.localizedDescription()} (코드 {error.code()})"


def wait_for(event, timeout, cancel):
    """Give up as soon as cancel is set."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if event.wait(0.05):
            return True
        if cancel.is_set():
            return False
    return False


def _call(what, method, cancel, has_result=False):
    """Call an API that takes a completion handler and wait for its result."""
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
    """Receives the SCStream callbacks on system threads."""

    def initWithOutputs_onStopped_(self, outputs, on_stopped):
        self = objc.super(_StreamHandler, self).init()
        if self is not None:
            self._outputs = outputs
            self._on_stopped = on_stopped
        return self

    def detach(self):
        """Ignore callbacks that still arrive from a closed stream."""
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
        # The user stopped sharing from the menu bar, so the stream must stay closed
        by_user = error is not None and error.code() == SCK.SCStreamErrorUserStopped
        callback(by_user)


class Stream:
    """One SCStream that can be opened and closed once."""

    def __init__(self, display_id, config, outputs, on_stopped, cancel):
        """Args:
            display_id: CGDirectDisplayID
            config: SCStreamConfiguration
            outputs: {SCStreamOutputType: callback(sample_buffer)}
            on_stopped: callback(by_user) when the system or the user ends the stream, not for close()
            cancel: threading.Event that aborts a waiting open()
        """
        self._display_id = display_id
        self._config = config
        self._outputs = outputs
        self._on_stopped = on_stopped
        self._cancel = cancel
        self._stream = None
        self._handler = None

    def open(self):
        """Raise CaptureUnavailableError on failure."""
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
        """Safe to call on a stream that already ended."""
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
