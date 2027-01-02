"""Restores vivid colours that the weighted average of the grid washes out.

build_led_region_masks(weight_matrix, top_pct)
boost_per_led_vivid(...)    adds a local colour per LED and an ambient colour for all LEDs
smooth_per_led(...)         smoothing that lets large changes through

Averaging with the weight matrix lowered the saturation of a red heart from 0.84 to 0.15.
Saturations are 0-1, colours RGB 0-255.
Side effect: boost_per_led_vivid() and smooth_per_led() change per_led_colors in place.
"""

import numpy as np

from core.hsv_utils import amplify_saturation, saturation_array


VIVID_SAT_THRESHOLD = 0.30
VIVID_MIN_BRIGHTNESS = 20.0   # max(R, G, B); excludes letterbox bars
VIVID_TARGET_SAT = 0.70
VIVID_DEFAULT_BLEND = 0.40    # share of the local colour
VIVID_REGION_TOP_PCT = 0.10   # share of the grid cells with weight that count as the region of an LED

AMBIENT_BLEND = 0.20           # share of the ambient colour
AMBIENT_SAT_THRESHOLD = 0.35
AMBIENT_MIN_AREA_PCT = 0.02    # share of the grid that has to be vivid


def build_led_region_masks(weight_matrix, top_pct=VIVID_REGION_TOP_PCT):
    """Return (n_leds, n_grid) bool, True for the cells with the highest weights of each LED.

    top_pct: share 0-1 of the cells with a nonzero weight
    """
    n_leds, n_grid = weight_matrix.shape
    masks = np.zeros((n_leds, n_grid), dtype=bool)

    for i in range(n_leds):
        row = weight_matrix[i]
        if row.max() <= 0:
            continue

        # Most weights are close to 0, so the percentile is taken over the nonzero ones
        nonzero_mask = row > 0
        if not nonzero_mask.any():
            continue

        nonzero_vals = row[nonzero_mask]
        threshold = np.percentile(nonzero_vals, (1.0 - top_pct) * 100)
        masks[i] = row >= threshold

    return masks


def boost_per_led_vivid(grid_flat, region_weights, per_led_colors,
                        sat_threshold=VIVID_SAT_THRESHOLD,
                        min_brightness=VIVID_MIN_BRIGHTNESS,
                        target_sat=VIVID_TARGET_SAT,
                        blend=VIVID_DEFAULT_BLEND,
                        ambient_blend=AMBIENT_BLEND,
                        prev_ambient_color=None):
    """Args:
        grid_flat: (n_grid, 3) screen frame
        region_weights: (n_leds, n_grid) weight matrix, 0 for the cells outside the region of each LED
        per_led_colors: (n_leds, 3) float32, changed in place
        min_brightness: max(R, G, B) below which a cell is ignored
        blend: 0-1, share of the vivid colour near the LED, e.g. from a thumbnail at the edge
        ambient_blend: 0-1, share of the vivid colour of the whole screen, e.g. from a cover in the centre
        prev_ambient_color: (3,) result of the previous frame, or None for no smoothing

    Returns:
        per_led_colors: the changed input array
        n_boosted: number of LEDs with a local vivid colour
        ambient_color: (3,) for the next call, or None
    """
    if blend <= 0 and ambient_blend <= 0:
        return per_led_colors, 0, prev_ambient_color

    grid_flat = np.asarray(grid_flat, dtype=np.float32)

    grid_max = grid_flat.max(axis=1)  # (n_grid,)
    grid_min = grid_flat.min(axis=1)  # (n_grid,)
    grid_sats = np.zeros_like(grid_max)
    nz = grid_max > 0
    grid_sats[nz] = (grid_max[nz] - grid_min[nz]) / grid_max[nz]

    vivid_mask = (grid_sats >= sat_threshold) & (grid_max >= min_brightness)

    n_vivid = vivid_mask.sum()
    if n_vivid == 0:
        return per_led_colors, 0, prev_ambient_color

    current_ambient = prev_ambient_color

    if ambient_blend > 0:
        n_grid = len(grid_flat)
        ambient_vivid = (grid_sats >= AMBIENT_SAT_THRESHOLD) & (grid_max >= min_brightness)
        n_ambient = ambient_vivid.sum()

        if n_ambient >= max(n_grid * AMBIENT_MIN_AREA_PCT, 3):
            amb_pixels = grid_flat[ambient_vivid]    # (k, 3)
            amb_sats = grid_sats[ambient_vivid]      # (k,)

            amb_weights = amb_sats / amb_sats.sum()
            raw_ambient = (amb_pixels * amb_weights[:, np.newaxis]).sum(axis=0, keepdims=True)

            raw_ambient = amplify_saturation(raw_ambient, saturation_array(raw_ambient), target_sat)[0]

            # Small changes such as scrolling are smoothed, scene changes apply at once
            if prev_ambient_color is not None:
                diff = float(np.abs(raw_ambient - prev_ambient_color).max())
                if diff < 30:
                    ema = 0.7
                elif diff < 80:
                    ema = 0.7 * (1.0 - (diff - 30) / 50.0)
                else:
                    ema = 0.0

                ambient_color = (
                    prev_ambient_color * ema + raw_ambient * (1.0 - ema)
                )
            else:
                ambient_color = raw_ambient

            current_ambient = ambient_color.copy()

            per_led_colors[:] = np.clip(
                per_led_colors * (1.0 - ambient_blend)
                + ambient_color[np.newaxis, :] * ambient_blend,
                0, 255,
            )

    n_boosted = 0

    if blend > 0:
        vivid_sats = np.where(vivid_mask, grid_sats, 0.0)
        sums = region_weights @ np.column_stack((grid_flat * vivid_sats[:, np.newaxis], vivid_sats))
        boosted = sums[:, 3] > 0
        vivid_colors = sums[boosted, :3] / sums[boosted, 3:]
        vivid_colors = amplify_saturation(vivid_colors, saturation_array(vivid_colors), target_sat)
        per_led_colors[boosted] = np.clip(
            per_led_colors[boosted] * (1.0 - blend) + vivid_colors * blend,
            0, 255,
        )
        n_boosted = int(boosted.sum())

    return per_led_colors, n_boosted, current_ambient


def smooth_per_led(per_led_colors, prev_per_led, smoothing=0.5):
    """per_led_colors: (n_leds, 3), changed in place and returned.

    prev_per_led: previous result, or None for no smoothing
    smoothing: 0-1, weight of the previous colours for changes below 40; 0 from 120 on
    """
    if prev_per_led is None or smoothing <= 0:
        return per_led_colors

    diff_per_led = np.abs(per_led_colors - prev_per_led).max(axis=1)  # (n_leds,)

    ema = np.where(
        diff_per_led < 40,
        smoothing,
        np.where(
            diff_per_led < 120,
            smoothing * (1.0 - (diff_per_led - 40) / 80.0),
            0.0,
        ),
    )

    ema_3d = ema[:, np.newaxis]  # (n_leds, 1)
    per_led_colors[:] = prev_per_led * ema_3d + per_led_colors * (1.0 - ema_3d)

    return per_led_colors
