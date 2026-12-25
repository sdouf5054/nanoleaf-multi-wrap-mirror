"""Picture of the monitor with the LEDs glowing on the wall behind it.

MonitorPreview(config)
    set_colors(colors): (n_leds, 3) RGB 0-255, one colour for all LEDs, or None for LEDs that are off
    set_text(title, detail): shown on the monitor
    reload(): reads the layout from config again; also happens each time the widget is shown
"""

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget

from core.layout import get_led_positions

# The wall is dark in both themes, because light on a bright wall would not be visible
_WALL = (12, 15, 14)
_MONITOR, _MONITOR_EDGE = QColor("#161b1a"), QColor("#343d3a")
_LED_OFF = QColor("#2e3432")
_TITLE, _DETAIL = QColor("#eef3f0"), QColor("#a9b5b0")

_GLOW_CELL = 6       # pixels per cell of the glow image; it is blurred when scaled up
_GLOW_GAIN = 0.55


class MonitorPreview(QWidget):
    def __init__(self, config, parent=None):
        super().__init__(parent)
        self._config = config
        self._colors = None
        self._title = self._detail = ""
        self._points = self._glow_weights = None
        self.setMinimumSize(280, 130)
        self.reload()

    def reload(self):
        layout, mirror = self._config["layout"], self._config.get("mirror", {})
        count = self._config["device"]["led_count"]
        self._portrait = mirror.get("orientation") == "portrait"
        # get_led_positions turns the segments itself when the orientation is portrait
        positions, sides = get_led_positions(
            1.0, 1.0, layout["segments"], count,
            orientation=mirror.get("orientation", "auto"),
            portrait_rotation=mirror.get("portrait_rotation", "cw"))
        wraps, seen = {}, {}
        for segment in layout["segments"]:
            start, end = segment["start"], segment["end"]
            if start == end:
                continue
            wrap = seen.get(segment["side"], 0)
            seen[segment["side"]] = wrap + 1
            step = 1 if end > start else -1
            wraps.update(dict.fromkeys(range(start, end, step), wrap))
        self._n_wraps = max(seen.values(), default=1)
        self._leds = [(i, sides[i], float(positions[i][0]), float(positions[i][1]), wraps[i])
                      for i in range(count) if i in wraps]
        self._n_leds = count
        self._place_leds()
        self.update()

    def set_colors(self, colors):
        if colors is not None:
            colors = np.clip(np.asarray(colors, dtype=np.float32), 0, 255)
            if len(colors) == 1:
                colors = np.repeat(colors, self._n_leds, axis=0)
            if len(colors) < self._n_leds:
                return
        self._colors = colors
        self.update()

    def set_text(self, title, detail=""):
        if (title, detail) != (self._title, self._detail):
            self._title, self._detail = title, detail
            self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.reload()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_leds()

    def _place_leds(self):
        width, height = self.width(), self.height()
        gap = max(6.0, height * 0.042)
        margin = gap * (self._n_wraps + 1.5)
        aspect = 9 / 16 if self._portrait else 16 / 10
        screen_h = min((width - 2 * margin) / aspect, height - 2 * margin, height * 0.62)
        screen_w = screen_h * aspect
        left, top = (width - screen_w) / 2, (height - screen_h) / 2
        self._screen = QRectF(left, top, screen_w, screen_h)

        points = np.empty((len(self._leds), 2), dtype=np.float32)
        for row, (_, side, x, y, wrap) in enumerate(self._leds):
            offset = gap * (self._n_wraps - wrap)
            points[row] = (
                {"left": left - offset, "right": left + screen_w + offset}.get(side, left + x * screen_w),
                {"top": top - offset, "bottom": top + screen_h + offset}.get(side, top + y * screen_h))
        self._points = points

        columns, rows = max(2, width // _GLOW_CELL), max(2, height // _GLOW_CELL)
        cell_x = (np.arange(columns) + 0.5) * width / columns
        cell_y = (np.arange(rows) + 0.5) * height / rows
        cells = np.stack(np.meshgrid(cell_x, cell_y), axis=-1).reshape(-1, 1, 2)
        distance = np.linalg.norm(cells - points[None], axis=2) / max(1.0, height * 0.3)
        weights = np.clip(1 - distance, 0, None) ** 2
        # Independent of how many LEDs share the space
        weights *= _GLOW_GAIN / max(1e-6, np.percentile(weights.sum(axis=1), 95)) if len(points) else 1
        self._glow_weights = weights.astype(np.float32)
        self._glow_size = (columns, rows)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        area = QRectF(self.rect())
        outline = QPainterPath()
        outline.addRoundedRect(area, 10, 10)
        painter.setClipPath(outline)
        painter.fillRect(area, QColor(*_WALL))

        indices = [led[0] for led in self._leds]
        lit = self._colors is not None and len(self._colors) >= self._n_leds
        if lit and indices:
            colors = self._colors[indices]
            glow = np.clip(self._glow_weights @ colors + np.array(_WALL, dtype=np.float32), 0, 255)
            columns, rows = self._glow_size
            pixels = glow.astype(np.uint8).reshape(rows, columns, 3).tobytes()
            painter.drawImage(area, QImage(pixels, columns, rows, 3 * columns, QImage.Format.Format_RGB888))

        painter.setPen(_MONITOR_EDGE)
        painter.setBrush(_MONITOR)
        painter.drawRoundedRect(self._screen, 5, 5)

        painter.setPen(Qt.PenStyle.NoPen)
        size = min(7.0, max(3.5, self.height() * 0.017))
        for row, (x, y) in enumerate(self._points):
            if lit:
                level = colors[row]
                white = 0.25 * float(level.max()) / 255      # a lit LED looks whiter than its glow
                r, g, b = (level + (255 - level) * white).astype(int)
                painter.setBrush(QColor(int(r), int(g), int(b)))
            else:
                painter.setBrush(_LED_OFF)
            painter.drawRoundedRect(QRectF(x - size / 2, y - size / 2, size, size), 1.5, 1.5)

        self._paint_text(painter)
        painter.end()

    def _paint_text(self, painter):
        font = self.font()
        font.setPixelSize(15)
        font.setBold(True)
        painter.setFont(font)
        room = self._screen.adjusted(8, 0, -8, 0)
        middle = room.center().y()
        painter.setPen(_TITLE)
        title = painter.fontMetrics().elidedText(self._title, Qt.TextElideMode.ElideRight, int(room.width()))
        painter.drawText(QRectF(room.left(), middle - 22, room.width(), 22), Qt.AlignmentFlag.AlignCenter, title)
        font.setPixelSize(12)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(_DETAIL)
        painter.drawText(QRectF(room.left(), middle + 1, room.width(), room.bottom() - middle),
                         Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                         self._detail)
