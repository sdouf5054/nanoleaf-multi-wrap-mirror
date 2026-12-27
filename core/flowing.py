"""Flowing effect: shafts of light in the dominant screen colours drift, merge and part around the monitor.

Like sunlight through a curtain: every colour has two shafts, and one grows while the other fades.
They move in both directions, and a new one starts where it is darkest.
With glitter, single points flash up inside them, like sun on water.

FlowPalette(n_colors)
    update_from_screen(pixels, artwork_shape)   extract a new palette and start the crossfade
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

# Shafts; simulated with three covers at the default speed, a colour was hidden for 6 s at most, in one case of ten for 10 s
SHAFT_SPEED = (0.15, 0.6)      # relative to base_speed, in either direction
SHAFT_LIFE = (0.77, 1.43)      # perimeters at base_speed, 7-13 s at the default setting of 0.11 per second
SHAFT_WIDTH = (0.8, 1.6)       # relative to the width of the colour; wider is brighter but hides colours for longer
SHAFT_CONTRAST = 3             # 1 would mix the colours of merging shafts evenly, which looks muddy
SHAFT_MERGED_LEVEL = 1.15      # limit of the light where shafts merge, 1 is the middle of a single shaft

# Glints; the last three are for glitter = 1
GLINT_COUNT = 14
GLINT_LIFE = (0.5, 1.3)        # seconds
GLINT_HEIGHT = (0.4, 1.0)
GLINT_WIDTH = 0.018            # share of the perimeter, 0.8 LEDs of a wrap with 45
GLITTER_DIM = 0.4              # taken from the light between the glints, so that bright colours have room to flash
GLITTER_GAIN = 1.2             # relative to the light at that place
GLITTER_WHITE = 0.7            # white added, relative to the brightest channel at that place

_GRID = np.arange(100) / 100    # positions to look for the darkest place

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


class FlowBlob:
    __slots__ = (
        "color_current", "color_target", "color_start",
        "width", "brightness",
        "hsv_drift_rate", "hsv_drift_phase",
    )

    def __init__(self, color, width, brightness, drift_rate, drift_phase):
        self.color_current = np.array(color, dtype=np.float32)
        self.color_target = np.array(color, dtype=np.float32)
        self.color_start = np.array(color, dtype=np.float32)
        self.width = width
        self.brightness = brightness
        self.hsv_drift_rate = drift_rate
        self.hsv_drift_phase = drift_phase


class FlowPalette:
    def __init__(self, n_colors=FLOW_N_COLORS):
        self.n_colors = n_colors
        self.blobs = []
        self.transition_progress = 1.0
        self.transition_duration = FLOW_TRANSITION_DURATION
        self._prev_colors = None

        self._init_default_blobs()
        self._init_shafts()
        self.glint_age = np.random.uniform(0.0, 1.0, GLINT_COUNT)       # 0-1, brightest at 0.5
        self.glint_position = np.random.uniform(0.0, 1.0, GLINT_COUNT)
        self.glint_life = np.random.uniform(*GLINT_LIFE, GLINT_COUNT)
        self.glint_height = np.random.uniform(*GLINT_HEIGHT, GLINT_COUNT)

    def _init_default_blobs(self):
        self.blobs = []
        for i in range(self.n_colors):
            color = _DEFAULT_INIT_COLORS[i % len(_DEFAULT_INIT_COLORS)]
            width = FLOW_WIDTH_MIN + (FLOW_WIDTH_MAX - FLOW_WIDTH_MIN) * 0.5
            brightness = (FLOW_BRIGHTNESS_MIN + FLOW_BRIGHTNESS_MAX) / 2
            drift = np.random.uniform(0.02, FLOW_HSV_DRIFT_MAX)
            self.blobs.append(FlowBlob(color, width, brightness, drift, 2 * np.pi * i / self.n_colors))

    def _init_shafts(self):
        """All arrays are (n_colors, 2) except shaft_life, which both shafts of a colour share."""
        n = self.n_colors
        age = np.random.uniform(0.0, 1.0, n)
        self.shaft_age = np.stack([age, (age + 0.5) % 1.0], axis=1)     # 0-1, brightest at 0.5
        self.shaft_life = np.random.permutation(np.linspace(*SHAFT_LIFE, n))
        self.shaft_position = np.random.permutation(2 * n).reshape(n, 2) / (2 * n)
        self.shaft_speed = np.zeros((n, 2))
        self.shaft_width = np.zeros((n, 2))
        for shaft in np.ndindex(n, 2):
            self._vary_shaft(shaft)

    def _vary_shaft(self, shaft):
        self.shaft_speed[shaft] = np.random.choice([-1, 1]) * np.random.uniform(*SHAFT_SPEED)
        self.shaft_width[shaft] = np.random.uniform(*SHAFT_WIDTH)

    def light(self, positions):
        """positions: (n,) 0-1. Return (n, n_colors), 1 in the middle of a fully grown shaft."""
        delta = np.asarray(positions)[:, None, None] - self.shaft_position
        delta -= np.round(delta)
        width = self.shaft_width * np.array([[blob.width] for blob in self.blobs])
        growth = np.sin(np.pi * self.shaft_age) ** 2    # both shafts of a colour add up to 1
        return (np.exp(-delta ** 2 / (2.0 * width ** 2)) * growth).sum(axis=2)

    def glints(self, positions):
        """positions: (n,) 0-1. Return (n,) 0-1."""
        delta = np.asarray(positions)[:, None] - self.glint_position
        delta -= np.round(delta)
        height = np.sin(np.pi * self.glint_age) ** 2 * self.glint_height
        return np.minimum((np.exp(-delta ** 2 / (2.0 * GLINT_WIDTH ** 2)) * height).sum(axis=1), 1.0)

    def update_from_screen(self, pixels, artwork_shape=None):
        """pixels: (n, 3) RGB 0-255 of the whole picture; averages per LED have lost its small areas.

        artwork_shape: (rows, cols) if the picture is album art, None for the screen
        """
        if pixels is None or len(pixels) == 0:
            return

        colors, ratios = extract_dominant_colors(
            pixels,
            n_colors=self.n_colors,
            black_threshold=15,
            prev_colors=self._prev_colors,
            artwork_shape=artwork_shape,
        )

        for i in range(min(len(self.blobs), self.n_colors)):
            blob = self.blobs[i]
            blob.color_start = blob.color_current.copy()
            blob.color_target = colors[i].copy()

            area = ratios[i] if i < len(ratios) else 0.2
            blob.width = FLOW_WIDTH_MIN + area * (FLOW_WIDTH_MAX - FLOW_WIDTH_MIN)
            blob.brightness = FLOW_BRIGHTNESS_MIN + area * (FLOW_BRIGHTNESS_MAX - FLOW_BRIGHTNESS_MIN)

        self._prev_colors = colors.copy()
        self.transition_progress = 0.0

    def tick(self, dt, bass, mid, high, base_speed=FLOW_BASE_SPEED):
        """dt in seconds, energies 0-1, base_speed in perimeters per second."""
        if self.transition_progress < 1.0:
            self.transition_progress += dt / self.transition_duration
            self.transition_progress = min(1.0, self.transition_progress)

        t = _smooth_step(self.transition_progress)
        for blob in self.blobs:
            blob.color_current = lerp_hsv(blob.color_start, blob.color_target, t)

        travel = (base_speed + bass * FLOW_BASS_SPEED_BOOST) * dt
        self.shaft_position = (self.shaft_position + self.shaft_speed * travel) % 1.0
        self.shaft_age += travel / self.shaft_life[:, None]
        for shaft in zip(*np.nonzero(self.shaft_age >= 1.0)):
            self.shaft_age[shaft] %= 1.0
            self._vary_shaft(shaft)
            darkest = _GRID[self.light(_GRID).sum(axis=1).argmin()]
            # Reaches that place when it is brightest
            self.shaft_position[shaft] = (darkest - self.shaft_speed[shaft] * self.shaft_life[shaft[0]] * 0.5) % 1.0

        self.glint_age += dt / self.glint_life
        for i in np.flatnonzero(self.glint_age >= 1.0):
            self.glint_age[i] %= 1.0
            self.glint_position[i] = np.random.uniform()
            self.glint_life[i] = np.random.uniform(*GLINT_LIFE)
            self.glint_height[i] = np.random.uniform(*GLINT_HEIGHT)

        for blob in self.blobs:
            blob.hsv_drift_phase += dt * 1.5


def _limit(rgb):
    """Scaling all channels of an LED keeps the hue."""
    return rgb * (255.0 / np.maximum(rgb.max(axis=1, keepdims=True), 255.0))


def render_flowing(clockwise_t, palette, bass, brightness, mid=0.0,
                   min_brightness=0.05, glitter=0.0):
    """clockwise_t: LED positions 0-1. min_brightness is the level at bass = 0, limited to 0.02 or more.

    glitter: 0-1, strength of the glints
    """
    colors = np.zeros((len(palette.blobs), 3))
    for i, blob in enumerate(palette.blobs):
        # color_current stays unshifted so that the crossfade still ends on its target
        render_color = blob.color_current
        if blob.hsv_drift_rate > 0:
            drift_amp = blob.hsv_drift_rate * (1.0 + mid * FLOW_MID_DRIFT_BOOST)
            h, s, v = rgb_to_hsv(blob.color_current)
            h_delta = drift_amp * 0.016 * np.sin(blob.hsv_drift_phase)
            render_color = hsv_to_rgb((h + h_delta) % 1.0, s, v)

        colors[i] = render_color * blob.brightness

    light = palette.light(clockwise_t)
    weights = light ** SHAFT_CONTRAST + 1e-12
    rgb = weights @ colors / weights.sum(axis=1, keepdims=True)
    rgb *= np.minimum(light.sum(axis=1, keepdims=True), SHAFT_MERGED_LEVEL)

    bass_floor = max(min_brightness, 0.02)
    bass_mod = bass_floor + bass * FLOW_BASS_BRIGHT_RANGE
    rgb *= bass_mod * brightness

    rgb = _limit(rgb)
    if glitter > 0:
        glints = glitter * palette.glints(clockwise_t)[:, None]
        white = GLITTER_WHITE * rgb.max(axis=1, keepdims=True)
        rgb = _limit(rgb * (1.0 - GLITTER_DIM * glitter) + glints * (GLITTER_GAIN * rgb + white))

    np.clip(rgb, 0, 255, out=rgb)
    return rgb.astype(np.float32)
