"""LED layout page: where the strip runs around the monitor, and which monitor it is.

SetupTab(config, device_manager)
    Signals: request_mirror_stop() before it takes the USB device, saved()

Side effects: a scan lights one LED after another; saving writes config["layout"],
config["device"]["led_count"] and the monitor settings in config["mirror"] to config.json.
"""

import time

from PySide6.QtCore import QSignalBlocker, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from core.config import save_config
from core.platform import AUTO_MONITOR, IS_MACOS, list_monitor_choices
from ui.dialogs import msg_warning
from ui.mixins.device_owner import DeviceOwnerMixin
from ui.widgets.corner_diagram import CORNER_NAMES, CornerDiagram, strip_order
from ui.widgets.form import Card, ChoiceRow, button, form_row, hint, page_footer, scroll_page

# Names of the start corners in config.json
_START_KEYS = {"bl": "좌하 (기본)", "tl": "좌상", "tr": "우상", "br": "우하"}
_MAX_WRAPS = 5


def _order_error(values):
    """Why the LED numbers do not run in one direction, or None."""
    steps = [(a, b) for a, b in zip(values, values[1:]) if a != b]
    rising = bool(steps) and steps[0][1] > steps[0][0]
    for a, b in steps:
        if (b > a) != rising:
            order = "커지다가" if rising else "작아지다가"
            return f"번호는 한 방향으로만 이어져야 합니다. {order} {a} 다음에 {b}이(가) 나옵니다."
    return None


class LedScanThread(QThread):
    """Lights one LED after another; when paused only after step() or jump_to()."""

    led_changed = Signal(int)
    finished_scan = Signal()

    def __init__(self, device, led_count, paused, delay_ms=400):
        super().__init__()
        self._device = device
        self._led_count = led_count
        self._paused = paused
        self._delay = delay_ms / 1000.0
        self._running = True
        self._step = 0
        self._jump = None

    def run(self):
        led = 0
        try:
            while self._running and led < self._led_count:
                self._light(led)
                self.led_changed.emit(led)
                led = self._wait_for_next(led)
        except Exception:      # the device was unplugged
            pass
        finally:
            if self._device.connected:
                try:
                    self._device.turn_off()
                except Exception:
                    pass
            self.finished_scan.emit()

    def _wait_for_next(self, led):
        while self._running:
            if self._jump is not None:
                led, self._jump = self._jump, None
                return led
            if self._step:
                led, self._step = led + self._step, 0
                return max(0, min(led, self._led_count - 1))
            if not self._paused:
                time.sleep(self._delay)
                return led + 1
            time.sleep(0.05)
        return led

    def _light(self, led):
        if self._device.connected:
            data = bytearray(self._led_count * 3)
            data[led * 3:led * 3 + 3] = b"\xff\xff\xff"
            self._device.send_rgb(bytes(data))

    def jump_to(self, led):
        self._jump = led

    def step(self, step):
        self._step = step

    def stop_scan(self):
        self._running = False


class SetupTab(DeviceOwnerMixin, QWidget):
    _DEVICE_OWNER = "setup_tab"
    request_mirror_stop = Signal()
    saved = Signal()

    def __init__(self, config, device_manager=None, parent=None):
        super().__init__(parent)
        self.config = config
        self.scan_thread = None
        self._loading = True
        self._init_device_owner(device_manager)
        self._build_ui()
        self._load_from_config()

    # ── Build ──

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        content = QWidget()
        page = QVBoxLayout(content)
        page.setContentsMargins(16, 16, 16, 16)
        page.setSpacing(12)

        card = Card("코너 번호", "모니터를 앞에서 본 모습")
        self.diagram = CornerDiagram()
        self.diagram.changed.connect(self._on_changed)
        self.diagram.target_chosen.connect(self._on_target_chosen)
        card.body.addWidget(self.diagram)
        page.addWidget(card)

        columns = QHBoxLayout()
        columns.setSpacing(12)
        left, right = QVBoxLayout(), QVBoxLayout()
        for column in (left, right):
            column.setSpacing(12)
            columns.addLayout(column, 1)
        left.addWidget(self._build_strip_card())
        left.addStretch()
        right.addWidget(self._build_scan_card())
        right.addWidget(self._build_monitor_card())
        right.addStretch()
        page.addLayout(columns)
        page.addStretch()
        root.addWidget(scroll_page(content), 1)

        self.btn_connect = button("LED 연결", on_click=self._toggle_connection)
        self.btn_revert = button("되돌리기", on_click=self._load_from_config)
        self.btn_save = button("저장", "primary", self._save)
        footer, self.lbl_state = page_footer(self.btn_connect, self.btn_revert, self.btn_save)
        root.addWidget(footer)

    def _build_strip_card(self):
        card = Card("스트립")
        self.spin_led_count = QSpinBox()
        self.spin_led_count.setRange(1, 300)
        self.spin_wraps = QSpinBox()
        self.spin_wraps.setRange(1, _MAX_WRAPS)
        for spin in (self.spin_led_count, self.spin_wraps):
            spin.setFixedWidth(76)
            spin.valueChanged.connect(self._on_strip_changed)
        card.body.addWidget(form_row("LED 수", self.spin_led_count))
        card.body.addWidget(form_row("바퀴 수", self.spin_wraps))
        card.body.addWidget(hint("75개 기준 권장: 20인치 이하 3바퀴, 24~27인치 2바퀴, 32인치 이상 1바퀴"))
        self.choice_direction = ChoiceRow([("시계 방향", "cw"), ("반시계 방향", "ccw")])
        self.choice_direction.currentIndexChanged.connect(self._on_strip_changed)
        card.body.addWidget(form_row("감는 방향", self.choice_direction, stretch=True))
        self.combo_start = QComboBox()
        for corner, name in CORNER_NAMES.items():
            self.combo_start.addItem(name, corner)
        self.combo_start.currentIndexChanged.connect(self._on_strip_changed)
        card.body.addWidget(form_row("시작 위치", self.combo_start))

        self.btn_segments = button("구간 목록 보기", "link", self._toggle_segments)
        card.body.addWidget(self.btn_segments)
        self.lbl_segments = hint("")
        self.lbl_segments.hide()
        card.body.addWidget(self.lbl_segments)
        return card

    def _build_scan_card(self):
        card = Card("코너 찾기")
        card.body.addWidget(hint("LED를 하나씩 켜면서 코너에 왔을 때 기록합니다. 위 그림의 번호가 채워집니다."))
        self._scan_idle = QWidget()
        idle = QHBoxLayout(self._scan_idle)
        idle.setContentsMargins(0, 0, 0, 0)
        idle.setSpacing(8)
        idle.addWidget(button("자동 스캔", "primary", lambda: self._start_scan(paused=False)))
        idle.addWidget(button("직접 이동", on_click=lambda: self._start_scan(paused=True)))
        idle.addStretch()
        card.body.addWidget(self._scan_idle)

        self._scan_active = QWidget()
        active = QVBoxLayout(self._scan_active)
        active.setContentsMargins(0, 0, 0, 0)
        active.setSpacing(8)
        move = QHBoxLayout()
        move.setSpacing(8)
        self.spin_current_led = QSpinBox()
        self.spin_current_led.setFixedWidth(76)
        self.spin_current_led.setAccessibleName("켜진 LED 번호")
        self.spin_current_led.valueChanged.connect(self._on_led_chosen)
        move.addWidget(QLabel("켜진 LED"))
        move.addWidget(self._step_button("이전", "이전 LED", -1))
        move.addWidget(self.spin_current_led)
        move.addWidget(self._step_button("다음", "다음 LED", 1))
        move.addStretch()
        move.addWidget(button("중지", on_click=self._stop_scan))
        active.addLayout(move)
        mark = QHBoxLayout()
        self.lbl_target = QLabel()
        mark.addWidget(self.lbl_target, 1)
        self.btn_mark = button("코너로 기록", "primary", self._mark_corner)
        mark.addWidget(self.btn_mark)
        active.addLayout(mark)
        self._scan_active.hide()
        card.body.addWidget(self._scan_active)
        return card

    def _step_button(self, text, name, step):
        widget = QPushButton(text)
        widget.setAccessibleName(name)
        widget.setFixedWidth(50)
        widget.clicked.connect(lambda: self.scan_thread.step(step))
        return widget

    def _build_monitor_card(self):
        card = Card("모니터")
        self.combo_monitor = QComboBox()
        self.combo_monitor.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        monitor_row = form_row("LED 모니터", self.combo_monitor, stretch=True)
        monitor_row.setVisible(IS_MACOS)
        card.body.addWidget(monitor_row)
        self.combo_orientation = QComboBox()
        for text, key in (("자동 감지", "auto"), ("가로", "landscape"), ("세로", "portrait")):
            self.combo_orientation.addItem(text, key)
        card.body.addWidget(form_row("화면 방향", self.combo_orientation))
        self.choice_rotation = ChoiceRow([("시계 방향", "cw"), ("반시계 방향", "ccw")])
        rotation_row = form_row("세로 회전", self.choice_rotation, stretch=True)
        rotation_row.setToolTip("모니터를 세로로 세울 때 돌린 방향")
        card.body.addWidget(rotation_row)
        for choice in (self.combo_monitor, self.combo_orientation, self.choice_rotation):
            choice.currentIndexChanged.connect(self._on_changed)
        return card

    def showEvent(self, event):
        super().showEvent(event)
        self._list_monitors(self.combo_monitor.currentData())

    def _list_monitors(self, chosen):
        with QSignalBlocker(self.combo_monitor):
            self.combo_monitor.clear()
            self.combo_monitor.addItem("자동 (외장 모니터 우선)", AUTO_MONITOR)
            for text, monitor_id in list_monitor_choices():
                self.combo_monitor.addItem(text, monitor_id)
            if self.combo_monitor.findData(chosen) < 0:
                self.combo_monitor.addItem(f"{chosen} (연결 안 됨)", chosen)
            self.combo_monitor.setCurrentIndex(self.combo_monitor.findData(chosen))

    # ── Values ──

    def _strip(self):
        """The part that the segments are made from."""
        return (self.spin_wraps.value(), self.combo_start.currentData(),
                self.choice_direction.currentData(), self.diagram.values())

    def _others(self):
        return (self.spin_led_count.value(), self.combo_monitor.currentData(),
                self.combo_orientation.currentData(), self.choice_rotation.currentData())

    def _load_from_config(self):
        layout, mirror = self.config["layout"], self.config.get("mirror", {})
        corners = layout.get("corners", {})
        n_wraps = layout.get("n_wraps") or max((int(key[1]) for key in corners), default=1)
        start = next((c for c, key in _START_KEYS.items() if key == layout.get("start_position")), "bl")
        direction = "ccw" if layout.get("wrap_direction") == "ccw" else "cw"

        self._loading = True
        self.spin_led_count.setValue(self.config["device"]["led_count"])
        self.spin_wraps.setValue(n_wraps)
        self.combo_start.setCurrentIndex(self.combo_start.findData(start))
        self.choice_direction.set_data(direction)
        self.diagram.set_strip(n_wraps, start, direction, self.spin_led_count.value())
        order, _ = strip_order(start, direction)
        keys = [f"w{wrap + 1}_{corner}" for wrap in range(n_wraps) for corner in order]
        self.diagram.set_values([corners.get(key) for key in keys + [f"w{n_wraps}_end"]])
        self._list_monitors(mirror.get("monitor_id", AUTO_MONITOR))
        self.combo_orientation.setCurrentIndex(
            max(0, self.combo_orientation.findData(mirror.get("orientation", "auto"))))
        self.choice_rotation.set_data(mirror.get("portrait_rotation", "cw"))
        self._loading = False
        self._remember_saved()

    def _remember_saved(self):
        self._saved_strip, self._saved_others = self._strip(), self._others()
        self._on_changed()

    def _on_strip_changed(self, _value):
        if not self._loading:
            self.diagram.set_strip(*self._strip()[:3], self.spin_led_count.value())
            self._show_target()
            self._on_changed()

    def _on_changed(self, _value=None):
        if self._loading:
            return
        changed = self._is_changed()
        self.btn_save.setEnabled(changed)
        self.btn_revert.setEnabled(changed)
        self._show_segments()
        self._show_state()

    def _is_changed(self):
        return (self._strip(), self._others()) != (self._saved_strip, self._saved_others)

    def _show_state(self):
        connection = "LED 연결됨" if self.owns_device else "LED 연결 안 됨"
        self.lbl_state.setText(
            f"{connection} · " + ("저장하지 않은 변경이 있습니다" if self._is_changed() else "모두 저장됨"))

    def _segments(self):
        """Returns: (segments, None), or (None, what is wrong with the numbers)."""
        if self._strip() == self._saved_strip and self.config["layout"].get("segments"):
            return self.config["layout"]["segments"], None      # may have been written by hand
        values = self.diagram.values()
        if None in values:
            return None, f"{self.diagram.field_name(values.index(None))} 번호가 비어 있습니다."
        error = _order_error(values)
        if error:
            return None, error
        _, sides = strip_order(self.combo_start.currentData(), self.choice_direction.currentData())
        return [{"start": start, "end": end, "side": sides[i % 4]}
                for i, (start, end) in enumerate(zip(values, values[1:]))], None

    def _toggle_segments(self):
        self.lbl_segments.setVisible(self.lbl_segments.isHidden())
        self.btn_segments.setText("구간 목록 보기" if self.lbl_segments.isHidden() else "구간 목록 숨기기")

    def _show_segments(self):
        names = {"left": "왼쪽", "top": "위", "right": "오른쪽", "bottom": "아래"}
        segments, error = self._segments()
        self.lbl_segments.setText(
            error or "\n".join(f"LED {s['start']} → {s['end']}  {names[s['side']]}" for s in segments))

    def _save(self):
        segments, error = self._segments()
        if error:
            msg_warning(self, "코너 번호", error)
            return
        n_wraps, start, direction, values = self._strip()
        layout = self.config["layout"]
        if segments is not layout.get("segments"):
            order, _ = strip_order(start, direction)
            corners = {}
            for wrap in range(n_wraps):
                numbers = values[4 * wrap:4 * wrap + 5]
                corners.update({f"w{wrap + 1}_{name}": n for name, n in zip(order + ["end"], numbers)})
            layout["corners"], layout["segments"] = corners, segments
        layout["n_wraps"] = n_wraps
        layout["start_position"] = _START_KEYS[start]
        layout["wrap_direction"] = direction
        self.config["device"]["led_count"] = self.spin_led_count.value()
        mirror = self.config.setdefault("mirror", {})
        mirror["monitor_id"] = self.combo_monitor.currentData()
        mirror["orientation"] = self.combo_orientation.currentData()
        mirror["portrait_rotation"] = self.choice_rotation.currentData()
        save_config(self.config)
        self._remember_saved()
        self.saved.emit()

    # ── Scan ──

    def _is_scanning(self):
        return self.scan_thread is not None and self.scan_thread.isRunning()

    def _start_scan(self, paused):
        if not self.owns_device:
            self._toggle_connection()
        if not self.owns_device or self._is_scanning():
            return
        led_count = self.spin_led_count.value()
        with QSignalBlocker(self.spin_current_led):
            self.spin_current_led.setRange(0, led_count - 1)
            self.spin_current_led.setValue(0)
        self.scan_thread = LedScanThread(self.dm.device, led_count, paused)
        self.scan_thread.led_changed.connect(self._on_led_changed)
        self.scan_thread.finished_scan.connect(self._on_scan_finished)
        values = self.diagram.values()
        self.diagram.set_target(values.index(None) if None in values else 0)
        self._scan_idle.hide()
        self._scan_active.show()
        self._show_target()
        self.scan_thread.start()

    def _stop_scan(self):
        if self._is_scanning():
            self.scan_thread.stop_scan()

    def _on_scan_finished(self):
        self._scan_active.hide()
        self._scan_idle.show()
        self.diagram.set_target(None)

    def _on_led_chosen(self, led):
        if self._is_scanning():
            self.scan_thread.jump_to(led)

    def _on_led_changed(self, led):
        with QSignalBlocker(self.spin_current_led):
            self.spin_current_led.setValue(led)

    def _on_target_chosen(self, index):
        if self._is_scanning():
            self.diagram.set_target(index)
            self._show_target()

    def _show_target(self):
        target = self.diagram.target
        self.btn_mark.setEnabled(target is not None)
        self.lbl_target.setText(
            "번호 칸을 눌러 고르세요" if target is None else f"다음: {self.diagram.field_name(target)}")

    def _mark_corner(self):
        self.diagram.set_target_value(self.spin_current_led.value())
        following = self.diagram.target + 1
        self.diagram.set_target(following if following < len(self.diagram.values()) else None)
        self._show_target()

    # ── Device ──

    def _show_connection(self, connected):
        self.btn_connect.setText("연결 해제" if connected else "LED 연결")
        self._show_state()

    def _on_device_force_released(self):
        if self._is_scanning():      # it must not write to a closed device
            self.scan_thread.stop_scan()
            self.scan_thread.wait(2000)

    def cleanup(self):
        self._on_device_force_released()
        self._device_cleanup()
