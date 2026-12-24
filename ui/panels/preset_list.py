"""List of presets for the sidebar. It only shows them; ControlTab loads and saves.

PresetList()
    show_presets(names, current, default, modified): current and default may be None
    Signals: selected(name), cleared(), new_requested(), overwrite_requested(), revert_requested(),
        default_requested(), delete_requested(); without a name they mean the current preset
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QToolButton, QVBoxLayout, QWidget

from ui.widgets.form import button, scroll_page, set_role

_NAME_WIDTH = 104


class PresetList(QWidget):
    selected = Signal(str)
    cleared = Signal()
    new_requested = Signal()
    overwrite_requested = Signal()
    revert_requested = Signal()
    default_requested = Signal()
    delete_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        title = set_role(QLabel("프리셋"), "hint")
        title.setContentsMargins(10, 0, 0, 0)
        layout.addWidget(title)
        content = QWidget()
        self._rows = QVBoxLayout(content)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(2)
        layout.addWidget(scroll_page(content), 1)

    def show_presets(self, names, current, default, modified):
        while self._rows.count():
            item = self._rows.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        for name in names:
            self._rows.addWidget(self._make_row(name, name == current, name == default))
            if name == current and modified:
                self._rows.addWidget(self._make_change_row())
        add = button("지금 설정 저장…", "link", self.new_requested.emit)
        add.setStyleSheet("padding-left: 10px;")
        self._rows.addWidget(add)
        self._rows.addStretch()

    def _make_row(self, name, is_current, is_default):
        row = QWidget()
        row.setObjectName("presetRow")
        row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row.setProperty("current", "true" if is_current else "false")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(0)

        choose = button("", "nav")
        choose.setCheckable(True)
        choose.setChecked(is_current)
        choose.clicked.connect(lambda: (choose.setChecked(is_current), self.selected.emit(name)))
        text = choose.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, _NAME_WIDTH)
        choose.setText(text.replace("&", "&&"))
        choose.setAccessibleName(name)
        if text != name:
            choose.setToolTip(name)
        layout.addWidget(choose, 1)

        if is_default:
            star = set_role(QLabel("★"), "hint")
            star.setToolTip("앱을 켤 때 이 프리셋으로 시작합니다")
            layout.addWidget(star)
        if is_current:
            more = QToolButton()
            more.setText("⋯")
            more.setAccessibleName("프리셋 메뉴")
            more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            menu = QMenu(more)
            menu.addAction("시작할 때 적용 안 함" if is_default else "시작할 때 적용", self.default_requested.emit)
            menu.addAction("선택 해제", self.cleared.emit)
            menu.addSeparator()
            menu.addAction("삭제…", self.delete_requested.emit)
            more.setMenu(menu)
            layout.addWidget(more)
        return row

    def _make_change_row(self):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(10, 0, 0, 4)
        layout.setSpacing(12)
        layout.addWidget(button("덮어쓰기", "link", self.overwrite_requested.emit))
        layout.addWidget(button("되돌리기", "link", self.revert_requested.emit))
        layout.addStretch()
        return row
