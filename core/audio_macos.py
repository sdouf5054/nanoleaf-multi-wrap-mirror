"""System sound capture on macOS through ScreenCaptureKit.

MacAudioSource(block_size, on_block): start(), stop(), sample_rate, name

Captures the whole system, so changing the output device does not interrupt it.
Uses the same permission as screen capture, but its own stream: sound also has to
work without mirroring and while the external monitor is disconnected.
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

_RESTART_DELAYS = (0.5, 1.0, 2.0, 5.0)   # seconds; the last value repeats


def sample_buffer_to_mono(sample):
    """Return float32 mono samples, or None if the buffer cannot be read as float32 PCM."""
    fmt = CoreMedia.CMSampleBufferGetFormatDescription(sample)
    block = CoreMedia.CMSampleBufferGetDataBuffer(sample)
    if fmt is None or block is None:
        return None
    asbd = CoreMedia.CMAudioFormatDescriptionGetStreamBasicDescription(fmt)
    # (rate, format ID, flags, bytes/packet, frames/packet, bytes/frame, channels, bits, reserved)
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
    """Gathers the few hundred samples macOS sends at a time into blocks of block_size."""

    name = "시스템 전체 소리"
    sample_rate = SAMPLE_RATE

    def __init__(self, block_size, on_block):
        """on_block: called on a system thread with a (block_size,) float32 array, or 1 s of zeros when the stream ends."""
        self._block_size = block_size
        self._on_block = on_block
        self._pending = np.empty(0, dtype=np.float32)
        self._stream = None
        self._lock = threading.Lock()       # serialises opening and closing
        self._closed = threading.Event()

    def start(self):
        """Raise CaptureUnavailableError on failure."""
        require_permission()
        with self._lock:
            self._open()

    def stop(self):
        self._closed.set()                  # interrupts a pending restart or open
        with self._lock:
            stream, self._stream = self._stream, None
            if stream is not None:
                stream.close()

    def _open(self):
        displays = list_displays()
        if not displays:
            raise CaptureUnavailableError("켜져 있는 디스플레이가 없어 소리를 캡처할 수 없습니다.")
        # The sound is the same whichever display the stream is opened on
        display = next((d for d in displays if d.is_main), displays[0])

        cfg = SCK.SCStreamConfiguration.alloc().init()
        if not cfg.respondsToSelector_("setCapturesAudio:"):
            raise CaptureUnavailableError("오디오 반응은 macOS 13 이상에서 사용할 수 있습니다.")
        cfg.setCapturesAudio_(True)
        cfg.setSampleRate_(SAMPLE_RATE)
        cfg.setChannelCount_(CHANNELS)
        # The video part cannot be turned off, so it is as small and slow as possible
        cfg.setWidth_(2)
        cfg.setHeight_(2)
        cfg.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, 1))

        self._pending = np.empty(0, dtype=np.float32)
        stream = Stream(
            display.display_id, cfg,
            {
                SCK.SCStreamOutputTypeAudio: self._on_sample,
                # Without a screen output the system logs an error for every frame
                SCK.SCStreamOutputTypeScreen: lambda _sample: None,
            },
            self._on_stopped,
            cancel=self._closed,
        )
        stream.open()
        self._stream = stream
        clog("[sck] 소리 OK: display=%s", display.monitor_id)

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
        # The LEDs would freeze at the last level; AudioEngine analyses more samples than one block
        self._on_block(np.zeros(SAMPLE_RATE, dtype=np.float32))
        if by_user or self._closed.is_set():
            return
        # A stream cannot safely be closed and reopened from its own callback
        threading.Thread(target=self._restart, daemon=True, name="audio-restart").start()

    def _restart(self):
        """Reopen a stream that ended, e.g. through sleep or a display change."""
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
