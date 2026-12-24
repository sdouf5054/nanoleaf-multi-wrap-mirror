"""Conversion between RGB (0-255) and HSV (each 0-1).

One colour:  rgb_to_hsv, hsv_to_rgb, lerp_hsv, saturation_of
Arrays:      rgb_array_to_hsv, hsv_to_rgb_array, saturation_array, amplify_saturation
"""

import numpy as np


def rgb_to_hsv(rgb):
    """rgb: (3,) 0-255. Return (h, s, v), each 0-1."""
    r, g, b = float(rgb[0]) / 255.0, float(rgb[1]) / 255.0, float(rgb[2]) / 255.0
    mx = max(r, g, b)
    mn = min(r, g, b)
    diff = mx - mn

    if diff == 0:
        h = 0.0
    elif mx == r:
        h = ((g - b) / diff) % 6.0 / 6.0
    elif mx == g:
        h = ((b - r) / diff + 2.0) / 6.0
    else:
        h = ((r - g) / diff + 4.0) / 6.0

    s = 0.0 if mx == 0 else diff / mx
    v = mx
    return h, s, v


def hsv_to_rgb(h, s, v):
    """h, s, v: 0-1. Return (3,) float32 0-255."""
    h6 = (h % 1.0) * 6.0
    i = int(h6)
    f = h6 - i
    p = v * (1.0 - s)
    q = v * (1.0 - s * f)
    t = v * (1.0 - s * (1.0 - f))

    if i == 0:   r, g, b = v, t, p
    elif i == 1: r, g, b = q, v, p
    elif i == 2: r, g, b = p, v, t
    elif i == 3: r, g, b = p, q, v
    elif i == 4: r, g, b = t, p, v
    else:        r, g, b = v, p, q

    return np.array([r * 255.0, g * 255.0, b * 255.0], dtype=np.float32)


def rgb_array_to_hsv(rgb):
    """rgb: (n, 3) 0-255. Return (h, s, v), each (n,) float64 0-1."""
    rgb_norm = np.asarray(rgb, dtype=np.float64) / 255.0
    r, g, b = rgb_norm[:, 0], rgb_norm[:, 1], rgb_norm[:, 2]

    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    diff = mx - mn

    h = np.zeros_like(mx)
    mask_r = (mx == r) & (diff > 0)
    mask_g = (mx == g) & (diff > 0) & ~mask_r
    mask_b = (mx == b) & (diff > 0) & ~mask_r & ~mask_g

    h[mask_r] = (((g[mask_r] - b[mask_r]) / diff[mask_r]) % 6.0) / 6.0
    h[mask_g] = ((b[mask_g] - r[mask_g]) / diff[mask_g] + 2.0) / 6.0
    h[mask_b] = ((r[mask_b] - g[mask_b]) / diff[mask_b] + 4.0) / 6.0

    # avoids 0/0 warnings for black
    mx_safe = np.where(mx > 0, mx, 1.0)
    s = np.where(mx > 0, diff / mx_safe, 0.0)
    v = mx
    return h, s, v


def hsv_to_rgb_array(h, s, v):
    """h, s, v: (n,) 0-1. Return (n, 3) float32 0-255."""
    h = np.asarray(h, dtype=np.float64) % 1.0
    s = np.asarray(s, dtype=np.float64)
    v = np.asarray(v, dtype=np.float64)

    h6 = h * 6.0
    i = h6.astype(np.int32) % 6
    f = h6 - np.floor(h6)
    p = v * (1.0 - s)
    q = v * (1.0 - s * f)
    t = v * (1.0 - s * (1.0 - f))

    n = len(h)
    rgb = np.zeros((n, 3), dtype=np.float64)

    m0 = i == 0; m1 = i == 1; m2 = i == 2
    m3 = i == 3; m4 = i == 4; m5 = i == 5

    rgb[m0] = np.column_stack([v[m0], t[m0], p[m0]])
    rgb[m1] = np.column_stack([q[m1], v[m1], p[m1]])
    rgb[m2] = np.column_stack([p[m2], v[m2], t[m2]])
    rgb[m3] = np.column_stack([p[m3], q[m3], v[m3]])
    rgb[m4] = np.column_stack([t[m4], p[m4], v[m4]])
    rgb[m5] = np.column_stack([v[m5], p[m5], q[m5]])

    return (rgb * 255.0).astype(np.float32)


def saturation_of(rgb):
    """rgb: (3,) 0-255. Return 0-1."""
    mx = max(float(rgb[0]), float(rgb[1]), float(rgb[2]))
    mn = min(float(rgb[0]), float(rgb[1]), float(rgb[2]))
    return (mx - mn) / mx if mx > 0 else 0.0


def saturation_array(pixels):
    """pixels: (n, 3) 0-255. Return (n,) 0-1."""
    pixels = np.asarray(pixels, dtype=np.float32)
    mx = pixels.max(axis=1)
    mn = pixels.min(axis=1)
    result = np.zeros_like(mx)
    nz = mx > 0
    result[nz] = (mx[nz] - mn[nz]) / mx[nz]
    return result


def lerp_hsv(color_a, color_b, t):
    """Colours: (3,) RGB 0-255. t = 0 gives color_a, t = 1 color_b. The hue takes the shorter way."""
    t = max(0.0, min(1.0, t))
    h1, s1, v1 = rgb_to_hsv(color_a)
    h2, s2, v2 = rgb_to_hsv(color_b)

    # shorter way around the colour wheel
    dh = h2 - h1
    if dh > 0.5:
        dh -= 1.0
    elif dh < -0.5:
        dh += 1.0

    h = (h1 + dh * t) % 1.0
    s = s1 + (s2 - s1) * t
    v = v1 + (v2 - v1) * t
    return hsv_to_rgb(h, max(0, min(1, s)), max(0, min(1, v)))


def amplify_saturation(pixels, sats, target_s=0.85):
    """Raise the saturation to at least target_s; hue and value stay.

    pixels: (n, 3) RGB 0-255, sats: (n,) their saturations. Return (n, 3) float32.
    """
    result = pixels.copy()
    rgb_norm = pixels / 255.0

    for i in range(len(pixels)):
        if sats[i] < 0.01:
            continue  # grey has no hue to amplify

        r, g, b = float(rgb_norm[i, 0]), float(rgb_norm[i, 1]), float(rgb_norm[i, 2])
        mx = max(r, g, b)
        mn = min(r, g, b)
        diff = mx - mn

        if diff <= 0 or mx <= 0:
            continue

        if mx == r:
            h = ((g - b) / diff) % 6.0 / 6.0
        elif mx == g:
            h = ((b - r) / diff + 2.0) / 6.0
        else:
            h = ((r - g) / diff + 4.0) / 6.0
        s = diff / mx
        v = mx

        new_s = max(s, target_s)

        # HSV → RGB
        h6 = (h % 1.0) * 6.0
        hi = int(h6)
        f = h6 - hi
        p = v * (1.0 - new_s)
        q = v * (1.0 - new_s * f)
        t_val = v * (1.0 - new_s * (1.0 - f))

        if hi == 0:   nr, ng, nb = v, t_val, p
        elif hi == 1: nr, ng, nb = q, v, p
        elif hi == 2: nr, ng, nb = p, v, t_val
        elif hi == 3: nr, ng, nb = p, q, v
        elif hi == 4: nr, ng, nb = t_val, p, v
        else:         nr, ng, nb = v, p, q

        result[i] = [nr * 255.0, ng * 255.0, nb * 255.0]

    return result
