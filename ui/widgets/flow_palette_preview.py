"""The colours of the flowing effect, side by side."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from styles.palette import current


class FlowPalettePreview(QWidget):
    _GAP = 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self._colors, self._ratios = [], []
        self.setFixedHeight(22)

    def set_colors(self, colors, ratios=None):
        """colors: RGB 0-255; ratios: relative widths, None for equal ones"""
        self._colors = [tuple(int(v) for v in color) for color in colors]
        if ratios is None or len(ratios) < len(colors):
            ratios = [1.0] * len(colors)
        total = sum(ratios) or 1.0
        self._ratios = [float(ratio) / total for ratio in ratios]
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if not self._colors:
            painter.setBrush(QColor(current()["fill"]))
            painter.drawRoundedRect(QRectF(self.rect()), 5, 5)
        room = self.width() - self._GAP * (len(self._colors) - 1)
        x = 0.0
        for color, ratio in zip(self._colors, self._ratios):
            painter.setBrush(QColor(*color))
            painter.drawRoundedRect(QRectF(x, 0, room * ratio, self.height()), 5, 5)
            x += room * ratio + self._GAP
        painter.end()
