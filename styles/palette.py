"""Colours of both themes.

DARK, LIGHT: the same keys; theme.qss uses them as {key}
current() -> colours of the active theme, for widgets that paint themselves
set_current(theme), get_palette(theme): theme is "dark" or "light"
"""

DARK = {
    "window":       "#1b1f1e",
    "sidebar":      "#131615",
    "card":         "#232827",
    "line":         "#343b39",
    "text":         "#e8edea",
    "muted":        "#9ba7a3",
    "disabled":     "#66716d",
    "fill":         "#303735",
    "fill_hover":   "#3b4441",
    "segment":      "#46504d",      # chosen part of a segmented control
    "track":        "#46504d",
    "accent":       "#2fa79b",
    "accent_hover": "#3cb9ac",
    "on_accent":    "#06211e",
    "accent_soft":  "#1d3a37",
    "warning":      "#f0a06a",
    "warning_soft": "#3a2a20",
}

LIGHT = {
    "window":       "#ffffff",
    "sidebar":      "#f0f2ee",
    "card":         "#f6f7f4",
    "line":         "#dfe3dc",
    "text":         "#17201f",
    "muted":        "#5b6663",
    "disabled":     "#9aa39f",
    "fill":         "#e6e9e3",
    "fill_hover":   "#d9ddd5",
    "segment":      "#ffffff",
    "track":        "#cfd5cc",
    "accent":       "#0b7a75",
    "accent_hover": "#096862",
    "on_accent":    "#ffffff",
    "accent_soft":  "#dcedea",
    "warning":      "#a84a12",
    "warning_soft": "#fbeadf",
}

_current_theme = "light"


def current():
    return get_palette(_current_theme)


def set_current(theme):
    global _current_theme
    _current_theme = theme


def get_palette(theme="dark"):
    return DARK if theme == "dark" else LIGHT
