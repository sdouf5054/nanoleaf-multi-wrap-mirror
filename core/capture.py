"""Screen capture on Windows through GDI, used while fast_capture.dll cannot capture.

MssCapture(grid_cols, grid_rows): the primary monitor; raises if it cannot be opened
    grab_rgb() -> (rows, cols, 3) uint8 RGB; raises if the desktop cannot be read
    close()
    screen_w, screen_h
"""

import mss
import numpy as np
from PIL import Image


class MssCapture:
    def __init__(self, grid_cols, grid_rows):
        self._grid_size = (grid_cols, grid_rows)
        self._sct = mss.mss()
        # Windows places the primary monitor at the origin
        self._monitor = next(m for m in self._sct.monitors[1:] if m["left"] == 0 and m["top"] == 0)
        self.screen_w = self._monitor["width"]
        self.screen_h = self._monitor["height"]

    def grab_rgb(self):
        shot = self._sct.grab(self._monitor)
        bgrx = Image.frombuffer("RGBX", shot.size, shot.raw, "raw", "RGBX", 0, 1)
        grid = bgrx.resize(self._grid_size, Image.Resampling.BOX)      # average of each cell, like fast_capture.dll
        return np.asarray(grid)[:, :, [2, 1, 0]]

    def close(self):
        try:
            self._sct.close()
        except Exception:      # mss keeps its handles per thread, and stop() can come from another one
            pass
