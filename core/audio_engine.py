"""System sound capture and FFT band energies.

AudioEngine(device_name, block_size, n_bands, sensitivity, smoothing)
    start() / stop()
    running: True between a successful start() and stop()
    device_changed(): True when a new AudioEngine should replace this one
    get_band_energies(), get_spectrum(), get_raw_fft()
GainControl(n_bands).normalize(levels, seconds): levels relative to the recent peak of each band
list_loopback_devices() -> [(index, name, sample rate, channels)], Windows only
HAS_AUDIO: False if this system has no usable sound source

Sources: WASAPI loopback on Windows, ScreenCaptureKit on macOS (audio_macos.py).
Side effect: a running engine analyses blocks on the thread of the sound source.
"""

import importlib.util

import numpy as np
import threading
import time

from core.platform import IS_MACOS

try:
    import pyaudiowpatch as pyaudio
    HAS_PYAUDIO = True
except ImportError:
    HAS_PYAUDIO = False

# The UI enables its audio toggle with this value
HAS_AUDIO = (
    importlib.util.find_spec("ScreenCaptureKit") is not None if IS_MACOS
    else HAS_PYAUDIO
)

# Hz
BAND_BASS = (20, 250)
BAND_MID = (250, 2000)
BAND_HIGH = (2000, 16000)

DEFAULT_BLOCK_SIZE = 2048      # samples; 23 Hz per FFT bin at 48 kHz
HOP_SIZE = 512                 # samples between two analyses, which overlap; 11 ms at 48 kHz
DEFAULT_SAMPLE_RATE = 48000
DEFAULT_N_BANDS = 16
FREQ_MIN = 20                  # Hz
FREQ_MAX = 16000               # Hz
SMOOTHING_PERIOD = 0.0215      # seconds that the smoothing refers to; twice as much delays the LEDs by 9 ms
ENERGY_SMOOTHING = 0.15        # EMA weight of the previous value, per SMOOTHING_PERIOD
SILENCE_TIMEOUT = 0.3          # seconds; sound arrives every 11 ms at 48 kHz
GAIN_PERIOD = 0.043            # seconds that GAIN_ATTACK and GAIN_RELEASE refer to
GAIN_ATTACK = 0.3              # share of the way to a louder level, per GAIN_PERIOD
GAIN_RELEASE = 0.002           # per GAIN_PERIOD; about 15 s to half the level
GAIN_FLOOR = 0.1               # FFT magnitude; noise at -80 dB has 0.003
GAIN_QUIET = 0.7               # share of the peak that music reaches again and again
GAIN_QUIET_TIME = 3.0          # seconds
GAIN_TAIL = 0.3                # seconds; the last loud beat fades and says nothing about the quiet part
GAIN_PAUSE = 1.0               # seconds; longer than the gap between two beats
DEVICE_CHECK_INTERVAL = 1.0    # seconds
DEVICE_RETRY_INTERVAL = 5.0    # seconds; each attempt stops the LEDs for about 0.1 s


# PortAudio is not thread-safe, and reads the devices again only if no other user keeps it initialised
_portaudio_lock = threading.Lock()


def _find_wasapi_loopback(p, name=None):
    """Prefer the device with this name, then the default output; None if there is no loopback device."""
    try:
        for dev in p.get_loopback_device_info_generator():
            if dev["name"] == name:
                return dev
        wasapi_info = p.get_host_api_info_by_type(pyaudio.paWASAPI)
        default_speakers = p.get_device_info_by_index(
            wasapi_info["defaultOutputDevice"]
        )
        for i in range(p.get_device_count()):
            dev = p.get_device_info_by_index(i)
            if (dev.get("isLoopbackDevice", False)
                    and default_speakers["name"] in dev["name"]):
                return dev
        for i in range(p.get_device_count()):
            dev = p.get_device_info_by_index(i)
            if dev.get("isLoopbackDevice", False):
                return dev
    except Exception:
        pass
    return None


def list_loopback_devices():
    if not HAS_PYAUDIO:
        return []
    result = []
    try:
        with _portaudio_lock:
            p = pyaudio.PyAudio()
            for i in range(p.get_device_count()):
                dev = p.get_device_info_by_index(i)
                if dev.get("isLoopbackDevice", False):
                    sr = int(dev.get("defaultSampleRate", DEFAULT_SAMPLE_RATE))
                    ch = int(dev.get("maxInputChannels", 2))
                    result.append((i, dev["name"], sr, ch))
            p.terminate()
    except Exception:
        pass
    return result


def _build_log_bands(n_bands, freq_min, freq_max, fft_freqs):
    """Return n_bands (start, end) FFT bin ranges, end exclusive."""
    log_min = np.log10(max(freq_min, 1))
    log_max = np.log10(freq_max)
    edges = np.logspace(log_min, log_max, n_bands + 1)

    band_bins = []
    for i in range(n_bands):
        lo = edges[i]
        hi = edges[i + 1]
        mask = (fft_freqs >= lo) & (fft_freqs < hi)
        indices = np.where(mask)[0]
        if len(indices) > 0:
            band_bins.append((indices[0], indices[-1] + 1))
        else:
            closest = np.argmin(np.abs(fft_freqs - (lo + hi) / 2))
            band_bins.append((closest, closest + 1))

    return band_bins


class GainControl:
    def __init__(self, n_bands):
        self._peaks = np.full(n_bands, GAIN_FLOOR)
        self._quiet_time = 0.0
        self._quiet_max = 0.0      # relative to _peaks
        self._silent_time = 0.0

    def normalize(self, levels, seconds):
        """levels: (n_bands,) FFT magnitudes. seconds: since the last call. Returns about 0-1, more at a sudden rise."""
        peaks = self._peaks
        periods = seconds / GAIN_PERIOD
        attack = 1.0 - (1.0 - GAIN_ATTACK) ** periods
        release = 1.0 - (1.0 - GAIN_RELEASE) ** periods
        peaks += np.where(levels > peaks, (levels - peaks) * attack, -peaks * release)
        np.maximum(peaks, GAIN_FLOOR, out=peaks)

        loudest = (levels / peaks).max()
        self._silent_time = 0.0 if levels.max() >= GAIN_FLOOR else self._silent_time + seconds
        if loudest >= GAIN_QUIET or self._silent_time > GAIN_PAUSE:      # a pause says nothing about the volume
            self._quiet_time = self._quiet_max = 0.0
        else:
            self._quiet_time += seconds
            if self._quiet_time > GAIN_TAIL:
                self._quiet_max = max(self._quiet_max, loudest)
            if self._quiet_time >= GAIN_QUIET_TIME:
                # One factor for all bands, so that a missing instrument is not replaced by noise
                np.maximum(peaks * self._quiet_max, GAIN_FLOOR, out=peaks)
                self._quiet_time = self._quiet_max = 0.0
        return levels / peaks


class _LoopbackSource:
    """Stays silent if there is no output; name is None then."""

    def __init__(self, device_name, block_size, on_block):
        if not HAS_PYAUDIO:
            raise ImportError("PyAudioWPatch가 필요합니다.\npip install PyAudioWPatch")
        from core.audio_devices_windows import output_devices
        self._output_devices = output_devices
        self._opened_with = self._last_seen = output_devices()
        self._last_check = time.monotonic()
        self._block_size = block_size
        self._on_block = on_block
        self._stream = None
        with _portaudio_lock:
            self._pa = pyaudio.PyAudio()

        info = _find_wasapi_loopback(self._pa, device_name) or {}
        self.name = info.get("name")
        self.device_index = info.get("index")
        self.sample_rate = int(info.get("defaultSampleRate", DEFAULT_SAMPLE_RATE))
        self._channels = info.get("maxInputChannels")

    def has_changed(self):
        failed = self.name is not None and self._stream is None
        now = time.monotonic()
        if now - self._last_check < (DEVICE_RETRY_INTERVAL if failed else DEVICE_CHECK_INTERVAL):
            return False
        self._last_check = now
        # A stream ends by itself if its device is removed, gets a new format or is taken over by another app
        if failed or (self._stream is not None and not self._stream.is_active()):
            return True
        previous, self._last_seen = self._last_seen, self._output_devices()
        # Bluetooth devices cause several changes while they connect
        return self._last_seen != self._opened_with and self._last_seen == previous

    def start(self):
        if self.name is None:
            return
        self._stream = self._pa.open(
            format=pyaudio.paFloat32,
            channels=self._channels,
            rate=self.sample_rate,
            input=True,
            input_device_index=self.device_index,
            frames_per_buffer=self._block_size,
            stream_callback=self._callback,
        )
        self._stream.start_stream()

    def stop(self):
        if self._stream is not None:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        try:
            with _portaudio_lock:
                self._pa.terminate()
        except Exception:
            pass

    def _callback(self, in_data, frame_count, time_info, status):
        try:
            audio = np.frombuffer(in_data, dtype=np.float32)
            if self._channels > 1:
                n_frames = len(audio) // self._channels
                audio = audio[:n_frames * self._channels]
                audio = audio.reshape(n_frames, self._channels).mean(axis=1)
            self._on_block(audio)
        except Exception:
            pass
        return (None, pyaudio.paContinue)


def _create_source(device_name, block_size, on_block):
    if IS_MACOS:
        # The system-wide sound is captured, so there is no device to choose
        from core.audio_macos import MacAudioSource
        return MacAudioSource(block_size, on_block)
    return _LoopbackSource(device_name, block_size, on_block)


class AudioEngine:
    def __init__(self, device_name=None, block_size=DEFAULT_BLOCK_SIZE,
                 n_bands=DEFAULT_N_BANDS, sensitivity=1.0,
                 smoothing=ENERGY_SMOOTHING):
        self.block_size = block_size
        self.n_bands = n_bands
        self.smoothing = smoothing

        self.bass_sensitivity = sensitivity
        self.mid_sensitivity = sensitivity
        self.high_sensitivity = sensitivity

        self._lock = threading.Lock()
        self._source = _create_source(device_name, HOP_SIZE, self._process_block)
        self._sample_rate = self._source.sample_rate

        self._fft_freqs = np.fft.rfftfreq(block_size, 1.0 / self._sample_rate)

        self._bass_mask = (self._fft_freqs >= BAND_BASS[0]) & (self._fft_freqs < BAND_BASS[1])
        self._mid_mask = (self._fft_freqs >= BAND_MID[0]) & (self._fft_freqs < BAND_MID[1])
        self._high_mask = (self._fft_freqs >= BAND_HIGH[0]) & (self._fft_freqs < BAND_HIGH[1])

        self._band_bins = _build_log_bands(n_bands, FREQ_MIN, FREQ_MAX, self._fft_freqs)

        self._window = np.hanning(block_size).astype(np.float32)
        self._recent = np.zeros(block_size, dtype=np.float32)

        self._bass = 0.0
        self._mid = 0.0
        self._high = 0.0
        self._peak = 0.0
        self._spectrum = np.zeros(n_bands, dtype=np.float64)

        self._raw_fft = np.zeros(block_size // 2 + 1, dtype=np.float64)

        self._gain_3band = GainControl(3)
        self._gain_nband = GainControl(n_bands)

        self._running = False
        self._last_block_time = 0.0

    @property
    def running(self):
        return self._running

    @property
    def sample_rate(self):
        return self._sample_rate

    @property
    def fft_freqs(self):
        """Hz, one per FFT bin."""
        return self._fft_freqs

    @property
    def device_index(self):
        return getattr(self._source, "device_index", None)

    @property
    def device_name(self):
        """None if there is no device."""
        return self._source.name

    def device_changed(self):
        """Call it regularly from the thread that created the engine. On macOS the source handles changes itself."""
        return not IS_MACOS and self._source.has_changed()

    def start(self):
        if self._running:
            return
        self._source.start()
        self._running = True

    def stop(self):
        self._running = False
        self._source.stop()
        with self._lock:
            self._clear()

    def _clear(self):
        self._bass = self._mid = self._high = self._peak = 0.0
        self._spectrum[:] = 0.0
        self._raw_fft[:] = 0.0

    def _clear_if_silent(self):
        # WASAPI loopback delivers no blocks at all while nothing is playing
        if time.monotonic() - self._last_block_time > SILENCE_TIMEOUT:
            self._clear()

    def get_band_energies(self):
        """Return bass, mid, high and peak, each 0-1."""
        with self._lock:
            self._clear_if_silent()
            return {
                "bass": self._bass, "mid": self._mid,
                "high": self._high, "peak": self._peak,
            }

    def get_spectrum(self):
        """Return (n_bands,) values 0-1 on a logarithmic frequency scale."""
        with self._lock:
            self._clear_if_silent()
            return self._spectrum.copy()

    def get_raw_fft(self):
        """Return (block_size // 2 + 1,) magnitudes without gain control or smoothing."""
        with self._lock:
            self._clear_if_silent()
            return self._raw_fft.copy()

    def _process_block(self, audio):
        """audio: new samples, any number. Called on the thread of the sound source."""
        try:
            seconds = len(audio) / self._sample_rate
            if time.monotonic() - self._last_block_time > SILENCE_TIMEOUT:
                self._recent[:] = 0.0      # sound from before a pause
            self._recent = np.concatenate((self._recent, audio))[-self.block_size:]

            spectrum = np.abs(np.fft.rfft(self._recent * self._window))
            spec_len = len(spectrum)

            bm = self._bass_mask[:spec_len]
            mm = self._mid_mask[:spec_len]
            hm = self._high_mask[:spec_len]

            raw_3 = np.array([
                float(np.sqrt(np.mean(spectrum[bm] ** 2))) if bm.any() else 0.0,
                float(np.sqrt(np.mean(spectrum[mm] ** 2))) if mm.any() else 0.0,
                float(np.sqrt(np.mean(spectrum[hm] ** 2))) if hm.any() else 0.0,
            ])

            norm_3 = self._gain_3band.normalize(raw_3, seconds)

            sens = np.array([self.bass_sensitivity, self.mid_sensitivity,
                             self.high_sensitivity])
            val_3 = np.minimum(1.0, (norm_3 * sens) ** 1.5)

            raw_n = np.zeros(self.n_bands, dtype=np.float64)
            for i, (lo, hi) in enumerate(self._band_bins):
                if lo < spec_len and hi <= spec_len and hi > lo:
                    band_data = spectrum[lo:hi]
                    raw_n[i] = float(np.sqrt(np.mean(band_data ** 2)))

            norm_n = self._gain_nband.normalize(raw_n, seconds)

            third = self.n_bands // 3
            band_sens = np.ones(self.n_bands, dtype=np.float64)
            band_sens[:third] = self.bass_sensitivity
            band_sens[third:third*2] = self.mid_sensitivity
            band_sens[third*2:] = self.high_sensitivity

            val_n = np.minimum(1.0, (norm_n * band_sens) ** 1.5)

            # Keeps the mean delay of the smoothing the same for every hop size
            s = self.smoothing / (self.smoothing + (1 - self.smoothing) * seconds / SMOOTHING_PERIOD)
            with self._lock:
                self._last_block_time = time.monotonic()
                self._bass = self._bass * s + float(val_3[0]) * (1 - s)
                self._mid = self._mid * s + float(val_3[1]) * (1 - s)
                self._high = self._high * s + float(val_3[2]) * (1 - s)
                self._peak = self._peak * s + float(max(val_3)) * (1 - s)
                self._spectrum = self._spectrum * s + val_n * (1 - s)
                self._raw_fft[:spec_len] = spectrum[:spec_len]

        except Exception:
            pass
