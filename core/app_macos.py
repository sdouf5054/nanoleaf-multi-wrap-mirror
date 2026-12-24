"""Dock icon and reopen requests on macOS.

set_dock_icon(visible)
on_reopen(callback): call callback when the running app is opened again or its Dock icon is clicked
"""

import AppKit
from Foundation import NSAppleEventManager, NSObject

_CORE_EVENT_CLASS = int.from_bytes(b"aevt", "big")
_REOPEN_APPLICATION = int.from_bytes(b"rapp", "big")

_handler = None      # NSAppleEventManager does not retain it


class _ReopenHandler(NSObject):
    def reopen_reply_(self, _event, _reply):
        self.callback()


def on_reopen(callback):
    global _handler
    _handler = _ReopenHandler.alloc().init()
    _handler.callback = callback
    NSAppleEventManager.sharedAppleEventManager().setEventHandler_andSelector_forEventClass_andEventID_(
        _handler, "reopen:reply:", _CORE_EVENT_CLASS, _REOPEN_APPLICATION)


def set_dock_icon(visible):
    AppKit.NSApplication.sharedApplication().setActivationPolicy_(
        AppKit.NSApplicationActivationPolicyRegular if visible
        else AppKit.NSApplicationActivationPolicyAccessory)
