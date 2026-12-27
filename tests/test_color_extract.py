"""color_extract.py 테스트 — Phase 1 + 점멸 방지 hotfix

기존 테스트 + 추가:
- 순서 안정성 (warm start + greedy matching)
- EMA 스무딩 (extract_zone_dominant)
- 면적이 작아도 눈에 띄는 색
- 프레임 시뮬레이션 (연속 호출 안정성)
"""

import sys
import os
import time
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.color_extract import (
    extract_dominant_colors,
    extract_zone_dominant,
    _filter_black_pixels,
    _match_to_previous,
)


def test_basic_extraction():
    np.random.seed(42)
    pixels = np.vstack([
        np.tile([0, 200, 0], (30, 1)),
        np.tile([200, 0, 0], (20, 1)),
        np.tile([0, 0, 200], (15, 1)),
        np.tile([255, 255, 255], (10, 1)),
    ]).astype(np.float32)
    colors, ratios = extract_dominant_colors(pixels, n_colors=4)
    assert colors.shape == (4, 3)
    assert abs(ratios.sum() - 1.0) < 0.05
    dominant = colors[0]
    assert dominant[1] > dominant[0] and dominant[1] > dominant[2]
    print("  ✓ test_basic_extraction")


def test_letterbox_filter():
    np.random.seed(42)
    pixels = np.vstack([
        np.tile([0, 0, 0], (37, 1)),
        np.tile([0, 180, 30], (38, 1)),
    ]).astype(np.float32)
    colors, _ = extract_dominant_colors(pixels, n_colors=3, black_threshold=15)
    assert colors[0][1] > 100
    print("  ✓ test_letterbox_filter")


def test_all_black():
    pixels = np.zeros((75, 3), dtype=np.float32)
    colors, ratios = extract_dominant_colors(pixels, n_colors=5)
    assert colors.shape == (5, 3)
    print("  ✓ test_all_black")


def test_uniform_color():
    np.random.seed(42)
    green = np.tile([50, 200, 80], (75, 1)).astype(np.float32)
    colors, _ = extract_dominant_colors(green, n_colors=5)
    assert colors.shape == (5, 3)
    print("  ✓ test_uniform_color")


def test_empty_and_tiny():
    empty = np.zeros((0, 3), dtype=np.float32)
    c, _ = extract_dominant_colors(empty, n_colors=3)
    assert c.shape == (3, 3)
    single = np.array([[100, 200, 50]], dtype=np.float32)
    c, _ = extract_dominant_colors(single, n_colors=3)
    assert c.shape == (3, 3)
    bad = np.array([1, 2, 3], dtype=np.float32)
    c, _ = extract_dominant_colors(bad, n_colors=3)
    assert c.shape == (3, 3)
    print("  ✓ test_empty_and_tiny")


def test_order_stability_with_warm_start():
    """warm start 시 같은 데이터 반복 → 순서 유지."""
    np.random.seed(42)
    pixels = np.vstack([
        np.tile([200, 30, 30], (30, 1)),
        np.tile([30, 30, 200], (25, 1)),
        np.tile([30, 200, 30], (20, 1)),
    ]).astype(np.float32)

    c1, _ = extract_dominant_colors(pixels, n_colors=3)
    prev = c1
    for i in range(10):
        c, _ = extract_dominant_colors(pixels, n_colors=3, prev_colors=prev)
        for j in range(3):
            diff = np.abs(c[j] - prev[j]).max()
            assert diff < 30, f"Iter {i} cluster {j}: diff={diff:.1f}"
        prev = c
    print("  ✓ test_order_stability_with_warm_start")


def test_order_stability_with_noise():
    """데이터에 ±10 노이즈 → 순서 안정."""
    np.random.seed(42)
    base = np.vstack([
        np.tile([200, 30, 30], (30, 1)),
        np.tile([30, 30, 200], (25, 1)),
        np.tile([30, 200, 30], (20, 1)),
    ]).astype(np.float32)

    c_prev, _ = extract_dominant_colors(base, n_colors=3)
    order_changes = 0
    prev = c_prev
    for _ in range(20):
        noisy = base + np.random.uniform(-10, 10, base.shape).astype(np.float32)
        np.clip(noisy, 0, 255, out=noisy)
        c, _ = extract_dominant_colors(noisy, n_colors=3, prev_colors=prev)
        for j in range(3):
            if np.argmax(c[j]) != np.argmax(prev[j]):
                order_changes += 1
        prev = c

    assert order_changes < 5, f"Too many order changes: {order_changes}/60"
    print(f"  ✓ test_order_stability_with_noise (changes: {order_changes}/60)")


def test_zone_dominant_smoothing():
    """EMA 스무딩 동작 확인."""
    np.random.seed(42)
    per_led = np.zeros((75, 3), dtype=np.float32)
    zone_map = np.zeros(75, dtype=np.int32)
    per_led[0:37] = [200, 50, 50]; zone_map[0:37] = 0
    per_led[37:75] = [50, 50, 200]; zone_map[37:75] = 1

    prev = None
    smooth_diffs = []
    for _ in range(10):
        result = extract_zone_dominant(per_led, zone_map, 2,
                                        smoothing=0.5, prev_zone_colors=prev)
        if prev is not None:
            smooth_diffs.append(np.abs(result - prev).max())
        prev = result.copy()

    if smooth_diffs:
        assert max(smooth_diffs) < 100, f"Smoothing should reduce jumps: max={max(smooth_diffs)}"
    print("  ✓ test_zone_dominant_smoothing")


def test_zone_dominant_warm_start():
    """prev_zone_colors로 warm start 동작."""
    np.random.seed(42)
    per_led = np.zeros((75, 3), dtype=np.float32)
    zone_map = np.zeros(75, dtype=np.int32)
    per_led[0:30] = [200, 30, 30]; per_led[30:37] = [230, 230, 230]; zone_map[0:37] = 0
    per_led[37:65] = [30, 30, 200]; per_led[65:75] = [5, 5, 5]; zone_map[37:75] = 1

    r1 = extract_zone_dominant(per_led, zone_map, 2)
    assert r1[0][0] > 100
    assert r1[1][2] > 100

    r2 = extract_zone_dominant(per_led, zone_map, 2,
                                prev_zone_colors=r1, smoothing=0.3)
    assert r2[0][0] > 100
    assert r2[1][2] > 100
    print("  ✓ test_zone_dominant_warm_start")


def _nearest(colors, color):
    """RGB distance from color to the closest palette colour."""
    return float(np.sqrt(((colors - color) ** 2).sum(axis=1)).min())


# A red cat in front of a night sky, with the face of a person in cyan
_CAT_PICTURE = (((235, 60, 60), 0.45), ((180, 35, 45), 0.20), ((150, 28, 38), 0.10),
                ((22, 13, 37), 0.20), ((100, 226, 233), 0.05))


def _picture(parts, n=2048, noise=6):
    pixels = np.vstack([np.tile(color, (round(share * n), 1)) for color, share in parts])
    pixels = pixels + np.random.default_rng(0).uniform(-noise, noise, pixels.shape)
    return np.clip(pixels, 0, 255).astype(np.float32)


def test_small_but_striking_colour_is_kept():
    colors, _ = extract_dominant_colors(_picture(_CAT_PICTURE), n_colors=5)
    for name, color in (("red", (235, 60, 60)), ("night sky", (22, 13, 37)), ("cyan face", (100, 226, 233))):
        assert _nearest(colors, color) < 15, f"{name} is missing in {colors.astype(int).tolist()}"


def test_specks_are_ignored():
    colors, _ = extract_dominant_colors(
        _picture((((235, 60, 60), 0.995), ((100, 226, 233), 0.005))), n_colors=5)
    assert _nearest(colors, (100, 226, 233)) > 100


def test_spare_colours_repeat_the_largest_areas():
    colors, ratios = extract_dominant_colors(
        _picture((((235, 60, 60), 0.8), ((22, 13, 37), 0.2)), noise=0), n_colors=5)
    reds = colors[:, 0] > 200
    assert reds.sum() == 4
    assert abs(ratios[reds].sum() - 0.8) < 0.01


def test_same_picture_gives_same_palette():
    pixels = _picture(_CAT_PICTURE)
    first, _ = extract_dominant_colors(pixels, n_colors=5)
    for _ in range(5):
        again, _ = extract_dominant_colors(pixels, n_colors=5, prev_colors=first)
        assert np.array_equal(again, first)


def _crimson_cover(cells):
    """A frame of 64x32 in two shades of crimson, with some white, and the given cells in cyan."""
    frame = np.full((32, 64, 3), (188, 27, 68), np.float32)
    frame[:, :14] = frame[:, 50:] = (88, 12, 33)
    frame[20:24, 25:35] = (240, 225, 222)
    for cell in cells:
        frame[cell] = (43, 213, 242)
    return frame.reshape(-1, 3)


_SYMBOL = [(row, col) for row in (2, 3) for col in (30, 31, 32)]
_CYAN = (43, 213, 242)


def test_small_symbol_of_album_art_is_kept():
    pixels = _crimson_cover(_SYMBOL)
    colors, ratios = extract_dominant_colors(pixels, n_colors=5, artwork_shape=(32, 64))
    assert colors.shape == (5, 3)
    assert abs(ratios.sum() - 1.0) < 0.001
    for color in (_CYAN, (188, 27, 68), (88, 12, 33), (240, 225, 222)):
        assert _nearest(colors, color) < 5, f"{color} is missing in {colors.astype(int).tolist()}"


def test_small_symbol_on_the_screen_is_ignored():
    colors, _ = extract_dominant_colors(_crimson_cover(_SYMBOL), n_colors=5)
    assert _nearest(colors, _CYAN) > 100


def test_scattered_cells_of_album_art_are_ignored():
    scattered = [(2, 5), (6, 40), (12, 20), (17, 55), (25, 10), (29, 45)]
    colors, _ = extract_dominant_colors(_crimson_cover(scattered), n_colors=5, artwork_shape=(32, 64))
    assert _nearest(colors, _CYAN) > 100


def _asphalt_cover(*things):
    """A frame of 64x32 in greys with navy bars at both sides. things: (row, col, height, width, color)"""
    frame = np.full((32, 64, 3), (100, 90, 86), np.float32)
    frame[::3, ::2] = (127, 110, 109)
    frame[:, :14] = frame[:, 50:] = (48, 58, 76)
    for row, col, height, width, color in things:
        frame[row:row + height, col:col + width] = color
    return frame.reshape(-1, 3)


def test_scattered_shades_of_one_hue_count_together():
    pinks = [(2, 15, 3, 4, (236, 150, 178)), (26, 42, 2, 4, (250, 130, 215)), (18, 20, 2, 4, (225, 130, 165))]
    blue = (14, 30, 4, 5, (135, 185, 248))      # larger than each of the pink things
    colors, ratios = extract_dominant_colors(_asphalt_cover(*pinks, blue), n_colors=5, artwork_shape=(32, 64))
    assert colors.shape == (5, 3)
    assert abs(ratios.sum() - 1.0) < 0.001
    assert _nearest(colors, blue[-1]) < 10
    assert min(_nearest(colors, pink[-1]) for pink in pinks) < 25, colors.astype(int).tolist()


def _portrait_cover(hair):
    """White cover with a photo in the middle: grey wall, brown skin and 18 cells of hair."""
    cover = np.full((32, 64, 3), 229, dtype=np.float32)
    cover[6:26, 18:46] = (98, 93, 93)
    cover[12:26, 24:40] = (80, 48, 38)
    cover[14:18, 28:34] = (185, 111, 84)
    cover[9:12, 29:35] = hair
    return np.clip(cover + np.random.default_rng(4).integers(-2, 3, cover.shape), 0, 255).reshape(-1, 3)


def test_muted_colour_counts_in_a_grey_cover_only():
    green = (67, 91, 53)
    colors, _ = extract_dominant_colors(_portrait_cover(green), n_colors=5, artwork_shape=(32, 64))
    assert _nearest(colors, green) < 5

    vivid = _crimson_cover(_SYMBOL)
    vivid.reshape(32, 64, 3)[2:4, 30:33] = green
    colors, _ = extract_dominant_colors(vivid, n_colors=5, artwork_shape=(32, 64))
    assert _nearest(colors, green) > 30


def test_tint_of_a_grey_is_no_accent():
    tint = (150, 164, 150)
    cover = np.full((32, 64, 3), 229, dtype=np.float32)
    cover[6:26, 18:46] = 98
    cover[9:12, 29:35] = tint
    pixels = cover.reshape(-1, 3)
    screen, _ = extract_dominant_colors(pixels, n_colors=5)
    artwork, _ = extract_dominant_colors(pixels, n_colors=5, artwork_shape=(32, 64))
    assert np.array_equal(screen, artwork)


def test_one_odd_cell_does_not_decide_the_shade():
    pink, dark_red = (236, 150, 178), (173, 40, 70)
    cover = _asphalt_cover((2, 15, 4, 4, pink), (4, 17, 1, 1, dark_red))
    colors, _ = extract_dominant_colors(cover, n_colors=5, artwork_shape=(32, 64))
    assert _nearest(colors, pink) < 10
    assert _nearest(colors, dark_red) > 60


def test_strong_hue_is_not_lost_to_a_weaker_accent():
    pink, blue, yellow = (236, 150, 178), (135, 185, 248), (235, 190, 60)
    cover = _asphalt_cover((2, 15, 7, 8, pink), (14, 30, 4, 5, blue), (24, 40, 2, 3, yellow),
                           (20, 16, 6, 14, (209, 209, 225)))
    main, _ = extract_dominant_colors(cover, n_colors=5)
    assert _nearest(main, pink) < 10 and _nearest(main, blue) > 40      # pink is no accent here
    colors, _ = extract_dominant_colors(cover, n_colors=5, artwork_shape=(32, 64))
    assert _nearest(colors, pink) < 10, colors.astype(int).tolist()
    assert _nearest(colors, blue) < 10, colors.astype(int).tolist()


def _blocks(*colors_and_cells, background):
    """A frame of 64x32 in one colour, with rows of the other colours from the top."""
    frame = np.tile(np.float32(background), (2048, 1))
    start = 0
    for color, cells in colors_and_cells:
        frame[start:start + cells] = color
        start += cells
    return frame


def test_album_art_has_one_dark_colour_at_most():
    cover = _blocks(((60, 90, 200), 300), ((50, 14, 16), 500), ((150, 155, 165), 100), ((235, 200, 110), 100),
                    background=(18, 20, 24))
    screen, _ = extract_dominant_colors(cover, n_colors=5)
    artwork, _ = extract_dominant_colors(cover, n_colors=5, artwork_shape=(32, 64))
    assert (screen.max(axis=1) < 60).sum() == 2
    assert (artwork.max(axis=1) < 60).sum() == 1


def test_small_light_replaces_a_second_dim_colour():
    navy, light = (15, 21, 85), (135, 205, 239)
    cover = _blocks(((31, 60, 219), 300), ((12, 8, 27), 400), ((36, 21, 150), 100), (light, 12), background=navy)
    screen, _ = extract_dominant_colors(cover, n_colors=5)
    artwork, _ = extract_dominant_colors(cover, n_colors=5, artwork_shape=(32, 64))
    assert (np.abs(screen - navy).max(axis=1) < 5).sum() == 2
    assert (np.abs(artwork - navy).max(axis=1) < 5).sum() == 1
    assert _nearest(artwork, light) < 5


def test_bright_colour_of_album_art_may_repeat():
    pink = (232, 34, 120)
    cover = _blocks(((100, 180, 230), 60), ((150, 125, 190), 12), background=pink)
    colors, _ = extract_dominant_colors(cover, n_colors=5, artwork_shape=(32, 64))
    assert (np.abs(colors - pink).max(axis=1) < 5).sum() == 4


def test_black_album_art_stays_dark():
    cover = _blocks(((46, 46, 46), 60), background=(20, 21, 22))
    colors, ratios = extract_dominant_colors(cover, n_colors=5, artwork_shape=(32, 64))
    assert _nearest(colors, (46, 46, 46)) < 2
    assert colors.max() < 50
    assert abs(ratios.sum() - 1.0) < 0.001


def test_album_art_without_a_new_hue_keeps_its_palette():
    pixels = _picture(_CAT_PICTURE)[:2048]
    screen, _ = extract_dominant_colors(pixels, n_colors=5)
    artwork, _ = extract_dominant_colors(pixels, n_colors=5, artwork_shape=(32, 64))
    assert np.array_equal(screen, artwork)


def test_match_to_previous():
    """greedy matching 직접 검증."""
    centroids = np.array([[0,0,255],[255,0,0],[0,255,0]], dtype=np.float32)
    prev = np.array([[250,10,10],[10,10,250],[10,250,10]], dtype=np.float32)
    order = _match_to_previous(centroids, prev)
    assert order[0] == 1  # prev[0]=빨강 → centroids[1]
    assert order[1] == 0  # prev[1]=파랑 → centroids[0]
    assert order[2] == 2  # prev[2]=초록 → centroids[2]
    print("  ✓ test_match_to_previous")


def test_frame_simulation():
    """30프레임 연속 호출 — 최대 점프 < 50."""
    np.random.seed(42)
    zone_map = np.zeros(75, dtype=np.int32)
    zone_map[:37] = 0; zone_map[37:] = 1

    prev_zone = None
    max_jump = 0.0

    for frame in range(30):
        t = frame / 30.0
        per_led = np.zeros((75, 3), dtype=np.float32)
        per_led[:37] = [200 + 20*np.sin(t*3), 30, 30]
        per_led[37:] = [30, 30, 200 + 20*np.cos(t*2)]
        per_led += np.random.uniform(-3, 3, (75, 3))
        np.clip(per_led, 0, 255, out=per_led)

        result = extract_zone_dominant(per_led, zone_map, 2,
                                        prev_zone_colors=prev_zone, smoothing=0.4)
        if prev_zone is not None:
            jump = np.abs(result - prev_zone).max()
            max_jump = max(max_jump, jump)
        prev_zone = result.copy()

    assert max_jump < 50, f"Max jump = {max_jump:.1f} — too much flicker"
    print(f"  ✓ test_frame_simulation (max jump: {max_jump:.1f})")


def test_performance():
    np.random.seed(42)
    pixels = np.random.rand(75, 3).astype(np.float32) * 255
    for _ in range(5):
        extract_dominant_colors(pixels, n_colors=5)

    n_runs = 100
    t0 = time.perf_counter()
    prev = None
    for _ in range(n_runs):
        c, _ = extract_dominant_colors(pixels, n_colors=5, prev_colors=prev)
        prev = c
    elapsed = (time.perf_counter() - t0) / n_runs * 1000
    print(f"  ✓ test_performance: {elapsed:.3f}ms", end="")
    print(" (< 1ms OK)" if elapsed < 1.0 else " (WARNING)")


if __name__ == "__main__":
    print("=" * 60)
    print("  color_extract.py — Flicker Fix Tests")
    print("=" * 60)
    print()

    test_basic_extraction()
    test_letterbox_filter()
    test_all_black()
    test_uniform_color()
    test_empty_and_tiny()

    print("\n  ── 점멸 방지 테스트 ──")
    test_order_stability_with_warm_start()
    test_order_stability_with_noise()
    test_zone_dominant_smoothing()
    test_zone_dominant_warm_start()
    test_small_but_striking_colour_is_kept()
    test_specks_are_ignored()
    test_spare_colours_repeat_the_largest_areas()
    test_same_picture_gives_same_palette()
    test_small_symbol_of_album_art_is_kept()
    test_small_symbol_on_the_screen_is_ignored()
    test_scattered_cells_of_album_art_are_ignored()
    test_scattered_shades_of_one_hue_count_together()
    test_muted_colour_counts_in_a_grey_cover_only()
    test_tint_of_a_grey_is_no_accent()
    test_one_odd_cell_does_not_decide_the_shade()
    test_strong_hue_is_not_lost_to_a_weaker_accent()
    test_album_art_has_one_dark_colour_at_most()
    test_small_light_replaces_a_second_dim_colour()
    test_bright_colour_of_album_art_may_repeat()
    test_black_album_art_stays_dark()
    test_album_art_without_a_new_hue_keeps_its_palette()
    test_match_to_previous()
    test_frame_simulation()

    print()
    test_performance()

    print("\n" + "=" * 60)
    print("  All tests passed!")
    print("=" * 60)