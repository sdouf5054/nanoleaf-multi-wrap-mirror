"""Finds the window that shows the playing media, such as the browser with this tab in front.

MediaWindowFinder.find(media_info, monitor_id) -> (left, top, right, bottom) as fractions of the
    captured monitor, or None if no such window is seen there
    media_info: from MediaFrameProvider.get_media_info()
"""

import re

from core.platform import IS_MACOS

if IS_MACOS:
    from core.window_list_macos import WindowList
else:
    from core.window_list_windows import WindowList

_SAMPLES = (1 / 6, 1 / 2, 5 / 6)      # of the width and height of a window


def _plain(text):
    return " ".join(text.split()).casefold()


def _is_seen(windows, window_id, rect):
    """False if other windows or the edge of the screen hide more than half of the window."""
    left, top, right, bottom = windows.screen
    points = [(int(rect[0] + (rect[2] - rect[0]) * u), int(rect[1] + (rect[3] - rect[1]) * v))
              for u in _SAMPLES for v in _SAMPLES]
    seen = sum(left <= x < right and top <= y < bottom and windows.at(x, y) == window_id for x, y in points)
    return seen * 2 > len(points)


class MediaWindowFinder:
    def __init__(self):
        self._last_match = None      # (window id, window title)

    def find(self, media_info, monitor_id):
        windows = WindowList(monitor_id)
        media_title = _plain(media_info["title"])
        # Whole words, because a song can have a title of one letter
        pattern = re.compile(rf"(?<!\w){re.escape(media_title)}(?!\w)") if media_title else None
        for window_id, title, rect in windows.windows:
            if pattern and pattern.search(_plain(title)):
                self._last_match = (window_id, title)
            # YouTube reports the title of an advertisement while the tab keeps the title of the video
            elif (window_id, title) != self._last_match and not (
                    media_info["app"] and windows.is_fullscreen(window_id, rect, media_info["app"])):
                continue
            if _is_seen(windows, window_id, rect):
                left, top, right, bottom = windows.screen
                width, height = right - left, bottom - top
                return (max(0.0, (rect[0] - left) / width), max(0.0, (rect[1] - top) / height),
                        min(1.0, (rect[2] - left) / width), min(1.0, (rect[3] - top) / height))
        return None
