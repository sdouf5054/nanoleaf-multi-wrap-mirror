"""Color page: calibrates the LED colours with test colours shown on the strip.

ColorTab(config, device_manager)
    Signals: request_mirror_stop() before it takes the USB device, saved()

Side effects: lights the LEDs while connected; saving writes config["color"] to config.json.
"""

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from core.color_correction import ColorCorrection
from core.config import DEFAULT_CONFIG, save_config
from ui.mixins.device_owner import DeviceOwnerMixin
from ui.widgets.form import Card, SliderRow, button, hint, page_footer, scroll_page, set_property, set_role

TEST_COLORS = [
    ("흰색", 255, 255, 255), ("빨강", 255, 0, 0), ("초록", 0, 255, 0),
    ("파랑", 0, 0, 255), ("노랑", 255, 255, 0), ("시안", 0, 255, 255),
    ("마젠타", 255, 0, 255), ("연두", 128, 255, 0), ("주황", 255, 128, 0),
    ("따뜻한 백", 255, 220, 180),
]
_CHANNELS = [("r", "빨강"), ("g", "초록"), ("b", "파랑")]


def _text_color(rgb):
    return "#000000" if rgb[0] * 0.3 + rgb[1] * 0.6 + rgb[2] * 0.1 > 110 else "#ffffff"


class ColorTab(DeviceOwnerMixin, QWidget):
    _DEVICE_OWNER = "color_tab"
    request_mirror_stop = Signal()
    saved = Signal()

    def __init__(self, config, device_manager=None, parent=None):
        super().__init__(parent)
        self.config = config
        self._test_rgb = TEST_COLORS[0][1:]
        self._init_device_owner(device_manager)
        self._build_ui()
        self._load(config["color"])

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        content = QWidget()
        columns = QHBoxLayout(content)
        columns.setContentsMargins(16, 16, 16, 16)
        columns.setSpacing(12)
        left, right = QVBoxLayout(), QVBoxLayout()
        for column in (left, right):
            column.setSpacing(12)
            columns.addLayout(column, 1)

        left.addWidget(self._build_connection_card())
        left.addWidget(self._build_test_card())
        left.addStretch()

        self._sliders = {}
        for title, prefix, low, high in (("화이트밸런스", "wb", 0.5, 1.5), ("감마", "gamma", 0.5, 3.0)):
            card = Card(title)
            for channel, name in _CHANNELS:
                self._add_slider(card, f"{prefix}_{channel}", name, low, high)
            right.addWidget(card)
        card = Card("채널 섞기", "노랑이 초록빛으로 보일 때 올리세요")
        self._add_slider(card, "green_red_bleed", "초록 → 빨강", 0.0, 1.5)
        right.addWidget(card)
        right.addStretch()
        root.addWidget(scroll_page(content), 1)

        self.btn_save = button("저장", "primary", self._save)
        footer, self.lbl_state = page_footer(button("기본값으로", on_click=self._reset_defaults), self.btn_save)
        root.addWidget(footer)

    def _build_connection_card(self):
        card = Card()
        row = QHBoxLayout()
        lines = QVBoxLayout()
        lines.setSpacing(1)
        self.lbl_connection = set_role(QLabel(), "strong")
        lines.addWidget(self.lbl_connection)
        lines.addWidget(hint("연결하면 고른 색이 LED에 바로 보입니다"))
        row.addLayout(lines, 1)
        self.btn_off = button("LED 끄기", on_click=self._turn_off_leds)
        row.addWidget(self.btn_off)
        self.btn_connect = button("LED 연결", "primary", self._toggle_connection)
        row.addWidget(self.btn_connect)
        card.body.addLayout(row)
        self._show_connection(False)
        return card

    def _build_test_card(self):
        card = Card("테스트 색")
        grid = QGridLayout()
        grid.setSpacing(6)
        self._swatches = QButtonGroup(self)
        for i, (name, *rgb) in enumerate(TEST_COLORS):
            swatch = button("", "swatch")
            swatch.setCheckable(True)
            swatch.setMinimumSize(40, 34)
            swatch.setToolTip(name)
            swatch.setAccessibleName(name)
            swatch.setStyleSheet("QPushButton {{ background: rgb({},{},{}); }}".format(*rgb))
            swatch.clicked.connect(lambda _checked, value=tuple(rgb): self._choose_test_color(value))
            self._swatches.addButton(swatch, i)
            grid.addWidget(swatch, i // 5, i % 5)
        self._swatches.button(0).setChecked(True)
        card.body.addLayout(grid)

        pair = QHBoxLayout()
        pair.setSpacing(0)
        self._lbl_original, self._lbl_sent = QLabel(), QLabel()
        for label in (self._lbl_original, self._lbl_sent):
            label.setFixedHeight(76)
            label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
            pair.addWidget(label, 1)
        card.body.addLayout(pair)
        return card

    def _add_slider(self, card, key, name, low, high):
        row = SliderRow(name, low, high, low, "{:.2f}", scale=100)
        row.valueChanged.connect(lambda _value: self._on_value_changed())
        self._sliders[key] = row
        card.body.addWidget(row)

    # ── Values ──

    def _values(self):
        return {key: row.value() for key, row in self._sliders.items()}

    def _load(self, values):
        for key, row in self._sliders.items():
            row.set_silently(values[key])
        self._on_value_changed()

    def _on_value_changed(self):
        self._show_test_color()
        saved = self.config["color"]
        changed = any(round(saved[key], 2) != value for key, value in self._values().items())
        self.btn_save.setEnabled(changed)
        self.lbl_state.setText("저장하지 않은 변경이 있습니다" if changed else "모두 저장됨")

    def _reset_defaults(self):
        self._load(DEFAULT_CONFIG["color"])

    def _save(self):
        self.config["color"].update(self._values())
        save_config(self.config)
        self._on_value_changed()
        self.saved.emit()

    # ── LEDs ──

    def _choose_test_color(self, rgb):
        self._test_rgb = rgb
        self._show_test_color()

    def _show_test_color(self):
        leds = np.array([self._test_rgb], dtype=np.float32)
        sent = tuple(int(v) for v in np.clip(ColorCorrection(self._values()).apply(leds)[0], 0, 255))
        for label, text, rgb, corners in (
                (self._lbl_original, "원래 색", self._test_rgb, "left"),
                (self._lbl_sent, "LED로 보내는 색\n{}, {}, {}".format(*sent), sent, "right")):
            label.setText(text)
            label.setStyleSheet(
                "background: rgb({},{},{});".format(*rgb) +
                f"color: {_text_color(rgb)}; padding: 8px; font-size: 12px;"
                f"border-top-{corners}-radius: 7px; border-bottom-{corners}-radius: 7px;")
        if self.owns_device:
            self.dm.device.set_all_color(*sent)

    def _turn_off_leds(self):
        if self.owns_device:
            self.dm.device.turn_off()

    def _show_connection(self, connected):
        self.lbl_connection.setText("LED가 연결됨" if connected else "LED가 연결되지 않음")
        self.btn_connect.setText("연결 해제" if connected else "LED 연결")
        set_property(self.btn_connect, "kind", "" if connected else "primary")
        self.btn_off.setVisible(connected)
        if connected:
            self._show_test_color()

    def cleanup(self):
        self._device_cleanup()
