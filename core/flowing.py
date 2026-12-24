"""Flowing effect: dominant screen colours rotate clockwise around the monitor.

FlowPalette(n_colors)
    update_from_screen(per_led_colors)   extract a new palette and start the crossfade
    tick(dt, bass, mid, high, base_speed)
render_flowing(clockwise_t, palette, ...) -> (n_leds, 3) float32 RGB 0-255

Used with audio (bass changes brightness and speed, mid the hue drift) and for plain mirroring (energies 0).
"""

import numpy as np
from core.color_extract import extract_dominant_colors
from core.hsv_utils import rgb_to_hsv, hsv_to_rgb, lerp_hsv

FLOW_N_COLORS = 5
FLOW_BASE_SPEED = 0.08         # perimeters per second
FLOW_TRANSITION_DURATION = 2.0 # seconds
FLOW_HSV_DRIFT_MAX = 0.15      # hue shift (0-1 scale) before the factor 0.016 in render_flowing

FLOW_WIDTH_MIN = 0.04          # share of the perimeter; colour with a small area
FLOW_WIDTH_MAX = 0.08          # colour with a large area

FLOW_BRIGHTNESS_MIN = 0.9      # colour with a small area
FLOW_BRIGHTNESS_MAX = 1.2      # colour with a large area

FLOW_BASS_BRIGHT_RANGE = 0.6   # added at bass = 1
FLOW_MID_DRIFT_BOOST = 0.5     # relative drift increase at mid = 1
FLOW_BASS_SPEED_BOOST = 0.02   # perimeters per second at bass = 1

# RGB distance from the previous palette, average and largest
_WARM_START_RESET_THRESHOLD = 80.0
_WARM_START_PER_CENTROID_THRESHOLD = 120.0

# RGB distance to every colour now on the screen
_GHOST_DISTANCE_THRESHOLD = 60.0

# Shown until the first screen frame arrives
_DEFAULT_INIT_COLORS = np.array([
    [255, 200, 150],  # warm white
    [200, 150, 255],  # light purple
    [150, 220, 255],  # sky blue
    [255, 180, 100],  # orange
    [180, 255, 200],  # mint
], dtype=np.float32)


def _smooth_step(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _min_dist_to_set(color, color_set):
    dists = np.sqrt(np.sum((color_set - color) ** 2, axis=1))
    return float(np.min(dists))


class FlowBlob:
    __slots__ = (
        "color_current", "color_target", "color_start",
        "phase", "speed", "width", "brightness",
        "hsv_drift_rate", "hsv_drift_phase",
    )

    def __init__(self, color, phase, speed, width, brightness, drift_rate):
        self.color_current = np.array(color, dtype=np.float32)
        self.color_target = np.array(color, dtype=np.float32)
        self.color_start = np.array(color, dtype=np.float32)
        self.phase = phase
        self.speed = speed
        self.width = width
        self.brightness = brightness
        self.hsv_drift_rate = drift_rate
        self.hsv_drift_phase = 0.0


class FlowPalette:
    def __init__(self, n_colors=FLOW_N_COLORS):
        self.n_colors = n_colors
        self.blobs = []
        self.transition_progress = 1.0
        self.transition_duration = FLOW_TRANSITION_DURATION
        self._prev_centroids = None

        self._init_default_blobs()

    def _init_default_blobs(self):
        self.blobs = []
        for i in range(self.n_colors):
            color = _DEFAULT_INIT_COLORS[i % len(_DEFAULT_INIT_COLORS)]
            phase = i / self.n_colors
            speed = FLOW_BASE_SPEED + np.random.uniform(-0.02, 0.02)
            width = FLOW_WIDTH_MIN + (FLOW_WIDTH_MAX - FLOW_WIDTH_MIN) * 0.5
            brightness = (FLOW_BRIGHTNESS_MIN + FLOW_BRIGHTNESS_MAX) / 2
            drift = np.random.uniform(0.02, FLOW_HSV_DRIFT_MAX)
            self.blobs.append(FlowBlob(color, phase, speed, width, brightness, drift))

    def update_from_screen(self, per_led_colors):
        """per_led_colors: (n, 3) RGB 0-255."""
        if per_led_colors is None or len(per_led_colors) == 0:
            return

        fresh_colors, fresh_ratios = extract_dominant_colors(
            per_led_colors,
            n_colors=self.n_colors,
            black_threshold=15,
            prev_centroids=None,
        )

        use_warm_start = False
        if self._prev_centroids is not None:
            per_centroid_dists = np.sqrt(np.sum(
                (fresh_colors - self._prev_centroids) ** 2, axis=1
            ))
            avg_dist = float(np.mean(per_centroid_dists))
            max_dist = float(np.max(per_centroid_dists))

            use_warm_start = (
                avg_dist < _WARM_START_RESET_THRESHOLD
                and max_dist < _WARM_START_PER_CENTROID_THRESHOLD
            )

        if use_warm_start:
            warm_colors, warm_ratios = extract_dominant_colors(
                per_led_colors,
                n_colors=self.n_colors,
                black_threshold=15,
                prev_centroids=self._prev_centroids,
            )

            # Warm-started K-means can hold on to colours that left the screen
            final_colors = warm_colors.copy()
            final_ratios = warm_ratios.copy()

            for i in range(self.n_colors):
                min_dist = _min_dist_to_set(warm_colors[i], fresh_colors)
                if min_dist > _GHOST_DISTANCE_THRESHOLD:
                    best_fresh_idx = np.argmin(
                        np.sqrt(np.sum((fresh_colors - warm_colors[i]) ** 2, axis=1))
                    )
                    final_colors[i] = fresh_colors[best_fresh_idx]
                    final_ratios[i] = fresh_ratios[best_fresh_idx]

            colors, ratios = final_colors, final_ratios
        else:
            colors, ratios = fresh_colors, fresh_ratios

        for i in range(min(len(self.blobs), self.n_colors)):
            blob = self.blobs[i]
            blob.color_start = blob.color_current.copy()
            blob.color_target = colors[i].copy()

            area = ratios[i] if i < len(ratios) else 0.2
            blob.width = FLOW_WIDTH_MIN + area * (FLOW_WIDTH_MAX - FLOW_WIDTH_MIN)
            blob.brightness = FLOW_BRIGHTNESS_MIN + area * (FLOW_BRIGHTNESS_MAX - FLOW_BRIGHTNESS_MIN)

        self._prev_centroids = colors.copy()
        self.transition_progress = 0.0

    def tick(self, dt, bass, mid, high, base_speed=FLOW_BASE_SPEED):
        """dt in seconds, energies 0-1, base_speed in perimeters per second."""
        if self.transition_progress < 1.0:
            self.transition_progress += dt / self.transition_duration
            self.transition_progress = min(1.0, self.transition_progress)

        t = _smooth_step(self.transition_progress)
        for blob in self.blobs:
            blob.color_current = lerp_hsv(blob.color_start, blob.color_target, t)

        for blob in self.blobs:
            speed_offset = blob.speed - FLOW_BASE_SPEED
            effective_speed = base_speed + speed_offset
            blob.phase += effective_speed * dt
            blob.phase += bass * FLOW_BASS_SPEED_BOOST * dt
            blob.phase %= 1.0

        for blob in self.blobs:
            blob.hsv_drift_phase += dt * 1.5


def render_flowing(clockwise_t, palette, bass, brightness, mid=0.0,
                   min_brightness=0.05):
    """clockwise_t: LED positions 0-1. min_brightness is the level at bass = 0, limited to 0.02 or more."""
    n_leds = len(clockwise_t)
    rgb = np.zeros((n_leds, 3), dtype=np.float64)

    for blob in palette.blobs:
        delta = clockwise_t - blob.phase
        delta = delta - np.round(delta)

        w = blob.width
        if w <= 0:
            continue
        two_sigma_sq = 2.0 * w * w
        influence = np.exp(-(delta * delta) / two_sigma_sq)

        # color_current stays unshifted so that the crossfade still ends on its target
        render_color = blob.color_current
        if blob.hsv_drift_rate > 0:
            drift_amp = blob.hsv_drift_rate * (1.0 + mid * FLOW_MID_DRIFT_BOOST)
            h, s, v = rgb_to_hsv(blob.color_current)
            h_delta = drift_amp * 0.016 * np.sin(blob.hsv_drift_phase + blob.phase * 6.28)
            render_color = hsv_to_rgb((h + h_delta) % 1.0, s, v)

        color_scaled = render_color * blob.brightness * influence[:, np.newaxis]
        rgb += color_scaled

    bass_floor = max(min_brightness, 0.02)
    bass_mod = bass_floor + bass * FLOW_BASS_BRIGHT_RANGE
    rgb *= bass_mod * brightness

    # Scaling all channels keeps the hue
    max_per_led = rgb.max(axis=1, keepdims=True)
    scale = np.where(max_per_led > 255, 255.0 / max_per_led, 1.0)
    rgb *= scale

    np.clip(rgb, 0, 255, out=rgb)
    return rgb.astype(np.float32)
