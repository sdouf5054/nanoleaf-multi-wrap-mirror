"""Settings for LEDs that follow the screen or the album art.

DisplayMirrorSection(config)
    collect_params() -> dict of EngineParams fields
    collect_for_preset(), apply_from_preset(data): slider positions as shown
    apply_to_config(), load_from_config(): config["mirror"]
    get_layout_params() -> arguments of EngineController.update_layout_params()
    set_effect(effect), set_media_active(active), show_media(info, thumbnail, decision, state)
    update_flow_palette(colors, ratios)
    Signals: params_changed(), color_effect_changed(effect), layout_params_changed(),
        zone_count_changed(), refresh_media_requested(), media_source_changed()

describe_source(decision, state, override) -> what the LEDs show while media is on
"""

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from core.engine_utils import COLOR_EFFECT_FLOWING, COLOR_EFFECT_STATIC, N_ZONES_PER_LED
from ui.panels.effect_controls import GRADIENT, EffectControls
from ui.widgets.flow_palette_preview import FlowPalettePreview
from ui.widgets.form import Card, ChoiceRow, SliderRow, ToggleRow, button, form_row, hint, set_role

_ZONES = [
    ("LED별", N_ZONES_PER_LED),
    ("1구역 (화면 전체)", 1),
    ("2구역 (상/하)", 2),
    ("4구역 (4분할)", 4),
    ("8구역", 8),
    ("16구역", 16),
    ("32구역", 32),
]
_SOURCES = [("자동", "auto"), ("앨범아트 고정", "media"), ("화면 고정", "mirror")]
_SIDES = [("top", "위"), ("bottom", "아래"), ("left", "왼쪽"), ("right", "오른쪽")]
_THUMBNAIL = 52


def describe_source(decision, state, override="auto"):
    """decision, state: from MediaSourceDetector; override: "auto", "media" or "mirror" """
    if override != "auto":
        return "앨범아트 사용 중 (고정)" if override == "media" else "화면 사용 중 (고정)"
    if state == "audio_idle":
        return "화면 사용 중 (무음)"
    source = "앨범아트" if decision == "media" else "화면"
    return f"{source} (판별 중)" if state == "phase1" else f"{source} 사용 중"


def thumbnail_pixmap(frame, size, ratio):
    """frame: (h, w, 3) RGB uint8; size: longest side in points; ratio: pixels per point"""
    height, width = frame.shape[:2]
    image = QImage(frame.tobytes(), width, height, 3 * width, QImage.Format.Format_RGB888)
    pixmap = QPixmap.fromImage(image).scaled(
        round(size * ratio), round(size * ratio),
        Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def _select(combo, data):
    with QSignalBlocker(combo):
        combo.setCurrentIndex(max(0, combo.findData(data)))


class DisplayMirrorSection(QWidget):
    params_changed = Signal()
    color_effect_changed = Signal(str)
    layout_params_changed = Signal()
    zone_count_changed = Signal()
    refresh_media_requested = Signal()
    media_source_changed = Signal()

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self._config = config
        self._media_active = False
        self._media_toggle_count = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self._build_media_card(layout)
        self._build_color_card(layout)
        self.load_from_config()

    def _build_media_card(self, layout):
        self._media_card = Card("미디어")
        self._media_card.header.addWidget(button("새로고침", "link", self.refresh_media_requested.emit))

        row = QHBoxLayout()
        row.setSpacing(12)
        self.lbl_thumbnail = QLabel("♪")
        self.lbl_thumbnail.setObjectName("thumbnail")
        self.lbl_thumbnail.setFixedSize(_THUMBNAIL, _THUMBNAIL)
        self.lbl_thumbnail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.lbl_thumbnail)
        lines = QVBoxLayout()
        lines.setSpacing(2)
        self.lbl_song = set_role(QLabel(), "strong")
        self.lbl_song.setWordWrap(True)
        self.lbl_source = hint("")
        lines.addWidget(self.lbl_song)
        lines.addWidget(self.lbl_source)
        row.addLayout(lines, 1)
        self._media_card.body.addLayout(row)

        self.combo_media_source = QComboBox()
        self.combo_media_source.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for text, key in _SOURCES:
            self.combo_media_source.addItem(text, key)
        self.combo_media_source.currentIndexChanged.connect(self._on_source_changed)
        self.btn_swap_source = button("전환", on_click=self.swap_source)
        self.btn_swap_source.setToolTip(
            "자동 판별이 틀렸을 때 이번 곡만 소스를 전환합니다.\n다음 곡부터는 다시 자동으로 판별합니다.")
        source_row = form_row("소스", self.combo_media_source, stretch=True)
        source_row.columns.addWidget(self.btn_swap_source)
        self._media_card.body.addWidget(source_row)
        layout.addWidget(self._media_card)

    def _build_color_card(self, layout):
        card = Card("미러링 설정")
        layout.addWidget(card)

        self.effects = EffectControls([
            ("기본", COLOR_EFFECT_STATIC), ("그라데이션", GRADIENT), ("Flowing", COLOR_EFFECT_FLOWING)])
        self.effects.choice.set_item_tooltip(
            COLOR_EFFECT_FLOWING, "화면에서 추출한 색이 LED를 따라 흐릅니다.\n오디오를 켜면 소리에도 반응합니다.")
        self.effects.effect_changed.connect(self._on_effect_changed)
        self.effects.changed.connect(self.params_changed)
        card.body.addWidget(self.effects)

        self._flow_box = QWidget()
        flow = QVBoxLayout(self._flow_box)
        flow.setContentsMargins(0, 0, 0, 0)
        flow.setSpacing(8)
        self.slider_flow_interval = SliderRow("갱신 주기", 1, 10, 3, "{:.1f}초", scale=10)
        self.slider_flow_speed = SliderRow("흐름 속도", 0, 100, 50)
        self.slider_flow_glitter = SliderRow("반짝임", 0, 100, 0)
        self.slider_flow_glitter.setToolTip("물에 비친 햇빛처럼 빛줄기 안에서 작은 점들이 반짝입니다.\n0이면 반짝이지 않습니다.")
        self.flow_palette = FlowPalettePreview()
        flow.addWidget(self.slider_flow_interval)
        flow.addWidget(self.slider_flow_speed)
        flow.addWidget(self.slider_flow_glitter)
        flow.addWidget(form_row("현재 팔레트", self.flow_palette, stretch=True))
        card.body.addWidget(self._flow_box)

        self._sampling_box = QWidget()
        sampling = QVBoxLayout(self._sampling_box)
        sampling.setContentsMargins(0, 0, 0, 0)
        sampling.setSpacing(8)
        self.combo_zone_count = QComboBox()
        for text, count in _ZONES:
            self.combo_zone_count.addItem(text, count)
        self.combo_zone_count.currentIndexChanged.connect(self._on_zone_count_changed)
        sampling.addWidget(form_row("구역", self.combo_zone_count))
        self.choice_extract = ChoiceRow([("평균", "average"), ("선명", "distinctive")])
        self.choice_extract.currentIndexChanged.connect(lambda _index: self.params_changed.emit())
        sampling.addWidget(form_row("색 추출", self.choice_extract, stretch=True))
        self.slider_smoothing = SliderRow("스무딩", 0, 95, 50)
        sampling.addWidget(self.slider_smoothing)
        card.body.addWidget(self._sampling_box)
        for row in (self.slider_flow_interval, self.slider_flow_speed, self.slider_flow_glitter,
                    self.slider_smoothing):
            row.valueChanged.connect(lambda _value: self.params_changed.emit())

        self.btn_advanced = button("▸ 고급 설정", "link", self._toggle_advanced)
        card.body.addWidget(self.btn_advanced)
        self._advanced_box = QWidget()
        advanced = QVBoxLayout(self._advanced_box)
        advanced.setContentsMargins(0, 0, 0, 0)
        advanced.setSpacing(8)
        self.toggle_black_bars = ToggleRow("영화의 검은 띠 무시", "위아래나 양옆에 검은 띠가 있으면 영상 부분의 색만 씁니다")
        self.toggle_black_bars.switch.toggled.connect(lambda _on: self.params_changed.emit())
        advanced.addWidget(self.toggle_black_bars)
        self._decay, self._penalty = self._add_reach_sliders(advanced)
        self.toggle_per_side = ToggleRow("변마다 개별 설정")
        self.toggle_per_side.switch.toggled.connect(self._on_per_side_toggled)
        advanced.addWidget(self.toggle_per_side)
        self._per_side_box = QWidget()
        per_side = QVBoxLayout(self._per_side_box)
        per_side.setContentsMargins(0, 0, 0, 0)
        per_side.setSpacing(8)
        self._side_decay, self._side_penalty = {}, {}
        for side, name in _SIDES:
            per_side.addWidget(set_role(QLabel(name), "strong"))
            self._side_decay[side], self._side_penalty[side] = self._add_reach_sliders(per_side)
        advanced.addWidget(self._per_side_box)
        card.body.addWidget(self._advanced_box)
        self._advanced_box.hide()

    def _add_reach_sliders(self, layout):
        decay = SliderRow("감지 범위", 0.05, 1.0, 0.3, "{:.2f}", scale=100)
        decay.setToolTip("LED 하나가 감지하는 화면 범위입니다.")
        penalty = SliderRow("가장자리 집중", 1.0, 10.0, 5.0, "{:.2f}", scale=100)
        penalty.setToolTip("클수록 LED에 가까운 가장자리 색만 반영합니다.")
        for row in (decay, penalty):
            row.valueChanged.connect(lambda _value: self.layout_params_changed.emit())
            layout.addWidget(row)
        return decay, penalty

    # ── Events ──

    def _on_effect_changed(self, effect):
        self._show_used_rows()
        self.color_effect_changed.emit(effect)

    def _show_used_rows(self):
        is_flowing = self.effects.effect() == COLOR_EFFECT_FLOWING
        self._flow_box.setVisible(is_flowing)
        self._sampling_box.setVisible(not is_flowing)

    def _on_zone_count_changed(self, _index):
        self.zone_count_changed.emit()
        self.params_changed.emit()

    def _on_source_changed(self, _index):
        self._show_source_choice()
        self.params_changed.emit()

    def _show_source_choice(self):
        override = self.combo_media_source.currentData()
        self.btn_swap_source.setEnabled(override == "auto")
        if override != "auto":
            self.lbl_source.setText(describe_source(None, None, override))
        self.media_source_changed.emit()

    def swap_source(self):
        if self.combo_media_source.currentData() == "auto":
            self._media_toggle_count += 1
            self.params_changed.emit()
            self.media_source_changed.emit()

    def _toggle_advanced(self):
        show = self._advanced_box.isHidden()
        self._advanced_box.setVisible(show)
        self.btn_advanced.setText("▾ 고급 설정" if show else "▸ 고급 설정")

    def _on_per_side_toggled(self, checked):
        self._show_per_side(checked)
        self.layout_params_changed.emit()

    def _show_per_side(self, per_side):
        self._per_side_box.setVisible(per_side)
        self._decay.setVisible(not per_side)
        self._penalty.setVisible(not per_side)

    # ── Called by ControlTab ──

    def set_effect(self, effect):
        """Without signals."""
        self.effects.set_effect(effect)
        self._show_used_rows()

    def set_media_source(self, override):
        """Like a choice by the user."""
        self.combo_media_source.setCurrentIndex(self.combo_media_source.findData(override))

    def set_media_active(self, active):
        if active and not self._media_active:
            self.show_media(None, None)
        self._media_active = active
        self._media_card.setVisible(active)

    def show_media(self, info, thumbnail, decision=None, state=None):
        """info: {"title", "artist"} or None; decision, state: from MediaSourceDetector"""
        title = (info or {}).get("title", "")
        artist = (info or {}).get("artist", "")
        self.lbl_song.setText(" — ".join(t for t in (artist, title) if t) if title else "재생 중인 미디어 없음")
        override = self.combo_media_source.currentData()
        if title and decision:
            self.lbl_source.setText(describe_source(decision, state, override))
        elif override == "auto":
            self.lbl_source.setText("재생 대기 중")
        if thumbnail is None:
            self.lbl_thumbnail.setText("♪")
        else:
            self.lbl_thumbnail.setPixmap(
                thumbnail_pixmap(thumbnail, _THUMBNAIL, self.lbl_thumbnail.devicePixelRatioF()))

    def update_flow_palette(self, colors, ratios=None):
        self.flow_palette.set_colors(colors, ratios)

    # ── Values ──

    def _per_side(self, rows):
        if not self.toggle_per_side.switch.isChecked():
            return {}
        return {side: row.value() for side, row in rows.items()}

    def get_layout_params(self):
        return {
            "decay_radius": self._decay.value(),
            "parallel_penalty": self._penalty.value(),
            "decay_per_side": self._per_side(self._side_decay),
            "penalty_per_side": self._per_side(self._side_penalty),
        }

    def collect_params(self):
        params = {
            "smoothing_factor": self.slider_smoothing.value() / 100.0,
            "mirror_n_zones": self.combo_zone_count.currentData(),
            "color_extract_mode": self.choice_extract.currentData(),
            "ignore_black_bars": self.toggle_black_bars.switch.isChecked(),
            "flowing_interval": self.slider_flow_interval.value(),
            "flowing_speed": 0.02 + self.slider_flow_speed.value() / 100.0 * 0.18,
            "flowing_glitter": self.slider_flow_glitter.value() / 100.0,
            **self.effects.engine_params(),
        }
        if self._media_active:
            params["media_source_override"] = self.combo_media_source.currentData()
            params["media_decision_toggle_count"] = self._media_toggle_count
        return params

    def collect_for_preset(self):
        speed, hue, sv = self.effects.values()
        return {
            "smoothing_factor": self.slider_smoothing.value(),
            "mirror_n_zones": self.combo_zone_count.currentData(),
            "color_extract_mode": self.choice_extract.currentData(),
            "mirror_color_effect": self.effects.effect(),
            "mirror_gradient_speed": speed,
            "mirror_gradient_hue": hue,
            "mirror_gradient_sv": sv,
            "media_source_override": self.combo_media_source.currentData(),
            "flowing_interval": self.slider_flow_interval.slider.value(),
            "flowing_speed": self.slider_flow_speed.value(),
            "flowing_glitter": self.slider_flow_glitter.value(),
        }

    def apply_from_preset(self, data):
        if "smoothing_factor" in data:
            self.slider_smoothing.set_silently(data["smoothing_factor"])
        if "mirror_n_zones" in data:
            _select(self.combo_zone_count, data["mirror_n_zones"])
        if "color_extract_mode" in data:
            self.choice_extract.set_data(data["color_extract_mode"])
        if "mirror_color_effect" in data:
            self.set_effect(data["mirror_color_effect"])
        self.effects.set_values(
            data.get("mirror_gradient_speed"), data.get("mirror_gradient_hue"), data.get("mirror_gradient_sv"))
        if "media_source_override" in data:
            _select(self.combo_media_source, data["media_source_override"])
            self._show_source_choice()
        if "flowing_interval" in data:
            self.slider_flow_interval.set_silently(data["flowing_interval"] / 10)
        if "flowing_speed" in data:
            self.slider_flow_speed.set_silently(data["flowing_speed"])
        if "flowing_glitter" in data:
            self.slider_flow_glitter.set_silently(data["flowing_glitter"])

    def apply_to_config(self):
        m = self._config.setdefault("mirror", {})
        m["smoothing_factor"] = self.slider_smoothing.value() / 100.0
        m["zone_count"] = self.combo_zone_count.currentData()
        m["color_extract_mode"] = self.choice_extract.currentData()
        m["ignore_black_bars"] = self.toggle_black_bars.switch.isChecked()
        layout = self.get_layout_params()
        m["decay_radius"] = layout["decay_radius"]
        m["parallel_penalty"] = layout["parallel_penalty"]
        m["decay_radius_per_side"] = layout["decay_per_side"]
        m["parallel_penalty_per_side"] = layout["penalty_per_side"]
        m["color_effect"] = self.effects.effect()
        m["gradient_speed"], m["gradient_hue"], m["gradient_sv"] = self.effects.values()
        m["media_source_override"] = self.combo_media_source.currentData()
        m["flowing_interval"] = self.slider_flow_interval.slider.value()      # in 0.1 s
        m["flowing_speed"] = self.slider_flow_speed.value()
        m["flowing_glitter"] = self.slider_flow_glitter.value()

    def load_from_config(self):
        m = self._config.get("mirror", {})
        # Settings of versions that kept these values with the audio state
        old = self._config.get("options", {}).get("audio_state", {})

        self.slider_smoothing.set_silently(m.get("smoothing_factor", 0.5) * 100)
        _select(self.combo_zone_count, m.get("zone_count", N_ZONES_PER_LED))
        self.choice_extract.set_data(m.get("color_extract_mode", "average"))
        with QSignalBlocker(self.toggle_black_bars.switch):
            self.toggle_black_bars.switch.setChecked(m.get("ignore_black_bars", True))

        decay, penalty = m.get("decay_radius", 0.3), m.get("parallel_penalty", 5.0)
        self._decay.set_silently(decay)
        self._penalty.set_silently(penalty)
        side_decay, side_penalty = m.get("decay_radius_per_side", {}), m.get("parallel_penalty_per_side", {})
        for side, _ in _SIDES:
            self._side_decay[side].set_silently(side_decay.get(side, decay))
            self._side_penalty[side].set_silently(side_penalty.get(side, penalty))
        per_side = bool(side_decay or side_penalty)
        with QSignalBlocker(self.toggle_per_side.switch):
            self.toggle_per_side.switch.setChecked(per_side)
        self._show_per_side(per_side)

        self.set_effect(m.get("color_effect") or old.get("color_effect", COLOR_EFFECT_STATIC))
        self.effects.set_values(
            m.get("gradient_speed", old.get("gradient_speed", 50)),
            m.get("gradient_hue", old.get("gradient_hue", 40)),
            m.get("gradient_sv", old.get("gradient_sv", 50)))
        _select(self.combo_media_source, m.get("media_source_override", "auto"))
        self._show_source_choice()
        self.slider_flow_interval.set_silently(m.get("flowing_interval", old.get("flowing_interval", 30)) / 10)
        self.slider_flow_speed.set_silently(m.get("flowing_speed", old.get("flowing_speed", 50)))
        self.slider_flow_glitter.set_silently(m.get("flowing_glitter", 0))
