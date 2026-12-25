"""Message boxes without the icon of QMessageBox.

msg_warning(parent, title, text)
msg_question(parent, title, text, accept_text, reject_text) -> bool
input_text(parent, title, label) -> (text, accepted)
"""

from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout

from ui.widgets.form import button


def _run(parent, title, text, accept_text, reject_text=None, edit=None):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setMinimumWidth(320)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(20, 18, 20, 16)
    layout.setSpacing(14)
    label = QLabel(text)
    label.setWordWrap(True)
    layout.addWidget(label)
    if edit is not None:
        layout.addWidget(edit)
    row = QHBoxLayout()
    row.addStretch()
    if reject_text:
        reject = button(reject_text, on_click=dialog.reject)
        reject.setAutoDefault(False)
        row.addWidget(reject)
    accept = button(accept_text, "primary", dialog.accept)
    accept.setDefault(True)
    row.addWidget(accept)
    layout.addLayout(row)
    if edit is not None:
        edit.setFocus()
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    dialog.deleteLater()
    return accepted


def msg_warning(parent, title, text):
    _run(parent, title, text, "확인")


def msg_question(parent, title, text, accept_text="예", reject_text="아니요"):
    return _run(parent, title, text, accept_text, reject_text)


def input_text(parent, title, label):
    edit = QLineEdit()
    accepted = _run(parent, title, label, "확인", "취소", edit)
    return (edit.text(), True) if accepted else ("", False)
