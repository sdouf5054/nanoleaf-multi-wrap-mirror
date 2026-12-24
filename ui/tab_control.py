"""Main page: live preview, on/off, the sources of the colours and their settings; also the preset logic.

ControlTab(config, engine_ctrl)
    preset_list: list view that MainWindow puts into the sidebar
    display_enabled, audio_enabled, media_enabled, is_running, current_preset_name
    select_preset_by_name(name) -> False if it does not exist
    cycle_audio_mode(): next sound mode, off after the last one
    build_engine_params() -> EngineParams
    restart_engine(): if it is running
    sync_config(): writes the state of the page to config
    set_running_state(running), set_paused(paused), update_fps/status/spectrum/preview_colors(...)
    Signals: request_engine_start(), request_engine_stop(), request_engine_pause(),
        request_engine_restart(), config_applied() (config has to be saved),
        state_changed(): anything the mini window shows as well has changed,
        state_text_changed(title, detail), presets_changed()

Side effect: reads and writes the preset files.
"""

import time

from PySide6.QtCore import QSignalBlocker, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from core.audio_engine import HAS_AUDIO
from core.engine_utils import COLOR_EFFECT_FLOWING, COLOR_EFFECT_STATIC
from core.media_session import HAS_MEDIA_SESSION
from core.platform import IS_MACOS
from core.preset import (
    collect_preset_data, delete_preset, list_presets, load_preset, preset_differs, preset_exists, save_preset,
)
from ui.dialogs import input_text, msg_question
from ui.engine_params_builder import EngineParamsBuilder
from ui.panels.audio_reactive_section import AUDIO_MODES, AudioReactiveSection
from ui.panels.display_color_section import DisplayColorSection
from ui.panels.display_mirror_section import DisplayMirrorSection
from ui.panels.preset_list import PresetList
from ui.widgets.form import Card, SliderRow, ToggleRow, button, rule, scroll_page, set_property
from ui.widgets.monitor_preview import MonitorPreview

_SETTINGS_WIDTH = 364


class ControlTab(QWidget):
    request_engine_start = Signal()
    request_engine_stop = Signal()
    request_engine_pause = Signal()
    request_engine_restart = Signal()
    config_applied = Signal()
    state_changed = Signal()
    state_text_changed = Signal(str, str)
    presets_changed = Signal()

    def __init__(self, config, engine_ctrl=None, parent=None):
        super().__init__(parent)
        self.config = config
        self._engine_ctrl = engine_ctrl
        self._params_builder = EngineParamsBuilder()
        self.is_running = False
        self._paused = False
        self._fps = 0
        self._status = ""
        self._song = ""

        opts = config.get("options", {})
        self.display_enabled = opts.get("default_display_enabled", False)
        # A source that is not available here would keep the engine from starting
        self.audio_enabled = opts.get("default_audio_enabled", False) and HAS_AUDIO
        self.media_enabled = opts.get("default_media_enabled", False) and HAS_MEDIA_SESSION
        self._media_before_display_off = False
        self.last_media_confirmed = None      # carried over to the next engine

        self.current_preset_name = None
        self._loaded_preset_data = None
        self._preset_modified = False

        self._build_ui()

        self._layout_debounce = QTimer(self)
        self._layout_debounce.setSingleShot(True)
        self._layout_debounce.setInterval(300)
        self._layout_debounce.timeout.connect(self._push_layout_params)

        self._media_timer = QTimer(self)
        self._media_timer.setInterval(3000)
        self._media_timer.timeout.connect(self.update_media)

        self._match_audio_mode_to_effect()
        self._restore_preset()
        self._show_sources()

    # ── Build ──

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 16, 8, 16)
        root.setSpacing(16)

        left = QVBoxLayout()
        left.setSpacing(12)
        self.monitor_preview = MonitorPreview(self.config)
        left.addWidget(self.monitor_preview, 1)
        left.addLayout(self._build_play_row())
        left.addWidget(self._build_sources())
        root.addLayout(left, 1)

        settings = QWidget()
        column = QVBoxLayout(settings)
        column.setContentsMargins(0, 0, 8, 0)
        column.setSpacing(12)
        self.section_mirror = DisplayMirrorSection(self.config)
        self.section_mirror.params_changed.connect(self._on_params_changed)
        self.section_mirror.color_effect_changed.connect(self._on_mirror_effect_changed)
        self.section_mirror.layout_params_changed.connect(self._on_layout_params_changed)
        self.section_mirror.zone_count_changed.connect(self.restart_engine)
        self.section_mirror.refresh_media_requested.connect(self.refresh_media)
        self.section_mirror.media_source_changed.connect(self._on_media_source_changed)
        self.section_color = DisplayColorSection(self.config)
        self.section_color.params_changed.connect(self._on_params_changed)
        self.section_audio = AudioReactiveSection(self.config, self.display_enabled)
        self.section_audio.audio_mode_changed.connect(self._on_audio_mode_changed)
        self.section_audio.params_changed.connect(self._on_params_changed)
        for section in (self.section_mirror, self.section_color, self.section_audio):
            column.addWidget(section)
        column.addStretch()
        page = scroll_page(settings)
        page.setFixedWidth(_SETTINGS_WIDTH)
        root.addWidget(page)

        self.preset_list = PresetList()
        self.preset_list.selected.connect(self.select_preset_by_name)
        self.preset_list.cleared.connect(self._on_preset_cleared)
        self.preset_list.new_requested.connect(self._on_preset_new)
        self.preset_list.overwrite_requested.connect(self._on_preset_overwrite)
        self.preset_list.revert_requested.connect(self._on_preset_revert)
        self.preset_list.default_requested.connect(self.toggle_default_preset)
        self.preset_list.delete_requested.connect(self._on_preset_delete)

    def _build_play_row(self):
        row = QHBoxLayout()
        row.setSpacing(12)
        self.btn_start = button("시작", "primary", self.toggle_engine)
        self.btn_start.setMinimumSize(100, 40)
        row.addWidget(self.btn_start)
        self.btn_pause = button("일시정지", on_click=self.request_engine_pause.emit)
        self.btn_pause.setMinimumHeight(40)
        self.btn_pause.hide()
        row.addWidget(self.btn_pause)
        brightness = self.config.get("mirror", {}).get("master_brightness", 1.0)
        self.slider_master_brightness = SliderRow("밝기", 0, 100, brightness * 100, compact=True)
        self.slider_master_brightness.valueChanged.connect(self._on_brightness_changed)
        row.addWidget(self.slider_master_brightness, 1)
        return row

    def _build_sources(self):
        card = Card()
        card.body.setContentsMargins(16, 4, 16, 4)
        card.body.setSpacing(0)
        self._row_display = ToggleRow("화면 미러링", "", self.display_enabled)
        self._row_audio = ToggleRow("오디오", "", self.audio_enabled)
        self._row_media = ToggleRow("미디어", "", self.media_enabled)
        for row in (self._row_display, self._row_audio, self._row_media):
            if row is not self._row_display:
                card.body.addWidget(rule())
            card.body.addWidget(row)
        self.toggle_display = self._row_display.switch
        self.toggle_audio = self._row_audio.switch
        self.toggle_media = self._row_media.switch
        self.toggle_display.toggled.connect(self._on_display_toggled)
        self.toggle_audio.toggled.connect(self._on_audio_toggled)
        self.toggle_media.toggled.connect(self._on_media_toggled)
        if not HAS_AUDIO:
            package = "pyobjc-framework-ScreenCaptureKit" if IS_MACOS else "PyAudioWPatch"
            self.toggle_audio.setEnabled(False)
            self._row_audio.set_hint(f"{package} 패키지가 필요합니다")
        return card

    # ── Sources ──

    def _show_sources(self):
        """Brings all widgets in line with the three sources."""
        for switch, enabled in ((self.toggle_display, self.display_enabled),
                                (self.toggle_audio, self.audio_enabled),
                                (self.toggle_media, self.media_enabled)):
            with QSignalBlocker(switch):
                switch.setChecked(enabled)
            switch.update()
        self.toggle_media.setEnabled(self.display_enabled and HAS_MEDIA_SESSION)
        if not HAS_MEDIA_SESSION:
            self._row_media.set_hint("winrt 패키지가 필요합니다")
        else:
            self._row_media.setToolTip("" if self.display_enabled else "화면 미러링을 켜야 사용할 수 있습니다")
        self.section_mirror.setVisible(self.display_enabled)
        self.section_color.setVisible(not self.display_enabled)
        self.section_audio.setVisible(self.audio_enabled)
        self.section_mirror.set_media_active(self.media_enabled and self.display_enabled)
        self._run_media_timer()
        self._show_state()
        self.state_changed.emit()

    def _on_display_toggled(self, checked):
        self.display_enabled = checked
        if checked:
            self.media_enabled = self._media_before_display_off and HAS_MEDIA_SESSION
        else:
            self._media_before_display_off = self.media_enabled
            self.media_enabled = False
        self.section_audio.set_display_enabled(checked)
        self._match_audio_mode_to_effect()
        self._on_sources_changed()

    def _on_audio_toggled(self, checked):
        self.audio_enabled = checked
        self._match_audio_mode_to_effect()
        self._on_sources_changed()

    def _on_media_toggled(self, checked):
        self.media_enabled = checked
        self._show_sources()
        self._on_params_changed()

    def _on_sources_changed(self):
        self._show_sources()
        self._check_preset_modified()
        self.restart_engine()

    def _match_audio_mode_to_effect(self):
        """With screen and sound on, "flowing" is a single effect of both sections."""
        if not (self.audio_enabled and self.display_enabled):
            return
        if self.section_mirror.effects.effect() == COLOR_EFFECT_FLOWING:
            self.section_audio.set_mode("flowing")
        elif self.section_audio.mode == "flowing":
            self.section_audio.set_mode("pulse")

    def _match_effect_to_audio_mode(self):
        flowing = self.section_audio.mode == "flowing"
        if flowing != (self.section_mirror.effects.effect() == COLOR_EFFECT_FLOWING):
            self.section_mirror.set_effect(COLOR_EFFECT_FLOWING if flowing else COLOR_EFFECT_STATIC)

    def set_mirror_effect(self, effect):
        """Like a choice by the user."""
        self.section_mirror.set_effect(effect)
        self._on_mirror_effect_changed(effect)
        self._on_params_changed()

    def _on_mirror_effect_changed(self, _effect):
        self._match_audio_mode_to_effect()

    def set_audio_mode(self, mode):
        """Like a choice by the user."""
        self.section_audio.set_mode(mode)
        self._on_audio_mode_changed(mode)
        self._on_params_changed()

    def _on_audio_mode_changed(self, _mode):
        self._match_effect_to_audio_mode()

    def cycle_audio_mode(self):
        modes = [mode for mode, _ in AUDIO_MODES if mode != "flowing" or self.display_enabled]
        if not self.audio_enabled:
            self.audio_enabled = True
            self.section_audio.set_mode(modes[0])
            self._match_effect_to_audio_mode()
            self._on_sources_changed()
        elif self.section_audio.mode == modes[-1]:
            self.audio_enabled = False
            self._on_sources_changed()
        else:
            self.set_audio_mode(modes[modes.index(self.section_audio.mode) + 1])

    # ── Changes while the engine runs ──

    def _on_params_changed(self):
        self._check_preset_modified()
        self._push_params()
        self.state_changed.emit()

    def _on_brightness_changed(self, value):
        self.config.setdefault("mirror", {})["master_brightness"] = value / 100.0
        self._on_params_changed()

    def _on_layout_params_changed(self):
        if self.is_running:
            self._layout_debounce.start()

    def _push_layout_params(self):
        if self._engine_ctrl:
            self._engine_ctrl.update_layout_params(**self.section_mirror.get_layout_params())

    def _push_params(self):
        if self.is_running and self._engine_ctrl:
            self._engine_ctrl.set_params(self.build_engine_params())

    def restart_engine(self):
        if not self.is_running:
            return
        self.sync_config()
        if self._engine_ctrl and self._engine_ctrl.engine:
            self.last_media_confirmed = self._engine_ctrl.engine.media_detector.last_confirmed
        self.request_engine_restart.emit()

    def build_engine_params(self):
        return self._params_builder.build(
            display_enabled=self.display_enabled,
            audio_enabled=self.audio_enabled,
            media_color_enabled=self.media_enabled,
            master_brightness=self.slider_master_brightness.value() / 100.0,
            display_params=self.section_mirror.collect_params() if self.display_enabled else None,
            color_params=None if self.display_enabled else self.section_color.collect_params(),
            audio_params=self.section_audio.collect_params() if self.audio_enabled else None,
        )

    def sync_config(self):
        self.section_color.apply_to_config()
        self.section_mirror.apply_to_config()
        self.section_audio.apply_to_config()

    # ── Presets ──

    def _default_preset(self):
        return self.config.get("options", {}).get("default_preset")

    def _show_presets(self):
        self.preset_list.show_presets(
            list_presets(), self.current_preset_name, self._default_preset(), self._preset_modified)
        self.presets_changed.emit()

    def _set_preset(self, name, data):
        self.current_preset_name = name
        self._loaded_preset_data = data
        self._preset_modified = False
        self._show_presets()

    def _restore_preset(self):
        """The default preset is applied; the last one is only compared with the current settings."""
        default = self._default_preset()
        if default and preset_exists(default):
            data = load_preset(default)
            if data:
                self._apply_preset(data)
            self._set_preset(default, data)
            return
        last = self.config.get("options", {}).get("last_preset")
        if last and preset_exists(last):
            self._set_preset(last, load_preset(last))
            self._check_preset_modified()
        else:
            self._show_presets()

    def select_preset_by_name(self, name):
        if name == self.current_preset_name:
            return True
        data = load_preset(name)
        if data is None:
            return False
        self._use_preset(name, data)
        return True

    def _use_preset(self, name, data):
        before = (self.display_enabled, self.audio_enabled, self.media_enabled)
        self._apply_preset(data)
        self._set_preset(name, data)
        if before != (self.display_enabled, self.audio_enabled, self.media_enabled):
            self.restart_engine()
        else:
            self._push_params()
        self.state_changed.emit()

    def _apply_preset(self, data):
        self.display_enabled = data.get("display_enabled", self.display_enabled)
        self.audio_enabled = data.get("audio_enabled", self.audio_enabled) and HAS_AUDIO
        self.media_enabled = data.get("media_color_enabled", self.media_enabled) and HAS_MEDIA_SESSION
        if "master_brightness" in data:
            self.slider_master_brightness.set_silently(data["master_brightness"])
        self.section_audio.set_display_enabled(self.display_enabled)      # may change the screen effect too
        self.section_mirror.apply_from_preset(data)
        self.section_color.apply_from_preset(data)
        self.section_audio.apply_from_preset(data)
        self._show_sources()

    def _check_preset_modified(self):
        if self._loaded_preset_data is None:
            return
        modified = preset_differs(collect_preset_data(self), self._loaded_preset_data)
        if modified != self._preset_modified:
            self._preset_modified = modified
            self._show_presets()

    def _on_preset_cleared(self):
        self._set_preset(None, None)
        self.config_applied.emit()

    def _on_preset_overwrite(self):
        name = self.current_preset_name
        if msg_question(self, "프리셋 덮어쓰기", f"프리셋 '{name}'을(를) 현재 설정으로 덮어쓸까요?"):
            self._save_preset(name)

    def _on_preset_new(self):
        name, ok = input_text(self, "새 프리셋", "프리셋 이름")
        name = name.strip()
        if not ok or not name:
            return
        if preset_exists(name) and not msg_question(
                self, "프리셋 덮어쓰기", f"프리셋 '{name}'이(가) 이미 있습니다. 덮어쓸까요?"):
            return
        self._save_preset(name)

    def _save_preset(self, name):
        data = collect_preset_data(self)
        if save_preset(name, data):
            self._set_preset(name, data)
            self.config_applied.emit()

    def _on_preset_revert(self):
        self._use_preset(self.current_preset_name, self._loaded_preset_data)

    def _on_preset_delete(self):
        name = self.current_preset_name
        if msg_question(self, "프리셋 삭제", f"프리셋 '{name}'을(를) 삭제할까요?") and delete_preset(name):
            if self._default_preset() == name:
                self.config["options"]["default_preset"] = None
            self._set_preset(None, None)
            self.config_applied.emit()

    def toggle_default_preset(self):
        """Makes the current preset the one that is applied at the start, or no longer."""
        name = self.current_preset_name
        if name is None:
            return
        self.config.setdefault("options", {})["default_preset"] = None if self._default_preset() == name else name
        self._show_presets()
        self.config_applied.emit()

    # ── Media ──

    def _run_media_timer(self):
        if self.media_enabled and self.is_running:
            self._media_timer.start()
        else:
            self._media_timer.stop()

    def _media_source(self):
        """Returns: (MediaFrameProvider, MediaSourceDetector), or None while there are none."""
        engine = self._engine_ctrl.engine if self._engine_ctrl else None
        provider = getattr(engine, "_media_provider", None)
        if provider is None or not (self.media_enabled and self.is_running):
            return None
        return provider, engine.media_detector

    def media_state(self):
        """Returns: (info, thumbnail, decision, state), all None without media."""
        source = self._media_source()
        if source is None:
            return None, None, None, None
        provider, detector = source
        return provider.get_media_info(), provider.get_thumbnail(), detector.decision, detector.state

    def _on_media_source_changed(self):
        fps = self.config.get("mirror", {}).get("target_fps", 36)
        QTimer.singleShot(100 + 1000 // fps, self.update_media)      # the engine applies it with its next frame

    def update_media(self):
        if not self.media_enabled:
            return
        info, thumbnail, decision, state = self.media_state()
        self._media_timer.setInterval(500 if state == "phase1" else 3000)      # the detection takes up to 3 s
        self.section_mirror.show_media(info, thumbnail, decision, state)
        override = self.section_mirror.combo_media_source.currentData()
        source = decision if override == "auto" else override
        self._song = (info or {}).get("title", "") if source == "media" else ""
        self._show_state()
        self.state_changed.emit()

    def refresh_media(self):
        source = self._media_source()
        if source is None:
            return
        provider, detector = source
        with provider._lock:
            provider._media_hash = 0      # makes the next poll read the artwork again
        detector.restart(time.monotonic())
        self.update_media()

    # ── State of the engine ──

    def toggle_engine(self):
        if self.is_running:
            self.request_engine_stop.emit()
        else:
            self.sync_config()
            self.request_engine_start.emit()

    def set_running_state(self, running):
        self.is_running = running
        self.btn_start.setText("중지" if running else "시작")
        set_property(self.btn_start, "kind", "dark" if running else "primary")
        self.btn_pause.setVisible(running)
        if not running:
            self._fps = 0
            self._song = ""
            self.monitor_preview.set_colors(None)
            self.section_audio.update_spectrum([0.0] * 16)
        self.set_paused(False)
        self._run_media_timer()
        self.state_changed.emit()

    def set_paused(self, paused):
        self._paused = paused
        self.btn_pause.setText("재개" if paused else "일시정지")
        self._show_state()

    def update_fps(self, fps):
        self._fps = fps
        self._show_state()

    def update_status(self, text):
        self._status = text
        self._show_state()

    def state_text(self):
        """Returns: (title, detail) for the preview."""
        if not self.is_running:
            idle = self._status in ("", "대기 중", "엔진 중지됨")
            return "꺼짐", "시작을 누르면 LED가 켜집니다" if idle else self._status
        if self._paused:
            return "일시정지", ""
        sources = []
        if self.display_enabled:
            sources.append("앨범아트" if self._song else "화면")
        if self.audio_enabled:
            sources.append("오디오")
        title = " + ".join(sources) or "색상"
        if "실행 중" not in self._status:      # still starting, or waiting for the monitor or USB
            return title, self._status
        return title, " · ".join(t for t in (self._song, f"{self._fps:.0f} fps" if self._fps else "") if t)

    def _show_state(self):
        title, detail = self.state_text()
        self.monitor_preview.set_text(title, detail)
        self.state_text_changed.emit(title, detail)

    def update_preview_colors(self, colors):
        if self.monitor_preview.isVisible():
            self.monitor_preview.set_colors(colors)

    def update_spectrum(self, spectrum):
        if isinstance(spectrum, dict):
            self.section_mirror.update_flow_palette(spectrum["colors"], spectrum.get("ratios"))
        else:
            self.section_audio.update_spectrum(spectrum)

    def cleanup(self):
        self._media_timer.stop()
        self._layout_debounce.stop()
