"""Dominant colours of a set of pixels, with numpy only.

extract_dominant_colors(pixels, n_colors, ...)            K-means palette
extract_zone_dominant(per_led_colors, zone_map, n_zones, ...)   one colour per zone
Colours are RGB 0-255. Pixels at or below black_threshold (max of R, G, B) are ignored.
"""

import numpy as np

from core.hsv_utils import (
    saturation_of as _saturation_of,
    saturation_array as _saturation_array,
    amplify_saturation as _amplify_saturation,
)

BLACK_THRESHOLD_DEFAULT = 15   # max(R, G, B); darker pixels count as letterbox bars
KMEANS_MAX_ITER = 10           # enough to converge with 75 LEDs
KMEANS_CONVERGE_ATOL = 1.0    # RGB distance per channel


def extract_dominant_colors(pixels, n_colors=5, black_threshold=BLACK_THRESHOLD_DEFAULT,
                            prev_centroids=None, saturation_weight=0.0):
    """Args:
        pixels: (n, 3)
        prev_centroids: (n_colors, 3) start values from the previous call, or None
        saturation_weight: 0-1, share of the saturation in the sort order; not used with prev_centroids

    Returns:
        colors: (n_colors, 3) float32, most important first or in the order of prev_centroids
        ratios: (n_colors,) float32 shares of the pixels, sum 1
    """
    pixels = np.asarray(pixels, dtype=np.float32)

    if pixels.ndim != 2 or pixels.shape[1] != 3:
        fallback = np.full((n_colors, 3), 128.0, dtype=np.float32)
        return fallback, np.full(n_colors, 1.0 / n_colors, dtype=np.float32)

    valid = _filter_black_pixels(pixels, black_threshold)

    if len(valid) < max(n_colors, 3):
        valid = pixels

    if len(valid) <= n_colors:
        colors = np.zeros((n_colors, 3), dtype=np.float32)
        ratios = np.zeros(n_colors, dtype=np.float32)
        for i in range(min(len(valid), n_colors)):
            colors[i] = valid[i]
            ratios[i] = 1.0 / len(valid)
        if len(valid) > 0:
            for i in range(len(valid), n_colors):
                colors[i] = valid[-1]
        return colors, ratios

    # 2. K-means
    centroids, labels, counts = _kmeans_numpy(
        valid, n_colors,
        max_iter=KMEANS_MAX_ITER,
        prev_centroids=prev_centroids,
    )

    if prev_centroids is not None and prev_centroids.shape == (n_colors, 3):
        # Keeps the order of the previous palette, so colours do not swap places
        order = _match_to_previous(centroids, prev_centroids)
    else:
        order = _score_order(centroids, counts, saturation_weight)

    centroids = centroids[order]
    counts = counts[order]

    total = counts.sum()
    ratios = (counts / total).astype(np.float32) if total > 0 else np.full(
        n_colors, 1.0 / n_colors, dtype=np.float32
    )

    return centroids.astype(np.float32), ratios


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


def _score_order(centroids, counts, saturation_weight=0.0):
    k = len(centroids)
    if saturation_weight <= 0:
        return np.argsort(-counts)

    total = counts.sum()
    if total <= 0:
        return np.arange(k)

    area_norm = counts / total
    sats = np.array([_saturation_of(centroids[i]) for i in range(k)])
    score = area_norm * (1.0 - saturation_weight) + sats * saturation_weight
    return np.argsort(-score)


def _match_to_previous(centroids, prev_centroids):
    """Return the index of the closest free centroid for each previous one."""
    k = len(centroids)
    used = set()
    order = np.full(k, -1, dtype=np.int32)

    for pi in range(k):
        best_ci = -1
        best_dist = float('inf')
        for ci in range(k):
            if ci in used:
                continue
            dist = float(np.sum((centroids[ci] - prev_centroids[pi]) ** 2))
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


def _kmeans_numpy(pixels, k, max_iter=KMEANS_MAX_ITER, prev_centroids=None):
    """Return (centroids, labels, counts). prev_centroids: start values, or None for K-means++."""
    n = len(pixels)

    if n <= k:
        centroids = np.zeros((k, 3), dtype=np.float32)
        centroids[:n] = pixels[:n]
        if n > 0:
            for i in range(n, k):
                centroids[i] = pixels[-1]
        labels = np.arange(min(n, k), dtype=np.int32)
        counts = np.ones(k, dtype=np.float64)
        return centroids, labels, counts

    if prev_centroids is not None and prev_centroids.shape == (k, 3):
        centroids = prev_centroids.copy().astype(np.float32)
    else:
        centroids = _kmeans_pp_init(pixels, k)

    labels = np.zeros(n, dtype=np.int32)
    counts = np.zeros(k, dtype=np.float64)

    for _ in range(max_iter):
        dists = np.array([np.sum((pixels - c) ** 2, axis=1) for c in centroids])
        labels = dists.argmin(axis=0).astype(np.int32)

        new_centroids = np.zeros_like(centroids)
        counts = np.zeros(k, dtype=np.float64)

        for ki in range(k):
            mask = labels == ki
            count = mask.sum()
            if count > 0:
                new_centroids[ki] = pixels[mask].mean(axis=0)
                counts[ki] = count
            else:
                new_centroids[ki] = centroids[ki]

        if np.allclose(centroids, new_centroids, atol=KMEANS_CONVERGE_ATOL):
            centroids = new_centroids
            break
        centroids = new_centroids

    return centroids, labels, counts


def _kmeans_pp_init(pixels, k):
    n = len(pixels)
    centroids = np.zeros((k, 3), dtype=np.float32)
    idx = np.random.randint(n)
    centroids[0] = pixels[idx]

    for ci in range(1, k):
        dists = np.array([np.sum((pixels - centroids[j]) ** 2, axis=1) for j in range(ci)])
        min_dists = dists.min(axis=0)
        total = min_dists.sum()
        if total > 0:
            idx = np.random.choice(n, p=min_dists / total)
        else:
            idx = np.random.randint(n)
        centroids[ci] = pixels[idx]

    return centroids
