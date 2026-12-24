"""Choice of a colour effect with its direction, speed and variation.

EffectControls(items): items: [(text, effect)]; GRADIENT stands for both directions
    effect() -> one of the COLOR_EFFECT_* values
    set_effect(effect): without signals
    values(), set_values(speed, hue, sv): slider positions 0-100; None keeps a slider as it is
    engine_params() -> dict of EngineParams fields
    Signals: effect_changed(effect), then changed(); a slider only emits changed()
"""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from core.engine_utils import (
    COLOR_EFFECT_GRADIENT_CCW, COLOR_EFFECT_GRADIENT_CW, COLOR_EFFECT_RAINBOW_TIME,
    gradient_speed_from_slider,
)
from ui.widgets.form import ChoiceRow, SliderRow, form_row

GRADIENT = "gradient"
_GRADIENTS = (COLOR_EFFECT_GRADIENT_CW, COLOR_EFFECT_GRADIENT_CCW)


class EffectControls(QWidget):
    changed = Signal()
    effect_changed = Signal(str)

    def __init__(self, items, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.choice = ChoiceRow(items)
        layout.addWidget(form_row("효과", self.choice, stretch=True))
        self.direction = ChoiceRow([
            ("시계 방향", COLOR_EFFECT_GRADIENT_CW), ("반시계 방향", COLOR_EFFECT_GRADIENT_CCW)])
        self._direction_row = form_row("방향", self.direction, stretch=True)
        layout.addWidget(self._direction_row)
        for choice in (self.choice, self.direction):
            choice.currentIndexChanged.connect(self._on_effect)

        self.speed = SliderRow("속도", 0, 100, 50)
        self.hue = SliderRow("색조 변화", 0, 100, 40)
        self.sv = SliderRow("밝기 변화", 0, 100, 50)
        for row in (self.speed, self.hue, self.sv):
            row.valueChanged.connect(lambda _value: self.changed.emit())
            layout.addWidget(row)
        self._show_used_rows()

    def effect(self):
        effect = self.choice.currentData()
        return self.direction.currentData() if effect == GRADIENT else effect

    def set_effect(self, effect):
        if effect in _GRADIENTS:
            self.direction.set_data(effect)
            effect = GRADIENT
        self.choice.set_data(effect)
        self._show_used_rows()

    def values(self):
        return self.speed.value(), self.hue.value(), self.sv.value()

    def set_values(self, speed=None, hue=None, sv=None):
        for row, value in ((self.speed, speed), (self.hue, hue), (self.sv, sv)):
            if value is not None:
                row.set_silently(value)

    def engine_params(self):
        return {
            "color_effect": self.effect(),
            "gradient_speed": gradient_speed_from_slider(self.speed.value()),
            "gradient_hue_range": self.hue.value() / 100.0 * 0.20,
            "gradient_sv_range": self.sv.value() / 100.0,
        }

    def _on_effect(self, _index):
        self._show_used_rows()
        self.effect_changed.emit(self.effect())
        self.changed.emit()

    def _show_used_rows(self):
        is_gradient = self.choice.currentData() == GRADIENT
        self._direction_row.setVisible(is_gradient)
        self.hue.setVisible(is_gradient)
        self.sv.setVisible(is_gradient)
        self.speed.setVisible(is_gradient or self.choice.currentData() == COLOR_EFFECT_RAINBOW_TIME)
