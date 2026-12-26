"""Display queries for the engine and UI on every system.

get_monitor_count(), get_primary_resolution(), get_primary_monitor_ids()
resolve_target_monitor(), get_monitor_resolution(), count_target_monitors(), list_monitor_choices()

Windows captures the primary monitor and ignores monitor_id; macOS needs it to select one.
Unsupported systems, or macOS without pyobjc, get fallback values instead of errors.
"""

import sys

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"

AUTO_MONITOR = "auto"


def _mac_displays():
    """None if the displays cannot be queried."""
    try:
        from core.display_macos import list_displays
        return list_displays()
    except Exception:
        return None


def get_monitor_count():
    """Return -1 on failure."""
    if IS_MACOS:
        displays = _mac_displays()
        return -1 if displays is None else len(displays)
    if not IS_WINDOWS:
        return -1
    try:
        import ctypes
        return ctypes.windll.user32.GetSystemMetrics(80)
    except Exception:
        return -1


def get_primary_resolution():
    """Return (width, height), or (0, 0) on failure. macOS reports points."""
    if IS_MACOS:
        for d in _mac_displays() or ():
            if d.is_main:
                return (d.width, d.height)
        return (0, 0)
    if not IS_WINDOWS:
        return (0, 0)
    try:
        import ctypes
        w = ctypes.windll.user32.GetSystemMetrics(0)
        h = ctypes.windll.user32.GetSystemMetrics(1)
        return (w, h)
    except Exception:
        return (0, 0)


def get_primary_monitor_ids():
    """Return a set, empty on failure and outside Windows. Ids: see display_windows.py."""
    if not IS_WINDOWS:
        return set()
    try:
        from core.display_windows import primary_monitor_ids
        return primary_monitor_ids()
    except Exception:
        return set()


def resolve_target_monitor(configured=AUTO_MONITOR, current=None):
    """Return the monitor_id to capture; outside macOS this is current. Rules: display_macos.choose_target."""
    if not IS_MACOS:
        return current
    displays = _mac_displays()
    if displays is None:
        return current
    from core.display_macos import choose_target
    return choose_target(displays, configured, current)


def get_monitor_resolution(monitor_id=None):
    """Return (0, 0) if the monitor is not connected."""
    if not IS_MACOS:
        return get_primary_resolution()
    displays = _mac_displays()
    if not displays:
        return (0, 0)
    from core.display_macos import find_display
    d = find_display(displays, monitor_id)
    return (d.width, d.height) if d else (0, 0)


def count_target_monitors(monitor_id=None):
    """A falling value means that the captured monitor was disconnected, on Windows perhaps another one.

    Windows counts all monitors. macOS counts only the captured one, because closing the lid
    of a MacBook lowers the total while the monitor with the LEDs is still there.
    """
    if not IS_MACOS:
        return get_monitor_count()
    displays = _mac_displays()
    if displays is None:
        return -1
    from core.display_macos import find_display
    return 1 if find_display(displays, monitor_id) else 0


def list_monitor_choices():
    """Return [(label, monitor_id)], empty where monitors cannot be chosen. UI thread only."""
    if not IS_MACOS:
        return []
    displays = _mac_displays()
    if not displays:
        return []
    try:
        from core.display_macos import display_names
        names = display_names()
    except Exception:
        names = {}
    return [
        (f"{names.get(d.display_id, d.monitor_id)} ({d.width}×{d.height})", d.monitor_id)
        for d in displays
    ]
