"""Animated gradient and rainbow colours.

GradientPhase                       phase that advances with time
gradient_speed_from_slider()        slider value -> speed factor
build_base_color_array_animated()   LED colours without a screen source
apply_mirror_gradient_modulation()  gradient on top of screen colours

COLOR_EFFECT_FLOWING is rendered by core/flowing.py, not here.
"""

import numpy as np

from core.hsv_utils import (
    rgb_to_hsv as _rgb_to_hsv_single,
    hsv_to_rgb as _hsv_to_rgb_single,
    hsv_to_rgb_array as _hsv_to_rgb_array,
    rgb_array_to_hsv as _rgb_array_to_hsv,
)
from core.audio_render import build_base_color_array, band_color_vectorized

COLOR_EFFECT_STATIC = "static"
COLOR_EFFECT_GRADIENT_CW = "gradient_cw"
COLOR_EFFECT_GRADIENT_CCW = "gradient_ccw"
COLOR_EFFECT_RAINBOW_TIME = "rainbow_time"
COLOR_EFFECT_FLOWING = "flowing"  # mirroring without audio only

_GRADIENT_V_PHASE_OFFSET = np.pi / 3
_GRADIENT_HUE_FREQ = 0.7

_RAINBOW_TIME_SPEED = 0.08

_RAINBOW_ROTATION_SPEED = 0.03


class GradientPhase:
    """Accumulates dt * speed, so a new speed does not make the colours jump."""
    __slots__ = ("phase", "hue_phase")

    def __init__(self):
        self.phase = 0.0
        self.hue_phase = 0.0

    def tick(self, dt, speed=1.0):
        self.phase += dt * speed
        self.hue_phase += dt * speed * 0.5

    def reset(self):
        self.phase = 0.0
        self.hue_phase = 0.0


def gradient_speed_from_slider(slider_pct):
    """Map 0-100 linearly to 0.3-3.0."""
    t = slider_pct / 100.0
    return 0.3 + t * 2.7


def build_base_color_array_animated(
    led_band_indices, n_bands, clockwise_t, current_time,
    color_effect="static",
    rainbow=True, solid_color=None, screen_colors=None,
    gradient_speed=1.0, gradient_hue_range=0.08, gradient_sv_range=0.5,
    gradient_phase=None,
):
    """Return (n_leds, 3) RGB 0-255.

    Unknown effects and COLOR_EFFECT_FLOWING are treated like COLOR_EFFECT_STATIC.
    gradient_phase: GradientPhase, or None to derive the phase from current_time.
    """
    if screen_colors is not None:
        return screen_colors.copy()

    if color_effect == COLOR_EFFECT_STATIC:
        return build_base_color_array(
            led_band_indices, n_bands,
            rainbow=rainbow, solid_color=solid_color,
        )

    n_leds = len(led_band_indices)
    ct = np.asarray(clockwise_t, dtype=np.float64)

    if gradient_phase is not None:
        main_phase = gradient_phase.phase
        hue_phase_val = gradient_phase.hue_phase
    else:
        main_phase = current_time * gradient_speed
        hue_phase_val = current_time * gradient_speed * 0.5

    if color_effect == COLOR_EFFECT_RAINBOW_TIME:
        hue = (main_phase * _RAINBOW_TIME_SPEED) % 1.0
        rgb = _hsv_to_rgb_single(hue, 1.0, 1.0)
        return np.broadcast_to(rgb, (n_leds, 3)).copy()

    if color_effect in (COLOR_EFFECT_GRADIENT_CW, COLOR_EFFECT_GRADIENT_CCW):
        direction = 1.0 if color_effect == COLOR_EFFECT_GRADIENT_CW else -1.0

        sv = max(0.0, min(1.0, gradient_sv_range))
        s_min = 1.0 - sv * 0.8
        s_range = sv * 0.8
        v_min = 1.0 - sv * 0.7
        v_range = sv * 0.7

        hue_range = max(0.0, min(0.25, gradient_hue_range))

        phase = ct * 2.0 * np.pi + main_phase * direction
        hue_p = ct * 2.0 * np.pi * _GRADIENT_HUE_FREQ + hue_phase_val * direction

        if rainbow:
            rainbow_offset = main_phase * _RAINBOW_ROTATION_SPEED * direction
            t = (led_band_indices / max(1, n_bands - 1) + rainbow_offset) % 1.0
            base_rgb = band_color_vectorized(t)
            h, s, v = _rgb_array_to_hsv(base_rgb)

            s_mod = s_min + s_range * (0.5 + 0.5 * np.sin(phase))
            v_mod = v_min + v_range * (0.5 + 0.5 * np.sin(phase + _GRADIENT_V_PHASE_OFFSET))
            s = np.clip(s * s_mod, 0, 1)
            v = np.clip(v * v_mod, 0, 1)
            return _hsv_to_rgb_array(h, s, v)
        else:
            if solid_color is None:
                solid_color = np.array([255, 0, 80], dtype=np.float32)
            base_h, base_s, base_v = _rgb_to_hsv_single(solid_color)

            s_mod = s_min + s_range * (0.5 + 0.5 * np.sin(phase))
            v_mod = v_min + v_range * (0.5 + 0.5 * np.sin(phase + _GRADIENT_V_PHASE_OFFSET))

            h_shift = hue_range * np.sin(hue_p)

            h = (base_h + h_shift) % 1.0
            s = np.clip(base_s * s_mod, 0, 1)
            v = np.clip(base_v * v_mod, 0, 1)
            return _hsv_to_rgb_array(h, s, v)

    return build_base_color_array(
        led_band_indices, n_bands,
        rainbow=rainbow, solid_color=solid_color,
    )


def _has_mirror_gradient_effect(color_effect, gradient_sv_range, gradient_hue_range):
    """False for flowing, which has its own renderer."""
    if color_effect == COLOR_EFFECT_STATIC:
        return False
    if color_effect == COLOR_EFFECT_FLOWING:
        return False
    if color_effect not in (COLOR_EFFECT_GRADIENT_CW, COLOR_EFFECT_GRADIENT_CCW):
        return False
    if gradient_sv_range < 0.001 and gradient_hue_range < 0.001:
        return False
    return True


def apply_mirror_gradient_modulation(
    per_led_rgb, clockwise_t, current_time,
    color_effect="static",
    gradient_speed=1.0, gradient_hue_range=0.08, gradient_sv_range=0.5,
    gradient_phase=None,
):
    """per_led_rgb: (n_leds, 3) RGB 0-255. Returned unchanged if the effect is not a gradient."""
    if not _has_mirror_gradient_effect(color_effect, gradient_sv_range, gradient_hue_range):
        return per_led_rgb

    ct = np.asarray(clockwise_t, dtype=np.float64)
    direction = 1.0 if color_effect == COLOR_EFFECT_GRADIENT_CW else -1.0

    sv = max(0.0, min(1.0, gradient_sv_range))
    s_min = 1.0 - sv * 0.8
    s_range = sv * 0.8
    v_min = 1.0 - sv * 0.7
    v_range = sv * 0.7

    hue_range = max(0.0, min(0.25, gradient_hue_range))

    if gradient_phase is not None:
        main_phase = gradient_phase.phase
        hue_phase_val = gradient_phase.hue_phase
    else:
        main_phase = current_time * gradient_speed
        hue_phase_val = current_time * gradient_speed * 0.5

    h, s, v = _rgb_array_to_hsv(per_led_rgb)

    phase = ct * 2.0 * np.pi + main_phase * direction

    s_mod = s_min + s_range * (0.5 + 0.5 * np.sin(phase))
    s = np.clip(s * s_mod, 0, 1)

    v_mod = v_min + v_range * (0.5 + 0.5 * np.sin(phase + _GRADIENT_V_PHASE_OFFSET))
    v = np.clip(v * v_mod, 0, 1)

    if hue_range > 0.001:
        hue_p = (ct * 2.0 * np.pi * _GRADIENT_HUE_FREQ
                 + hue_phase_val * direction)
        h_shift = hue_range * np.sin(hue_p)
        h = (h + h_shift) % 1.0

    return _hsv_to_rgb_array(h, s, v)
