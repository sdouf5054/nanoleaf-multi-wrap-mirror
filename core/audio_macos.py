"""시스템 소리 캡처 (macOS) — ScreenCaptureKit

WASAPI Loopback처럼 스피커로 나가는 소리를 그대로 받습니다. 특정 출력 장치가 아니라
시스템 전체의 소리이므로 장치 선택이 없고, 이어폰을 꽂아도 끊기지 않습니다.
화면 캡처와 같은 권한을 사용하므로 추가로 허용할 것이 없습니다.

화면 캡처와 별개의 스트림을 엽니다. 미러링 없이 오디오만 켤 수도 있고,
외장 모니터가 빠져도 소리 반응은 계속되어야 하기 때문입니다.
"""

import threading

import numpy as np
import CoreMedia
import ScreenCaptureKit as SCK

from core.capture_log import clog
from core.display_macos import list_displays
from core.sck_macos import CaptureUnavailableError, Stream, require_permission

SAMPLE_RATE = 48000
CHANNELS = 2

_FLAG_IS_FLOAT = 1 << 0             # kAudioFormatFlagIsFloat
_FLAG_NON_INTERLEAVED = 1 << 5      # kAudioFormatFlagIsNonInterleaved

_RESTART_DELAYS = (0.5, 1.0, 2.0, 5.0)   # 마지막 값을 계속 반복


def sample_buffer_to_mono(sample):
    """float32 PCM CMSampleBuffer → 모노 float32 배열. 읽을 수 없으면 None."""
    fmt = CoreMedia.CMSampleBufferGetFormatDescription(sample)
    block = CoreMedia.CMSampleBufferGetDataBuffer(sample)
    if fmt is None or block is None:
        return None
    asbd = CoreMedia.CMAudioFormatDescriptionGetStreamBasicDescription(fmt)
    # (rate, formatID, flags, bytes/packet, frames/packet, bytes/frame, channels, bits, _)
    flags, channels, bits = asbd[2], asbd[6], asbd[7]
    if not flags & _FLAG_IS_FLOAT or bits != 32 or channels < 1:
        return None

    size = CoreMedia.CMBlockBufferGetDataLength(block)
    err, raw = CoreMedia.CMBlockBufferCopyDataBytes(block, 0, size, None)
    if err != 0:
        return None
    data = np.frombuffer(raw, dtype=np.float32)
    frames = len(data) // channels
    data = data[:frames * channels]
    if flags & _FLAG_NON_INTERLEAVED:
        return data.reshape(channels, frames).mean(axis=0)
    return data.reshape(frames, channels).mean(axis=1)


class MacAudioSource:
    """시스템 소리를 block_size 단위의 모노 블록으로 잘라 콜백에 전달.

    macOS는 한 번에 수백 샘플씩 보내므로 block_size가 찰 때까지 모읍니다.
    Windows와 블록 크기가 같아야 FFT 해상도와 반응 속도(스무딩, 자동 음량 보정)도 같습니다.
    """

    name = "시스템 전체 소리"
    sample_rate = SAMPLE_RATE

    def __init__(self, block_size, on_block):
        """
        Args:
            block_size: int — 콜백에 전달할 블록 크기 (샘플)
            on_block: callback(np.ndarray) — (block_size,) float32. 시스템 스레드에서 호출
        """
        self._block_size = block_size
        self._on_block = on_block
        self._pending = np.empty(0, dtype=np.float32)
        self._stream = None
        self._lock = threading.Lock()       # 열기/닫기 직렬화
        self._closed = threading.Event()

    def start(self):
        """캡처 시작. 실패하면 CaptureUnavailableError."""
        require_permission()
        with self._lock:
            self._open()

    def stop(self):
        self._closed.set()                  # 재시작 대기와 진행 중인 열기를 중단
        with self._lock:
            stream, self._stream = self._stream, None
            if stream is not None:
                stream.close()

    # ── 스트림 ──

    def _open(self):
        displays = list_displays()
        if not displays:
            raise CaptureUnavailableError("켜져 있는 디스플레이가 없어 소리를 캡처할 수 없습니다.")
        # 소리는 어느 디스플레이로 열어도 같음
        display = next((d for d in displays if d.is_main), displays[0])

        cfg = SCK.SCStreamConfiguration.alloc().init()
        if not cfg.respondsToSelector_("setCapturesAudio:"):
            raise CaptureUnavailableError("오디오 반응은 macOS 13 이상에서 사용할 수 있습니다.")
        cfg.setCapturesAudio_(True)
        cfg.setSampleRate_(SAMPLE_RATE)
        cfg.setChannelCount_(CHANNELS)
        # 화면은 쓰지 않지만 끌 수 없으므로 가장 작고 느리게 받아서 버림
        cfg.setWidth_(2)
        cfg.setHeight_(2)
        cfg.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, 1))

        self._pending = np.empty(0, dtype=np.float32)
        stream = Stream(
            display.display_id, cfg,
            {
                SCK.SCStreamOutputTypeAudio: self._on_sample,
                # 화면 출력을 받지 않으면 시스템이 프레임마다 오류 로그를 남김
                SCK.SCStreamOutputTypeScreen: lambda _sample: None,
            },
            self._on_stopped,
            cancel=self._closed,
        )
        stream.open()
        self._stream = stream
        clog("[sck] 소리 OK: display=%s", display.monitor_id)

    # ── 시스템 콜백 (별도 스레드) ──

    def _on_sample(self, sample):
        mono = sample_buffer_to_mono(sample)
        if mono is None:
            return
        buf = np.concatenate((self._pending, mono))
        size = self._block_size
        while len(buf) >= size:
            self._on_block(buf[:size])
            buf = buf[size:]
        self._pending = buf

    def _on_stopped(self, by_user):
        self._on_block(np.zeros(self._block_size, dtype=np.float32))   # LED가 마지막 세기로 굳지 않게
        if by_user or self._closed.is_set():
            return
        # 콜백 안에서 스트림을 닫고 여는 것을 피하려고 별도 스레드에서 재시작
        threading.Thread(target=self._restart, daemon=True, name="audio-restart").start()

    def _restart(self):
        """디스플레이 변경, 잠자기 등으로 끊긴 스트림을 다시 연다."""
        attempt = 0
        while True:
            delay = _RESTART_DELAYS[min(attempt, len(_RESTART_DELAYS) - 1)]
            if self._closed.wait(delay):
                return
            attempt += 1
            with self._lock:
                if self._closed.is_set():
                    return
                old, self._stream = self._stream, None
                if old is not None:
                    old.close()
                try:
                    self._open()
                    return
                except CaptureUnavailableError as e:
                    clog("[sck] 소리 재시작 실패 (%d회): %s", attempt, e)
