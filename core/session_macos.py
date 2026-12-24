"""Lock, sleep and display-off detection on macOS.

SessionMonitor(callback) calls callback(event) on the main thread; stop() ends it.
    "lock"            the screen was locked, went to sleep or was turned off
    "unlock"          none of these applies any more
    "session_resume"  the Mac woke up, so USB and capture need to reconnect
"""

import AppKit
import objc
from Foundation import NSDistributedNotificationCenter, NSObject

_LOCKED = "locked"
_ASLEEP = "asleep"
_DISPLAY_OFF = "display_off"


class _Observer(NSObject):
    def initWithMonitor_(self, monitor):
        self = objc.super(_Observer, self).init()
        if self is not None:
            self._monitor = monitor
        return self

    def screenLocked_(self, _note):
        self._monitor._away(_LOCKED)

    def screenUnlocked_(self, _note):
        # Unlocking needs an awake Mac with a lit display, whatever notifications were missed
        self._monitor._back(_LOCKED, _ASLEEP, _DISPLAY_OFF)

    def willSleep_(self, _note):
        self._monitor._away(_ASLEEP)

    def didWake_(self, _note):
        self._monitor._callback("session_resume")
        self._monitor._back(_ASLEEP, _DISPLAY_OFF)

    def displaysOff_(self, _note):
        self._monitor._away(_DISPLAY_OFF)

    def displaysOn_(self, _note):
        self._monitor._back(_DISPLAY_OFF)


class SessionMonitor:
    def __init__(self, callback):
        self._callback = callback
        self._reasons = set()      # these overlap and arrive in no fixed order
        self._observer = _Observer.alloc().initWithMonitor_(self)
        self._centers = (
            NSDistributedNotificationCenter.defaultCenter(),
            AppKit.NSWorkspace.sharedWorkspace().notificationCenter(),
        )
        system, workspace = self._centers
        for center, selector, name in (
            (system, "screenLocked:", "com.apple.screenIsLocked"),
            (system, "screenUnlocked:", "com.apple.screenIsUnlocked"),
            (workspace, "willSleep:", AppKit.NSWorkspaceWillSleepNotification),
            (workspace, "didWake:", AppKit.NSWorkspaceDidWakeNotification),
            (workspace, "displaysOff:", AppKit.NSWorkspaceScreensDidSleepNotification),
            (workspace, "displaysOn:", AppKit.NSWorkspaceScreensDidWakeNotification),
        ):
            center.addObserver_selector_name_object_(self._observer, selector, name, None)

    def stop(self):
        for center in self._centers:
            center.removeObserver_(self._observer)

    def _away(self, reason):
        was_present = not self._reasons
        self._reasons.add(reason)
        if was_present:
            self._callback("lock")

    def _back(self, *reasons):
        was_away = bool(self._reasons)
        self._reasons.difference_update(reasons)
        if was_away and not self._reasons:
            self._callback("unlock")
