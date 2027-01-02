"""Removal of the black bars around films from the captured frames.

BlackBars()
    crop(frame, now) -> frame of the same shape in which the picture fills the whole area; now in seconds
    bars: removed cells (top, bottom, left, right)

find_bars(frame) -> the same tuple for one frame, or None if it does not show clearly where the picture ends
"""

import numpy as np
from PIL import Image

_NO_BARS = (0, 0, 0, 0)
# Compared on Tears of Steel, Elephants Dream and Big Buck Bunny, with and without bars and subtitles
_BLACK = 12              # brightest value of a cell without light; the bars of a compressed video reached 10
_MAX_LIT_BAR = 0.2       # share of cells with light in a row or column of a bar, for subtitles
_MIN_LIT_EDGE = 0.3      # the same along the outline of the picture
_MAX_SHARE = 0.4         # of the width or height per bar; an upright phone video on 16:9 leaves 0.34 per side
_HOLD = 3.0              # seconds; with 2.0 some dark scenes were cut
_LOOK_INTERVAL = 0.2     # seconds


def _dark_ends(lit):
    """Number of dark rows at the start and at the end, or None if all are dark. lit: share of cells with light"""
    rows = np.flatnonzero(lit > _MAX_LIT_BAR)
    return (int(rows[0]), len(lit) - 1 - int(rows[-1])) if len(rows) else None


def find_bars(frame):
    lit = frame.max(axis=2) > _BLACK
    rows, cols = lit.shape
    vertical, horizontal = _dark_ends(lit.mean(axis=1)), _dark_ends(lit.mean(axis=0))
    if vertical is None or horizontal is None:
        return None
    (top, bottom), (left, right) = vertical, horizontal
    # Light up to one end of the screen, so what is dark at the other end is no bar
    if min(top, bottom) == 0:
        top = bottom = 0
    if min(left, right) == 0:
        left = right = 0
    picture = lit[top:rows - bottom, left:cols - right]
    for first, last, size, edges in (
            (top, bottom, rows, (picture[0], picture[-1])),
            (left, right, cols, (picture[:, 0], picture[:, -1]))):
        # A dark scene has an irregular outline
        if first and (abs(first - last) > 1 or max(first, last) > _MAX_SHARE * size
                      or min(edge.mean() for edge in edges) < _MIN_LIT_EDGE):
            return None
    return top, bottom, left, right


class BlackBars:
    def __init__(self):
        self.bars = _NO_BARS
        self._shape = None
        self._candidate = None
        self._since = 0.0
        self._last_look = 0.0

    def crop(self, frame, now):
        if frame.shape != self._shape:      # the monitor was turned
            self._shape, self.bars, self._candidate = frame.shape, _NO_BARS, None
        if now - self._last_look >= _LOOK_INTERVAL:
            self._last_look, found = now, find_bars(frame)
            if found != self._candidate:
                self._candidate, self._since = found, now
        if self._candidate is not None and now - self._since >= _HOLD:
            self.bars = self._candidate
        if self.bars == _NO_BARS:
            return frame
        top, bottom, left, right = self.bars
        rows, cols = frame.shape[:2]
        picture = Image.fromarray(frame[top:rows - bottom, left:cols - right])
        return np.asarray(picture.resize((cols, rows), Image.Resampling.BILINEAR))
