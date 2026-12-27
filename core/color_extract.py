"""Dominant colours of a set of pixels, with numpy only.

extract_dominant_colors(pixels, n_colors, ...)            palette of clearly different colours
extract_zone_dominant(per_led_colors, zone_map, n_zones, ...)   one colour per zone
Colours are RGB 0-255. Pixels at or below black_threshold (max of R, G, B) are ignored.
"""

import numpy as np

from core.hsv_utils import (
    saturation_array as _saturation_array,
    amplify_saturation as _amplify_saturation,
)

BLACK_THRESHOLD_DEFAULT = 15   # max(R, G, B); darker pixels count as letterbox bars

# Compared on 20 album covers, a thumbnail and stills of two videos; distances are in Oklab, black to white is 1
_SAME_SHADE = 0.06      # colours this close are averaged into one palette colour
_MIN_DISTANCE = 0.08    # between two palette colours
_MIN_SHARE = 0.01       # of the pixels, 20 cells of a 64x32 frame
_SHARE_EXPONENT = 0.35  # 1 would rank by area alone; a face with 5 % of the area then loses to shades of red
_CHROMA_WEIGHT = 3.0    # the chroma of vivid colours is 0.2-0.3

# https://bottosson.github.io/posts/oklab/
_RGB_TO_LMS = np.array([[0.4122214708, 0.5363325363, 0.0514459929],
                        [0.2119034982, 0.6806995451, 0.1073969566],
                        [0.0883024619, 0.2817188376, 0.6299787005]])
_LMS_TO_OKLAB = np.array([[0.2104542553, 0.7936177850, -0.0040720468],
                          [1.9779984951, -2.4285922050, 0.4505937099],
                          [0.0259040371, 0.7827717662, -0.8086757660]])


def extract_dominant_colors(pixels, n_colors=5, black_threshold=BLACK_THRESHOLD_DEFAULT,
                            prev_colors=None):
    """Small areas count too if their colour is vivid or unlike the rest.

    Args:
        pixels: (n, 3)
        prev_colors: (n_colors, 3) result of the previous call, or None; only decides the order

    Returns:
        colors: (n_colors, 3) float32, largest area first or in the order of prev_colors;
            colours repeat if the pixels have fewer different ones
        ratios: (n_colors,) float32 shares of the pixels, sum 1
    """
    pixels = np.asarray(pixels, dtype=np.float32)

    if pixels.ndim != 2 or pixels.shape[1] != 3:
        fallback = np.full((n_colors, 3), 128.0, dtype=np.float32)
        return fallback, np.full(n_colors, 1.0 / n_colors, dtype=np.float32)

    valid = _filter_black_pixels(pixels, black_threshold)

    if len(valid) < max(n_colors, 3):
        valid = pixels

    if len(valid) == 0:
        return np.zeros((n_colors, 3), dtype=np.float32), np.zeros(n_colors, dtype=np.float32)

    colors, ratios = _pick_colors(*_group_similar(valid), n_colors)

    if prev_colors is not None and prev_colors.shape == (n_colors, 3):
        # Keeps the order of the previous palette, so colours do not swap places
        order = _match_to_previous(colors, prev_colors)
    else:
        order = np.argsort(-ratios, kind="stable")

    return colors[order].astype(np.float32), ratios[order].astype(np.float32)


def _to_oklab(rgb):
    """rgb: (n, 3) 0-255. Return (n, 3): lightness 0-1 and two colour axes."""
    c = rgb / 255.0
    linear = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return np.cbrt(linear @ _RGB_TO_LMS.T) @ _LMS_TO_OKLAB.T


def _group_similar(pixels):
    """Return (rgb, shares): the mean colour and the share of the pixels of each 16x16x16 RGB cube in use."""
    r, g, b = pixels.astype(np.int32).T >> 4
    _, group, counts = np.unique(r * 256 + g * 16 + b, return_inverse=True, return_counts=True)
    sums = np.stack([np.bincount(group, pixels[:, i]) for i in range(3)], axis=1)
    return sums / counts[:, None], counts / len(pixels)


def _pick_colors(rgb, shares, n_colors):
    """Return (colors, ratios), n_colors each. rgb: (n, 3), shares: (n,) with the sum 1."""
    lab = _to_oklab(rgb)
    distances = np.linalg.norm(lab[:, None] - lab[None], axis=2)
    same_shade = distances < _SAME_SHADE
    vividness = 1.0 + _CHROMA_WEIGHT * np.hypot(lab[:, 1], lab[:, 2])

    picks = [int((same_shade @ shares).argmax())]
    while len(picks) < n_colors:
        to_picks = distances[:, picks].min(axis=1)
        free = to_picks >= _MIN_DISTANCE
        area = same_shade @ (shares * free)
        score = area ** _SHARE_EXPONENT * vividness * to_picks * (free & (area >= _MIN_SHARE))
        best = int(score.argmax())
        if score[best] <= 0:
            break
        picks.append(best)

    nearest = distances[:, picks].argmin(axis=1)
    ratios = np.bincount(nearest, shares, minlength=len(picks))
    colors = np.array([
        np.average(rgb, axis=0, weights=shares * same_shade[pick] * (nearest == i))
        for i, pick in enumerate(picks)
    ])

    repeats = np.ones(len(picks), dtype=np.int32)
    while repeats.sum() < n_colors:
        repeats[(ratios / (repeats + 1)).argmax()] += 1
    return np.repeat(colors, repeats, axis=0), np.repeat(ratios / repeats, repeats)


def extract_zone_dominant(per_led_colors, zone_map, n_zones,
                          black_threshold=BLACK_THRESHOLD_DEFAULT,
                          prev_zone_colors=None, smoothing=0.0,
                          saturation_boost=0.0):
    """Return (n_zones, 3) float32: the median of each zone, mixed with its vivid pixels.

    prev_zone_colors: previous result, or None for no smoothing
    smoothing: 0-1, weight of the previous colours for changes below 20; 0 from 80 on
    saturation_boost: 0-1, share of the vivid pixels
    """
    per_led_colors = np.asarray(per_led_colors, dtype=np.float32)
    zone_map = np.asarray(zone_map, dtype=np.int32)
    zone_colors = np.zeros((n_zones, 3), dtype=np.float32)

    for zi in range(n_zones):
        mask = zone_map == zi
        if not mask.any():
            continue

        zone_pixels = per_led_colors[mask]

        valid = _filter_black_pixels(zone_pixels, black_threshold)
        if len(valid) < 1:
            valid = zone_pixels
        if len(valid) == 0:
            continue

        median_color = np.median(valid, axis=0)

        if saturation_boost > 0 and len(valid) >= 3:
            sats = _saturation_array(valid)
            median_sat = float(np.median(sats))
            max_sat = float(sats.max())

            if max_sat > median_sat + 0.08 and max_sat > 0.10:
                high_threshold = median_sat + 0.05
                high_sat_mask = sats >= high_threshold

                if high_sat_mask.sum() >= 1:
                    high_pixels = valid[high_sat_mask]
                    high_sats = sats[high_sat_mask]

                    amplified = _amplify_saturation(high_pixels, high_sats)

                    weights = high_sats / high_sats.sum()
                    high_sat_color = (amplified * weights[:, np.newaxis]).sum(axis=0)

                    zone_colors[zi] = np.clip(
                        median_color * (1.0 - saturation_boost)
                        + high_sat_color * saturation_boost,
                        0, 255,
                    )
                else:
                    zone_colors[zi] = median_color
            else:
                zone_colors[zi] = median_color
        else:
            zone_colors[zi] = median_color

    if prev_zone_colors is not None and smoothing > 0:
        prev = np.asarray(prev_zone_colors, dtype=np.float32)
        for zi in range(n_zones):
            if prev[zi].max() <= 0:
                continue

            diff = float(np.abs(zone_colors[zi] - prev[zi]).max())

            if diff < 20:
                effective = smoothing
            elif diff < 80:
                effective = smoothing * (1.0 - (diff - 20) / 60.0)
            else:
                effective = 0.0

            zone_colors[zi] = (
                prev[zi] * effective
                + zone_colors[zi] * (1.0 - effective)
            )

    return zone_colors


def _match_to_previous(colors, prev_colors):
    """Return the index of the closest free colour for each previous one."""
    k = len(colors)
    used = set()
    order = np.full(k, -1, dtype=np.int32)

    for pi in range(k):
        best_ci = -1
        best_dist = float('inf')
        for ci in range(k):
            if ci in used:
                continue
            dist = float(np.sum((colors[ci] - prev_colors[pi]) ** 2))
            if dist < best_dist:
                best_dist = dist
                best_ci = ci
        if best_ci >= 0:
            order[pi] = best_ci
            used.add(best_ci)

    remaining = [ci for ci in range(k) if ci not in used]
    empty_slots = [pi for pi in range(k) if order[pi] == -1]
    for pi, ci in zip(empty_slots, remaining):
        order[pi] = ci

    return order


def _filter_black_pixels(pixels, threshold=BLACK_THRESHOLD_DEFAULT):
    if len(pixels) == 0:
        return pixels
    brightness = pixels.max(axis=1)
    return pixels[brightness > threshold]
