"""Colour of the LEDs while they do not follow the screen.

DisplayColorSection(config)
    collect_params() -> dict of EngineParams fields
    collect_for_preset(), apply_from_preset(data): slider positions as shown
    apply_to_config(), load_from_config(): config["options"]["audio_state"]
    is_rainbow, color, effects
    choose_color(rgb), set_effect(effect), pick_custom_color(): like a choice by the user
    Signals: params_changed()
"""

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QColorDialog, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from core.engine_utils import COLOR_EFFECT_RAINBOW_TIME, COLOR_EFFECT_STATIC
from ui.panels.effect_controls import GRADIENT, EffectControls
from ui.widgets.form import Card, button

COLOR_PRESETS = [
    ("무지개", None),
    ("핑크", (255, 0, 80)),
    ("빨강", (255, 30, 0)),
    ("주황", (255, 120, 0)),
    ("노랑", (255, 220, 0)),
    ("초록", (0, 255, 80)),
    ("시안", (0, 220, 255)),
    ("파랑", (30, 0, 255)),
    ("보라", (150, 0, 255)),
    ("흰색", (255, 255, 255)),
]
_RAINBOW = ("qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #f00,stop:0.17 #ffa500,stop:0.33 #ff0,"
            "stop:0.5 #0f0,stop:0.67 #0ff,stop:0.83 #00f,stop:1 #800080)")
_SWATCH_COLUMNS = 5


class DisplayColorSection(QWidget):
    params_changed = Signal()

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self._config = config
        self.is_rainbow = True
        self.color = (255, 0, 80)
        self._build_ui()
        self.load_from_config()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        card = Card("색")
        layout.addWidget(card)

        self.effects = EffectControls([
            ("고정", COLOR_EFFECT_STATIC), ("그라데이션", GRADIENT), ("무지개 순환", COLOR_EFFECT_RAINBOW_TIME)])
        self.effects.changed.connect(self._on_effects_changed)
        card.body.addWidget(self.effects)

        self._color_box = QWidget()
        box = QVBoxLayout(self._color_box)
        box.setContentsMargins(0, 4, 0, 0)
        box.setSpacing(10)
        grid = QGridLayout()
        grid.setSpacing(6)
        self._swatches = []
        for i, (name, rgb) in enumerate(COLOR_PRESETS):
            swatch = button("", "swatch")
            swatch.setCheckable(True)
            swatch.setMinimumSize(40, 34)
            swatch.setToolTip(name)
            swatch.setAccessibleName(name)
            fill = _RAINBOW if rgb is None else "rgb({},{},{})".format(*rgb)
            swatch.setStyleSheet(f"QPushButton {{ background: {fill}; }}")
            swatch.clicked.connect(lambda _checked, value=rgb: self.choose_color(value))
            grid.addWidget(swatch, i // _SWATCH_COLUMNS, i % _SWATCH_COLUMNS)
            self._swatches.append(swatch)
        box.addLayout(grid)

        custom = QHBoxLayout()
        custom.addWidget(button("다른 색 고르기…", on_click=self.pick_custom_color))
        self._custom_color = QLabel()
        self._custom_color.setFixedSize(44, 26)
        custom.addWidget(self._custom_color)
        custom.addStretch()
        box.addLayout(custom)
        card.body.addWidget(self._color_box)

    def _on_effects_changed(self):
        self._show_color()
        self.params_changed.emit()

    def choose_color(self, rgb):
        """rgb: None for the rainbow"""
        self.is_rainbow = rgb is None
        if rgb is not None:
            self.color = tuple(rgb)
        self._show_color()
        self.params_changed.emit()

    def set_effect(self, effect):
        """Like a choice by the user."""
        self.effects.set_effect(effect)
        self._on_effects_changed()

    def pick_custom_color(self):
        color = QColorDialog.getColor(QColor(*self.color), self.window(), "색 고르기")
        if color.isValid():
            self.choose_color((color.red(), color.green(), color.blue()))

    def _show_color(self):
        self._color_box.setVisible(self.effects.effect() != COLOR_EFFECT_RAINBOW_TIME)
        chosen = None if self.is_rainbow else self.color
        for swatch, (_, rgb) in zip(self._swatches, COLOR_PRESETS):
            swatch.setChecked(rgb == chosen)
        is_custom = all(rgb != chosen for _, rgb in COLOR_PRESETS)
        self._custom_color.setVisible(is_custom)
        self._custom_color.setStyleSheet("background: rgb({},{},{}); border-radius: 7px;".format(*self.color))

    def collect_params(self):
        return {"rainbow": self.is_rainbow, "base_color": self.color, **self.effects.engine_params()}

    def collect_for_preset(self):
        speed, hue, sv = self.effects.values()
        return {
            "rainbow": self.is_rainbow,
            "base_color": list(self.color),
            "color_effect": self.effects.effect(),
            "gradient_speed": speed,
            "gradient_hue": hue,
            "gradient_sv": sv,
        }

    def apply_from_preset(self, data):
        if "color_effect" in data:
            self.effects.set_effect(data["color_effect"])
        self.effects.set_values(data.get("gradient_speed"), data.get("gradient_hue"), data.get("gradient_sv"))
        self.is_rainbow = data.get("rainbow", self.is_rainbow)
        self.color = tuple(int(v) for v in data.get("base_color", self.color))
        self._show_color()

    def apply_to_config(self):
        state = self._config.setdefault("options", {}).setdefault("audio_state", {})
        state["color_rainbow"] = self.is_rainbow
        state["color_rgb"] = list(self.color)
        state["color_effect"] = self.effects.effect()
        state["gradient_speed"], state["gradient_hue"], state["gradient_sv"] = self.effects.values()

    def load_from_config(self):
        state = self._config.get("options", {}).get("audio_state", {})
        self.is_rainbow = state.get("color_rainbow", True)
        self.color = tuple(state.get("color_rgb", (255, 0, 80)))
        self.effects.set_effect(state.get("color_effect", COLOR_EFFECT_STATIC))
        self.effects.set_values(
            state.get("gradient_speed", 50), state.get("gradient_hue", 40), state.get("gradient_sv", 50))
        self._show_color()
