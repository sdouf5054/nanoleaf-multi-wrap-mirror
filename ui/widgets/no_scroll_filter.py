"""Event filter that keeps the mouse wheel from changing fields inside a scroll area."""

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QSlider, QSpinBox


class NoScrollFilter(QObject):
    FILTERED_TYPES = (QComboBox, QSpinBox, QDoubleSpinBox, QSlider)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel and isinstance(obj, self.FILTERED_TYPES):
            event.ignore()      # the scroll area gets it instead
            return True
        return False
