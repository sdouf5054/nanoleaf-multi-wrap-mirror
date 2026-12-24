"""Three bars for the strength of low, middle and high tones."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from styles.palette import current


class CompactEnergyBar(QWidget):
    _GAP, _BAR_HEIGHT = 4, 6

    def __init__(self, parent=None):
        super().__init__(parent)
        self._values = (0.0, 0.0, 0.0)
        self.setFixedHeight(12)

    def set_values(self, bass, mid, high):
        """bass, mid, high: 0-1"""
        self._values = tuple(max(0.0, min(1.0, value)) for value in (bass, mid, high))
        self.update()

    def paintEvent(self, _event):
        colors = current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        width = (self.width() - 2 * self._GAP) / 3
        top = (self.height() - self._BAR_HEIGHT) / 2
        for i, value in enumerate(self._values):
            for key, share in (("track", 1.0), ("accent", value)):
                painter.setBrush(QColor(colors[key]))
                painter.drawRoundedRect(QRectF(i * (width + self._GAP), top, width * share, self._BAR_HEIGHT), 3, 3)
        painter.end()
