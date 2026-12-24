"""Colour correction of the LED strip: gamma, green to red bleed, white balance, in this order.

ColorCorrection(color_cfg)
    apply(leds)          corrects an array in place
    rebuild(color_cfg)   takes over new settings
color_cfg: the "color" section of config.json
"""

import numpy as np


class ColorCorrection:
    """enabled = False turns apply() into a no-op."""

    def __init__(self, color_cfg=None):
        self.enabled = True

        self.lut_r = None  # (256,) float32, 0-255
        self.lut_g = None
        self.lut_b = None

        self.wb_r = np.float32(1.0)
        self.wb_g = np.float32(1.0)
        self.wb_b = np.float32(1.0)

        self.green_red_bleed = np.float32(0.0)

        if color_cfg is not None:
            self.rebuild(color_cfg)

    def rebuild(self, color_cfg):
        """Missing keys: gamma and white balance 1.0, green_red_bleed 0.0."""
        x = np.arange(256, dtype=np.float32) / 255.0

        gamma_r = color_cfg.get("gamma_r", 1.0)
        gamma_g = color_cfg.get("gamma_g", 1.0)
        gamma_b = color_cfg.get("gamma_b", 1.0)

        self.lut_r = (
            (np.power(x, gamma_r) * 255.0).astype(np.float32)
            if gamma_r != 1.0
            else (x * 255.0).astype(np.float32)
        )
        self.lut_g = (
            (np.power(x, gamma_g) * 255.0).astype(np.float32)
            if gamma_g != 1.0
            else (x * 255.0).astype(np.float32)
        )
        self.lut_b = (
            (np.power(x, gamma_b) * 255.0).astype(np.float32)
            if gamma_b != 1.0
            else (x * 255.0).astype(np.float32)
        )

        self.wb_r = np.float32(color_cfg.get("wb_r", 1.0))
        self.wb_g = np.float32(color_cfg.get("wb_g", 1.0))
        self.wb_b = np.float32(color_cfg.get("wb_b", 1.0))
        self.green_red_bleed = np.float32(color_cfg.get("green_red_bleed", 0.0))

    def apply(self, leds):
        """leds: (n_leds, 3) float32 RGB 0-255, changed in place and returned."""
        if not self.enabled or self.lut_r is None:
            return leds

        idx = np.clip(leds, 0, 255).astype(np.uint8)
        R = np.take(self.lut_r, idx[:, 0])
        G = np.take(self.lut_g, idx[:, 1])
        B = np.take(self.lut_b, idx[:, 2])

        if self.green_red_bleed > 0:
            bleed = np.maximum(0, G - R)
            bleed *= self.green_red_bleed
            R += bleed

        R *= self.wb_r
        G *= self.wb_g
        B *= self.wb_b

        leds[:, 0] = R
        leds[:, 1] = G
        leds[:, 2] = B

        return leds
