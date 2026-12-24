"""Debug log of the capture, used while options.debug_profile is set.

enable_capture_log(): creates capture_debug.log, replacing the previous one
clog(msg, *args): does nothing until the log is enabled
"""

import logging
import os
import sys

_enabled = False
_logger = None


def enable_capture_log():
    global _enabled, _logger

    if _enabled:
        return

    _logger = logging.getLogger("nanoleaf.capture_debug")
    _logger.setLevel(logging.DEBUG)
    _logger.propagate = False

    if not _logger.handlers:
        if getattr(sys, 'frozen', False):
            log_dir = os.path.dirname(sys.executable)
        else:
            log_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

        from core.config import get_log_dir
        log_path = os.path.join(get_log_dir(log_dir), "capture_debug.log")

        try:
            fh = logging.FileHandler(log_path, encoding="utf-8", mode="w")
            fh.setFormatter(logging.Formatter(
                "%(asctime)s.%(msecs)03d %(message)s", datefmt="%H:%M:%S"
            ))
            _logger.addHandler(fh)
            _enabled = True
        except OSError:
            pass


def clog(msg, *args):
    if _enabled and _logger is not None:
        try:
            _logger.debug(msg, *args)
        except Exception:
            pass
