"""Launch at login on macOS through a LaunchAgent plist.

is_registered() -> bool, register() -> bool (success), unregister(), verify()

Side effect: writes or removes PLIST_PATH. Changes apply from the next login.
"""

import os
import plistlib
import sys

LABEL = "nanoleaf-multi-wrap-mirror.startup"
PLIST_PATH = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")


def _launch_command():
    if getattr(sys, "frozen", False):
        # The executable is at <name>.app/Contents/MacOS/<name>
        app = os.path.abspath(os.path.join(os.path.dirname(sys.executable), "..", ".."))
        # Screen recording permission is attributed to the app when it starts through open
        return ["/usr/bin/open", "-a", app, "--args", "--startup"]
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [sys.executable, os.path.join(root, "main.py"), "--startup"]


def _registered_command():
    try:
        with open(PLIST_PATH, "rb") as f:
            return plistlib.load(f).get("ProgramArguments")
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None


def is_registered():
    return _registered_command() is not None


def register():
    try:
        os.makedirs(os.path.dirname(PLIST_PATH), exist_ok=True)
        with open(PLIST_PATH, "wb") as f:
            plistlib.dump({
                "Label": LABEL,
                "ProgramArguments": _launch_command(),
                "RunAtLoad": True,
                "LimitLoadToSessionType": "Aqua",
                "ProcessType": "Interactive",     # the default type gets throttled CPU and I/O
            }, f)
        return True
    except OSError:
        return False


def unregister():
    try:
        os.remove(PLIST_PATH)
    except OSError:
        pass


def verify():
    """Re-register if the registered path no longer exists, e.g. after the app was moved."""
    command = _registered_command()
    if not command or command == _launch_command():
        return
    paths = [arg for arg in command if arg.startswith("/")]
    if not all(os.path.exists(p) for p in paths):
        register()
