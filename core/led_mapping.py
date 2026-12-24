"""Mapping of LEDs to perimeter positions, frequency bands and screen zones.

_compute_led_perimeter_t(config), compute_led_normalized_y(config)   0 = bottom centre, 1 = top centre
_compute_led_clockwise_t(config)    0-1 clockwise, starting at the top left corner
_compute_led_band_mapping(perimeter_t, n_bands, zone_weights)
_build_led_zone_map_by_side(config, n_zones), per_led_to_zone_colors(...)
compute_side_t_ranges(config)

config is the whole config.json dict.
"""

import numpy as np
from core.layout import get_led_positions


def _remap_t(t, zone_weights):
    """Map perimeter position t (0-1) to a position on the frequency scale (0-1).

    zone_weights: percentages of the perimeter for bass, mid and high, which each cover a third of the scale
    """
    b_pct = zone_weights[0] / 100.0
    m_pct = zone_weights[1] / 100.0
    h_pct = zone_weights[2] / 100.0

    t_bound1 = b_pct
    t_bound2 = b_pct + m_pct

    c0, c1 = 0.0, 1.0 / 3.0
    c2, c3 = 1.0 / 3.0, 2.0 / 3.0
    c4, c5 = 2.0 / 3.0, 1.0

    t = max(0.0, min(1.0, t))

    if t <= t_bound1 and b_pct > 0:
        frac = t / b_pct
        return c0 + frac * (c1 - c0)
    elif t <= t_bound2 and m_pct > 0:
        frac = (t - t_bound1) / m_pct
        return c2 + frac * (c3 - c2)
    elif h_pct > 0:
        frac = (t - t_bound2) / h_pct
        return c4 + frac * (c5 - c4)
    else:
        return t


def _led_positions_on_grid(config):
    """Returns (screen_w, screen_h, positions, sides) for a virtual screen with the grid's aspect ratio."""
    mirror_cfg = config.get("mirror", {})
    screen_w = mirror_cfg.get("grid_cols", 64) * 40
    screen_h = mirror_cfg.get("grid_rows", 32) * 40
    positions, sides = get_led_positions(
        screen_w, screen_h,
        config["layout"]["segments"], config["device"]["led_count"],
        orientation=mirror_cfg.get("orientation", "auto"),
        portrait_rotation=mirror_cfg.get("portrait_rotation", "cw"),
    )
    return screen_w, screen_h, positions, sides


def _compute_led_perimeter_t(config):
    """Return (n_leds,) float64, from 0 at the bottom centre to 1 at the top centre.

    The left and the right half of the monitor have the same values.
    """
    screen_w, screen_h, positions, sides = _led_positions_on_grid(config)
    led_count = len(positions)

    cx = screen_w / 2.0
    half_bottom = screen_w / 2.0
    side_height = screen_h
    half_top = screen_w / 2.0
    half_perimeter = half_bottom + side_height + half_top

    perimeter_t = np.zeros(led_count, dtype=np.float64)

    for i in range(led_count):
        x, y = positions[i, 0], positions[i, 1]
        side = sides[i]

        if side == "bottom":
            dist = abs(x - cx)
        elif side == "left" or side == "right":
            dist = half_bottom + (screen_h - y)
        elif side == "top":
            dist_to_center = abs(x - cx)
            dist = half_bottom + side_height + (half_top - dist_to_center)
        else:
            dist = 0.0

        t = dist / half_perimeter if half_perimeter > 0 else 0.5
        perimeter_t[i] = max(0.0, min(1.0, t))

    return perimeter_t


def _compute_led_clockwise_t(config):
    """Return (n_leds,) float64 0-1, different for every LED.

    Starts at the top left corner: top, right, bottom, left.
    """
    screen_w, screen_h, positions, sides = _led_positions_on_grid(config)
    led_count = len(positions)

    full_perimeter = 2.0 * (screen_w + screen_h)
    if full_perimeter <= 0:
        return np.linspace(0, 1, led_count)

    clockwise_t = np.zeros(led_count, dtype=np.float64)

    for i in range(led_count):
        x, y = positions[i, 0], positions[i, 1]
        side = sides[i]

        if side == "top":
            dist = x
        elif side == "right":
            dist = screen_w + y
        elif side == "bottom":
            dist = screen_w + screen_h + (screen_w - x)
        elif side == "left":
            dist = 2.0 * screen_w + screen_h + (screen_h - y)
        else:
            dist = 0.0

        clockwise_t[i] = max(0.0, min(dist / full_perimeter, 0.9999))

    return clockwise_t


def compute_led_normalized_y(config):
    """Return (n_leds,) float64, from 0 at the bottom centre to 1 at the top centre."""
    return _compute_led_perimeter_t(config)


def _compute_led_band_mapping(perimeter_t, n_bands, zone_weights):
    """Return (n_leds,) float64 band positions 0 to n_bands - 1, not rounded."""
    led_count = len(perimeter_t)
    band_indices = np.zeros(led_count, dtype=np.float64)

    for i in range(led_count):
        remapped = _remap_t(perimeter_t[i], zone_weights)
        band_indices[i] = remapped * (n_bands - 1)

    return band_indices


def _build_led_zone_map_by_side(config, n_zones):
    """Return (n_leds,) int32 zone indices."""
    screen_w, screen_h, positions, sides = _led_positions_on_grid(config)
    led_count = len(positions)

    mapping = np.zeros(led_count, dtype=np.int32)

    if n_zones == 1:
        pass

    elif n_zones == 2:
        cy = screen_h / 2.0
        for i in range(led_count):
            side = sides[i]
            if side == "top":
                mapping[i] = 0
            elif side == "bottom":
                mapping[i] = 1
            elif side in ("left", "right"):
                y = positions[i, 1]
                mapping[i] = 0 if y <= cy else 1
            else:
                mapping[i] = 0

    elif n_zones == 4:
        cx, cy = screen_w / 2.0, screen_h / 2.0
        for i in range(led_count):
            x, y = positions[i]
            if x <= cx:
                mapping[i] = 0 if y <= cy else 3
            else:
                mapping[i] = 1 if y <= cy else 2

    elif n_zones == 8:
        cx, cy = screen_w / 2.0, screen_h / 2.0
        for i in range(led_count):
            x, y = positions[i]
            side = sides[i]
            if side == "top":
                mapping[i] = 0 if x <= cx else 1
            elif side == "right":
                mapping[i] = 2 if y <= cy else 3
            elif side == "bottom":
                mapping[i] = 4 if x >= cx else 5
            elif side == "left":
                mapping[i] = 6 if y >= cy else 7
            else:
                mapping[i] = 0

    else:
        for i in range(led_count):
            side = sides[i]
            x, y = positions[i]

            if side == "top":
                progress = x / screen_w if screen_w > 0 else 0.5
                cw_t = 0.00 + progress * 0.25
            elif side == "right":
                progress = y / screen_h if screen_h > 0 else 0.5
                cw_t = 0.25 + progress * 0.25
            elif side == "bottom":
                progress = 1.0 - (x / screen_w if screen_w > 0 else 0.5)
                cw_t = 0.50 + progress * 0.25
            elif side == "left":
                progress = 1.0 - (y / screen_h if screen_h > 0 else 0.5)
                cw_t = 0.75 + progress * 0.25
            else:
                cw_t = 0.0

            cw_t = max(0.0, min(cw_t, 0.9999))
            mapping[i] = int(cw_t * n_zones)

    return mapping


def per_led_to_zone_colors(per_led_colors, zone_map, n_zones):
    """Return (n_zones, 3) float32 mean colours."""
    zone_colors = np.zeros((n_zones, 3), dtype=np.float32)
    zone_counts = np.zeros(n_zones, dtype=np.int32)

    for i in range(len(per_led_colors)):
        zi = zone_map[i]
        if 0 <= zi < n_zones:
            zone_colors[zi] += per_led_colors[i]
            zone_counts[zi] += 1

    for zi in range(n_zones):
        if zone_counts[zi] > 0:
            zone_colors[zi] /= zone_counts[zi]

    return zone_colors


_SIDES = ("bottom", "left", "top", "right")


def compute_side_t_ranges(config):
    """Return {side: (lowest, highest clockwise position)}; (0.0, 0.0) for a side without LEDs."""
    screen_w, screen_h, positions, sides = _led_positions_on_grid(config)
    led_count = len(positions)

    cw_t = _compute_led_clockwise_t(config)

    side_ranges = {}
    for side in _SIDES:
        t_vals = [cw_t[i] for i in range(led_count) if sides[i] == side]
        if t_vals:
            side_ranges[side] = (min(t_vals), max(t_vals))
        else:
            side_ranges[side] = (0.0, 0.0)

    return side_ranges
