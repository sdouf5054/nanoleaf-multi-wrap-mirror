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

# Dark colours of album art, max(R, G, B); compared on 195 covers with a simulated strip
_DARK_LEVEL = 60        # looks switched off on the strip; a second such colour left half of the LEDs unlit
_DIM_LEVEL = 90         # not worth a second slot, e.g. the navy that YouTube adds beside a cover
_SPARE_MIN_SHARE = 0.003        # of the pixels, for the colours that take such a slot instead

# Accents of album art: hues that the palette lacks, such as a small symbol or the pink of several
# scattered things; compared on 191 covers as frames of 64x32
_ACCENT_MAX = 2
_ACCENT_MIN_CELLS = 3           # of one connected patch; single cells are noise
_ACCENT_MIN_VIVIDNESS = 0.6     # chroma of the most vivid cell of that patch, relative to the top 1 % of the picture
_ACCENT_MIN_CHROMA = (0.05, 0.10)       # limits of the chroma that results; green hair on a grey cover has 0.066
_ACCENT_EDGE_VIVIDNESS = 0.8    # relative to that chroma, for the other cells, which are mixed with the surroundings
_ACCENT_EDGE_CHROMA = 0.06      # is enough for them in any picture
_ACCENT_HUE_DISTANCE = np.radians(60)
_ACCENT_HUE_RANGE = np.radians(30)      # to both sides; shades within it count as one hue
_ACCENT_CHROMA_EXPONENT = 1.5   # with 1 the shade was duller than what one notices, e.g. a grey-blue for a sky
_NEUTRAL_CHROMA = 0.04          # the hue of greyer palette colours is not noticeable

# https://bottosson.github.io/posts/oklab/
_RGB_TO_LMS = np.array([[0.4122214708, 0.5363325363, 0.0514459929],
                        [0.2119034982, 0.6806995451, 0.1073969566],
                        [0.0883024619, 0.2817188376, 0.6299787005]])
_LMS_TO_OKLAB = np.array([[0.2104542553, 0.7936177850, -0.0040720468],
                          [1.9779984951, -2.4285922050, 0.4505937099],
                          [0.0259040371, 0.7827717662, -0.8086757660]])


def extract_dominant_colors(pixels, n_colors=5, black_threshold=BLACK_THRESHOLD_DEFAULT,
                            prev_colors=None, artwork_shape=None):
    """Small areas count too if their colour is vivid or unlike the rest.

    Args:
        pixels: (n, 3)
        prev_colors: (n_colors, 3) result of the previous call, or None; only decides the order
        artwork_shape: (rows, cols) if the pixels are album art, where up to two hues count as well
            that are small or scattered, and dark colours get one slot at most if there are others;
            None for the screen, where small patches come and go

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

    ranking = _rank_colors(*_group_similar(valid), n_colors, artwork_shape is not None)
    colors, ratios = _first_colors(*ranking, n_colors)

    accents = []
    while artwork_shape and len(accents) < _ACCENT_MAX:
        accent = _find_accent(pixels, artwork_shape, colors, black_threshold)
        if accent is None:
            break
        accents.append(accent)
        # Without the colour that the next accent replaces, whose hue could otherwise get lost to a weaker one
        colors = np.vstack([_first_colors(*ranking, n_colors - len(accents) - 1)[0], *(color for color, _ in accents)])
    if accents:
        accent_shares = np.array([n_cells for _, n_cells in accents]) / len(valid)
        colors, ratios = _first_colors(*ranking, n_colors - len(accents))
        colors = np.vstack([colors, *(color for color, _ in accents)])
        ratios = np.append(ratios * (1.0 - accent_shares.sum()), accent_shares)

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


def _rank_colors(rgb, shares, n_colors, artwork):
    """Return (rgb, shares, distances, repeatable, picks).

    rgb: (n, 3), shares: (n,) with the sum 1
    repeatable: (n,) bool, False for colours that should not fill spare slots
    picks: up to n_colors indices, the most important first
    """
    lab = _to_oklab(rgb)
    distances = np.linalg.norm(lab[:, None] - lab[None], axis=2)
    same_shade = (distances < _SAME_SHADE).astype(np.float64)   # bool is several times slower with @
    vividness = 1.0 + _CHROMA_WEIGHT * np.hypot(lab[:, 1], lab[:, 2])

    level = rgb.max(axis=1)
    lit = level >= _DARK_LEVEL
    if not artwork or shares[lit].sum() < _SPARE_MIN_SHARE:
        lit[:] = True       # the screen, or a black cover without any other colour

    picks = [int((same_shade @ shares).argmax())]
    while len(picks) < n_colors:
        to_picks = distances[:, picks].min(axis=1)
        free = to_picks >= _MIN_DISTANCE
        if not lit[picks].all():
            free &= lit
        area = same_shade @ (shares * free)
        appeal = area ** _SHARE_EXPONENT * vividness * to_picks * free
        score = appeal * (area >= _MIN_SHARE)
        if artwork and score.max() <= 0:
            areas = np.bincount(distances[:, picks].argmin(axis=1), shares, minlength=len(picks))
            if level[picks[areas.argmax()]] < _DIM_LEVEL:
                score = appeal * (lit & (area >= _SPARE_MIN_SHARE))
        best = int(score.argmax())
        if score[best] <= 0:
            break
        picks.append(best)
    return rgb, shares, distances, lit, picks


def _first_colors(rgb, shares, distances, repeatable, picks, n_colors):
    """Return (colors, ratios), n_colors each, from the first picks of _rank_colors()."""
    picks = picks[:n_colors]
    nearest = distances[:, picks].argmin(axis=1)
    ratios = np.bincount(nearest, shares, minlength=len(picks))
    colors = np.array([
        np.average(rgb, axis=0, weights=shares * (distances[pick] < _SAME_SHADE) * (nearest == i))
        for i, pick in enumerate(picks)
    ])

    repeats = np.ones(len(picks), dtype=np.int32)
    candidates = repeatable[picks] if repeatable[picks].any() else np.ones(len(picks), dtype=bool)
    while repeats.sum() < n_colors:
        repeats[(ratios * candidates / (repeats + 1)).argmax()] += 1
    return np.repeat(colors, repeats, axis=0), np.repeat(ratios / repeats, repeats)


def _find_accent(pixels, shape, colors, black_threshold):
    """Return (color, n_cells) of the most vivid hue that is not in colors, or None.

    The cells of a hue may be scattered, but some of them have to form a patch.
    """
    lab = _to_oklab(pixels)
    chroma, hue = np.hypot(lab[:, 1], lab[:, 2]), np.arctan2(lab[:, 2], lab[:, 1])
    min_chroma = np.clip(_ACCENT_MIN_VIVIDNESS * np.percentile(chroma, 99), *_ACCENT_MIN_CHROMA)
    edge_chroma = min(_ACCENT_EDGE_VIVIDNESS * min_chroma, _ACCENT_EDGE_CHROMA)
    candidate = (chroma >= edge_chroma) & (pixels.max(axis=1) > black_threshold)
    for _, a, b in _to_oklab(colors):
        if np.hypot(a, b) >= _NEUTRAL_CHROMA:
            candidate &= _hue_distance(hue, np.arctan2(b, a)) >= _ACCENT_HUE_DISTANCE

    centers = np.radians(np.arange(0, 360, 10))
    families = candidate & (_hue_distance(hue, centers[:, None]) <= _ACCENT_HUE_RANGE)
    glow = families @ (chroma * lab[:, 0])      # dark cells hardly light the LEDs
    for i in np.argsort(-glow, kind="stable"):
        if glow[i] <= 0:
            break
        family = families[i]
        if any(len(patch) >= _ACCENT_MIN_CELLS and chroma[patch].max() >= min_chroma
               for patch in _connected_patches(family.reshape(shape))):
            return _vivid_shade(pixels[family]), int(family.sum())
    return None


def _hue_distance(a, b):
    """Angles in radians. Return 0 to pi."""
    return np.abs((a - b + np.pi) % (2 * np.pi) - np.pi)


def _vivid_shade(pixels):
    """Return the (3,) colour that stands out most among pixels of one hue; a single odd cell does not."""
    rgb, shares = _group_similar(pixels)
    lab = _to_oklab(rgb)
    same_shade = np.linalg.norm(lab[:, None] - lab[None], axis=2) < _SAME_SHADE
    chroma = np.hypot(lab[:, 1], lab[:, 2])
    best = ((same_shade @ shares) ** _SHARE_EXPONENT * chroma ** _ACCENT_CHROMA_EXPONENT * lab[:, 0]).argmax()
    return np.average(rgb, axis=0, weights=shares * same_shade[best])


def _connected_patches(mask):
    """mask: (rows, cols) bool. Return arrays of flat indices of the True cells that touch, also at corners."""
    cols = mask.shape[1]
    free = set(np.flatnonzero(mask).tolist())
    patches = []
    while free:
        patch = [free.pop()]
        for cell in patch:      # grows while it is read
            row, col = divmod(cell, cols)
            for r in range(row - 1, row + 2):
                for c in range(max(col - 1, 0), min(col + 2, cols)):
                    if r * cols + c in free:
                        free.remove(r * cols + c)
                        patch.append(r * cols + c)
        patches.append(np.array(sorted(patch)))
    return patches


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
