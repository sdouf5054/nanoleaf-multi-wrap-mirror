"""Choice of the monitor to capture on macOS.

list_displays(), find_display(), choose_target(), display_names()

monitor_id:
    "auto"       an external monitor if there is one, otherwise the main one
    "builtin"    the built-in screen
    "05e3-2701"  vendor and model number; "#2" and so on is added for identical monitors

CGDirectDisplayID can change on reconnect, so it is not stored in the settings.
Needs pyobjc; other modules use it through core.platform.
"""

from dataclasses import dataclass

import Quartz

AUTO = "auto"
BUILTIN = "builtin"
_MAX_DISPLAYS = 16


@dataclass(frozen=True)
class Display:
    display_id: int      # CGDirectDisplayID, valid until the display is reconnected
    monitor_id: str      # the form stored in the settings
    width: int           # points, with the rotation applied
    height: int
    is_main: bool
    is_builtin: bool


def list_displays():
    """Active displays without mirrored copies."""
    err, ids, count = Quartz.CGGetActiveDisplayList(_MAX_DISPLAYS, None, None)
    if err != 0 or not ids:
        return []

    displays = []
    seen = {}
    for did in ids[:count]:
        is_builtin = bool(Quartz.CGDisplayIsBuiltin(did))
        if is_builtin:
            monitor_id = BUILTIN
        else:
            monitor_id = (f"{Quartz.CGDisplayVendorNumber(did):04x}"
                          f"-{Quartz.CGDisplayModelNumber(did):04x}")
            seen[monitor_id] = seen.get(monitor_id, 0) + 1
            if seen[monitor_id] > 1:
                monitor_id = f"{monitor_id}#{seen[monitor_id]}"
        size = Quartz.CGDisplayBounds(did).size
        displays.append(Display(
            display_id=int(did),
            monitor_id=monitor_id,
            width=int(size.width),
            height=int(size.height),
            is_main=bool(Quartz.CGDisplayIsMain(did)),
            is_builtin=is_builtin,
        ))
    return displays


def find_display(displays, monitor_id):
    """None if the display is not connected."""
    for d in displays:
        if d.monitor_id == monitor_id:
            return d
    return None


def _pick_auto(displays):
    """External monitors first, preferably the main one; otherwise the main display."""
    if not displays:
        return None
    return min(displays, key=lambda d: (d.is_builtin, not d.is_main))


def choose_target(displays, configured, current=None):
    """Return the monitor_id to capture, or None in auto mode without any display.

    Auto mode never moves from an external monitor to the built-in screen: the LEDs are
    mounted on the external one, so the capture waits for it. The other direction does switch.

    Args:
        configured: "auto" or a monitor_id
        current: monitor_id being captured, or None
    """
    if configured and configured != AUTO:
        return configured

    best = _pick_auto(displays)
    if current is None:
        return best.monitor_id if best else None

    cur = find_display(displays, current)
    if best is not None and not best.is_builtin and (cur is None or cur.is_builtin):
        return best.monitor_id
    return current


def display_names():
    """Return {display_id: name}. NSScreen restricts this to the main thread."""
    from AppKit import NSScreen
    return {
        int(s.deviceDescription()["NSScreenNumber"]): str(s.localizedName())
        for s in NSScreen.screens()
    }
