"""Information for bug reports, without the names of the user, songs and sound devices.

install(): makes unhandled exceptions part of the report
remember(text): keeps a message with its time; the last ones stay in memory
report(config, engine) -> text; engine is a UnifiedEngine or None. UI thread only
"""

import os
import platform
import sys
import threading
import time
import traceback
from collections import deque

from PySide6 import __version__ as qt_version
from PySide6.QtCore import QSysInfo
from PySide6.QtGui import QGuiApplication

from core.device import find_strips
from core.version import VERSION

_messages = deque(maxlen=40)


def remember(text):
    if not _messages or _messages[-1][1] != text:
        _messages.append((time.strftime("%H:%M:%S"), text))


def install():
    show = sys.excepthook

    def on_exception(kind, error, trace):
        remember("".join(traceback.format_exception(kind, error, trace)).strip())
        show(kind, error, trace)

    sys.excepthook = on_exception
    threading.excepthook = lambda args: on_exception(args.exc_type, args.exc_value, args.exc_traceback)


def _describe_screen(screen):
    scale = screen.devicePixelRatio()
    # Qt rounds the scaled size, so 2560 at 150 % would come back as 2561
    width, height = (round(length * scale / 2) * 2 for length in screen.size().toTuple())
    primary = ", 주 모니터" if screen is QGuiApplication.primaryScreen() else ""
    return f"{width}×{height} ({scale:.0%}, {screen.refreshRate():.0f} Hz{primary})"


def report(config, engine):
    options, layout = config.get("options", {}), config["layout"]
    kind = "빌드" if getattr(sys, "frozen", False) else "소스"
    lines = [
        f"Nanoleaf Mirror {VERSION} ({kind})",
        f"{QSysInfo.prettyProductName()} ({platform.version()}) {platform.machine()}, Python {platform.python_version()}, Qt {qt_version}",
        "모니터: " + " / ".join(map(_describe_screen, QGuiApplication.screens())),
        "LED 스트립: " + (", ".join(find_strips(config["device"])) or "찾을 수 없음"),
        f"LED 설정: {config['device']['led_count']}개, 구간 {len(layout['segments'])}개",
        "소리 장치: " + ("직접 선택" if options.get("audio_device") else "자동"),
        *(engine.describe() if engine is not None else ["엔진: 꺼짐"]),
        "",
        "최근 기록:",
        *(f"{at} {text}" for at, text in _messages),
    ]
    return "\n".join(lines).replace(os.path.expanduser("~"), "~")
