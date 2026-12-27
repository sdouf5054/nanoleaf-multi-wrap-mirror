"""Loading and saving of config.json.

DEFAULT_CONFIG
load_config(on_damaged) -> dict with missing keys filled from DEFAULT_CONFIG
save_config(config)
is_first_start(): config.json does not exist yet
import_settings(directory): copies config.json and presets/ of an older version, except for its default hotkeys
get_config_dir(): directory of config.json and presets/
get_log_dir(default): directory for log files

Location of the directory:
    macOS app            ~/Library/Application Support/NanoleafMirror
    otherwise            next to the program if config.json is there or it is writable
    read-only program    %APPDATA%/NanoleafMirror (macOS: as for the app)

Side effects: load_config() writes the defaults if config.json does not exist, and renames a
damaged one to config.damaged.json.
"""

import json
import os
import copy
import shutil
import sys

DEFAULT_CONFIG = {
    "device": {
        "vendor_id": "0x37FA",
        "product_id": "0x8202",
        "led_count": 75,
    },
    "layout": {
        "corners": {
            "w1_bl": 74, "w1_tl": 56, "w1_tr": 37, "w1_br": 19, "w1_end": 0,
        },
        "segments": [
            {"start": 74, "end": 56, "side": "left"},
            {"start": 56, "end": 37, "side": "top"},
            {"start": 37, "end": 19, "side": "right"},
            {"start": 19, "end": 0,  "side": "bottom"},
        ],
    },
    "color": {
        "wb_r": 1.0,
        "wb_g": 0.86,
        "wb_b": 0.67,
        "gamma_r": 1.00,
        "gamma_g": 1.00,
        "gamma_b": 1.00,
        "green_red_bleed": 0.60,
    },
    "mirror": {
        "monitor_index": 0,
        "monitor_id": "auto",       # macOS only; see core/display_macos.py
        "target_fps": 36,
        "grid_cols": 64,
        "grid_rows": 32,
        "decay_radius": 0.30,
        "parallel_penalty": 5.0,
        "decay_radius_per_side": {},
        "parallel_penalty_per_side": {},
        "smoothing_factor": 0.5,
        "brightness": 1.0,
        "master_brightness": 1.0,
        "orientation": "auto",
        "portrait_rotation": "cw",
        "zone_count": -1,
        "color_extract_mode": "average",
        "ignore_black_bars": True,
        "color_effect": "static",
        "gradient_speed": 80,
        "gradient_hue": 5,
        "gradient_sv": 30,
        "media_source_override": "auto",
        "flowing_interval": 30,
        "flowing_speed": 50,
        "flowing_glitter": 0,
    },
    "audio_pulse": {
        "min_brightness": 50,
        "bass_sens": 100,
        "mid_sens": 100,
        "high_sens": 100,
        "brightness": 100,
        "attack": 50,
        "release": 80,
        "input_smooth": 30,
        "zone_bass": 34,
        "zone_mid": 33,
        "zone_high": 33,
    },
    "audio_spectrum": {
        "min_brightness": 50,
        "bass_sens": 100,
        "mid_sens": 115,
        "high_sens": 180,
        "brightness": 100,
        "attack": 75,
        "release": 50,
        "input_smooth": 30,
        "zone_bass": 65,
        "zone_mid": 15,
        "zone_high": 20,
    },
    "audio_bass_detail": {
        "min_brightness": 50,
        "bass_sens": 120,
        "mid_sens": 100,
        "high_sens": 100,
        "brightness": 100,
        "attack": 20,
        "release": 80,
        "input_smooth": 75,
        "zone_bass": 50,
        "zone_mid": 25,
        "zone_high": 25,
    },
    "audio_wave": {
        "min_brightness": 80,
        "bass_sens": 100,
        "mid_sens": 100,
        "high_sens": 100,
        "brightness": 100,
        "attack": 60,
        "release": 20,
        "wave_speed": 50,
        "zone_bass": 34,
        "zone_mid": 33,
        "zone_high": 33,
    },
    "audio_dynamic": {
        "min_brightness": 50,
        "bass_sens": 100,
        "mid_sens": 110,
        "high_sens": 120,
        "brightness": 100,
        "attack": 40,
        "release": 30,
        "zone_bass": 34,
        "zone_mid": 33,
        "zone_high": 33,
    },
    "audio_flowing": {
        "min_brightness": 70,
        "bass_sens": 100,
        "mid_sens": 100,
        "high_sens": 100,
        "brightness": 100,
        "attack": 40,
        "release": 60,
        "zone_bass": 34,
        "zone_mid": 33,
        "zone_high": 33,
    },
    "options": {
        "tray_enabled": True,
        "hotkey_enabled": True,
        "minimize_to_tray": True,
        "hotkey_toggle": "ctrl+shift+o",
        "hotkey_bright_up": "ctrl+shift+up",
        "hotkey_bright_down": "ctrl+shift+down",
        "hotkey_audio_cycle": "ctrl+shift+a",
        "hotkey_compact_view": "ctrl+shift+s",
        "default_display_enabled": True,
        "default_audio_enabled": True,
        "default_media_enabled": True,
        "audio_state": {
            "sub_mode": "pulse",
            "default_audio_mode": "dynamic",
            "color_rainbow": False,
            "color_rgb": [150, 0, 255],
            "min_brightness": 50,
            "color_effect": "static",
            "gradient_speed": 25,
            "gradient_hue": 0,
            "gradient_sv": 50,
            "zone_count": -1,
            "color_extract_mode": "average",
            "flowing_interval": 30,
            "flowing_speed": 50,
        },
        "auto_start_engine": False,
        "turn_off_on_lock": True,
        "last_preset": None,
        "default_preset": None,
    },
}
# Defaults of all systems up to version 1.0.2
_OLD_HOTKEYS = {key: value for key, value in DEFAULT_CONFIG["options"].items() if key.startswith("hotkey_")}
if sys.platform != "darwin":
    # Other apps no longer receive these: Ctrl+Shift+S is often "Save as", VS Code uses Ctrl+Alt with the arrows
    DEFAULT_CONFIG["options"].update({
        "hotkey_toggle": "ctrl+alt+o",
        "hotkey_bright_up": "ctrl+alt+=",
        "hotkey_bright_down": "ctrl+alt+-",
        "hotkey_audio_cycle": "ctrl+alt+a",
        "hotkey_compact_view": "ctrl+alt+s",
    })


def _deep_merge(base, override):
    """Merge override into base in place. Only dicts are merged; lists are replaced."""
    for key, override_val in override.items():
        if (
            key in base
            and isinstance(base[key], dict)
            and isinstance(override_val, dict)
        ):
            _deep_merge(base[key], override_val)
        else:
            base[key] = override_val
    return base


def _migrate_config(config):
    """Convert keys of older versions in place. Existing new keys win, except for default_mode.

    default_mode       -> default_display_enabled, default_audio_enabled
    hybrid_state       -> audio_state
    mirror.brightness  -> mirror.master_brightness
    auto_start_mirror  -> auto_start_engine
    """
    opts = config.get("options", {})

    if "default_mode" in opts:
        mode = opts["default_mode"]
        opts["default_display_enabled"] = mode in ("mirror", "hybrid")
        opts["default_audio_enabled"] = mode in ("audio", "hybrid")
        del opts["default_mode"]

    if "hybrid_state" in opts:
        hybrid = opts["hybrid_state"]
        audio = opts.setdefault("audio_state", {})

        _hybrid_only_keys = (
            "zone_count", "color_extract_mode",
            "flowing_interval", "flowing_speed",
        )
        for key in _hybrid_only_keys:
            if key in hybrid and key not in audio:
                audio[key] = hybrid[key]

        if "sub_mode" in hybrid and "sub_mode" not in audio:
            audio["sub_mode"] = hybrid["sub_mode"]

        if "min_brightness" in hybrid and "min_brightness" not in audio:
            audio["min_brightness"] = hybrid["min_brightness"]

        _effect_keys = ("color_effect", "gradient_speed", "gradient_hue", "gradient_sv")
        for key in _effect_keys:
            if key in hybrid and key not in audio:
                audio[key] = hybrid[key]

    mirror = config.get("mirror", {})
    if "master_brightness" not in mirror:
        mirror["master_brightness"] = mirror.get("brightness", 1.0)

    if "auto_start_mirror" in opts and "auto_start_engine" not in opts:
        opts["auto_start_engine"] = opts["auto_start_mirror"]
    if "auto_start_mirror" in opts:
        del opts["auto_start_mirror"]

    return config


def _exe_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(__file__))


def _is_mac_app():
    return sys.platform == "darwin" and getattr(sys, 'frozen', False)


def _appdata_dir():
    """Falls back to the program directory if APPDATA is not set."""
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/NanoleafMirror")
    appdata = os.environ.get("APPDATA")
    if appdata:
        return os.path.join(appdata, "NanoleafMirror")
    return _exe_dir()


def _is_writable(directory):
    try:
        test_path = os.path.join(directory, ".write_test")
        with open(test_path, "w") as f:
            f.write("t")
        os.remove(test_path)
        return True
    except OSError:
        return False


_resolved_config_dir = None


def _config_dir():
    global _resolved_config_dir
    if _resolved_config_dir is not None:
        return _resolved_config_dir

    # Writing inside a .app breaks its code signature
    if _is_mac_app():
        _resolved_config_dir = _appdata_dir()
        os.makedirs(_resolved_config_dir, exist_ok=True)
        return _resolved_config_dir

    exe = _exe_dir()

    if os.path.exists(os.path.join(exe, "config.json")):
        _resolved_config_dir = exe
        return exe

    if _is_writable(exe):
        _resolved_config_dir = exe
        return exe

    appdata = _appdata_dir()
    os.makedirs(appdata, exist_ok=True)
    _resolved_config_dir = appdata
    return appdata


def _config_path():
    return os.path.join(_config_dir(), "config.json")


def load_config(on_damaged=None):
    """on_damaged(path of the renamed file) is called if config.json cannot be read as JSON."""
    path = _config_path()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                user = json.load(f)
        except ValueError:
            damaged = os.path.join(_config_dir(), "config.damaged.json")
            os.replace(path, damaged)
            if on_damaged is not None:
                on_damaged(damaged)
            return load_config()
        merged = copy.deepcopy(DEFAULT_CONFIG)
        # After the merge, the defaults would count as existing new keys
        _migrate_config(user)
        _deep_merge(merged, user)
        return merged
    else:
        save_config(DEFAULT_CONFIG)
        return copy.deepcopy(DEFAULT_CONFIG)


def save_config(config):
    """Write errors are ignored."""
    path = _config_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())      # otherwise a power loss can leave an empty file under the new name
        os.replace(temporary, path)
    except OSError:
        pass


def is_first_start():
    return not os.path.exists(_config_path())


def import_settings(directory):
    """Raises OSError or ValueError if there is no usable config.json."""
    with open(os.path.join(directory, "config.json"), "r", encoding="utf-8") as f:
        settings = json.load(f)
    if not isinstance(settings, dict) or "layout" not in settings:
        raise ValueError("config.json of another program")
    options = settings.get("options", {})
    for key, hotkey in _OLD_HOTKEYS.items():
        if options.get(key) == hotkey:
            del options[key]      # load_config() fills in the present default
    presets = os.path.join(directory, "presets")
    if os.path.isdir(presets):
        shutil.copytree(presets, os.path.join(_config_dir(), "presets"), dirs_exist_ok=True)
    save_config(settings)


def get_config_dir():
    return _config_dir()


def get_log_dir(default):
    return _config_dir() if _is_mac_app() else default
