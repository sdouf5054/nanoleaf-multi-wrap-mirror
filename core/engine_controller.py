"""Starts and stops the engine for the UI and forwards parameters and signals.

EngineController(config)
    start_engine(mode, initial_params), stop_engine(wait_ms), stop_engine_sync(), toggle_pause()
    set_params(EngineParams), update_layout_params(...), set_audio_device(name)
    on_display_changed(), on_session_resume()
    is_running, current_mode, engine
    Signals: those of BaseEngine, engine_started, engine_stopped, running_changed
"""

from PySide6.QtCore import QObject, Signal

from core.engine_params import EngineParams
from core.unified_engine import UnifiedEngine


class EngineController(QObject):
    fps_updated = Signal(float)
    status_changed = Signal(str)
    error = Signal(str, str)
    energy_updated = Signal(float, float, float)
    spectrum_updated = Signal(object)
    screen_colors_updated = Signal(object)

    engine_started = Signal(str)
    engine_stopped = Signal()
    running_changed = Signal(bool)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = config
        self._engine = None
        self._current_mode = "unified"
        self._audio_device = None
        # Qt aborts the process if a QThread object is deleted while its thread still runs
        self._unfinished = []

    @property
    def is_running(self) -> bool:
        return self._engine is not None and self._engine.isRunning()

    @property
    def current_mode(self) -> str:
        return self._current_mode

    @property
    def engine(self):
        return self._engine

    def set_audio_device(self, name):
        """None follows the default output."""
        self._audio_device = name

    def start_engine(self, mode=None, initial_params=None):
        """mode is only a label for current_mode and engine_started; UnifiedEngine always runs."""
        self.stop_engine_sync()
        self._unfinished = [engine for engine in self._unfinished if engine.isRunning()]
        if self._unfinished:
            # Two engines cannot share the USB device and the capture
            self.error.emit("이전 작업이 아직 끝나지 않았습니다. 잠시 후 다시 시작하세요.", "warning")
            return

        if mode is not None:
            self._current_mode = mode

        engine = UnifiedEngine(
            self.config,
            audio_device=self._audio_device,
        )

        if initial_params is not None:
            engine.update_params(initial_params)

        self._engine = engine
        self._connect_signals(engine)
        engine.start()
        self.running_changed.emit(True)
        self.engine_started.emit(self._current_mode)

    def stop_engine(self, wait_ms=0):
        """wait_ms: longest time to block until the engine has ended; 0 returns at once."""
        if self._engine and self._engine.isRunning():
            self._engine.stop_engine()
            self.status_changed.emit("중지 중...")
            if wait_ms:
                self._engine.wait(wait_ms)

    def stop_engine_sync(self):
        """Blocks for at most 3 seconds; an engine that needs longer ends in the background."""
        if self._engine is None:
            return
        old = self._engine
        self._engine = None
        self._disconnect_signals(old)
        if old.isRunning():
            old.stop_engine()
            if not old.wait(3000):
                self._unfinished.append(old)
        self.running_changed.emit(False)

    def toggle_pause(self):
        if self._engine and self._engine.isRunning():
            self._engine.toggle_pause()
            return self._engine._paused
        return False

    def on_display_changed(self):
        if self._engine and self._engine.isRunning():
            self._engine.on_display_changed()

    def on_session_resume(self):
        if self._engine and self._engine.isRunning():
            self._engine.on_session_resume()

    def set_params(self, params: EngineParams):
        if self._engine:
            self._engine.update_params(params)

    def update_layout_params(self, **kwargs):
        if self._engine:
            self._engine.update_layout_params(**kwargs)

    def _connect_signals(self, engine):
        engine.fps_updated.connect(self.fps_updated)
        engine.status_changed.connect(self.status_changed)
        engine.error.connect(self.error)
        engine.energy_updated.connect(self.energy_updated)
        engine.spectrum_updated.connect(self.spectrum_updated)
        engine.screen_colors_updated.connect(self.screen_colors_updated)
        engine.finished.connect(self._on_engine_finished)

    def _disconnect_signals(self, engine):
        for sig_name in ("fps_updated", "status_changed", "error",
                         "energy_updated", "spectrum_updated",
                         "screen_colors_updated", "finished"):
            try:
                getattr(engine, sig_name).disconnect()
            except (TypeError, RuntimeError):
                pass

    def _on_engine_finished(self):
        self._engine = None
        self.running_changed.emit(False)
        self.engine_stopped.emit()
        self.status_changed.emit("대기 중")

    def cleanup(self):
        self.stop_engine_sync()
        for engine in self._unfinished:
            engine.wait(10000)
