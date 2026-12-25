"""Entry point of the app.

    python main.py
    python main.py --startup    starts hidden in the tray; used for the launch at login
"""

import ctypes
import os
import signal
import sys

# pythonw.exe has no output streams, and print would fail
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

if getattr(sys, "frozen", False):
    os.chdir(os.path.dirname(sys.executable))
else:
    os.chdir(os.path.dirname(os.path.abspath(__file__)))

try:
    ctypes.windll.user32.ShowWindow(ctypes.windll.kernel32.GetConsoleWindow(), 0)
except Exception:      # not on Windows
    pass

from PySide6.QtCore import QEvent, Qt, QTimer, QtMsgType, Signal, qInstallMessageHandler
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

# Known messages of Qt on Windows without any effect on the app
_HARMLESS_MESSAGES = ("SetProcessDpiAwarenessContext", "QPainter", "CreateFontFaceFromHDC")

IS_MACOS = sys.platform == "darwin"


def _qt_message_handler(mode, _context, message):
    if any(text in message for text in _HARMLESS_MESSAGES):
        return
    if mode == QtMsgType.QtWarningMsg:
        print(f"Qt Warning: {message}", file=sys.stderr)
    elif mode == QtMsgType.QtCriticalMsg:
        print(f"Qt Critical: {message}", file=sys.stderr)


qInstallMessageHandler(_qt_message_handler)
QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)

from core import diagnostics
from core.config import is_first_start, load_config
from styles import load_theme
from ui.first_start import offer_import
from ui.main_window import MainWindow


class Application(QApplication):
    quitting = Signal()

    def event(self, event):
        # Cmd+Q and logout are cancelled if a window refuses to close, as MainWindow does to stay in the tray
        if IS_MACOS and event.type() == QEvent.Type.Quit:
            self.quitting.emit()
        return super().event(event)


def _exit_if_running_on_windows():
    """Shows the window of the instance that is already running."""
    try:
        kernel32, user32 = ctypes.windll.kernel32, ctypes.windll.user32
        kernel32.CreateMutexW(None, False, "nanoleaf_mirror_singleton_mutex")
        if kernel32.GetLastError() != 183:      # ERROR_ALREADY_EXISTS
            return
        hwnd = user32.FindWindowW(None, "Nanoleaf Screen Mirror")
        if hwnd:
            user32.PostMessageW(hwnd, 0x8001, 0, 0)      # WM_SHOW_WINDOW of ui/main_window.py
    except Exception:
        return
    sys.exit(0)


def _set_icon(app):
    frozen = getattr(sys, "frozen", False)
    # On macOS this replaces the Dock icon, which a bundled app already has
    if IS_MACOS and frozen:
        return
    base = sys._MEIPASS if frozen else os.path.dirname(os.path.abspath(__file__))
    app.setWindowIcon(QIcon(os.path.join(base, "assets", "icon_macos.png" if IS_MACOS else "icon.ico")))


def main():
    _exit_if_running_on_windows()
    diagnostics.install()
    start_to_tray = "--startup" in sys.argv
    try:
        # Without its own id the taskbar shows the icon of python.exe
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NanoleafMirror")
    except Exception:
        pass

    app = Application(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())

    instance = None
    if sys.platform != "win32":
        from core.single_instance import SingleInstance
        instance = SingleInstance()
        if not instance.acquire():
            sys.exit(0)
    if IS_MACOS and start_to_tray:
        from core.app_macos import set_dock_icon
        set_dock_icon(False)

    _set_icon(app)
    # The macOS app keeps its settings in one place for all versions
    if sys.platform == "win32" and not start_to_tray and is_first_start():
        load_theme(app)
        offer_import()
    damaged_configs = []
    config = load_config(damaged_configs.append)
    load_theme(app, config.get("options", {}).get("theme", "light"))

    window = MainWindow(config, start_hidden=start_to_tray)
    if damaged_configs:
        window.show_warning(
            "설정 파일이 손상되어 기본 설정으로 시작했습니다. LED 설정을 다시 확인하세요.\n"
            f"이전 파일: {damaged_configs[0]}", stays=True)
    app.quitting.connect(window.allow_close)
    if instance is not None:
        instance.show_requested.connect(window._show_window)
    if IS_MACOS:
        from core.app_macos import on_reopen
        # AppKit installs its own handler when the event loop starts
        QTimer.singleShot(0, lambda: on_reopen(window._show_window))

    area = app.primaryScreen().availableGeometry()
    window.resize(min(980, area.width()), min(700, area.height()))
    window.move(area.center() - window.rect().center())

    if start_to_tray:
        def hide():
            window.hide()
            try:
                # Windows shows the native window that winId() creates although Qt considers it hidden
                ctypes.windll.user32.ShowWindow(int(window.winId()), 0)
            except Exception:
                pass
        hide()
        QTimer.singleShot(0, hide)
    else:
        window.show()

    if config.get("options", {}).get("auto_start_engine", False):
        # Right after the login the USB devices may not be ready yet
        QTimer.singleShot(3000 if start_to_tray else 1000, window.start_engine)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
