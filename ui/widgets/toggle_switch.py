"""On/off switch with the interface of QCheckBox, but without a text."""

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QCheckBox

from styles.palette import current


class ToggleSwitch(QCheckBox):
    _WIDTH, _HEIGHT, _MARGIN = 36, 21, 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(self.sizeHint())
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        return QSize(self._WIDTH + 4, self._HEIGHT + 4)      # room for the focus ring

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, _event):
        colors = current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.45)

        track = QRectF(2, 2, self._WIDTH, self._HEIGHT)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(colors["accent" if self.isChecked() else "track"]))
        painter.drawRoundedRect(track, self._HEIGHT / 2, self._HEIGHT / 2)

        size = self._HEIGHT - 2 * self._MARGIN
        x = track.right() - self._MARGIN - size if self.isChecked() else track.left() + self._MARGIN
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QRectF(x, track.top() + self._MARGIN, size, size))

        if self.hasFocus():
            painter.setPen(QPen(QColor(colors["accent"]), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            ring = track.adjusted(-1.5, -1.5, 1.5, 1.5)
            painter.drawRoundedRect(ring, ring.height() / 2, ring.height() / 2)
        painter.end()
