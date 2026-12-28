"""Reopen requests on macOS.

on_reopen(callback): call callback when the running app is opened again or its Dock icon is clicked
"""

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
