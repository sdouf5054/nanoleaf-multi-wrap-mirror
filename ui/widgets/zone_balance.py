"""Shares of low, middle and high tones along the strip; they always add up to 100 %."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ui.widgets.form import SliderRow
from ui.widgets.gradient_preview import GradientPreview


class ZoneBalanceWidget(QWidget):
    zone_changed = Signal(int, int, int)
    MIN_ZONE = 5
    _NAMES = ("저음", "중음", "고음")

    def __init__(self, bass=33, mid=33, high=34, parent=None):
        super().__init__(parent)
        self._updating = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.gradient_preview = GradientPreview()
        layout.addWidget(self.gradient_preview)
        self._rows = []
        for index, (name, value) in enumerate(zip(self._NAMES, (bass, mid, high))):
            row = SliderRow(name, self.MIN_ZONE, 100 - 2 * self.MIN_ZONE, value)
            row.valueChanged.connect(lambda _value, i=index: self._on_changed(i))
            layout.addWidget(row)
            self._rows.append(row)
        self._show_shares()

    def _on_changed(self, changed):
        if self._updating:
            return
        self._updating = True
        others = [row for i, row in enumerate(self._rows) if i != changed]
        before = [row.value() for row in others]
        rest = 100 - self._rows[changed].value()
        for row, value in zip(others, before):
            row.setValue(max(self.MIN_ZONE, round(rest * value / sum(before))))
        missing = 100 - sum(self.get_values())
        for row in others:
            if missing and self.MIN_ZONE <= row.value() + missing <= 100 - 2 * self.MIN_ZONE:
                row.setValue(row.value() + missing)
                break
        self._updating = False
        self._show_shares()
        self.zone_changed.emit(*self.get_values())

    def _show_shares(self):
        self.gradient_preview.set_zone_weights(*self.get_values())

    def get_values(self):
        return tuple(row.value() for row in self._rows)

    def set_values(self, bass, mid, high):
        self._updating = True
        for row, value in zip(self._rows, (bass, mid, high)):
            row.setValue(value)
        self._updating = False
        self._show_shares()
