"""Life cycle shared by the engines: capture, USB device, layout, monitor watcher.

BaseEngine(config, audio_device)
    start() (QThread), stop_engine(), toggle_pause()
    update_params(EngineParams), update_layout_params(...)
    on_display_changed(), on_session_resume()
    Signals: fps_updated, error, status_changed, energy_updated, spectrum_updated, screen_colors_updated

Side effects: opens the USB device and the screen capture; writes capture_debug.log if
options.debug_profile is set.
"""

import time
import os
import copy
import logging
import threading
import numpy as np

from PySide6.QtCore import QThread, Signal

from core.device import NanoleafDevice
from core.layout import get_led_positions, build_weight_matrix
from core.color import ColorPipeline
from core.config import get_log_dir
from core.constants import HW_ERRORS, HW_CONNECT_ERRORS
from core.engine_params import EngineParams, LayoutParams
from core.engine_utils import N_ZONES_PER_LED
from core.platform import (
    AUTO_MONITOR, IS_MACOS,
    count_target_monitors, get_monitor_resolution, get_primary_monitor_ids, resolve_target_monitor,
)
from core.capture_log import clog, enable_capture_log

_USB_WAIT = 30.0      # seconds; right after the login the strip can appear late


class BaseEngine(QThread):
    """Subclasses set mode and implement _init_mode_resources(), _run_loop() and _cleanup_mode()."""

    fps_updated = Signal(float)
    error = Signal(str, str)              # message, "critical" | "permission" | "warning"
    status_changed = Signal(str)
    energy_updated = Signal(float, float, float)
    spectrum_updated = Signal(object)
    screen_colors_updated = Signal(object)

    mode: str = ""

    def __init__(self, config, audio_device=None):
        super().__init__()
        self.config = copy.deepcopy(config)
        self._stop_event = threading.Event()

        self._pending_params: EngineParams | None = None
        self._current_params = EngineParams(
            master_brightness=config.get("mirror", {}).get("master_brightness",
                              config.get("mirror", {}).get("brightness", 1.0)),
            smoothing_factor=config.get("mirror", {}).get("smoothing_factor", 0.5),
            mirror_n_zones=config.get("mirror", {}).get("zone_count", N_ZONES_PER_LED),
        )

        self._layout_params = LayoutParams(
            decay_radius=config["mirror"]["decay_radius"],
            parallel_penalty=config["mirror"]["parallel_penalty"],
            decay_per_side=config["mirror"].get("decay_radius_per_side", {}),
            penalty_per_side=config["mirror"].get("parallel_penalty_per_side", {}),
        )
        self._layout_lock = threading.Lock()

        self._display_change_flag = threading.Event()

        self._session_resume_flag = threading.Event()

        self._device: NanoleafDevice | None = None
        self._capture = None
        self._pipeline: ColorPipeline | None = None
        self._weight_matrix = None

        self._active_w = 0
        self._active_h = 0
        self._active_grid_cols = config["mirror"].get("grid_cols", 64)
        self._active_grid_rows = config["mirror"].get("grid_rows", 32)

        self._led_count = config["device"]["led_count"]
        self._audio_device = audio_device
        self._paused = False

        self._configured_monitor = config["mirror"].get("monitor_id", AUTO_MONITOR)
        # Stays None on Windows, which always captures the primary monitor
        self._target_monitor = None

        self._expected_monitors = 0
        self._primary_monitors = set()      # at the start of the watcher; empty on macOS
        self._expected_resolution = (0, 0)
        self._monitor_disconnected = False
        self._monitor_watcher_stop = threading.Event()

        self._logger = None
        self._debug_profile = False

    def update_params(self, params: EngineParams):
        """May be called from any thread; takes effect with the next frame."""
        self._pending_params = params

    def update_layout_params(self, decay_radius=None, parallel_penalty=None,
                             decay_per_side=None, penalty_per_side=None):
        with self._layout_lock:
            lp = self._layout_params
            if decay_radius is not None:
                lp.decay_radius = decay_radius
            if parallel_penalty is not None:
                lp.parallel_penalty = parallel_penalty
            if decay_per_side is not None:
                lp.decay_per_side = decay_per_side
            if penalty_per_side is not None:
                lp.penalty_per_side = penalty_per_side
            lp.dirty = True

    def _swap_params(self):
        p = self._pending_params
        if p is not None:
            self._pending_params = None
            self._current_params = p

    def pause(self):
        self._paused = True
        self.status_changed.emit("일시정지")

    def resume(self):
        self._paused = False
        self.status_changed.emit("실행 중")

    def toggle_pause(self):
        self.resume() if self._paused else self.pause()

    def stop_engine(self):
        self._stop_event.set()
        self._monitor_watcher_stop.set()

    def on_display_changed(self):
        self._display_change_flag.set()

    def on_session_resume(self):
        self._session_resume_flag.set()

    def _handle_session_resume(self):
        self._session_resume_flag.clear()
        self.status_changed.emit("절전 복귀 — USB 재연결 중...")
        if self._device is not None:
            self._device.force_reconnect()
            if self._device.connected:
                self.status_changed.emit("USB 재연결 성공")
            else:
                self.error.emit("절전 복귀 후 USB 재연결 실패", "warning")
        self._display_change_flag.set()

    def _check_and_handle_session_resume(self):
        if self._session_resume_flag.is_set():
            self._handle_session_resume()

    def _resolve_grid_size(self, screen_w, screen_h):
        mirror_cfg = self.config["mirror"]
        base_cols = mirror_cfg.get("grid_cols", 64)
        base_rows = mirror_cfg.get("grid_rows", 32)
        orientation = mirror_cfg.get("orientation", "auto")
        is_portrait = False
        if orientation == "auto":
            is_portrait = screen_h > screen_w
        elif orientation == "portrait":
            is_portrait = True
        if is_portrait:
            return base_rows, base_cols
        else:
            return base_cols, base_rows

    def _find_target_monitor(self, timeout=10.0):
        """timeout: seconds."""
        # External monitors appear a few seconds late after login or wake
        deadline = time.monotonic() + timeout
        while True:
            self._target_monitor = resolve_target_monitor(self._configured_monitor)
            if count_target_monitors(self._target_monitor) != 0:
                return
            if time.monotonic() >= deadline:
                return   # starting the capture then reports the missing monitor
            self.status_changed.emit("모니터 연결 대기 중...")
            if self._stop_event.wait(0.5):
                return

    def _create_capture(self, grid_cols, grid_rows):
        """The caller starts the returned capture."""
        if IS_MACOS:
            from core.capture_macos import MacScreenCapture
            clog("[engine] using MacScreenCapture: monitor=%s", self._target_monitor)
            return MacScreenCapture(
                self._target_monitor,
                grid_cols=grid_cols, grid_rows=grid_rows,
                stop_event=self._stop_event,
            )

        from native_capture import NativeScreenCapture
        clog("[engine] using NativeScreenCapture")
        return NativeScreenCapture(
            monitor_index=self.config["mirror"]["monitor_index"],
            grid_cols=grid_cols, grid_rows=grid_rows,
            stop_event=self._stop_event,
        )

    def _init_capture(self):
        mirror_cfg = self.config["mirror"]
        target_fps = mirror_cfg["target_fps"]
        self._find_target_monitor()
        init_res = get_monitor_resolution(self._target_monitor)

        if self.config.get("options", {}).get("debug_profile", False):
            enable_capture_log()

        clog("[engine] _init_capture: init_res=%s", init_res)
        if init_res[0] > 0 and init_res[1] > 0:
            grid_cols, grid_rows = self._resolve_grid_size(init_res[0], init_res[1])
        else:
            grid_cols = mirror_cfg.get("grid_cols", 64)
            grid_rows = mirror_cfg.get("grid_rows", 32)
        self._active_grid_cols = grid_cols
        self._active_grid_rows = grid_rows
        clog("[engine] _init_capture: grid=%dx%d", grid_cols, grid_rows)
        self.status_changed.emit("화면 캡처 초기화...")
        self._capture = self._create_capture(grid_cols, grid_rows)
        self._capture.start(target_fps=target_fps)
        clog("[engine] start() 완료: screen=%dx%d, last_frame=%s",
             self._capture.screen_w, self._capture.screen_h,
             "None" if self._capture.last_frame is None
             else "shape=%s" % (self._capture.last_frame.shape,))

        self.status_changed.emit("가중치 행렬 생성...")
        # On Windows the capture has no size while the desktop cannot be read, and opens later
        self._active_w = self._capture.screen_w or init_res[0]
        self._active_h = self._capture.screen_h or init_res[1]
        clog("[engine] active=%dx%d", self._active_w, self._active_h)
        self._weight_matrix = self._build_layout(self._active_w, self._active_h)

    def _init_usb(self):
        dev_cfg = self.config["device"]
        vendor_id = int(dev_cfg["vendor_id"], 16)
        product_id = int(dev_cfg["product_id"], 16)
        self.status_changed.emit("Nanoleaf 연결 중...")
        self._device = NanoleafDevice(vendor_id, product_id, self._led_count, self._stop_event)
        deadline = time.monotonic() + _USB_WAIT
        while True:
            try:
                self._device.connect()
                return
            except ConnectionError as e:
                if time.monotonic() >= deadline:
                    raise
                self.status_changed.emit(f"{e} 다시 시도하는 중...")
            if self._stop_event.wait(1.0):
                return

    def _build_layout(self, w, h):
        mirror_cfg = self.config["mirror"]
        layout_cfg = self.config["layout"]
        led_count = self._led_count
        with self._layout_lock:
            lp = self._layout_params
            base_decay = lp.decay_radius
            per_decay = lp.decay_per_side
            base_penalty = lp.parallel_penalty
            per_penalty = lp.penalty_per_side
        decay_param = (
            {s: per_decay.get(s, base_decay) for s in ("top", "bottom", "left", "right")}
            if per_decay else base_decay
        )
        penalty_param = (
            {s: per_penalty.get(s, base_penalty) for s in ("top", "bottom", "left", "right")}
            if per_penalty else base_penalty
        )
        positions, sides = get_led_positions(
            w, h, layout_cfg["segments"], led_count,
            orientation=mirror_cfg.get("orientation", "auto"),
            portrait_rotation=mirror_cfg.get("portrait_rotation", "cw"),
        )
        return build_weight_matrix(
            w, h, positions, sides,
            self._active_grid_cols, self._active_grid_rows,
            decay_param, penalty_param,
        )

    def _rebuild_pipeline(self):
        color_cfg = self.config["color"]
        ep = self._current_params
        mirror_cfg_copy = {
            "brightness": ep.master_brightness,
            "smoothing_factor": ep.smoothing_factor,
        }
        self._pipeline = ColorPipeline(self._weight_matrix, color_cfg, mirror_cfg_copy)

    def _start_monitor_watcher(self):
        self._expected_resolution = get_monitor_resolution(self._target_monitor)
        self._expected_monitors = count_target_monitors(self._target_monitor)
        self._primary_monitors = get_primary_monitor_ids()
        t = threading.Thread(target=self._monitor_watcher_loop, daemon=True)
        t.start()

    def _monitor_watcher_loop(self):
        while not self._monitor_watcher_stop.wait(timeout=1.0):
            self._monitor_watcher_tick()

    def _monitor_watcher_tick(self):
        """Only sets flags: the device and the capture belong to the thread of the loop."""
        if self._stop_event.is_set():
            return
        target = resolve_target_monitor(self._configured_monitor, self._target_monitor)
        if target != self._target_monitor:
            # Auto mode: an external monitor was connected
            clog("[engine] 캡처 대상 변경: %s → %s", self._target_monitor, target)
            self._target_monitor = target
            self._expected_monitors = 1
            self._expected_resolution = get_monitor_resolution(target)
            self._monitor_disconnected = False
            self._display_change_flag.set()
            return
        current_res = get_monitor_resolution(self._target_monitor)
        if (current_res[0] > 0 and current_res[1] > 0
                and self._expected_resolution[0] > 0
                and current_res != self._expected_resolution):
            if not self._display_change_flag.is_set():
                self._display_change_flag.set()
            self._expected_resolution = current_res
        current_monitors = count_target_monitors(self._target_monitor)
        # On Windows the count also falls when a monitor without LEDs is unplugged or a laptop is closed
        is_connected = (current_monitors >= self._expected_monitors
                        or not self._primary_monitors.isdisjoint(get_primary_monitor_ids()))
        if not self._monitor_disconnected and not is_connected:
            self._monitor_disconnected = True
            self.status_changed.emit("외부 모니터 분리 감지 — LED 대기 중...")
        elif self._monitor_disconnected and is_connected:
            self._monitor_disconnected = False
            self._display_change_flag.set()

    def _handle_monitor_loss(self):
        try:
            self._device.turn_off()
        except HW_ERRORS:
            pass
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass

    def _handle_display_change(self):
        self._display_change_flag.clear()
        clog("[engine] _handle_display_change: active was %dx%d", self._active_w, self._active_h)
        self.status_changed.emit("디스플레이 변경 — 재초기화 중...")
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass
            self._capture = None
        new_res = get_monitor_resolution(self._target_monitor)
        if new_res[0] <= 0 or new_res[1] <= 0:
            # The loop cannot run without a capture; the watcher reinitialises once the monitor is back
            self._monitor_disconnected = True
            self.status_changed.emit("모니터를 찾을 수 없음 — LED 대기 중...")
            return
        new_w, new_h = new_res
        new_grid_cols, new_grid_rows = self._resolve_grid_size(new_w, new_h)
        mirror_cfg = self.config["mirror"]
        try:
            self._capture = self._create_capture(new_grid_cols, new_grid_rows)
            self._capture.start(max_wait=10, target_fps=mirror_cfg.get("target_fps", 60))
        except Exception as e:
            self.status_changed.emit(f"캡처 재생성 실패: {e}")
            return
        self._active_w = self._capture.screen_w if self._capture.screen_w > 0 else new_w
        self._active_h = self._capture.screen_h if self._capture.screen_h > 0 else new_h
        self._active_grid_cols = new_grid_cols
        self._active_grid_rows = new_grid_rows
        try:
            self._weight_matrix = self._build_layout(self._active_w, self._active_h)
            self._rebuild_pipeline()
            self.status_changed.emit(
                f"디스플레이 변경 반영 완료 "
                f"({self._active_w}×{self._active_h}, grid {new_grid_cols}×{new_grid_rows})"
            )
        except (ValueError, IndexError, np.linalg.LinAlgError) as e:
            self.status_changed.emit(f"layout 재빌드 실패: {e}")
        self._expected_resolution = new_res
        clog("[engine] _handle_display_change 완료: active=%dx%d, grid=%dx%d",
             self._active_w, self._active_h,
             self._active_grid_cols, self._active_grid_rows)

    def run(self):
        self._init_logging()
        try:
            self._swap_params()
            self._init_mode_resources()
            self._init_usb()
            self._expected_monitors = count_target_monitors(self._target_monitor)
            self._expected_resolution = get_monitor_resolution(self._target_monitor)
        except HW_CONNECT_ERRORS as e:
            self.error.emit(str(e), getattr(e, "severity", "critical"))
            self._cleanup_partial()
            return
        except Exception as e:
            self.error.emit(f"초기화 오류: {e}", "critical")
            self._cleanup_partial()
            return
        try:
            if not self._stop_event.is_set():      # set if it was stopped before the strip appeared
                self._run_loop()
        except Exception as e:
            self.error.emit(f"엔진 오류: {e}", "warning")
        finally:
            self._cleanup()

    def _init_mode_resources(self):
        raise NotImplementedError

    def _run_loop(self):
        raise NotImplementedError

    def _cleanup_mode(self):
        pass

    def _cleanup_partial(self):
        self._cleanup_mode()
        if self._capture:
            self._capture.stop()
            self._capture = None

    def _cleanup(self):
        self._monitor_watcher_stop.set()
        self._cleanup_mode()
        try:
            if self._device:
                self._device.turn_off()
                self._device.disconnect()
        except HW_ERRORS:
            pass
        if self._capture:
            self._capture.stop()
        self.status_changed.emit("엔진 중지됨")

    def _init_logging(self):
        self._debug_profile = self.config.get("options", {}).get("debug_profile", False)
        self._logger = logging.getLogger("nanoleaf.engine")
        if self._debug_profile:
            self._logger.setLevel(logging.DEBUG)
            log_path = os.path.join(
                get_log_dir(os.path.dirname(os.path.dirname(__file__))), "mirror_debug.log"
            )
            if not self._logger.handlers:
                fh = logging.FileHandler(log_path, encoding="utf-8")
                fh.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
                self._logger.addHandler(fh)
            self._logger.propagate = False
