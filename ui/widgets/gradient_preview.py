"""Colours of the frequency bands along the strip, with a line between low, middle and high tones."""

from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from core.engine_utils import _remap_t

RAINBOW_KEYPOINTS = [
    (0.000, 255,   0,   0), (0.130, 255, 127,   0),
    (0.260, 255, 255,   0), (0.400,   0, 255,   0),
    (0.540,   0, 180, 255), (0.680,   0,  50, 255),
    (0.820,  80,   0, 255), (1.000, 160,   0, 220),
]


def rainbow_color_at(t):
    t = max(0.0, min(1.0, t))
    for (t0, *start), (t1, *end) in zip(RAINBOW_KEYPOINTS, RAINBOW_KEYPOINTS[1:]):
        if t <= t1:
            f = (t - t0) / (t1 - t0)
            return tuple(int(a + (b - a) * f) for a, b in zip(start, end))


class GradientPreview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._zone_weights = (33, 33, 34)
        self.setFixedHeight(18)

    def set_zone_weights(self, bass, mid, high):
        self._zone_weights = (bass, mid, high)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        width, height = self.width(), self.height()
        for x in range(width):
            t = _remap_t(x / max(1, width - 1), self._zone_weights)
            painter.setPen(QColor(*rainbow_color_at(t)))
            painter.drawLine(x, 0, x, height)
        bass, mid, _ = self._zone_weights
        painter.setPen(QColor(255, 255, 255, 160))
        for share in (bass, bass + mid):
            painter.drawLine(int(share * width / 100), 0, int(share * width / 100), height)
        painter.end()
