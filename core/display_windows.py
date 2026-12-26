"""Monitors on Windows, identified by the path of their device interface.

primary_monitor_ids() -> set of str: monitors that show the primary desktop, several if it is duplicated

Names like DISPLAY1 belong to an output of the graphics card and can move to another monitor.
"""

import ctypes
from ctypes import wintypes

# From wingdi.h and winuser.h
_ACTIVE = 0x1
_PRIMARY = 0x4
_GET_INTERFACE_NAME = 0x1


class _DisplayDevice(ctypes.Structure):
    """DISPLAY_DEVICEW"""
    _fields_ = [("size", wintypes.DWORD), ("name", wintypes.WCHAR * 32), ("description", wintypes.WCHAR * 128),
                ("state", wintypes.DWORD), ("id", wintypes.WCHAR * 128), ("key", wintypes.WCHAR * 128)]


_EnumDisplayDevices = ctypes.WinDLL("user32").EnumDisplayDevicesW
_EnumDisplayDevices.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(_DisplayDevice), wintypes.DWORD]
_EnumDisplayDevices.restype = wintypes.BOOL


def _devices(output, flags):
    """Yields the monitors of an output, or all outputs for None."""
    index = 0
    while True:
        device = _DisplayDevice(size=ctypes.sizeof(_DisplayDevice))
        if not _EnumDisplayDevices(output, index, ctypes.byref(device), flags):
            return
        yield device
        index += 1


def primary_monitor_ids():
    return {
        monitor.id
        for output in _devices(None, 0) if output.state & _PRIMARY
        for monitor in _devices(output.name, _GET_INTERFACE_NAME) if monitor.state & _ACTIVE
    }
