"""Drawing of the strip around the monitor, with a field at each corner for the number of its LED.

strip_order(start, direction) -> (corners, sides) in the order of the strip; corners: 4 of "bl", "tl",
    "tr", "br"; sides[i] follows corners[i]; direction: "cw" or "ccw" as seen from the front
CornerDiagram()
    set_strip(n_wraps, start, direction, led_count): keeps the numbers in the order of the strip
    values(), set_values(values): 4 per wrap and the end of the strip; None is an empty field
    target, set_target(index), set_target_value(value): field that is to be filled next, or None
    field_name(index)
    Signals: changed(), target_chosen(index) when the user enters a field
"""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QIntValidator, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from styles.palette import current
from ui.widgets.form import set_property, set_role

CORNER_NAMES = {"bl": "왼쪽 아래", "tl": "왼쪽 위", "tr": "오른쪽 위", "br": "오른쪽 아래"}
_CLOCKWISE = ["bl", "tl", "tr", "br"]
_SIDES = ["left", "top", "right", "bottom"]      # _SIDES[i] follows _CLOCKWISE[i] clockwise

_WRAP_GAP = 13
_LINE = 6
_FIELD_AREA = 150


def strip_order(start, direction):
    first = _CLOCKWISE.index(start)
    if direction == "ccw":
        indices = [(first - i) % 4 for i in range(4)]
        return [_CLOCKWISE[i] for i in indices], [_SIDES[(i - 1) % 4] for i in indices]
    indices = [(first + i) % 4 for i in range(4)]
    return [_CLOCKWISE[i] for i in indices], [_SIDES[i] for i in indices]


class _CornerField(QLineEdit):
    entered = Signal()

    def __init__(self):
        super().__init__()
        self.setFixedWidth(54)
        self.setValidator(QIntValidator(0, 999, self))

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.entered.emit()


class CornerDiagram(QWidget):
    changed = Signal()
    target_chosen = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._n_wraps, self._start, self._direction, self._led_count = 0, "bl", "cw", 0
        self._fields = []
        self.target = None
        self.setMinimumHeight(200)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(20)
        grid.setColumnMinimumWidth(0, _FIELD_AREA)
        grid.setColumnStretch(1, 1)
        grid.setColumnMinimumWidth(2, _FIELD_AREA)
        self._boxes = {}
        for corner in _CLOCKWISE:
            box = QVBoxLayout()
            box.setSpacing(6)
            vertical = Qt.AlignmentFlag.AlignTop if corner[0] == "t" else Qt.AlignmentFlag.AlignBottom
            grid.addLayout(box, 0 if corner[0] == "t" else 1, 0 if corner[1] == "l" else 2, vertical)
            self._boxes[corner] = box

    def set_strip(self, n_wraps, start, direction, led_count):
        self._led_count = led_count
        if (n_wraps, start, direction) != (self._n_wraps, self._start, self._direction):
            values = self.values() or [None]
            wraps, end = values[:-1][:4 * n_wraps], values[-1]
            wraps += [None] * (4 * n_wraps - len(wraps))
            self._n_wraps, self._start, self._direction = n_wraps, start, direction
            self._build_fields(wraps + [end])
        self.update()

    def _build_fields(self, values):
        for field in self._fields:
            row = field.parentWidget()
            row.hide()
            row.deleteLater()
        self._fields = []
        self.target = None
        corners, _ = strip_order(self._start, self._direction)
        for index, value in enumerate(values):
            corner = corners[index % 4]
            row = QWidget()
            columns = QHBoxLayout(row)
            columns.setContentsMargins(0, 0, 0, 0)
            columns.setSpacing(8)
            label = set_role(QLabel(self._field_label(index)), "hint")
            label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            columns.addWidget(label, 1)
            field = _CornerField()
            field.setAccessibleName(self.field_name(index))
            field.setText("" if value is None else str(value))
            field.textChanged.connect(lambda _text: self.changed.emit())
            field.entered.connect(lambda i=index: self.target_chosen.emit(i))
            columns.addWidget(field)
            self._boxes[corner].addWidget(row)
            self._fields.append(field)
        for before, after in zip(self._fields, self._fields[1:]):
            QWidget.setTabOrder(before, after)

    def _field_label(self, index):
        if index == 4 * self._n_wraps:
            return "끝"
        return f"{index // 4 + 1}바퀴" + (" 시작" if index % 4 == 0 else "")

    def field_name(self, index):
        corners, _ = strip_order(self._start, self._direction)
        return f"{self._field_label(index)} ({CORNER_NAMES[corners[index % 4]]})"

    def values(self):
        return [int(field.text()) if field.text() else None for field in self._fields]

    def set_values(self, values):
        for field, value in zip(self._fields, values):
            field.setText("" if value is None else str(value))

    def set_target(self, index):
        self.target = index
        for i, field in enumerate(self._fields):
            set_property(field, "target", "true" if i == index else "false")

    def set_target_value(self, value):
        self._fields[self.target].setText(str(value))

    # ── Drawing ──

    def paintEvent(self, _event):
        if not self._n_wraps:
            return
        colors = current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(_FIELD_AREA + 28, 14, -_FIELD_AREA - 28, -14)
        width = min(area.width(), area.height() * 1.7)
        outer = QRectF(area.center().x() - width / 2, area.top(), width, area.height())
        corners, _ = strip_order(self._start, self._direction)

        for wrap in range(self._n_wraps):
            box = outer.adjusted(*(sign * wrap * _WRAP_GAP for sign in (1, 1, -1, -1)))
            places = {"bl": box.bottomLeft(), "tl": box.topLeft(), "tr": box.topRight(), "br": box.bottomRight()}
            points = [places[corner] for corner in corners]
            last, first = points[3], points[0]
            length = abs(first.x() - last.x()) + abs(first.y() - last.y())
            points.append(first + (last - first) * (_WRAP_GAP + 6) / max(1.0, length))
            color = QColor(colors["accent"])
            color.setAlphaF(max(0.25, 1 - 0.45 * wrap))
            painter.setPen(QPen(color, _LINE, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolyline(QPolygonF(points))
            if wrap == 0:
                outer_points = points

        painter.setPen(QPen(QColor(colors["text"]), 2.2))
        for a, b in zip(outer_points[:3], outer_points[1:]):
            self._paint_arrow(painter, a, b)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(colors["text"]))
        painter.drawEllipse(outer_points[0], 7, 7)

        inset = self._n_wraps * _WRAP_GAP + 6
        screen = outer.adjusted(inset, inset, -inset, -inset)
        painter.setBrush(QColor(colors["fill"]))
        painter.drawRoundedRect(screen, 6, 6)
        self._paint_text(painter, screen, colors)
        painter.end()

    @staticmethod
    def _paint_arrow(painter, a, b):
        middle = (a + b) / 2
        dx = (b.x() > a.x()) - (b.x() < a.x())
        dy = (b.y() > a.y()) - (b.y() < a.y())
        tip = middle + QPointF(dx * 5, dy * 5)
        for side in (-1, 1):
            painter.drawLine(tip, middle + QPointF(-dx * 5 + side * dy * 6, -dy * 5 + side * dx * 6))

    def _paint_text(self, painter, screen, colors):
        font = self.font()
        font.setPixelSize(14)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(colors["text"]))
        direction = "시계 방향" if self._direction == "cw" else "반시계 방향"
        middle = screen.center().y()
        painter.drawText(QRectF(screen.left(), middle - 22, screen.width(), 22), Qt.AlignmentFlag.AlignCenter,
                         f"{self._led_count}개 · {self._n_wraps}바퀴 · {direction}")
        font.setPixelSize(12)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QColor(colors["muted"]))
        painter.drawText(QRectF(screen.left(), middle + 2, screen.width(), 20), Qt.AlignmentFlag.AlignCenter,
                         "● 시작점, 바깥쪽이 1바퀴" if self._n_wraps > 1 else "● 시작점")
