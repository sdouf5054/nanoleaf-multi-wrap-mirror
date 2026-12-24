"""Conversion of a screen frame to LED colours.

ColorPipeline(weight_matrix, color_cfg, mirror_cfg)
    process(frame, prev_colors), process_raw(raw_rgb, prev_colors) -> (GRB bytes, RGB array)
    update_brightness(brightness), smoothing, smoothing_enabled

Order: grid average, gamma, green to red bleed, white balance and brightness, smoothing.
"""

import numpy as np
import cv2

from core.color_correction import ColorCorrection


class ColorPipeline:
    def __init__(self, weight_matrix, color_cfg, mirror_cfg):
        self.weight_matrix = weight_matrix
        self.grid_rows = mirror_cfg["grid_rows"]
        self.grid_cols = mirror_cfg["grid_cols"]
        self.n_leds = weight_matrix.shape[0]

        self.smoothing = mirror_cfg["smoothing_factor"]
        self.smoothing_enabled = True

        self.green_red_bleed = color_cfg["green_red_bleed"]
        self.brightness = mirror_cfg["brightness"]

        self._grb_buf = np.empty((self.n_leds, 3), dtype=np.uint8)

        self._cc = ColorCorrection(color_cfg)
        self._build_lut(color_cfg, self.brightness)

    def _build_lut(self, color_cfg, brightness):
        self._cc.rebuild(color_cfg)

        self._lut_r_gamma = self._cc.lut_r
        self._lut_g_gamma = self._cc.lut_g

        wb_bright_b = color_cfg.get("wb_b", 1.0) * brightness
        b_full = self._cc.lut_b * wb_bright_b
        self._lut_b_full = np.clip(b_full, 0, 255).astype(np.float32)

        self._wb_bright_r = np.float32(color_cfg.get("wb_r", 1.0) * brightness)
        self._wb_bright_g = np.float32(color_cfg.get("wb_g", 1.0) * brightness)

        self.green_red_bleed = color_cfg.get("green_red_bleed", 0.0)

    def update_brightness(self, brightness):
        if self.brightness == brightness:
            return
        old = self.brightness if self.brightness > 0 else 1.0
        ratio = np.float32(brightness / old)
        self._wb_bright_r *= ratio
        self._wb_bright_g *= ratio
        self._lut_b_full = np.clip(self._lut_b_full * ratio, 0, 255)
        self.brightness = brightness

    def process(self, frame, prev_colors=None):
        """frame: (h, w, 3) RGB 0-255. prev_colors: RGB array of the previous call, or None.

        Return (GRB bytes, (n_leds, 3) float32 RGB 0-255).
        """
        grid = cv2.resize(frame, (self.grid_cols, self.grid_rows),
                          interpolation=cv2.INTER_LINEAR)
        grid_flat = grid.reshape(-1, 3).astype(np.float32)
        rgb = self.weight_matrix @ grid_flat

        return self._correct(rgb, prev_colors)

    def process_raw(self, raw_rgb, prev_colors=None):
        """Like process(), for (n_leds, 3) colours that are already averaged. raw_rgb is not changed."""
        return self._correct(raw_rgb.copy(), prev_colors)

    def _correct(self, rgb, prev_colors):
        """Changes rgb in place."""
        idx = np.clip(rgb, 0, 255).astype(np.uint8)
        R = np.take(self._lut_r_gamma, idx[:, 0])
        G = np.take(self._lut_g_gamma, idx[:, 1])
        B = np.take(self._lut_b_full,  idx[:, 2])

        if self.green_red_bleed > 0:
            bleed = np.maximum(0, G - R)
            bleed *= self.green_red_bleed
            R += bleed

        # The blue table already contains white balance and brightness
        R *= self._wb_bright_r
        G *= self._wb_bright_g

        rgb[:, 0] = R
        rgb[:, 1] = G
        rgb[:, 2] = B

        if prev_colors is not None and self.smoothing_enabled and self.smoothing > 0:
            rgb *= (1.0 - self.smoothing)
            rgb += prev_colors * self.smoothing

        np.clip(rgb, 0, 255, out=rgb)
        rgb_u8 = rgb.astype(np.uint8)

        grb = self._grb_buf
        grb[:, 0] = rgb_u8[:, 1]  # G
        grb[:, 1] = rgb_u8[:, 0]  # R
        grb[:, 2] = rgb_u8[:, 2]  # B

        return grb.tobytes(), rgb
