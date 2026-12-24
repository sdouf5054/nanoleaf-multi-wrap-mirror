"""Settings for LEDs that react to sound; every mode keeps its own slider positions.

AudioReactiveSection(config, display_enabled)
    mode, set_mode(mode): the latter without signals
    set_display_enabled(enabled): the mode "flowing" needs the screen
    collect_params() -> dict of EngineParams fields
    collect_for_preset(), apply_from_preset(data): slider positions as shown
    apply_to_config(), load_from_config(): config["audio_<mode>"], config["options"]["audio_state"]
    update_spectrum(values): 0-1 per band
    Signals: audio_mode_changed(mode), then params_changed()

AUDIO_MODES: [(mode, name)]
"""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from core.engine_utils import wave_speed_from_slider
from ui.widgets.form import Card, SliderRow, TileGrid, set_role
from ui.widgets.spectrum import SpectrumWidget
from ui.widgets.zone_balance import ZoneBalanceWidget

AUDIO_MODES = [
    ("pulse",       "Pulse"),
    ("spectrum",    "Spectrum"),
    ("bass_detail", "Bass Detail"),
    ("wave",        "Wave"),
    ("dynamic",     "Dynamic"),
    ("flowing",     "Flowing"),
]
_MODE_KEYS = [mode for mode, _ in AUDIO_MODES]
_MODE_TOOLTIPS = {
    "pulse":       "베이스에 맞춰 전체 점멸",
    "spectrum":    "주파수 대역별 표시",
    "bass_detail": "저음 상세 표시",
    "wave":        "아래에서 위로 퍼짐",
    "dynamic":     "비트에 맞춰 퍼짐",
    "flowing":     "미러링의 Flowing 효과가 소리에 반응합니다.\n선택하면 미러링 효과도 Flowing으로 바뀝니다.",
}

_BASS_ONLY_MODES = {"pulse", "wave", "dynamic"}
_BANDED_MODES = {"spectrum", "bass_detail"}

_AUDIO_DEFAULTS = {
    "pulse":       {"min_brightness": 5, "bass_sens": 100, "mid_sens": 100, "high_sens": 100, "attack": 50, "release": 50, "zone_bass": 33, "zone_mid": 33, "zone_high": 34},
    "spectrum":    {"min_brightness": 5, "bass_sens": 100, "mid_sens": 100, "high_sens": 100, "attack": 50, "release": 50, "zone_bass": 33, "zone_mid": 33, "zone_high": 34},
    "bass_detail": {"min_brightness": 5, "bass_sens": 100, "mid_sens": 100, "high_sens": 100, "attack": 10, "release": 70, "zone_bass": 48, "zone_mid": 26, "zone_high": 26},
    "wave":        {"min_brightness": 5, "bass_sens": 120, "mid_sens": 100, "high_sens": 100, "attack": 60, "release": 40, "wave_speed": 50, "zone_bass": 33, "zone_mid": 33, "zone_high": 34},
    "dynamic":     {"min_brightness": 5, "bass_sens": 110, "mid_sens": 110, "high_sens": 120, "attack": 55, "release": 45, "zone_bass": 33, "zone_mid": 33, "zone_high": 34},
    "flowing":     {"min_brightness": 5, "bass_sens": 100, "mid_sens": 100, "high_sens": 100, "attack": 40, "release": 60, "zone_bass": 33, "zone_mid": 33, "zone_high": 34},
}


class AudioReactiveSection(QWidget):
    params_changed = Signal()
    audio_mode_changed = Signal(str)

    def __init__(self, config, display_enabled=False, parent=None):
        super().__init__(parent)
        self._config = config
        self._display_enabled = display_enabled
        self.mode = "pulse"
        self._build_ui()
        self.load_from_config()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        card = Card("오디오 설정")
        layout.addWidget(card)

        self.choice_mode = TileGrid([(name, mode) for mode, name in AUDIO_MODES])
        for mode, text in _MODE_TOOLTIPS.items():
            self.choice_mode.set_item_tooltip(mode, text)
        self.choice_mode.currentIndexChanged.connect(self._on_mode_chosen)
        card.body.addWidget(self.choice_mode)

        chart = QVBoxLayout()
        chart.setContentsMargins(0, 6, 0, 6)
        chart.setSpacing(3)
        self.spectrum_widget = SpectrumWidget(n_bands=16)
        chart.addWidget(self.spectrum_widget)
        ends = QHBoxLayout()
        ends.addWidget(set_role(QLabel("저음"), "hint"))
        ends.addStretch()
        ends.addWidget(set_role(QLabel("고음"), "hint"))
        chart.addLayout(ends)
        card.body.addLayout(chart)

        self.min_brightness = SliderRow("최소 밝기", 0, 100, 5)
        self.bass_sens = SliderRow("감도", 10, 300, 100)
        self.mid_sens = SliderRow("중음 감도", 10, 300, 100)
        self.high_sens = SliderRow("고음 감도", 10, 300, 100)
        self.wave_speed = SliderRow("Wave 속도", 0, 100, 50)
        self.attack = SliderRow("Attack", 0, 100, 50)
        self.attack.setToolTip("클수록 빠르게 밝아집니다.")
        self.release = SliderRow("Release", 0, 100, 50)
        self.release.setToolTip("클수록 천천히 어두워집니다.")
        self._sliders = {
            "min_brightness": self.min_brightness,
            "bass_sens": self.bass_sens,
            "mid_sens": self.mid_sens,
            "high_sens": self.high_sens,
            "wave_speed": self.wave_speed,
            "attack": self.attack,
            "release": self.release,
        }
        for row in self._sliders.values():
            row.valueChanged.connect(lambda _value: self.params_changed.emit())
            card.body.addWidget(row)

        self._zone_box = QWidget()
        zones = QVBoxLayout(self._zone_box)
        zones.setContentsMargins(0, 8, 0, 0)
        zones.setSpacing(8)
        zones.addWidget(set_role(QLabel("대역 비율"), "strong"))
        self.zone_balance = ZoneBalanceWidget()
        self.zone_balance.zone_changed.connect(lambda *_: self.params_changed.emit())
        zones.addWidget(self.zone_balance)
        card.body.addWidget(self._zone_box)

    # ── Mode ──

    def _on_mode_chosen(self, _index):
        self.set_mode(self.choice_mode.currentData())
        self.audio_mode_changed.emit(self.mode)
        self.params_changed.emit()

    def set_mode(self, mode):
        if mode != self.mode:
            self._save_mode_params(self.mode)
            self.mode = mode
            self._load_mode_params(mode)
        self.choice_mode.set_data(mode)
        self._show_used_rows()

    def _show_used_rows(self):
        uses_all_bands = self.mode not in _BASS_ONLY_MODES
        self.bass_sens.label.setText("저음 감도" if uses_all_bands else "감도")
        self.mid_sens.setVisible(uses_all_bands)
        self.high_sens.setVisible(uses_all_bands)
        self.wave_speed.setVisible(self.mode == "wave")
        self._zone_box.setVisible(self.mode in _BANDED_MODES)

    def _show_flowing_available(self):
        self.choice_mode.set_item_enabled("flowing", self._display_enabled)
        self.choice_mode.set_item_tooltip(
            "flowing", _MODE_TOOLTIPS["flowing"] if self._display_enabled else "화면 미러링을 켜야 사용할 수 있습니다.")

    def set_display_enabled(self, enabled):
        self._display_enabled = enabled
        self._show_flowing_available()
        if not enabled and self.mode == "flowing":
            self.choice_mode.setCurrentIndex(0)

    def update_spectrum(self, values):
        self.spectrum_widget.set_values(values)

    # ── Values ──

    def _save_mode_params(self, mode):
        d = self._config.setdefault(f"audio_{mode}", {})
        for key, row in self._sliders.items():
            if key != "wave_speed" or mode == "wave":
                d[key] = row.value()
        d["zone_bass"], d["zone_mid"], d["zone_high"] = self.zone_balance.get_values()

    def _load_mode_params(self, mode):
        d = {**_AUDIO_DEFAULTS[mode], **self._config.get(f"audio_{mode}", {})}
        for key, row in self._sliders.items():
            if key in d:
                row.set_silently(d[key])
        self.zone_balance.set_values(d["zone_bass"], d["zone_mid"], d["zone_high"])

    def collect_params(self):
        return {
            "audio_mode": self.mode,
            "min_brightness": self.min_brightness.value() / 100.0,
            "bass_sensitivity": self.bass_sens.value() / 100.0,
            "mid_sensitivity": self.mid_sens.value() / 100.0,
            "high_sensitivity": self.high_sens.value() / 100.0,
            "attack": self.attack.value() / 100.0,
            "release": self.release.value() / 100.0,
            "zone_weights": self.zone_balance.get_values(),
            "wave_speed": wave_speed_from_slider(self.wave_speed.value()),
        }

    _PRESET_KEYS = {
        "min_brightness": "min_brightness",
        "bass_sensitivity": "bass_sens",
        "mid_sensitivity": "mid_sens",
        "high_sensitivity": "high_sens",
        "attack": "attack",
        "release": "release",
        "wave_speed": "wave_speed",
    }

    def collect_for_preset(self):
        return {
            "audio_mode": self.mode,
            "zone_weights": list(self.zone_balance.get_values()),
            **{key: self._sliders[name].value() for key, name in self._PRESET_KEYS.items()},
        }

    def apply_from_preset(self, data):
        if data.get("audio_mode") in _MODE_KEYS:
            self.set_mode(data["audio_mode"])
        for key, name in self._PRESET_KEYS.items():
            if key in data:
                self._sliders[name].set_silently(data[key])
        if "zone_weights" in data:
            self.zone_balance.set_values(*data["zone_weights"])

    def apply_to_config(self):
        self._save_mode_params(self.mode)
        state = self._config.setdefault("options", {}).setdefault("audio_state", {})
        state["sub_mode"] = self.mode
        state["min_brightness"] = self.min_brightness.value()

    def load_from_config(self):
        mode = self._config.get("options", {}).get("audio_state", {}).get("sub_mode", "pulse")
        if mode not in _MODE_KEYS or (mode == "flowing" and not self._display_enabled):
            mode = "pulse"
        self.mode = mode
        self._load_mode_params(mode)
        self.choice_mode.set_data(mode)
        self._show_flowing_available()
        self._show_used_rows()
