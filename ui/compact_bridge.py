"""Keeps the mini window and ControlTab in step; ControlTab holds the state.

CompactBridge(compact, tab, engine_ctrl)
    sync(): shows the state of ControlTab in the mini window
"""

from PySide6.QtCore import QObject, QTimer

from core.preset import list_presets
from ui.compact_window import CUSTOM_COLOR
from ui.panels.display_mirror_section import describe_source


class CompactBridge(QObject):
    def __init__(self, compact, tab, engine_ctrl, parent=None):
        super().__init__(parent)
        self._compact = compact
        self._tab = tab

        compact.shown.connect(self.sync)
        compact.start_clicked.connect(tab.toggle_engine)
        compact.display_toggled.connect(tab.toggle_display.setChecked)
        compact.audio_toggled.connect(tab.toggle_audio.setChecked)
        compact.media_toggled.connect(tab.toggle_media.setChecked)
        compact.brightness_changed.connect(tab.slider_master_brightness.setValue)
        compact.preset_chosen.connect(self._on_preset_chosen)
        compact.default_clicked.connect(tab.toggle_default_preset)
        compact.mirror_effect_chosen.connect(tab.set_mirror_effect)
        compact.color_chosen.connect(self._on_color_chosen)
        compact.effect_chosen.connect(tab.section_color.set_effect)
        compact.speed_changed.connect(tab.section_color.effects.speed.setValue)
        compact.audio_mode_chosen.connect(tab.set_audio_mode)
        compact.source_clicked.connect(self._on_source_clicked)
        compact.media_refresh_clicked.connect(tab.refresh_media)

        tab.state_changed.connect(self._sync_if_visible)
        tab.presets_changed.connect(self._show_presets)
        tab.state_text_changed.connect(compact.monitor_preview.set_text)
        engine_ctrl.energy_updated.connect(compact.show_energy)
        engine_ctrl.running_changed.connect(self._on_running_changed)

    # ── ControlTab to mini window ──

    def _sync_if_visible(self):
        if self._compact.isVisible():
            self.sync()

    def sync(self):
        tab, color = self._tab, self._tab.section_color
        self._compact.show_sources(tab.display_enabled, tab.audio_enabled, tab.media_enabled, tab.is_running)
        self._compact.show_settings(
            brightness=tab.slider_master_brightness.value(),
            mirror_effect=tab.section_mirror.effects.effect(),
            color=None if color.is_rainbow else color.color,
            effect=color.effects.effect(),
            speed=color.effects.speed.value(),
            audio_mode=tab.section_audio.mode,
        )
        self._show_presets()
        self._show_media()
        self._compact.monitor_preview.set_text(*tab.state_text())

    def _show_presets(self):
        default = self._tab.config.get("options", {}).get("default_preset")
        self._compact.show_presets(list_presets(), self._tab.current_preset_name, default)

    def _media_source(self):
        """Returns: (override, "media" or "mirror", or None while nothing plays)."""
        info, _, decision, _ = self._tab.media_state()
        override = self._tab.section_mirror.combo_media_source.currentData()
        if not (info or {}).get("title"):
            return override, None
        return override, decision if override == "auto" else override

    def _show_media(self):
        info, thumbnail, decision, state = self._tab.media_state()
        override, source = self._media_source()
        text = describe_source(decision, state, override) if source else ""
        self._compact.show_media(info, thumbnail, text, source)

    def _on_running_changed(self, running):
        if not running:
            self._compact.monitor_preview.set_colors(None)
            self._compact.energy_bar.set_values(0, 0, 0)

    # ── Mini window to ControlTab ──

    def _on_preset_chosen(self, name):
        if self._tab.select_preset_by_name(name) and not self._tab.is_running:
            self._tab.toggle_engine()

    def _on_color_chosen(self, rgb):
        if rgb == CUSTOM_COLOR:
            self._tab.section_color.pick_custom_color()
            self.sync()      # shows the old colour again if the dialog was cancelled
        else:
            self._tab.section_color.choose_color(rgb)

    def _on_source_clicked(self):
        """Swaps the source, for this song only if it is chosen automatically."""
        override, source = self._media_source()
        if override == "auto":
            self._tab.section_mirror.swap_source()
        else:
            self._tab.section_mirror.set_media_source("mirror" if source == "media" else "media")
        QTimer.singleShot(300, self._tab.update_media)      # the engine applies it with its next frame
