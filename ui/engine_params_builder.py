"""Combines the values of the settings sections into EngineParams.

EngineParamsBuilder().build(...): the *_params arguments are the dicts of collect_params(), or None
    for a section that is not in use; keys that are no EngineParams fields are left out
"""

from core.engine_params import EngineParams


class EngineParamsBuilder:
    _VALID_FIELDS = set(EngineParams.__dataclass_fields__)

    def build(self, display_enabled, audio_enabled, master_brightness, media_color_enabled=False,
              display_params=None, color_params=None, audio_params=None):
        """master_brightness: 0-1"""
        values = {
            "display_enabled": display_enabled,
            "audio_enabled": audio_enabled,
            "media_color_enabled": media_color_enabled,
            "master_brightness": master_brightness,
        }
        values.update((display_params if display_enabled else color_params) or {})
        if audio_enabled:
            values.update(audio_params or {})
        return EngineParams(**{k: v for k, v in values.items() if k in self._VALID_FIELDS})
