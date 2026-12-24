"""Mini window that stays on top. It only shows and sends; CompactBridge connects it to ControlTab.

CompactWindow(config)
    monitor_preview, update_preview_colors(colors)
    show_sources(display, audio, media, running), show_presets(names, current, default)
    show_settings(brightness, mirror_effect, color, effect, speed, audio_mode)
    show_media(info, thumbnail, source_text, source): source is "media", "mirror" or None
    show_energy(bass, mid, high)
    Signals: shown(), expand_requested(); the others are named after the
        control and carry its value
"""

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from core.audio_engine import HAS_AUDIO
from core.engine_utils import (
    COLOR_EFFECT_FLOWING, COLOR_EFFECT_GRADIENT_CCW, COLOR_EFFECT_GRADIENT_CW,
    COLOR_EFFECT_RAINBOW_TIME, COLOR_EFFECT_STATIC,
)
from core.media_session import HAS_MEDIA_SESSION
from ui.panels.audio_reactive_section import AUDIO_MODES
from ui.panels.display_color_section import COLOR_PRESETS
from ui.panels.display_mirror_section import thumbnail_pixmap
from ui.widgets.compact_energy_bar import CompactEnergyBar
from ui.widgets.form import SliderRow, button, form_row, set_property, set_role
from ui.widgets.monitor_preview import MonitorPreview
from ui.widgets.toggle_switch import ToggleSwitch

CUSTOM_COLOR = "custom"
_GRADIENTS = [("그라데이션 (시계)", COLOR_EFFECT_GRADIENT_CW), ("그라데이션 (반시계)", COLOR_EFFECT_GRADIENT_CCW)]
_MIRROR_EFFECTS = [("그대로", COLOR_EFFECT_STATIC), *_GRADIENTS, ("흐름", COLOR_EFFECT_FLOWING)]
_COLOR_EFFECTS = [("고정", COLOR_EFFECT_STATIC), *_GRADIENTS, ("무지개 순환", COLOR_EFFECT_RAINBOW_TIME)]
_WIDTH = 340
_THUMBNAIL = 40


def _combo(items, signal):
    """items: [(text, data)]; signal: gets the data of the user's choice"""
    combo = QComboBox()
    for text, data in items:
        combo.addItem(text, data)
    combo.activated.connect(lambda index: signal.emit(combo.itemData(index)))
    return combo


class _ClickablePreview(MonitorPreview):
    double_clicked = Signal()

    def mouseDoubleClickEvent(self, _event):
        self.double_clicked.emit()


class CompactWindow(QWidget):
    shown = Signal()
    expand_requested = Signal()
    start_clicked = Signal()
    display_toggled = Signal(bool)
    audio_toggled = Signal(bool)
    media_toggled = Signal(bool)
    brightness_changed = Signal(object)
    preset_chosen = Signal(str)
    default_clicked = Signal()
    mirror_effect_chosen = Signal(str)
    color_chosen = Signal(object)
    effect_chosen = Signal(str)
    speed_changed = Signal(object)
    audio_mode_chosen = Signal(str)
    source_clicked = Signal()
    media_refresh_clicked = Signal()

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.CustomizeWindowHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setWindowTitle("Nanoleaf")
        self.setObjectName("window")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedWidth(_WIDTH)
        self._build_ui(config)

    # ── Build ──

    def _build_ui(self, config):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        self.monitor_preview = _ClickablePreview(config)
        self.monitor_preview.setFixedHeight(132)
        self.monitor_preview.setToolTip("두 번 누르면 큰 창이 열립니다")
        self.monitor_preview.double_clicked.connect(self.expand_requested)
        root.addWidget(self.monitor_preview)
        root.addLayout(self._build_start_row())
        root.addLayout(self._build_sources())

        self.slider_brightness = SliderRow("밝기", 0, 100, 100)
        self.slider_brightness.valueChanged.connect(self.brightness_changed)
        root.addWidget(self.slider_brightness)

        self.combo_mirror_effect = _combo(_MIRROR_EFFECTS, self.mirror_effect_chosen)
        self._mirror_row = form_row("화면 효과", self.combo_mirror_effect, stretch=True)
        root.addWidget(self._mirror_row)

        self._color_box = QWidget()
        colors = QVBoxLayout(self._color_box)
        colors.setContentsMargins(0, 0, 0, 0)
        colors.setSpacing(10)
        self.combo_color = _combo([*COLOR_PRESETS, ("다른 색…", CUSTOM_COLOR)], self.color_chosen)
        colors.addWidget(form_row("색", self.combo_color, stretch=True))
        self.combo_effect = _combo(_COLOR_EFFECTS, self.effect_chosen)
        colors.addWidget(form_row("색 효과", self.combo_effect, stretch=True))
        self.slider_speed = SliderRow("속도", 0, 100, 50)
        self.slider_speed.valueChanged.connect(self.speed_changed)
        colors.addWidget(self.slider_speed)
        root.addWidget(self._color_box)

        self._audio_box = QWidget()
        audio = QVBoxLayout(self._audio_box)
        audio.setContentsMargins(0, 0, 0, 0)
        audio.setSpacing(6)
        self.combo_audio_mode = _combo([(name, mode) for mode, name, _ in AUDIO_MODES], self.audio_mode_chosen)
        audio.addWidget(form_row("소리 모드", self.combo_audio_mode, stretch=True))
        self.energy_bar = CompactEnergyBar()
        audio.addWidget(self.energy_bar)
        root.addWidget(self._audio_box)

        root.addWidget(self._build_media_row())
        root.addStretch()

    def _build_start_row(self):
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_start = button("시작", "primary", self.start_clicked.emit)
        self.btn_start.setFixedWidth(64)
        row.addWidget(self.btn_start)
        self.combo_preset = _combo([], self.preset_chosen)
        self.combo_preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo_preset.setAccessibleName("프리셋")
        row.addWidget(self.combo_preset, 1)
        self.btn_default = QToolButton()
        self.btn_default.setToolTip("앱을 켤 때 이 프리셋으로 시작")
        self.btn_default.clicked.connect(lambda: self.default_clicked.emit())
        row.addWidget(self.btn_default)
        expand = QToolButton()
        expand.setText("↗")
        expand.setToolTip("큰 창 열기")
        expand.setAccessibleName("큰 창 열기")
        expand.clicked.connect(lambda: self.expand_requested.emit())
        row.addWidget(expand)
        return row

    def _build_sources(self):
        row = QHBoxLayout()
        row.setSpacing(6)
        self._switches = []
        for name, signal in (("화면", self.display_toggled), ("소리", self.audio_toggled),
                             ("미디어", self.media_toggled)):
            tile = QFrame()
            tile.setObjectName("card")
            column = QVBoxLayout(tile)
            column.setContentsMargins(10, 7, 10, 7)
            column.setSpacing(4)
            column.addWidget(set_role(QLabel(name), "strong"))
            switch = ToggleSwitch()
            switch.setAccessibleName(name)
            switch.toggled.connect(signal)
            column.addWidget(switch)
            row.addWidget(tile, 1)
            self._switches.append(switch)
        self.toggle_display, self.toggle_audio, self.toggle_media = self._switches
        self.toggle_audio.setEnabled(HAS_AUDIO)
        return row

    def _build_media_row(self):
        self._media_box = QWidget()
        row = QHBoxLayout(self._media_box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.lbl_thumbnail = QLabel("♪")
        self.lbl_thumbnail.setObjectName("thumbnail")
        self.lbl_thumbnail.setFixedSize(_THUMBNAIL, _THUMBNAIL)
        self.lbl_thumbnail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.lbl_thumbnail)
        lines = QVBoxLayout()
        lines.setSpacing(1)
        self.lbl_song = set_role(QLabel(), "strong")
        self.lbl_source = set_role(QLabel(), "hint")
        lines.addWidget(self.lbl_song)
        lines.addWidget(self.lbl_source)
        row.addLayout(lines, 1)
        self.btn_source = button("화면으로", on_click=self.source_clicked.emit)
        self.btn_source.setToolTip("이번 곡의 색을 얻는 곳을 바꿉니다")
        row.addWidget(self.btn_source)
        refresh = QToolButton()
        refresh.setText("↻")
        refresh.setToolTip("미디어 새로 읽기")
        refresh.setAccessibleName("미디어 새로 읽기")
        refresh.clicked.connect(lambda: self.media_refresh_clicked.emit())
        row.addWidget(refresh)
        return self._media_box

    # ── Called by CompactBridge ──

    def show_sources(self, display, audio, media, running):
        for switch, on in zip(self._switches, (display, audio, media)):
            with QSignalBlocker(switch):
                switch.setChecked(on)
            switch.update()
        self.toggle_media.setEnabled(display and HAS_MEDIA_SESSION)
        self._mirror_row.setVisible(display)
        self._color_box.setVisible(not display)
        self._audio_box.setVisible(audio)
        self._media_box.setVisible(display and media)
        flowing = self.combo_audio_mode.findData("flowing")
        self.combo_audio_mode.model().item(flowing).setEnabled(display)
        self.btn_start.setText("중지" if running else "시작")
        set_property(self.btn_start, "kind", "dark" if running else "primary")
        QTimer.singleShot(0, self._fit_height)

    def _fit_height(self):
        self.resize(self.width(), self.sizeHint().height())

    def show_settings(self, brightness, mirror_effect, color, effect, speed, audio_mode):
        """color: RGB, or None for the rainbow"""
        self.slider_brightness.set_silently(brightness)
        self.slider_speed.set_silently(speed)
        self.slider_speed.setVisible(effect != COLOR_EFFECT_STATIC)
        color_index = next((i for i, (_, rgb) in enumerate(COLOR_PRESETS) if rgb == color), len(COLOR_PRESETS))
        self.combo_color.setCurrentIndex(color_index)
        for combo, data in ((self.combo_mirror_effect, mirror_effect), (self.combo_effect, effect),
                            (self.combo_audio_mode, audio_mode)):
            combo.setCurrentIndex(combo.findData(data))

    def show_presets(self, names, current, default):
        self.combo_preset.clear()
        for name in names:
            self.combo_preset.addItem(name, name)
        self.combo_preset.setPlaceholderText("프리셋" if names else "저장한 프리셋 없음")
        self.combo_preset.setCurrentIndex(self.combo_preset.findData(current))
        is_default = current is not None and current == default
        self.btn_default.setText("★" if is_default else "☆")
        self.btn_default.setAccessibleName("시작할 때 적용 안 함" if is_default else "시작할 때 적용")
        self.btn_default.setEnabled(current is not None)

    def show_media(self, info, thumbnail, source_text, source):
        title = (info or {}).get("title", "")
        artist = (info or {}).get("artist", "")
        text = " — ".join(t for t in (artist, title) if t) if title else "재생 중인 미디어 없음"
        room = _WIDTH - 210
        self.lbl_song.setText(self.lbl_song.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, room))
        self.lbl_song.setToolTip(text)
        self.lbl_source.setText(source_text)
        self.btn_source.setText("앨범아트로" if source == "mirror" else "화면으로")
        self.btn_source.setEnabled(source is not None)
        if thumbnail is None:
            self.lbl_thumbnail.setText("♪")
        else:
            self.lbl_thumbnail.setPixmap(
                thumbnail_pixmap(thumbnail, _THUMBNAIL, self.lbl_thumbnail.devicePixelRatioF()))

    def show_energy(self, bass, mid, high):
        if self.energy_bar.isVisible():
            self.energy_bar.set_values(bass, mid, high)

    def update_preview_colors(self, colors):
        if self.monitor_preview.isVisible():
            self.monitor_preview.set_colors(colors)

    def showEvent(self, event):
        super().showEvent(event)
        self.shown.emit()
