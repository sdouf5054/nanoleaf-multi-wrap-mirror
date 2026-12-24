"""Building blocks of the pages.

Card(title, hint): rounded box; add content to .body, and controls beside the title to .header
SliderRow(...): label, slider and value in aligned columns; used like a QSlider
form_row(label, widget): the same columns without a value
ChoiceRow, TileGrid: one choice out of several, used like a QComboBox
ToggleRow(title, hint): text with a ToggleSwitch in .switch
scroll_page(content): scroll area whose fields ignore the mouse wheel
page_footer(*buttons) -> (footer, label): bar below a page with a state text and buttons
set_property(widget, name, value), set_role(label, role), button(text, kind), hint(text), rule()
"""

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

from ui.widgets.no_scroll_filter import NoScrollFilter
from ui.widgets.toggle_switch import ToggleSwitch

LABEL_WIDTH = 86
VALUE_WIDTH = 44


def set_property(widget, name, value):
    """Sets a property that theme.qss selects on; Qt does not restyle the widget by itself."""
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def set_role(label, role):
    set_property(label, "role", role)
    return label


def button(text, kind="", on_click=None):
    widget = QPushButton(text)
    if kind:
        widget.setProperty("kind", kind)
    if on_click is not None:
        widget.clicked.connect(lambda: on_click())
    return widget


def hint(text):
    label = set_role(QLabel(text), "hint")
    label.setWordWrap(True)
    return label


def rule():
    line = QFrame()
    line.setObjectName("rule")
    return line


class Card(QFrame):
    def __init__(self, title="", hint_text="", parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 14, 16, 14)
        self.body.setSpacing(10)
        self.header = QHBoxLayout()
        self.header.setSpacing(8)
        if title:
            self.title = set_role(QLabel(title), "cardTitle")
            self.header.addWidget(self.title)
            self.header.addStretch()
            if hint_text:
                self.header.addWidget(set_role(QLabel(hint_text), "hint"))
            self.body.addLayout(self.header)


class _Row(QWidget):
    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.columns = QHBoxLayout(self)
        self.columns.setContentsMargins(0, 0, 0, 0)
        self.columns.setSpacing(10)
        self.label = QLabel(text)
        self.columns.addWidget(self.label)


def form_row(text, widget, stretch=False):
    """stretch: the widget fills the row instead of keeping its own width."""
    row = _Row(text)
    row.label.setFixedWidth(LABEL_WIDTH)
    row.columns.addWidget(widget, 1 if stretch else 0)
    if not stretch:
        row.columns.addStretch()
    return row


class SliderRow(_Row):
    """value() is an int, or a float if scale is not 1."""

    valueChanged = Signal(object)

    def __init__(self, text, low, high, value, fmt="{}%", scale=1, compact=False, parent=None):
        """fmt: format string or function for the value; compact: label only as wide as its text."""
        super().__init__(text, parent)
        self._scale = scale
        self._fmt = fmt.format if isinstance(fmt, str) else fmt
        if not compact:
            self.label.setFixedWidth(LABEL_WIDTH)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(round(low * scale), round(high * scale))
        self.slider.setAccessibleName(text)
        self.columns.addWidget(self.slider, 1)
        self.value_label = set_role(QLabel(), "value")
        self.value_label.setFixedWidth(VALUE_WIDTH)
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.columns.addWidget(self.value_label)
        self.slider.valueChanged.connect(self._on_slider)
        self.setValue(value)
        self._show_value()

    def _on_slider(self, _value):
        self._show_value()
        self.valueChanged.emit(self.value())

    def _show_value(self):
        self.value_label.setText(self._fmt(self.value()))

    def value(self):
        raw = self.slider.value()
        return raw if self._scale == 1 else raw / self._scale

    def setValue(self, value):
        self.slider.setValue(round(value * self._scale))

    def set_silently(self, value):
        with QSignalBlocker(self):      # the slider still updates the label
            self.setValue(value)


class _ChoiceGroup(QWidget):
    currentIndexChanged = Signal(int)

    def __init__(self, items, parent=None):
        """items: [(text, data)]"""
        super().__init__(parent)
        self._data = [data for _, data in items]
        self._group = QButtonGroup(self)
        for index, (text, _) in enumerate(items):
            choice = self._make_button(text)
            choice.setCheckable(True)
            self._group.addButton(choice, index)
        self._group.button(0).setChecked(True)
        self._index = 0
        self._group.idClicked.connect(self.setCurrentIndex)

    def count(self):
        return len(self._data)

    def itemData(self, index):
        return self._data[index]

    def currentIndex(self):
        return self._index

    def currentData(self):
        return self._data[self._index]

    def findData(self, data):
        return self._data.index(data) if data in self._data else -1

    def setCurrentIndex(self, index):
        if index == self._index:
            return
        self._index = index
        self._group.button(index).setChecked(True)
        self.currentIndexChanged.emit(index)

    def set_data(self, data):
        """Chooses without currentIndexChanged; the first item if data is unknown."""
        with QSignalBlocker(self):
            self.setCurrentIndex(max(0, self.findData(data)))

    def set_item_enabled(self, data, enabled):
        self._group.button(self.findData(data)).setEnabled(enabled)


class ChoiceRow(_ChoiceGroup):
    """The choices side by side in one bar."""

    def __init__(self, items, parent=None):
        super().__init__(items, parent)
        self.setObjectName("segmented")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(0)
        for choice in self._group.buttons():
            layout.addWidget(choice, 1)

    def _make_button(self, text):
        return button(text, "segment")


class TileGrid(_ChoiceGroup):
    """Three tiles per row with a name and a description. items: [((name, description), data)]"""

    _COLUMNS = 3

    def __init__(self, items, parent=None):
        super().__init__(items, parent)
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        for i, tile in enumerate(self._group.buttons()):
            layout.addWidget(tile, i // self._COLUMNS, i % self._COLUMNS)
            layout.setColumnStretch(i % self._COLUMNS, 1)

    def _make_button(self, text):
        name, description = text
        tile = button("", "tile")
        tile.setAccessibleName(name)
        tile.setMinimumHeight(50)
        tile.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        lines = QVBoxLayout(tile)
        lines.setContentsMargins(9, 5, 4, 5)
        lines.setSpacing(0)
        for label in (set_role(QLabel(name), "strong"), set_role(QLabel(description), "hint")):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lines.addWidget(label)
        return tile


class ToggleRow(QWidget):
    """A click anywhere on the row switches it."""

    def __init__(self, title, hint_text="", checked=False, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 6)
        layout.setSpacing(12)
        lines = QVBoxLayout()
        lines.setSpacing(3)
        self.title = QLabel(title)
        lines.addWidget(self.title)
        self.hint = hint(hint_text)
        self.hint.setVisible(bool(hint_text))
        lines.addWidget(self.hint)
        layout.addLayout(lines, 1)
        self.switch = ToggleSwitch()
        self.switch.setAccessibleName(title)
        self.switch.setChecked(checked)
        layout.addWidget(self.switch)

    def set_hint(self, text):
        self.hint.setText(text)
        self.hint.setVisible(bool(text))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.switch.click()


def scroll_page(content):
    content.setObjectName("scrollContent")
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(content)
    wheel_filter = NoScrollFilter(area)
    for field in content.findChildren(QWidget):
        if isinstance(field, NoScrollFilter.FILTERED_TYPES):
            field.installEventFilter(wheel_filter)
    return area


def page_footer(*buttons):
    footer = QWidget()
    footer.setObjectName("footer")
    footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    row = QHBoxLayout(footer)
    row.setContentsMargins(16, 10, 16, 10)
    row.setSpacing(8)
    label = set_role(QLabel(), "hint")
    row.addWidget(label, 1)
    for widget in buttons:
        row.addWidget(widget)
    return footer, label
