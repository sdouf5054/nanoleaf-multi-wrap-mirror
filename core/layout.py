"""LED positions on the screen and the matrix that averages screen pixels for each LED."""

import numpy as np

# Monitor turned 90° clockwise: its physical left side shows the top of the image
_ROTATE_CW = {"left": "top", "top": "right", "right": "bottom", "bottom": "left"}
# Monitor turned 90° counterclockwise
_ROTATE_CCW = {"left": "bottom", "top": "left", "right": "top", "bottom": "right"}


def _rotate_segments(segments, rotation):
    if rotation == "cw":
        rmap = _ROTATE_CW
    elif rotation == "ccw":
        rmap = _ROTATE_CCW
    else:
        return segments

    return [
        {"start": s["start"], "end": s["end"], "side": rmap.get(s["side"], s["side"])}
        for s in segments
    ]


def _is_counterclockwise(segments):
    # _ROTATE_CCW also maps each side to the next one counterclockwise
    return len(segments) > 1 and all(
        _ROTATE_CCW.get(a["side"]) == b["side"] for a, b in zip(segments, segments[1:])
    )


def get_led_positions(screen_w, screen_h, segments, led_count, orientation="auto",
                      portrait_rotation="cw"):
    """Args:
        segments: [{"start": int, "end": int, "side": str}] in the order of the strip;
            the order of the sides gives the winding direction
        orientation: "landscape", "portrait" or "auto"
        portrait_rotation: "cw" or "ccw"

    Returns:
        positions: (led_count, 2) x and y in pixels
        sides: list of "top", "bottom", "left", "right"
    """
    is_portrait = False
    if orientation == "auto":
        is_portrait = screen_h > screen_w
    elif orientation == "portrait":
        is_portrait = True

    if is_portrait:
        segments = _rotate_segments(segments, portrait_rotation)

    counterclockwise = _is_counterclockwise(segments)
    positions = np.zeros((led_count, 2), dtype=np.float32)
    sides = [None] * led_count

    for seg in segments:
        start, end, side = seg["start"], seg["end"], seg["side"]

        n = abs(start - end)

        # duplicate corner
        if n == 0:
            continue

        step = -1 if start > end else 1

        for i in range(n):
            led_idx = start + (step * i)
            t = (i + 0.5) / n
            if counterclockwise:
                t = 1 - t
            if side == "left":
                x, y = 0, screen_h * (1 - t)
            elif side == "top":
                x, y = screen_w * t, 0
            elif side == "right":
                x, y = screen_w, screen_h * t
            elif side == "bottom":
                x, y = screen_w * (1 - t), screen_h
            else:
                continue
            if 0 <= led_idx < led_count:
                positions[led_idx] = [x, y]
                sides[led_idx] = side

    # LEDs outside all segments copy their nearest assigned neighbour
    for i in range(led_count):
        if positions[i, 0] == 0 and positions[i, 1] == 0:
            for offset in range(1, led_count):
                if i + offset < led_count and not (
                    positions[i + offset, 0] == 0 and positions[i + offset, 1] == 0
                ):
                    positions[i] = positions[i + offset]
                    sides[i] = sides[i + offset]
                    break
                if i - offset >= 0 and not (
                    positions[i - offset, 0] == 0 and positions[i - offset, 1] == 0
                ):
                    positions[i] = positions[i - offset]
                    sides[i] = sides[i - offset]
                    break

    return positions, sides


def build_weight_matrix(screen_w, screen_h, led_positions, led_sides,
                        grid_cols, grid_rows, decay_radius, parallel_penalty):
    """Return (n_leds, n_grid) weights with an elliptical falloff.

    The falloff is wide at right angles to the edge and narrow along it.
    decay_radius, parallel_penalty: float for all sides, or {"top": v, ...} per side
    """
    n_leds = led_positions.shape[0]
    n_cells = grid_rows * grid_cols

    cell_w = screen_w / grid_cols
    cell_h = screen_h / grid_rows
    cell_centers = np.zeros((n_cells, 2), dtype=np.float32)
    for r in range(grid_rows):
        for c in range(grid_cols):
            cell_centers[r * grid_cols + c] = [(c + 0.5) * cell_w, (r + 0.5) * cell_h]

    diag = np.sqrt(screen_w ** 2 + screen_h ** 2)

    def _get(param, side, default):
        if isinstance(param, dict):
            return param.get(side, default)
        return param

    weight_matrix = np.zeros((n_leds, n_cells), dtype=np.float32)

    for i in range(n_leds):
        led_pos = led_positions[i]
        dx = cell_centers[:, 0] - led_pos[0]
        dy = cell_centers[:, 1] - led_pos[1]

        side = led_sides[i]
        pp = _get(parallel_penalty, side, 5.0)
        dr = _get(decay_radius, side, 0.3)
        max_dist = diag * dr

        if side in ("top", "bottom"):
            distances = np.sqrt((dx * pp) ** 2 + dy ** 2)
        elif side in ("left", "right"):
            distances = np.sqrt(dx ** 2 + (dy * pp) ** 2)
        else:
            distances = np.sqrt(dx ** 2 + dy ** 2)

        weights = np.maximum(0, 1.0 - distances / max_dist)

        total = weights.sum()
        if total > 0:
            weights /= total

        weight_matrix[i] = weights

    return weight_matrix
