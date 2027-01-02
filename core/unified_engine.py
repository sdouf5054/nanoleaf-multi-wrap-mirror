"""LED engine for all combinations of the display, audio and media toggles.

UnifiedEngine(config, audio_device), interface in BaseEngine
    display off, audio off   static or animated colour
    display on,  audio off   screen colours; effect "flowing" lets them drift as shafts of light
    display off, audio on    chosen colour with audio reaction
    display on,  audio on    screen colours with audio reaction
    media_detector           read by the UI
    describe()               lines for core/diagnostics.py

With the media toggle the album art can replace the screen frame; every later step stays
the same. MediaSourceDetector (media_detect.py) decides which of the two is used.

Side effects: sends colours to the USB device, captures screen and sound, polls the media session.
"""
from core.capture_log import clog
import time
from dataclasses import dataclass
from typing import Optional
import numpy as np

from core.base_engine import BaseEngine
from core.black_bars import BlackBars
from core.color_correction import ColorCorrection
from core.audio_engine import AudioEngine as AudioCapture, GainControl, _build_log_bands
from core.constants import HW_ERRORS
from core.engine_utils import (
    N_ZONES_PER_LED,
    SCREEN_UPDATE_INTERVAL,
    BASS_DETAIL_FREQ_MIN, BASS_DETAIL_FREQ_MAX, BASS_DETAIL_N_BANDS,
    COLOR_EFFECT_STATIC,
    COLOR_EFFECT_FLOWING,
    _compute_led_perimeter_t, _compute_led_band_mapping,
    _compute_led_clockwise_t,
    _build_led_zone_map_by_side,
    per_led_to_zone_colors, compute_side_t_ranges,
    build_base_color_array, build_base_color_array_animated,
    vectorized_render_pulse, vectorized_render_spectrum,
    vectorized_render_wave, vectorized_render_dynamic,
    leds_to_grb, compute_led_normalized_y,
    wave_tick_pulses, dynamic_tick_ripples,
    AUDIO_SPECTRUM, AUDIO_BASS_DETAIL,
    AUDIO_WAVE, AUDIO_DYNAMIC, AUDIO_FLOWING,
    apply_mirror_gradient_modulation,
    _has_mirror_gradient_effect,
    GradientPhase,
)
from core.color_extract import extract_zone_dominant
from core.vivid_extract import (
    build_led_region_masks,
    boost_per_led_vivid,
    smooth_per_led,
)
from core.flowing import FlowPalette, render_flowing

from core.media_session import MediaFrameProvider, HAS_MEDIA_SESSION
from core.media_detect import MediaSourceDetector
from core.media_window import MediaWindowFinder


# seconds
_STALE_THRESHOLD = 3.0
_STALE_RECREATE_COOLDOWN = 3.0
_STALE_LED_OFF_THRESHOLD = 10.0


@dataclass
class MirrorFrameResult:
    """raw_preview: (n_leds, 3) RGB for the UI. prev_colors: None restarts the smoothing."""
    raw_preview: np.ndarray
    grb_data: bytes
    prev_colors: Optional[np.ndarray]


def _ar(current, target, attack_rate, release_rate):
    if target > current:
        return current + (target - current) * attack_rate
    else:
        return current + (target - current) * release_rate


class UnifiedEngine(BaseEngine):
    mode = "unified"

    _MEDIA_DEBUG = False

    def __init__(self, config, **kwargs):
        super().__init__(config, **kwargs)

        self._audio_engine: AudioCapture | None = None
        self._cc: ColorCorrection | None = None

        self._last_status_key = None

        self._audio_monitor_only = False

        self._perimeter_t = None
        self._clockwise_t = None

        self._led_band_indices = None

        self._smooth_bass = 0.0
        self._smooth_mid = 0.0
        self._smooth_high = 0.0
        self._smooth_spectrum = None

        self._bd_band_bins = None
        self._bd_gain = None
        self._bd_smooth = None

        self._per_led_colors = None
        self._screen_pixels = None      # (n_grid, 3) RGB 0-255, the frame of _per_led_colors
        self._artwork = None            # (rows, cols, 3) RGB, side bars removed; None if the last frame was the screen
        self._zone_map = None
        self._prev_zone_dominant = None

        self._mirror_cc = None
        self._last_brightness = -1.0
        self._black_bars = BlackBars()

        self._fps = 0.0
        self._last_good_frame_time = 0.0
        self._last_recreate_time = 0.0
        self._led_turned_off = False

        self._vivid_weights = None      # (n_leds, n_grid), 0 outside the region of each LED
        self._prev_ambient_color = None
        self._prev_per_led_vivid = None

        self._cached_base_colors = None
        self._prev_base_colors = None      # smoothed _cached_base_colors of the last frame, with screen and sound
        self._cached_rainbow = None
        self._cached_base_color_tuple = None
        self._cached_color_effect = COLOR_EFFECT_STATIC

        self._wave_pulses = []
        self._wave_last_spawn = 0.0
        self._wave_prev_bass = 0.0
        self._led_norm_y = None

        self._dyn_ripples = []
        self._dyn_last_spawn = 0.0
        self._dyn_prev_bass = 0.0
        self._dyn_prev_raw_bass = 0.0
        self._dyn_side_t_ranges = None
        self._dyn_clockwise_t = None

        self._flow_palette = None
        self._flow_last_update = 0.0
        self._flow_palette_colors = None
        self._flow_palette_ratios = None

        self._mirror_flow_palette: Optional[FlowPalette] = None
        self._mirror_flow_last_update = 0.0

        self._static_dirty = True

        self._gradient_phase = GradientPhase()

        self._media_provider: Optional[MediaFrameProvider] = None
        self._prev_media_enabled: bool = False

        self.media_detector = MediaSourceDetector(self._media_debug)
        self._media_window_finder = MediaWindowFinder()
        self._prev_media_toggle_count = 0
        self._prev_media_override = "auto"

    def describe(self):
        ep, capture, audio, device = self._current_params, self._capture, self._audio_engine, self._device
        connected = "됨" if device is not None and device.connected else "안 됨"
        sources = [name for enabled, name in (
            (ep.display_enabled, "화면"), (ep.audio_enabled, "오디오"), (ep.use_media_frame, "미디어")) if enabled]
        lines = [f"엔진: {' + '.join(sources) or '색상'}, 효과 {ep.color_effect}, {self._fps:.0f} fps, LED 연결 {connected}"]
        if capture is not None:
            bars = f"검은 띠 {self._black_bars.bars}" if ep.ignore_black_bars else "검은 띠 무시 꺼짐"
            lines.append(f"캡처: {capture.name}, {capture.screen_w}×{capture.screen_h}, {bars}")
        if audio is not None:
            state = "출력 장치 없음" if audio.device_name is None else f"{audio.sample_rate} Hz"
            lines.append(f"소리: {state}, 모드 {ep.audio_mode}")
        return lines

    def _media_debug(self, msg):
        if self._MEDIA_DEBUG:
            self.status_changed.emit(msg)

    def _grab_screen(self):
        if self._capture is None:
            return None
        return self._capture.grab()

    def _find_media_window(self, media_info):
        return self._media_window_finder.find(media_info, self._target_monitor)

    def _grab_frame(self, ep):
        self._artwork = None
        if ep.use_media_frame and self._media_provider is not None:
            media_frame = self._media_provider.get_frame()
            if media_frame is not None:
                source = ep.media_source_override
                if source == "auto":
                    source = self.media_detector.resolve(
                        time.monotonic(), self._media_provider.get_media_info(),
                        self._grab_screen, self._get_audio_energy_total, self._find_media_window,
                    )
                if source == "media":
                    self._artwork = self._media_provider.get_cover()
                    return media_frame
        frame = self._grab_screen()
        if frame is None or not ep.ignore_black_bars:
            return frame
        return self._black_bars.crop(frame, time.monotonic())

    def _update_flow_palette(self, palette, screen_pixels):
        if self._artwork is None:
            palette.update_from_screen(screen_pixels)
        else:
            palette.update_from_screen(self._artwork.reshape(-1, 3), self._artwork.shape[:2])

    def _get_audio_energy_total(self):
        if self._audio_engine is None:
            return None
        if self._audio_monitor_only:
            if not self._audio_engine.running:
                return None
            bands = self._audio_engine.get_band_energies()
            return bands["bass"] + bands["mid"] + bands["high"]
        else:
            return self._smooth_bass + self._smooth_mid + self._smooth_high

    def _init_mode_resources(self):
        ep = self._current_params

        self._perimeter_t = _compute_led_perimeter_t(self.config)
        self._clockwise_t = _compute_led_clockwise_t(self.config)
        self._led_norm_y = compute_led_normalized_y(self.config)
        self._dyn_clockwise_t = self._clockwise_t
        self._dyn_side_t_ranges = compute_side_t_ranges(self.config)

        self._cc = ColorCorrection(self.config.get("color", {}))

        if ep.display_enabled:
            self._init_display_resources(ep)
        if ep.audio_enabled:
            self._init_audio_resources(ep)
        elif ep.use_media_frame:
            self._init_audio_monitor()
        if not ep.display_enabled:
            self._rebuild_base_colors_for_color_panel(ep)

        self._prev_media_enabled = ep.media_color_enabled
        if ep.use_media_frame and HAS_MEDIA_SESSION:
            self._media_provider = MediaFrameProvider(
                grid_cols=self._active_grid_cols,
                grid_rows=self._active_grid_rows,
            )
            self._media_provider.start()

    def _build_layout(self, w, h):
        weight_matrix = super()._build_layout(w, h)
        self._vivid_weights = weight_matrix * build_led_region_masks(weight_matrix, top_pct=0.10)
        return weight_matrix

    def _init_display_resources(self, ep):
        self._init_capture()
        self._per_led_colors = np.zeros((self._led_count, 3), dtype=np.float32)
        self._screen_pixels = None
        if ep.mirror_n_zones != N_ZONES_PER_LED:
            self._zone_map = _build_led_zone_map_by_side(self.config, ep.mirror_n_zones)
        if not ep.audio_enabled:
            self._rebuild_pipeline()
            self._mirror_cc = ColorCorrection(self.config.get("color", {}))
        self._last_brightness = ep.master_brightness

        self._mirror_flow_palette = FlowPalette(n_colors=5)
        self._mirror_flow_last_update = 0.0

    def _init_audio_resources(self, ep):
        self.status_changed.emit("오디오 캡처 초기화...")
        self._audio_monitor_only = False
        self._open_audio(ep)
        if ep.display_enabled:
            self._flow_palette = FlowPalette(n_colors=5)
            self._flow_last_update = 0.0

    def _open_audio(self, ep):
        self._audio_engine = AudioCapture(
            device_name=self._audio_device,
            sensitivity=1.0, smoothing=0.15,
        )
        self._audio_engine.bass_sensitivity = ep.bass_sensitivity
        self._audio_engine.mid_sensitivity = ep.mid_sensitivity
        self._audio_engine.high_sensitivity = ep.high_sensitivity
        self._audio_engine.start()
        self._init_band_mapping(ep)
        if self._audio_engine.device_name is None:
            self.error.emit("소리 출력 장치가 없습니다. 연결하면 소리에 반응합니다.", "warning")

    def _reopen_audio(self, ep):
        self._audio_engine.stop()
        if self._audio_monitor_only:
            self._init_audio_monitor()
            return
        try:
            self._open_audio(ep)
        except Exception as e:
            self.error.emit(f"소리 장치를 열 수 없습니다. ({e})", "warning")

    def _init_audio_monitor(self):
        self._audio_monitor_only = True
        try:
            self._audio_engine = AudioCapture(
                device_name=self._audio_device,
                sensitivity=1.0, smoothing=0.15,
            )
            self._audio_engine.start()
        except Exception:
            pass    # device_changed() asks for another attempt

    def _init_band_mapping(self, ep):
        n_bands = self._audio_engine.n_bands
        self._led_band_indices = _compute_led_band_mapping(
            self._perimeter_t, n_bands, ep.zone_weights
        )
        self._smooth_bass = self._smooth_mid = self._smooth_high = 0.0
        self._smooth_spectrum = np.zeros(n_bands, dtype=np.float64)
        fft_freqs = self._audio_engine.fft_freqs
        self._bd_band_bins = _build_log_bands(
            BASS_DETAIL_N_BANDS, BASS_DETAIL_FREQ_MIN,
            BASS_DETAIL_FREQ_MAX, fft_freqs
        )
        self._bd_gain = GainControl(BASS_DETAIL_N_BANDS)
        self._bd_smooth = np.zeros(BASS_DETAIL_N_BANDS, dtype=np.float64)
        self._rebuild_base_colors_for_audio(ep)

    def _rebuild_base_colors_for_color_panel(self, ep):
        n_bands = self._audio_engine.n_bands if self._audio_engine else 16
        if self._led_band_indices is None:
            self._led_band_indices = _compute_led_band_mapping(
                self._perimeter_t, n_bands, ep.zone_weights
            )
        self._cached_base_colors = build_base_color_array(
            self._led_band_indices, n_bands,
            rainbow=ep.rainbow,
            solid_color=np.array(ep.base_color, dtype=np.float32),
        )
        self._cached_rainbow = ep.rainbow
        self._cached_base_color_tuple = ep.base_color
        self._cached_color_effect = ep.color_effect
        self._static_dirty = False

    def _rebuild_base_colors_for_audio(self, ep):
        n_bands = self._audio_engine.n_bands if self._audio_engine else 16
        if ep.audio_mode == AUDIO_FLOWING:
            return
        if (ep.display_enabled
                and self._per_led_colors is not None
                and self._per_led_colors.sum() > 0):
            if (ep.mirror_n_zones != N_ZONES_PER_LED
                    and self._zone_map is not None):
                zone_colors = self._extract_zone_colors(self._per_led_colors, ep)
                self._cached_base_colors = zone_colors[self._zone_map]
            else:
                self._cached_base_colors = self._per_led_colors.copy()
        else:
            self._cached_base_colors = build_base_color_array(
                self._led_band_indices, n_bands,
                rainbow=ep.rainbow,
                solid_color=np.array(ep.base_color, dtype=np.float32),
            )
        self._cached_rainbow = ep.rainbow
        self._cached_base_color_tuple = ep.base_color
        self._cached_color_effect = ep.color_effect

    def _build_animated_base_colors(self, ep, n_bands, now):
        return build_base_color_array_animated(
            self._led_band_indices, n_bands, self._clockwise_t, now,
            color_effect=ep.color_effect,
            rainbow=ep.rainbow,
            solid_color=np.array(ep.base_color, dtype=np.float32),
            gradient_speed=ep.gradient_speed,
            gradient_hue_range=ep.gradient_hue_range,
            gradient_sv_range=ep.gradient_sv_range,
            gradient_phase=self._gradient_phase,
        )

    def _apply_gradient(self, colors, ep, now):
        return apply_mirror_gradient_modulation(
            colors, self._clockwise_t, now,
            color_effect=ep.color_effect,
            gradient_speed=ep.gradient_speed,
            gradient_hue_range=ep.gradient_hue_range,
            gradient_sv_range=ep.gradient_sv_range,
            gradient_phase=self._gradient_phase,
        )

    def _boost_distinctive(self, grid_flat, per_led_colors):
        per_led_colors, _, self._prev_ambient_color = boost_per_led_vivid(
            grid_flat, self._vivid_weights, per_led_colors,
            blend=0.4, ambient_blend=0.2,
            prev_ambient_color=self._prev_ambient_color,
        )
        per_led_colors = smooth_per_led(
            per_led_colors, self._prev_per_led_vivid, smoothing=0.5,
        )
        self._prev_per_led_vivid = per_led_colors.copy()
        return per_led_colors

    @staticmethod
    def _smooth_colors(colors, prev_colors, ep):
        if prev_colors is None or not ep.smoothing_enabled:
            return colors
        s = ep.smoothing_factor
        return colors * (1.0 - s) + prev_colors * s

    def _extract_zone_colors(self, per_led_colors, ep):
        if ep.color_extract_mode != "distinctive":
            return per_led_to_zone_colors(
                per_led_colors, self._zone_map, ep.mirror_n_zones
            )
        zone_colors = extract_zone_dominant(
            per_led_colors, self._zone_map, ep.mirror_n_zones,
            prev_zone_colors=self._prev_zone_dominant,
            smoothing=0.4, saturation_boost=0.3,
        )
        self._prev_zone_dominant = zone_colors.copy()
        return zone_colors

    def _maybe_rebuild_base_colors(self, ep):
        changed = (
            ep.rainbow != self._cached_rainbow
            or ep.base_color != self._cached_base_color_tuple
            or ep.color_effect != self._cached_color_effect
        )
        if changed:
            if ep.audio_enabled:
                self._rebuild_base_colors_for_audio(ep)
            else:
                self._rebuild_base_colors_for_color_panel(ep)
                self._static_dirty = False

    def _run_loop(self):
        ep = self._current_params
        frame_interval = 1.0 / self.config["mirror"].get("target_fps", 60)
        frame_count = 0
        fps_frames = 0
        fps_time = 0.0      # seconds spent on fps_frames, without pauses and waiting
        stop_wait = self._stop_event.wait

        prev_zone_weights = ep.zone_weights
        prev_n_zones = ep.mirror_n_zones

        prev_colors = None
        self._last_good_frame_time = time.monotonic()

        prev_loop_time = time.monotonic()

        if ep.display_enabled:
            self._start_monitor_watcher()

        self._emit_status_message(ep)

        while not self._stop_event.is_set():
            frame_start = time.perf_counter()      # monotonic() moves in steps of 16 ms on Windows
            loop_start = time.monotonic()
            dt = loop_start - prev_loop_time
            prev_loop_time = loop_start

            self._swap_params()
            ep = self._current_params

            self._emit_status_message(ep)

            if ep.color_effect != COLOR_EFFECT_STATIC:
                self._gradient_phase.tick(dt, ep.gradient_speed)

            if self._paused:
                if stop_wait(timeout=0.05):
                    break
                continue

            if ep.display_enabled:
                if self._monitor_disconnected:
                    if not self._led_turned_off:
                        self._handle_monitor_loss()
                        self._led_turned_off = True
                    if stop_wait(timeout=0.5):
                        break
                    continue
                self._check_and_handle_session_resume()
                if self._display_change_flag.is_set():
                    self._handle_display_change()
                    if self._media_provider is not None:
                        self._media_provider.update_grid_size(
                            self._active_grid_cols, self._active_grid_rows
                        )
                    if not ep.audio_enabled:
                        prev_colors = None
                    self._last_good_frame_time = time.monotonic()
                    self._led_turned_off = False

            prev_n_zones, prev_zone_weights = self._handle_runtime_param_changes(
                ep, prev_n_zones, prev_zone_weights, prev_colors,
            )

            if self._audio_engine is not None and self._audio_engine.device_changed():
                self._reopen_audio(ep)

            render_result = self._render_frame(
                ep, prev_colors, frame_count, loop_start, stop_wait,
            )

            if render_result is None:
                if self._stop_event.is_set():
                    break
                continue

            if isinstance(render_result, MirrorFrameResult):
                raw_rgb = render_result.raw_preview
                grb_data = render_result.grb_data
                prev_colors = render_result.prev_colors
            else:
                raw_rgb, grb_data = render_result

            should_break = self._send_frame_and_emit_signals(
                ep, grb_data, raw_rgb, frame_count, stop_wait,
            )
            if should_break:
                break

            frame_count += 1

            elapsed = time.perf_counter() - frame_start
            sleep_time = frame_interval - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)      # Event.wait() can end 16 ms late on Windows

            fps_frames += 1
            fps_time += time.perf_counter() - frame_start
            if fps_time >= 1.0:
                self._fps = fps_frames / fps_time
                self.fps_updated.emit(self._fps)
                fps_frames, fps_time = 0, 0.0

    def _handle_runtime_param_changes(self, ep, prev_n_zones, prev_zone_weights,
                                       prev_colors):
        current_media = ep.use_media_frame
        if current_media != self._prev_media_enabled:
            self._prev_media_enabled = current_media
            if current_media and HAS_MEDIA_SESSION:
                if self._media_provider is None:
                    self._media_provider = MediaFrameProvider(
                        grid_cols=self._active_grid_cols,
                        grid_rows=self._active_grid_rows,
                    )
                    self._media_provider.start()
                if not ep.audio_enabled and self._audio_engine is None:
                    self._init_audio_monitor()
                self.media_detector.reset()
            else:
                if self._media_provider is not None:
                    self._media_provider.stop()
                    self._media_provider = None
                if self._audio_monitor_only and self._audio_engine is not None:
                    self._audio_engine.stop()
                    self._audio_engine = None
                    self._audio_monitor_only = False
                self.media_detector.reset()

        if (ep.media_source_override == "auto"
                and ep.media_decision_toggle_count != self._prev_media_toggle_count):
            self._prev_media_toggle_count = ep.media_decision_toggle_count
            self.media_detector.flip()

        if ep.use_media_frame and ep.media_source_override != self._prev_media_override:
            if ep.media_source_override == "auto":
                self.media_detector.detect_again(time.monotonic(), self._prev_media_override)
            self._prev_media_override = ep.media_source_override

        if ep.display_enabled:
            with self._layout_lock:
                layout_dirty = self._layout_params.dirty
                if layout_dirty:
                    self._layout_params.dirty = False
            if layout_dirty:
                try:
                    self._weight_matrix = self._build_layout(
                        self._active_w, self._active_h
                    )
                    if not ep.audio_enabled:
                        self._rebuild_pipeline()
                except (ValueError, IndexError, np.linalg.LinAlgError):
                    pass

        if ep.mirror_n_zones != prev_n_zones:
            prev_n_zones = ep.mirror_n_zones
            if ep.mirror_n_zones != N_ZONES_PER_LED:
                self._zone_map = _build_led_zone_map_by_side(
                    self.config, ep.mirror_n_zones
                )
            else:
                self._zone_map = None
            self._prev_zone_dominant = None
            if ep.audio_enabled:
                self._rebuild_base_colors_for_audio(ep)

        if ep.audio_enabled and ep.zone_weights != prev_zone_weights:
            n_bands = self._audio_engine.n_bands
            self._led_band_indices = _compute_led_band_mapping(
                self._perimeter_t, n_bands, ep.zone_weights
            )
            prev_zone_weights = ep.zone_weights
            self._rebuild_base_colors_for_audio(ep)

        self._maybe_rebuild_base_colors(ep)

        return prev_n_zones, prev_zone_weights

    def _render_frame(self, ep, prev_colors, frame_count, loop_start, stop_wait):
        if ep.display_enabled and not ep.audio_enabled:
            result = self._frame_mirror_only(ep, prev_colors, frame_count)
            if result is None:
                self._handle_stale_frame(stop_wait)
            return result

        elif ep.audio_enabled:
            raw_rgb, grb_data = self._frame_audio(ep, loop_start, frame_count)
            return raw_rgb, grb_data

        else:
            raw_rgb, grb_data = self._frame_static(ep, loop_start)
            return raw_rgb, grb_data

    def _send_frame_and_emit_signals(self, ep, grb_data, raw_rgb,
                                      frame_count, stop_wait):
        try:
            self._device.send_rgb(grb_data)
        except HW_ERRORS:
            pass

        if not self._device.connected:
            self.status_changed.emit("USB 연결 끊김 — 재연결 시도 중...")
            self._device.force_reconnect()
            if self._device.connected:
                self._emit_status_message(ep)
            else:
                if stop_wait(timeout=2.0):
                    return True
                return False

        if frame_count % 3 == 0:
            if ep.audio_enabled:
                self.energy_updated.emit(
                    self._smooth_bass, self._smooth_mid, self._smooth_high
                )
                if (ep.audio_mode == AUDIO_BASS_DETAIL
                        and self._bd_smooth is not None):
                    self.spectrum_updated.emit(self._bd_smooth.copy())
                elif self._smooth_spectrum is not None:
                    self.spectrum_updated.emit(self._smooth_spectrum.copy())

                if (ep.audio_mode == AUDIO_FLOWING
                        and self._flow_palette_colors is not None):
                    self.spectrum_updated.emit(
                        {"type": "flow_palette",
                         "colors": self._flow_palette_colors,
                         "ratios": self._flow_palette_ratios}
                    )

            if raw_rgb is not None:
                self.screen_colors_updated.emit(raw_rgb.tolist())

            if (not ep.audio_enabled
                    and ep.color_effect == COLOR_EFFECT_FLOWING
                    and self._mirror_flow_palette is not None):
                palette_colors = [
                    blob.color_current.tolist()
                    for blob in self._mirror_flow_palette.blobs
                ]
                palette_ratios = [
                    blob.width
                    for blob in self._mirror_flow_palette.blobs
                ]
                self.spectrum_updated.emit(
                    {"type": "flow_palette",
                     "colors": palette_colors,
                     "ratios": palette_ratios}
                )

        return False

    def _frame_mirror_only(self, ep, prev_colors, frame_count):
        if ep.color_effect == COLOR_EFFECT_FLOWING:
            return self._frame_mirror_flowing(ep)

        pipeline = self._pipeline

        if ep.master_brightness != self._last_brightness:
            pipeline.update_brightness(ep.master_brightness)
            self._last_brightness = ep.master_brightness
        pipeline.smoothing = ep.smoothing_factor
        pipeline.smoothing_enabled = ep.smoothing_enabled

        frame = self._grab_frame(ep)
        if frame is None:
            # Logging every frame would flood the log
            if not hasattr(self, '_grab_none_count'):
                self._grab_none_count = 0
            self._grab_none_count += 1
            if self._grab_none_count <= 3 or self._grab_none_count % 100 == 0:
                clog("[mirror] _grab_frame → None (count=%d)", self._grab_none_count)
            return None

        self._mark_frame_received()

        if not ep.use_media_frame and self._capture_size_changed():
            self._display_change_flag.set()
            return None

        _gradient_active = _has_mirror_gradient_effect(
            ep.color_effect, ep.gradient_sv_range, ep.gradient_hue_range
        )

        if self._zone_map is not None:
            try:
                grb_data, raw_preview, new_prev = self._compute_mirror_zone_colors(
                    frame, ep, prev_colors
                )
                if _gradient_active:
                    raw_preview = self._apply_gradient(raw_preview, ep, time.monotonic())
                    leds_mod = raw_preview.copy()
                    self._mirror_cc.apply(leds_mod)
                    grb_data = leds_to_grb(leds_mod)
            except (ValueError, IndexError, FloatingPointError):
                return None

        elif ep.color_extract_mode == "distinctive":
            try:
                grb_data, raw_preview, new_prev = self._compute_mirror_per_led_distinctive(
                    frame, ep, prev_colors
                )
                if _gradient_active:
                    raw_preview = self._apply_gradient(raw_preview, ep, time.monotonic())
                    leds_mod = raw_preview.copy()
                    self._mirror_cc.apply(leds_mod)
                    grb_data = leds_to_grb(leds_mod)
            except (ValueError, IndexError, FloatingPointError):
                return None

        else:
            if not _gradient_active:
                try:
                    grb_data, rgb_colors = pipeline.process(frame, prev_colors)
                    new_prev = rgb_colors
                except (ValueError, IndexError, FloatingPointError):
                    return None

                if frame_count % 3 == 0:
                    try:
                        grid_flat = frame.reshape(-1, 3).astype(np.float32)
                        raw_preview = self._weight_matrix @ grid_flat
                    except Exception:
                        raw_preview = rgb_colors
                else:
                    raw_preview = rgb_colors

            else:
                try:
                    grid_flat = frame.reshape(-1, 3).astype(np.float32)
                    raw_rgb = pipeline.weight_matrix @ grid_flat
                except (ValueError, IndexError):
                    return None

                modulated = self._apply_gradient(raw_rgb, ep, time.monotonic())

                try:
                    grb_data, rgb_colors = pipeline.process_raw(
                        modulated, prev_colors
                    )
                    new_prev = rgb_colors
                except (ValueError, IndexError, FloatingPointError):
                    return None

                raw_preview = modulated

        return MirrorFrameResult(
            raw_preview=raw_preview,
            grb_data=grb_data,
            prev_colors=new_prev,
        )

    def _frame_mirror_flowing(self, ep):
        frame_interval = 1.0 / self.config["mirror"].get("target_fps", 60)

        frame = self._grab_frame(ep)
        if frame is None:
            return None

        self._mark_frame_received()
        if hasattr(self, '_grab_none_count') and self._grab_none_count > 0:
            clog("[mirror] 프레임 획득 성공 (이전 None %d회), shape=%s",
                 self._grab_none_count, frame.shape)
            self._grab_none_count = 0

        if not ep.use_media_frame and self._capture_size_changed():
            self._display_change_flag.set()
            return None

        palette = self._mirror_flow_palette
        now = time.monotonic()

        if (frame.any()
                and (now - self._mirror_flow_last_update) > ep.flowing_interval):
            self._update_flow_palette(palette, frame.reshape(-1, 3))
            self._mirror_flow_last_update = now

        palette.tick(
            frame_interval,
            bass=0.0, mid=0.0, high=0.0,
            base_speed=ep.flowing_speed,
        )

        # With bass = 0 this keeps the level constant, so only brightness controls it
        raw_rgb = render_flowing(
            self._clockwise_t, palette,
            bass=0.0,
            brightness=ep.master_brightness,
            mid=0.0,
            min_brightness=1.0,
            glitter=ep.flowing_glitter,
        )

        leds_out = raw_rgb.copy()
        self._mirror_cc.apply(leds_out)
        grb_data = leds_to_grb(leds_out)

        return MirrorFrameResult(
            raw_preview=raw_rgb,
            grb_data=grb_data,
            prev_colors=None,  # the crossfade already smooths flowing
        )

    def _compute_mirror_zone_colors(self, frame, ep, prev_colors):
        grid_flat = frame.reshape(-1, 3).astype(np.float32)
        per_led_raw = self._weight_matrix @ grid_flat

        if ep.color_extract_mode == "distinctive":
            per_led_raw = self._boost_distinctive(grid_flat, per_led_raw)

        zone_colors = self._extract_zone_colors(per_led_raw, ep)
        smoothed = self._smooth_colors(zone_colors[self._zone_map], prev_colors, ep)
        raw_preview = smoothed * ep.master_brightness
        leds = raw_preview.copy()
        self._mirror_cc.apply(leds)
        return leds_to_grb(leds), raw_preview, smoothed

    def _compute_mirror_per_led_distinctive(self, frame, ep, prev_colors):
        grid_flat = frame.reshape(-1, 3).astype(np.float32)
        per_led_raw = self._weight_matrix @ grid_flat

        per_led_raw = self._boost_distinctive(grid_flat, per_led_raw)

        per_led_raw = self._smooth_colors(per_led_raw, prev_colors, ep)

        raw_preview = per_led_raw.copy()
        raw_preview *= ep.master_brightness
        leds = per_led_raw * ep.master_brightness
        self._mirror_cc.apply(leds)
        grb_data = leds_to_grb(leds)
        return grb_data, raw_preview, per_led_raw

    def _capture_size_changed(self):
        cap_w, cap_h = self._capture.screen_w, self._capture.screen_h
        if cap_w <= 0 or cap_h <= 0 or (cap_w, cap_h) == (self._active_w, self._active_h):
            return False
        clog("[mirror] 해상도 불일치 감지: cap=%dx%d vs active=%dx%d → display_change",
             cap_w, cap_h, self._active_w, self._active_h)
        return True

    def _mark_frame_received(self):
        if self._last_recreate_time > self._last_good_frame_time:
            self._last_status_key = None  # the loop emits the running status again
        self._last_good_frame_time = time.monotonic()
        self._led_turned_off = False

    def _recreate_stale_capture(self):
        """Reopens the capture if no frame has arrived for a while. Returns seconds without a frame."""
        now = time.monotonic()
        stale_duration = now - self._last_good_frame_time
        if (stale_duration > _STALE_THRESHOLD
                and now - self._last_recreate_time >= _STALE_RECREATE_COOLDOWN):
            clog("[mirror] stale %.1fs → recreate 시도", stale_duration)
            self.status_changed.emit("캡처 복구 중...")
            self._capture._recreate()
            self._last_recreate_time = time.monotonic()  # recreate can block for seconds
            if self._capture_size_changed():
                self._display_change_flag.set()
        return stale_duration

    def _handle_stale_frame(self, stop_wait):
        stale_duration = self._recreate_stale_capture()

        if (stale_duration > _STALE_LED_OFF_THRESHOLD
                and not self._led_turned_off):
            try:
                self._device.turn_off()
                self._led_turned_off = True
                self.status_changed.emit("캡처 없음 — LED 대기 중")
            except HW_ERRORS:
                pass

        stop_wait(timeout=0.01)

    def _frame_audio(self, ep, loop_start, frame_count):
        frame_interval = 1.0 / self.config["mirror"].get("target_fps", 60)

        eng = self._audio_engine
        eng.bass_sensitivity = ep.bass_sensitivity
        eng.mid_sensitivity = ep.mid_sensitivity
        eng.high_sensitivity = ep.high_sensitivity
        eng.smoothing = ep.input_smoothing

        bands = eng.get_band_energies()
        raw_bass, raw_mid, raw_high = bands["bass"], bands["mid"], bands["high"]
        raw_spectrum = eng.get_spectrum()

        atk = 0.15 + ep.attack * 0.70
        rel = 0.25 - ep.release * 0.245

        self._smooth_bass = _ar(self._smooth_bass, raw_bass, atk, rel)
        self._smooth_mid = _ar(self._smooth_mid, raw_mid, atk, rel)
        self._smooth_high = _ar(self._smooth_high, raw_high, atk, rel)
        for i in range(len(self._smooth_spectrum)):
            self._smooth_spectrum[i] = _ar(
                self._smooth_spectrum[i], raw_spectrum[i], atk, rel
            )

        bass = self._smooth_bass
        mid = self._smooth_mid
        high = self._smooth_high
        spec = self._smooth_spectrum

        if (ep.display_enabled
                and self._capture is not None
                and self._weight_matrix is not None
                and frame_count % SCREEN_UPDATE_INTERVAL == 0):
            self._update_screen_colors(ep)

        has_screen_colors = (ep.display_enabled
                             and self._per_led_colors is not None
                             and self._per_led_colors.sum() > 0)
        if (ep.color_effect != COLOR_EFFECT_STATIC
                and ep.color_effect != COLOR_EFFECT_FLOWING
                and not has_screen_colors):
            self._cached_base_colors = self._build_animated_base_colors(
                ep, self._audio_engine.n_bands, loop_start
            )

        frame_base_colors = self._cached_base_colors
        if (ep.display_enabled
                and frame_base_colors is not None
                and ep.audio_mode != AUDIO_FLOWING):
            frame_base_colors = self._prev_base_colors = self._smooth_colors(
                frame_base_colors, self._prev_base_colors, ep
            )
            if _has_mirror_gradient_effect(
                    ep.color_effect, ep.gradient_sv_range, ep.gradient_hue_range):
                frame_base_colors = self._apply_gradient(
                    frame_base_colors.copy(), ep, loop_start
                )

        raw_rgb = self._render_audio_mode(
            ep, frame_base_colors, bass, mid, high, spec,
            raw_bass, frame_interval, loop_start,
        )

        leds_out = raw_rgb.copy()
        self._cc.apply(leds_out)
        grb_data = leds_to_grb(leds_out)

        return raw_rgb, grb_data

    def _render_audio_mode(self, ep, frame_base_colors,
                           bass, mid, high, spec,
                           raw_bass, frame_interval, loop_start):
        audio_mode = ep.audio_mode

        if audio_mode == AUDIO_WAVE:
            self._wave_last_spawn = wave_tick_pulses(
                self._wave_pulses, frame_interval,
                bass, self._wave_prev_bass,
                self._wave_last_spawn, loop_start,
                speed=ep.wave_speed,
            )
            self._wave_prev_bass = bass
            return vectorized_render_wave(
                frame_base_colors, self._led_norm_y,
                self._wave_pulses,
                ep.min_brightness, ep.master_brightness,
                speed=ep.wave_speed,
                min_brightness_mode=ep.min_brightness_mode,
            )

        elif audio_mode == AUDIO_DYNAMIC:
            self._dyn_last_spawn = dynamic_tick_ripples(
                self._dyn_ripples, frame_interval,
                bass, mid, high,
                self._dyn_clockwise_t,
                self._dyn_last_spawn, loop_start,
                prev_bass=self._dyn_prev_bass,
                side_t_ranges=self._dyn_side_t_ranges,
                attack=ep.attack,
                release=ep.release,
                sensitivity=ep.bass_sensitivity,
                raw_bass=raw_bass,
                prev_raw_bass=self._dyn_prev_raw_bass,
            )
            self._dyn_prev_bass = bass
            self._dyn_prev_raw_bass = raw_bass
            return vectorized_render_dynamic(
                frame_base_colors, self._dyn_clockwise_t,
                self._dyn_ripples, high,
                ep.min_brightness, ep.master_brightness,
                min_brightness_mode=ep.min_brightness_mode,
            )

        elif audio_mode == AUDIO_FLOWING and ep.display_enabled:
            return self._render_flowing_mode(
                ep, bass, mid, high, frame_interval, loop_start,
                frame_base_colors,
            )

        elif audio_mode == AUDIO_BASS_DETAIL:
            bd_spec = self._process_bass_detail(self._audio_engine,
                                                 0.15 + ep.attack * 0.70,
                                                 0.25 - ep.release * 0.245, ep,
                                                 frame_interval)
            return vectorized_render_spectrum(
                frame_base_colors, self._led_band_indices,
                bd_spec, ep.min_brightness, ep.master_brightness,
                min_brightness_mode=ep.min_brightness_mode,
            )

        elif audio_mode == AUDIO_SPECTRUM:
            return vectorized_render_spectrum(
                frame_base_colors, self._led_band_indices,
                spec, ep.min_brightness, ep.master_brightness,
                min_brightness_mode=ep.min_brightness_mode,
            )

        else:  # AUDIO_PULSE, or flowing without a display
            return vectorized_render_pulse(
                frame_base_colors, bass, mid, high,
                ep.min_brightness, ep.master_brightness,
                min_brightness_mode=ep.min_brightness_mode,
            )

    def _render_flowing_mode(self, ep, bass, mid, high,
                             frame_interval, loop_start, frame_base_colors):
        if (self._screen_pixels is not None
                and self._screen_pixels.any()
                and self._flow_palette is not None
                and (loop_start - self._flow_last_update) > ep.flowing_interval):
            self._update_flow_palette(self._flow_palette, self._screen_pixels)
            self._flow_last_update = loop_start

        if self._flow_palette is not None:
            self._flow_palette.tick(
                frame_interval, bass, mid, high,
                base_speed=ep.flowing_speed,
            )
            raw_rgb = render_flowing(
                self._clockwise_t, self._flow_palette,
                bass, ep.master_brightness, mid=mid,
                min_brightness=ep.min_brightness, glitter=ep.flowing_glitter,
            )
            self._flow_palette_colors = [
                blob.color_current.tolist() for blob in self._flow_palette.blobs
            ]
            self._flow_palette_ratios = [
                blob.width for blob in self._flow_palette.blobs
            ]
        else:
            raw_rgb = vectorized_render_pulse(
                frame_base_colors, bass, mid, high,
                ep.min_brightness, ep.master_brightness,
                min_brightness_mode=ep.min_brightness_mode,
            )
            self._flow_palette_colors = None
            self._flow_palette_ratios = None

        return raw_rgb

    def _update_screen_colors(self, ep):
        screen_frame = self._grab_frame(ep)
        if screen_frame is None:
            self._recreate_stale_capture()
            return
        self._mark_frame_received()

        try:
            grid_flat = screen_frame.reshape(-1, 3).astype(np.float32)
            raw_per_led = self._weight_matrix @ grid_flat
            self._screen_pixels = grid_flat

            if ep.audio_mode == AUDIO_FLOWING:
                self._per_led_colors = raw_per_led
                return

            self._per_led_colors = raw_per_led

            if ep.color_extract_mode == "distinctive":
                self._per_led_colors = self._boost_distinctive(
                    grid_flat, self._per_led_colors
                )
                if (ep.mirror_n_zones != N_ZONES_PER_LED
                        and self._zone_map is not None):
                    # updates _prev_zone_dominant; the rebuild below smooths a second time
                    self._extract_zone_colors(self._per_led_colors, ep)

            self._rebuild_base_colors_for_audio(ep)

        except (ValueError, IndexError):
            pass

    def _frame_static(self, ep, current_time):
        n_leds = self._led_count
        n_bands = 16

        if ep.color_effect == COLOR_EFFECT_STATIC:
            if self._static_dirty or self._cached_base_colors is None:
                self._rebuild_base_colors_for_color_panel(ep)
            raw_rgb = self._cached_base_colors.copy()
            raw_rgb *= ep.master_brightness
        else:
            raw_rgb = self._build_animated_base_colors(ep, n_bands, current_time)
            raw_rgb = raw_rgb * ep.master_brightness

        leds_out = raw_rgb.copy()
        self._cc.apply(leds_out)
        grb_data = leds_to_grb(leds_out)
        return raw_rgb, grb_data

    def _process_bass_detail(self, eng, atk_rate, rel_rate, ep, frame_interval):
        raw_fft = eng.get_raw_fft()
        spec_len = len(raw_fft)
        n = BASS_DETAIL_N_BANDS

        raw_vals = np.zeros(n, dtype=np.float64)
        for i, (lo, hi) in enumerate(self._bd_band_bins):
            if lo < spec_len and hi <= spec_len and hi > lo:
                band_data = raw_fft[lo:hi]
                raw_vals[i] = float(np.sqrt(np.mean(band_data ** 2)))

        normalized = self._bd_gain.normalize(raw_vals, frame_interval)
        val = np.minimum(1.0, (normalized * ep.bass_sensitivity) ** 1.5)

        for i in range(n):
            self._bd_smooth[i] = _ar(self._bd_smooth[i], val[i], atk_rate, rel_rate)

        return self._bd_smooth

    def _cleanup_mode(self):
        if self._audio_engine:
            self._audio_engine.stop()
            self._audio_engine = None
        self._audio_monitor_only = False
        if self._media_provider:
            self._media_provider.stop()
            self._media_provider = None

    _AUDIO_MODE_NAMES = {
        "pulse": "Pulse", "spectrum": "Spectrum",
        "bass_detail": "Bass Detail", "wave": "Wave",
        "dynamic": "Dynamic", "flowing": "Flowing",
    }

    def _emit_status_message(self, ep):
        if ep.audio_enabled:
            mode_name = self._AUDIO_MODE_NAMES.get(ep.audio_mode, ep.audio_mode)
            suffix = f" · 🔊 {mode_name}"
        else:
            suffix = ""

        if ep.display_enabled and ep.audio_enabled:
            msg = f"하이브리드 실행 중{suffix}"
        elif ep.display_enabled:
            if ep.color_effect == COLOR_EFFECT_FLOWING:
                msg = "디스플레이 Flowing 실행 중"
            else:
                msg = "디스플레이 미러링 실행 중"
        elif ep.audio_enabled:
            msg = f"오디오 반응 실행 중{suffix}"
        else:
            msg = "정적 LED 실행 중"

        key = (ep.display_enabled, ep.audio_enabled, ep.audio_mode, ep.color_effect)
        if key != self._last_status_key:
            self._last_status_key = key
            self.status_changed.emit(msg)
