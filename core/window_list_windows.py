"""Windows on the primary monitor of Windows, for core/media_window.py.

WindowList(monitor_id): monitor_id is ignored, because Windows always captures the primary monitor
    screen: (left, top, right, bottom)
    windows: [(id, title, rect)], visible windows, topmost first
    at(x, y) -> id of the window that is seen at this point
    is_fullscreen(id, rect, app): app is the name of the media session, e.g. "whale.exe" or "MSEdge"
"""

import ctypes
from ctypes import wintypes

import psutil

# From winuser.h
_GWL_STYLE = -16
_WS_CAPTION = 0x00C00000
_GA_ROOT = 2

_user32 = ctypes.WinDLL("user32")
_EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.EnumWindows.argtypes = [_EnumWindowsProc, wintypes.LPARAM]
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
# GetWindowTextW waits for the UI thread if the window belongs to this app
_user32.InternalGetWindowText.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.WindowFromPoint.argtypes = [wintypes.POINT]
_user32.WindowFromPoint.restype = wintypes.HWND
_user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
_user32.GetAncestor.restype = wintypes.HWND


class WindowList:
    def __init__(self, _monitor_id):
        self.screen = (0, 0, _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1))
        self.windows = []
        _user32.EnumWindows(_EnumWindowsProc(self._add), 0)

    def _add(self, window_id, _):
        text, rect = ctypes.create_unicode_buffer(1024), wintypes.RECT()
        if (_user32.IsWindowVisible(window_id) and _user32.InternalGetWindowText(window_id, text, len(text))
                and _user32.GetWindowRect(window_id, ctypes.byref(rect))):
            self.windows.append((window_id, text.value, (rect.left, rect.top, rect.right, rect.bottom)))
        return True

    def at(self, x, y):
        return _user32.GetAncestor(_user32.WindowFromPoint(wintypes.POINT(x, y)), _GA_ROOT)

    def is_fullscreen(self, window_id, rect, app):
        left, top, right, bottom = self.screen
        # A maximized window also covers the screen if the taskbar hides itself, but it keeps its caption
        if (rect[0] > left or rect[1] > top or rect[2] < right or rect[3] < bottom
                or _user32.GetWindowLongW(window_id, _GWL_STYLE) & _WS_CAPTION == _WS_CAPTION):
            return False
        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(window_id, ctypes.byref(pid))
        try:
            name = psutil.Process(pid.value).name()
        except psutil.Error:
            return False
        return name.lower().removesuffix(".exe") in app.lower()
