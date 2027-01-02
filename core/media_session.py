"""Album art and title of the media that is playing (Windows: SMTC, macOS: media_macos.py).

MediaFrameProvider(grid_cols, grid_rows)
    start(), stop()
    get_frame() -> (rows, cols, 3) uint8 RGB, the same format as a screen capture frame
    get_cover() -> (rows, cols, 3) uint8 RGB, the frame without the side bars that YouTube adds
    get_media_info() -> {"title", "artist", "playback_type", "paused", "app"}
    get_thumbnail() -> artwork for the UI
    update_grid_size(cols, rows)
    The getters return None if nothing is available and may be called from any thread.
HAS_MEDIA_SESSION: False if the system or its packages do not support this

Windows needs winrt-runtime, winrt-Windows.Media.Control, winrt-Windows.Storage.Streams
and winrt-Windows.Foundation. Decoding the artwork needs Pillow.
Side effect: start() polls the system on a background thread.
"""

import io
import asyncio
import threading
import numpy as np
from typing import Optional

from core.platform import IS_MACOS

HAS_MEDIA_SESSION = False
try:
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager,
        GlobalSystemMediaTransportControlsSession,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus,
    )
    from winrt.windows.storage.streams import (
        Buffer, DataReader, InputStreamOptions,
    )
    HAS_MEDIA_SESSION = True
except ImportError:
    pass

# Comes from the separate package winrt-Windows.Media, which may be missing
_MediaPlaybackType = None
try:
    from winrt.windows.media import MediaPlaybackType as _MediaPlaybackType
except ImportError:
    pass

HAS_PIL = False
try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    pass

POLL_INTERVAL = 2.5            # seconds
POLL_INTERVAL_RETRY = 0.8     # seconds; after a track change
THUMBNAIL_READ_SIZE = 1048576  # bytes
THUMBNAIL_RETRY_MAX = 3       # SMTC delivers the artwork 0.5-1.5 s after the title
SIDE_BAR_TOLERANCE = 5        # RGB levels; JPEG noise reached 4 in 1480 test pictures from 150 pixels width


async def _get_current_session():
    if not HAS_MEDIA_SESSION:
        return None
    try:
        manager = await GlobalSystemMediaTransportControlsSessionManager.request_async()
        session = manager.get_current_session()
        return session
    except Exception:
        return None


async def _get_media_properties(session):
    """Return (title, artist, artwork reference), all None on failure."""
    if session is None:
        return None, None, None
    try:
        props = await session.try_get_media_properties_async()
        title = props.title or ""
        artist = props.artist or ""
        thumbnail_ref = props.thumbnail  # IRandomAccessStreamReference or None
        return title, artist, thumbnail_ref
    except Exception:
        return None, None, None


def _get_playback_type(session):
    """Return "music", "video", "image" or "unknown"."""
    if session is None or _MediaPlaybackType is None:
        return "unknown"
    try:
        info = session.get_playback_info()
        if info is None or info.playback_type is None:
            return "unknown"
        pt = info.playback_type.value
        # MediaPlaybackType: Unknown=0, Music=1, Video=2, Image=3
        return {1: "music", 2: "video", 3: "image"}.get(pt, "unknown")
    except Exception:
        return "unknown"


def _is_paused(session):
    try:
        status = session.get_playback_info().playback_status
        return status is not None and status.value == 5      # PlaybackStatus: Paused=5
    except Exception:
        return False


def _get_app(session):
    """Return the name of the player, such as "whale.exe" or "MSEdge"."""
    return session.source_app_user_model_id or ""


async def _read_thumbnail_bytes(thumbnail_ref):
    if thumbnail_ref is None:
        return None
    try:
        stream = await thumbnail_ref.open_read_async()
        size = min(stream.size, THUMBNAIL_READ_SIZE)
        if size == 0:
            return None

        buf = Buffer(size)
        await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)

        reader = DataReader.from_buffer(buf)
        data = bytearray(reader.unconsumed_buffer_length)
        reader.read_bytes(data)
        return bytes(data)
    except Exception:
        return None


def _crop_side_bars(img):
    """Return the square cover in the middle of a 16:9 thumbnail with single-coloured sides, else img.

    YouTube also puts the 16:9 picture into 4:3 thumbnails, with black bars above and below.
    """
    width, height = img.size
    # The 16:9 picture of YouTube arrives on Windows as 150x83, a ratio 0.03 too large
    if min(abs(width / height - 16 / 9), abs(width / height - 4 / 3)) > 0.05:
        return img
    size = min(height, round(width * 9 / 16))
    top = (height - size) // 2
    cells = np.array(img.crop((0, top, width, top + size)).resize((64, 36), Image.BOX), dtype=int)
    # The cover takes columns 14 to 49; JPEG blocks spread its colours a few columns further
    sides = np.concatenate([cells[2:-2, 1:9], cells[2:-2, -9:-1]], axis=1)
    if np.ptp(sides, axis=(0, 1)).max() > SIDE_BAR_TOLERANCE:
        return img
    left = (width - size) // 2
    return img.crop((left, top, left + size, top + size))


def _thumbnail_bytes_to_frame(raw_bytes, grid_cols, grid_rows, side_bars=True):
    """Return (grid_rows, grid_cols, 3) uint8 RGB, or None if the image cannot be decoded."""
    if not HAS_PIL or raw_bytes is None:
        return None
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img = img.convert("RGB")
        if not side_bars:
            img = _crop_side_bars(img)
        img = img.resize((grid_cols, grid_rows), Image.LANCZOS)
        return np.array(img, dtype=np.uint8)
    except Exception:
        return None


def _thumbnail_bytes_to_square(raw_bytes, size=128):
    """Return (h, w, 3) uint8 RGB with the original aspect ratio and h, w <= size, or None."""
    if not HAS_PIL or raw_bytes is None:
        return None
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img = img.convert("RGB")
        img.thumbnail((size, size), Image.LANCZOS)
        return np.array(img, dtype=np.uint8)
    except Exception:
        return None


if IS_MACOS:
    from core.media_macos import (
        get_current_session as _get_current_session,
        get_app as _get_app,
        get_media_properties as _get_media_properties,
        is_paused as _is_paused,
        read_thumbnail_bytes as _read_thumbnail_bytes,
    )
    HAS_MEDIA_SESSION = True


class MediaFrameProvider:
    def __init__(self, grid_cols=64, grid_rows=32):
        self.grid_cols = grid_cols
        self.grid_rows = grid_rows

        self._lock = threading.Lock()
        self._cached_frame: Optional[np.ndarray] = None  # (rows, cols, 3) uint8
        self._cached_cover: Optional[np.ndarray] = None  # (rows, cols, 3) uint8, without side bars
        self._cached_thumbnail: Optional[np.ndarray] = None  # original aspect ratio, for the UI
        self._cached_title: str = ""
        self._cached_artist: str = ""
        self._cached_playback_type: str = "unknown"  # "music", "video", "image", "unknown"
        self._cached_paused: bool = False
        self._cached_app: str = ""
        self._media_hash: int = 0  # hash of title and artist

        self._pending_retry_hash: int = 0   # 0 = no retry pending
        self._retry_count: int = 0
        self._last_thumb_bytes: Optional[bytes] = None  # for detecting new artwork

        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._running = False

    def start(self):
        if self._running:
            return
        if not HAS_MEDIA_SESSION:
            return

        self._stop_event.clear()
        self._running = True
        self._thread = threading.Thread(
            target=self._poll_loop, daemon=True, name="media-frame-poll"
        )
        self._thread.start()

    def stop(self):
        self._running = False
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
        with self._lock:
            self._cached_frame = None
            self._cached_cover = None
            self._cached_thumbnail = None
            self._cached_title = ""
            self._cached_artist = ""
            self._cached_playback_type = "unknown"
            self._media_hash = 0
            self._pending_retry_hash = 0
            self._retry_count = 0
            self._last_thumb_bytes = None

    def get_frame(self) -> Optional[np.ndarray]:
        """Return (grid_rows, grid_cols, 3) uint8 RGB, or None without media."""
        with self._lock:
            if self._cached_frame is None:
                return None
            return self._cached_frame.copy()

    def get_cover(self) -> Optional[np.ndarray]:
        """Return (rows, cols, 3) uint8 RGB without the side bars of YouTube, or None without media."""
        with self._lock:
            if self._cached_cover is None:
                return None
            return self._cached_cover.copy()

    def get_media_info(self) -> Optional[dict]:
        """Return {"title", "artist", "playback_type", "paused", "app"}, or None without media.

        app: name of the player, "" on macOS
        """
        with self._lock:
            if not self._cached_title and not self._cached_artist:
                return None
            return {
                "title": self._cached_title,
                "artist": self._cached_artist,
                "playback_type": self._cached_playback_type,
                "paused": self._cached_paused,
                "app": self._cached_app,
            }

    def get_thumbnail(self, size: int = 128) -> Optional[np.ndarray]:
        """Return (h, w, 3) uint8 RGB with the original aspect ratio, or None. size is ignored."""
        with self._lock:
            if self._cached_thumbnail is None:
                return None
            return self._cached_thumbnail.copy()

    def update_grid_size(self, grid_cols, grid_rows):
        """Also resizes the cached frame."""
        if grid_cols == self.grid_cols and grid_rows == self.grid_rows:
            return
        self.grid_cols = grid_cols
        self.grid_rows = grid_rows
        with self._lock:
            if self._cached_frame is not None and HAS_PIL:
                try:
                    img = Image.fromarray(self._cached_frame)
                    img = img.resize((grid_cols, grid_rows), Image.LANCZOS)
                    self._cached_frame = np.array(img, dtype=np.uint8)
                except Exception:
                    pass

    def _poll_loop(self):
        while not self._stop_event.is_set():
            try:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                try:
                    loop.run_until_complete(self._poll_once())
                finally:
                    loop.close()
            except Exception:
                pass

            if self._pending_retry_hash != 0:
                self._stop_event.wait(timeout=POLL_INTERVAL_RETRY)
            else:
                self._stop_event.wait(timeout=POLL_INTERVAL)

    async def _poll_once(self):
        session = await _get_current_session()
        if session is None:
            self._clear_cache()
            return

        try:
            playback_info = session.get_playback_info()
            if playback_info is not None:
                status = playback_info.playback_status
                # Closed=0, Opened=1, Changing=2, Stopped=3, Playing=4, Paused=5
                if status is not None and status.value in (0, 3):
                    self._clear_cache()
                    return
        except Exception:
            pass

        title, artist, thumbnail_ref = await _get_media_properties(session)
        if title is None:
            self._clear_cache()
            return

        playback_type, paused, app = _get_playback_type(session), _is_paused(session), _get_app(session)
        with self._lock:
            self._cached_playback_type = playback_type
            self._cached_paused = paused
            self._cached_app = app

        new_hash = hash((title, artist))

        if new_hash != self._media_hash:
            raw_bytes = await _read_thumbnail_bytes(thumbnail_ref)
            frame = _thumbnail_bytes_to_frame(
                raw_bytes, self.grid_cols, self.grid_rows
            )
            cover = _thumbnail_bytes_to_frame(
                raw_bytes, self.grid_cols, self.grid_rows, side_bars=False
            )
            thumbnail = _thumbnail_bytes_to_square(raw_bytes, 128)

            with self._lock:
                self._cached_title = title
                self._cached_artist = artist
                self._media_hash = new_hash
                self._last_thumb_bytes = raw_bytes
                if frame is not None:
                    self._cached_frame = frame
                    self._cached_cover = cover
                if thumbnail is not None:
                    self._cached_thumbnail = thumbnail

            # The artwork can still belong to the previous track
            self._pending_retry_hash = new_hash
            self._retry_count = 0
            return

        if (self._pending_retry_hash != 0
                and self._pending_retry_hash == self._media_hash
                and self._retry_count < THUMBNAIL_RETRY_MAX):

            self._retry_count += 1

            # The artwork reference of the first session object can be outdated
            retry_session = await _get_current_session()
            if retry_session is not None:
                _, _, retry_thumb_ref = await _get_media_properties(retry_session)
                retry_bytes = await _read_thumbnail_bytes(retry_thumb_ref)

                if retry_bytes is not None:
                    # Browsers on macOS send uncompressed TIFF, whose length is the same for every cover
                    if retry_bytes != self._last_thumb_bytes:
                        new_frame = _thumbnail_bytes_to_frame(
                            retry_bytes, self.grid_cols, self.grid_rows
                        )
                        new_cover = _thumbnail_bytes_to_frame(
                            retry_bytes, self.grid_cols, self.grid_rows, side_bars=False
                        )
                        new_thumb = _thumbnail_bytes_to_square(retry_bytes, 128)

                        with self._lock:
                            self._last_thumb_bytes = retry_bytes
                            if new_frame is not None:
                                self._cached_frame = new_frame
                                self._cached_cover = new_cover
                            if new_thumb is not None:
                                self._cached_thumbnail = new_thumb

                        self._pending_retry_hash = 0
                        self._retry_count = 0
                        return

            if self._retry_count >= THUMBNAIL_RETRY_MAX:
                self._pending_retry_hash = 0
                self._retry_count = 0

    def _clear_cache(self):
        with self._lock:
            self._cached_title = ""
            self._cached_artist = ""
            self._cached_playback_type = "unknown"
            self._media_hash = 0
            self._cached_frame = None
            self._cached_cover = None
            self._cached_thumbnail = None
        self._pending_retry_hash = 0
        self._retry_count = 0
        self._last_thumb_bytes = None
