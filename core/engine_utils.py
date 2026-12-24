"""Constants of the engine, conversion to the LED byte order, and re-exports.

leds_to_grb(leds) -> bytes
Re-exports the names of led_mapping, audio_render, color_effects and hsv_utils.
"""

import numpy as np

AUDIO_PULSE = "pulse"
AUDIO_SPECTRUM = "spectrum"
AUDIO_BASS_DETAIL = "bass_detail"
AUDIO_WAVE = "wave"
AUDIO_DYNAMIC = "dynamic"
AUDIO_FLOWING = "flowing"

N_ZONES_PER_LED = -1

SCREEN_UPDATE_INTERVAL = 3

BASS_DETAIL_FREQ_MIN = 20
BASS_DETAIL_FREQ_MAX = 500
BASS_DETAIL_N_BANDS = 16


def leds_to_grb(leds):
    """leds: (n_leds, 3) RGB 0-255. Return 3 bytes per LED in the order G, R, B. Clips leds in place."""
    np.clip(leds, 0, 255, out=leds)
    u8 = leds.astype(np.uint8)
    grb = np.empty_like(u8)
    grb[:, 0] = u8[:, 1]  # G
    grb[:, 1] = u8[:, 0]  # R
    grb[:, 2] = u8[:, 2]  # B
    return grb.tobytes()


from core.led_mapping import (  # noqa: E402, F401
    _remap_t,
    _compute_led_perimeter_t,
    _compute_led_clockwise_t,
    _compute_led_band_mapping,
    compute_led_normalized_y,
    _build_led_zone_map_by_side,
    per_led_to_zone_colors,
    compute_side_t_ranges,
)

from core.audio_render import (  # noqa: E402, F401
    RAINBOW_KEYPOINTS,
    band_color_vectorized,
    build_base_color_array,
    vectorized_render_pulse,
    vectorized_render_spectrum,
    vectorized_render_wave,
    vectorized_render_dynamic,
    wave_speed_from_slider,
    WavePulse,
    wave_tick_pulses,
    DynamicRipple,
    dynamic_tick_ripples,
    WAVE_SPEED_DEFAULT,
)

from core.color_effects import (  # noqa: E402, F401
    COLOR_EFFECT_STATIC,
    COLOR_EFFECT_GRADIENT_CW,
    COLOR_EFFECT_GRADIENT_CCW,
    COLOR_EFFECT_RAINBOW_TIME,
    COLOR_EFFECT_FLOWING,
    GradientPhase,
    gradient_speed_from_slider,
    build_base_color_array_animated,
    apply_mirror_gradient_modulation,
    _has_mirror_gradient_effect,
)

from core.hsv_utils import (  # noqa: E402, F401
    rgb_to_hsv as _rgb_to_hsv_single,
    hsv_to_rgb as _hsv_to_rgb_single,
    hsv_to_rgb_array as _hsv_to_rgb_array,
    rgb_array_to_hsv as _rgb_array_to_hsv,
)
