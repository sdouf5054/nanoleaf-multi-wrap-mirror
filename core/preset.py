"""Presets: the toggles and main parameters of the control tab, without hardware settings.

list_presets() -> sorted names
load_preset(name) -> dict, or None if it cannot be read
save_preset(name, data), delete_preset(name) -> bool (success)
preset_exists(name) -> bool
collect_preset_data(tab_control) -> dict of the current UI state
preset_differs(current, saved) -> bool

Side effect: reads and writes presets/<name>.json in the directory of config.json.
"""

import json
import os


# Slider values are stored as shown in the UI, not converted for the engine
PRESET_FIELDS = {
    "display_enabled",
    "audio_enabled",
    "media_color_enabled",

    "master_brightness",       # int 0-100

    "audio_mode",              # "pulse", "spectrum", ...
    "min_brightness",          # int 0-100
    "bass_sensitivity",        # int 10-300
    "mid_sensitivity",         # int 10-300
    "high_sensitivity",        # int 10-300
    "attack",                  # int 0-100
    "release",                 # int 0-100
    "zone_weights",            # [int, int, int], sum 100
    "wave_speed",              # int 0-100
    "flowing_interval",        # int 10-100, in 0.1 s
    "flowing_speed",           # int 0-100
    "flowing_glitter",         # int 0-100

    "rainbow",                 # bool
    "base_color",              # [R, G, B] 0-255
    "color_effect",            # "static", "gradient_cw", ...
    "gradient_speed",          # int 0-100
    "gradient_hue",            # int 0-100
    "gradient_sv",             # int 0-100

    "smoothing_factor",        # int 0-95
    "mirror_n_zones",          # -1 (per LED), 1, 2, 4, 8, 16, 32
    "color_extract_mode",      # "average", "distinctive"
    # Effect used while mirroring; the one above applies without a display source
    "mirror_color_effect",     # "static", "gradient_cw", "gradient_ccw", "flowing"
    "mirror_gradient_speed",   # int 0-100
    "mirror_gradient_hue",     # int 0-100
    "mirror_gradient_sv",      # int 0-100

    "media_source_override",   # "auto", "media", "mirror"
}

# Missing in presets of version 1.1.1 and older
_NEW_FIELDS = {"flowing_glitter": 0}

_FLOAT_TOLERANCE = 0.001


def _presets_dir():
    from core.config import get_config_dir
    return os.path.join(get_config_dir(), "presets")


def _ensure_presets_dir():
    d = _presets_dir()
    os.makedirs(d, exist_ok=True)
    return d


def _preset_path(name):
    """Special characters are removed from the name."""
    safe_name = "".join(
        c for c in name if c.isalnum() or c in (" ", "-", "_", ".", "가-힣")
    ).strip()
    if not safe_name:
        safe_name = "unnamed"
    return os.path.join(_presets_dir(), f"{safe_name}.json")


def list_presets():
    d = _presets_dir()
    if not os.path.isdir(d):
        return []
    names = []
    for f in sorted(os.listdir(d)):
        if f.endswith(".json"):
            names.append(f[:-5])
    return names


def load_preset(name):
    path = _preset_path(name)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        data = {**_NEW_FIELDS, **data}
        return {k: v for k, v in data.items() if k in PRESET_FIELDS}
    except (json.JSONDecodeError, OSError):
        return None


def save_preset(name, data):
    _ensure_presets_dir()
    path = _preset_path(name)

    filtered = {}
    for k, v in data.items():
        if k not in PRESET_FIELDS:
            continue
        if isinstance(v, tuple):
            v = list(v)
        filtered[k] = v

    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(filtered, f, indent=2, ensure_ascii=False)
        return True
    except OSError:
        return False


def delete_preset(name):
    path = _preset_path(name)
    try:
        if os.path.exists(path):
            os.remove(path)
            return True
        return False
    except OSError:
        return False


def preset_exists(name):
    return os.path.exists(_preset_path(name))


def collect_preset_data(tab_control):
    data = {
        "display_enabled": tab_control.display_enabled,
        "audio_enabled": tab_control.audio_enabled,
        "media_color_enabled": tab_control.media_enabled,
        "master_brightness": tab_control.slider_master_brightness.value(),
    }

    if hasattr(tab_control, 'section_mirror'):
        data.update(tab_control.section_mirror.collect_for_preset())
    if hasattr(tab_control, 'section_color'):
        data.update(tab_control.section_color.collect_for_preset())
    if hasattr(tab_control, 'section_audio'):
        data.update(tab_control.section_audio.collect_for_preset())

    return {k: v for k, v in data.items() if k in PRESET_FIELDS}


def preset_differs(current, saved):
    if current is None or saved is None:
        return True

    for key in PRESET_FIELDS:
        cv = current.get(key)
        sv = saved.get(key)

        if cv is None and sv is None:
            continue

        if cv is None or sv is None:
            return True

        cv_cmp = _normalize_for_compare(cv)
        sv_cmp = _normalize_for_compare(sv)

        if isinstance(cv_cmp, float) and isinstance(sv_cmp, float):
            if abs(cv_cmp - sv_cmp) > _FLOAT_TOLERANCE:
                return True
        elif isinstance(cv_cmp, (list, tuple)) and isinstance(sv_cmp, (list, tuple)):
            if len(cv_cmp) != len(sv_cmp):
                return True
            for a, b in zip(cv_cmp, sv_cmp):
                if isinstance(a, float) and isinstance(b, float):
                    if abs(a - b) > _FLOAT_TOLERANCE:
                        return True
                elif a != b:
                    return True
        else:
            if cv_cmp != sv_cmp:
                return True

    return False


def _normalize_for_compare(value):
    if isinstance(value, tuple):
        return list(value)
    return value
