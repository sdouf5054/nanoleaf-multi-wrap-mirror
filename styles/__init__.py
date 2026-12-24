"""Applies a theme to the whole application.

load_theme(app, theme): theme is "dark" or "light"; also works while windows are open

Side effect: sets the palette and the style sheet of app.
"""

import os
import sys

from PySide6.QtGui import QColor, QPalette

from styles.palette import get_palette, set_current

_ROLES = {
    QPalette.ColorRole.Window: "window",
    QPalette.ColorRole.Base: "window",
    QPalette.ColorRole.AlternateBase: "card",
    QPalette.ColorRole.Button: "fill",
    QPalette.ColorRole.WindowText: "text",
    QPalette.ColorRole.Text: "text",
    QPalette.ColorRole.ButtonText: "text",
    QPalette.ColorRole.PlaceholderText: "muted",
    QPalette.ColorRole.ToolTipBase: "card",
    QPalette.ColorRole.ToolTipText: "text",
    QPalette.ColorRole.Highlight: "accent",
    QPalette.ColorRole.HighlightedText: "on_accent",
    QPalette.ColorRole.Link: "accent",
}


def _base_dir():
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_theme(app, theme="light"):
    set_current(theme)
    colors = get_palette(theme)

    palette = QPalette()
    for role, key in _ROLES.items():
        palette.setColor(role, QColor(colors[key]))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(colors["disabled"]))
    app.setPalette(palette)

    suffix = "-light" if theme == "dark" else ""
    assets = os.path.join(_base_dir(), "assets").replace("\\", "/")      # QSS url() needs forward slashes
    with open(os.path.join(_base_dir(), "styles", "theme.qss"), encoding="utf-8") as f:
        template = f.read()
    app.setStyleSheet(template.format(
        **colors,
        chevron_down=f"{assets}/chevron-down{suffix}.svg",
        chevron_up=f"{assets}/chevron-up{suffix}.svg",
    ))
