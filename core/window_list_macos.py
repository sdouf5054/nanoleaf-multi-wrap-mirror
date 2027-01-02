"""Windows on the captured monitor of macOS, for core/media_window.py.

WindowList(monitor_id): has the interface of window_list_windows.py, without is_fullscreen()

Titles of other apps need the screen recording permission, which the capture needs too.
"""

import Quartz

from core.display_macos import find_display, list_displays


def _to_rect(x, y, width, height):
    return (x, y, x + width, y + height)


class WindowList:
    def __init__(self, monitor_id):
        display = find_display(list_displays(), monitor_id)
        self.screen = (0, 0, 0, 0)
        self.windows = []
        if display is None:
            return
        bounds = Quartz.CGDisplayBounds(display.display_id)
        self.screen = _to_rect(bounds.origin.x, bounds.origin.y, bounds.size.width, bounds.size.height)
        options = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        for info in Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or ():
            if info[Quartz.kCGWindowLayer] == 0:      # the menu bar, the Dock and overlays have other layers
                b = info[Quartz.kCGWindowBounds]
                self.windows.append((int(info[Quartz.kCGWindowNumber]), str(info.get(Quartz.kCGWindowName) or ""),
                                     _to_rect(b["X"], b["Y"], b["Width"], b["Height"])))

    def at(self, x, y):
        for window_id, _, (left, top, right, bottom) in self.windows:
            if left <= x < right and top <= y < bottom:
                return window_id
        return None
