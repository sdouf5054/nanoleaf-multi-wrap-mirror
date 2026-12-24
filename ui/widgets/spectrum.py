"""Bar chart of the 16 frequency bands, low to high."""

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from styles.palette import current


class SpectrumWidget(QWidget):
    def __init__(self, n_bands=16, parent=None):
        super().__init__(parent)
        self._values = np.zeros(n_bands)
        self.setFixedHeight(44)

    def set_values(self, values):
        """values: 0-1 per band"""
        self._values = np.clip(values, 0, 1)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(current()["accent"]))
        gap = 3
        width = (self.width() - gap * (len(self._values) - 1)) / len(self._values)
        for i, value in enumerate(self._values):
            height = max(2.0, value * self.height())
            painter.drawRoundedRect(QRectF(i * (width + gap), self.height() - height, width, height), 1.5, 1.5)
        painter.end()
