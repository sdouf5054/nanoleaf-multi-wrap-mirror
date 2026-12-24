"""
Nanoleaf Screen Mirror — GUI 앱 진입점 (PySide6)

사용법:
    python main.py
    python main.py --startup   ← 트레이로 바로 시작 (창 숨김)

[ADR-028] Named Mutex 단일 인스턴스 (KEEP)
[ADR-029] PySide6 빌트인 High DPI 스케일링 (CHANGE → B)

[Hotfix] startup 모드에서 GUI 창이 뜨는 문제 수정
  근본 원인: MainWindow.__init__()에서 self.winId()를 호출
  (WTSRegisterSessionNotification에 HWND 필요)하면 Qt가
  내부적으로 네이티브 윈도우를 create()하면서 WS_VISIBLE이 설정됨.
  또한 resize/move도 내부적으로 윈도우를 생성할 수 있음.

  해결: start_to_tray 모드에서는 QTimer.singleShot(0) 으로
  이벤트 루프 첫 틱에서 즉시 hide() 호출 + Win32 SW_HIDE 직접 전송.

[QSS 테마] styles/ 패키지에서 다크 테마를 로드하여 적용.
"""

import sys
import os
import ctypes

# === 1) pythonw.exe 스트림 보호 ===
if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w')
if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w')

# === 2) DPI: PySide6가 자체 처리 (ADR-029) ===
# PySide6는 PER_MONITOR_AWARE_V2를 자동 설정.
# 중복 호출 경고를 억제하기 위해 환경 변수로 Qt 측 호출을 비활성화.
os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")

# === 3) 작업 디렉토리 설정 ===
if getattr(sys, 'frozen', False):
    os.chdir(os.path.dirname(sys.executable))
else:
    os.chdir(os.path.dirname(os.path.abspath(__file__)))

# === 4) 콘솔 창 숨기기 ===
try:
    ctypes.windll.user32.ShowWindow(
        ctypes.windll.kernel32.GetConsoleWindow(), 0
    )
except Exception:
    pass

# === 5) PySide6 High DPI (ADR-029: 빌트인 스케일링 사용) ===
from PySide6.QtCore import QEvent, Qt, QTimer, Signal, qInstallMessageHandler, QtMsgType
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon

def _qt_message_handler(mode, context, message):
    """무해한 Qt 경고를 필터링."""
    # DPI 중복 설정 경고 무시
    if "SetProcessDpiAwarenessContext" in message:
        return
    # QPainter 스타일 캐시 경고 무시 (Windows Fusion 스타일 + 스타일시트 조합에서
    # Qt가 내부 QPixmap 캐시에 그릴 때 발생하는 cosmetic 경고. 기능 영향 없음.)
    if "QPainter" in message: 
        return
    if "CreateFontFaceFromHDC" in message: # Windows에서 폰트 렌더링 시 발생하는 경고. 기능 영향 없음.
        return
    # 나머지 메시지는 stderr로 출력
    import sys as _sys
    if mode == QtMsgType.QtWarningMsg:
        print(f"Qt Warning: {message}", file=_sys.stderr)
    elif mode == QtMsgType.QtCriticalMsg:
        print(f"Qt Critical: {message}", file=_sys.stderr)

qInstallMessageHandler(_qt_message_handler)

QApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)

from core.config import load_config
from ui.main_window import MainWindow
from styles import load_theme                          # ★ QSS 테마 로더


class Application(QApplication):
    quitting = Signal()

    def event(self, event):
        # Cmd+Q and logout are cancelled if a window refuses to close, as MainWindow does to stay in the tray
        if sys.platform == "darwin" and event.type() == QEvent.Type.Quit:
            self.quitting.emit()
        return super().event(event)


def main():
    # === 0) ADR-028: 단일 인스턴스 — Named Mutex ===
    try:
        mutex_name = "nanoleaf_mirror_singleton_mutex"
        mutex = ctypes.windll.kernel32.CreateMutexW(None, False, mutex_name)
        if ctypes.windll.kernel32.GetLastError() == 183:
            hwnd = ctypes.windll.user32.FindWindowW(
                None, "Nanoleaf Screen Mirror"
            )
            if hwnd:
                ctypes.windll.user32.PostMessageW(hwnd, 0x8001, 0, 0)
            sys.exit(0)
    except Exception:
        pass  # Non-Windows: SingleInstance below

    start_to_tray = "--startup" in sys.argv

    # === 6) Windows 앱 ID ===
    try:
        myappid = 'NanoleafMirror'
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
    except Exception:
        pass

    app = Application(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")

    # Ctrl+C 터미널 종료 지원
    # Qt 이벤트 루프가 Python SIGINT를 삼키므로, 명시적 핸들러 등록
    import signal
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())

    # === 6.5) Single instance outside Windows ===
    instance = None
    if sys.platform != "win32":
        from core.single_instance import SingleInstance
        instance = SingleInstance()
        if not instance.acquire():
            sys.exit(0)
    if sys.platform == "darwin" and start_to_tray:
        from core.app_macos import set_dock_icon
        set_dock_icon(False)

    # === 7) 아이콘 ===
    if getattr(sys, 'frozen', False):
        base_path = sys._MEIPASS
    else:
        base_path = os.path.dirname(os.path.abspath(__file__))

    is_macos = sys.platform == "darwin"
    icon_path = os.path.join(base_path, "assets", "icon_macos.png" if is_macos else "icon.ico")
    # On macOS this replaces the Dock icon, which a bundled app already has
    if os.path.exists(icon_path) and not (is_macos and getattr(sys, 'frozen', False)):
        app.setWindowIcon(QIcon(icon_path))

    # === 8) 기본 폰트 ===
    font = app.font()
    font.setPointSize(10)
    app.setFont(font)

    # === 8.5) ★ QSS 테마 적용 ===
    config = load_config()
    theme = config.get("options", {}).get("theme", "light")
    load_theme(app, theme)

    # ★ start_to_tray 플래그를 MainWindow에 전달
    window = MainWindow(config, start_hidden=start_to_tray)
    app.quitting.connect(window.allow_close)
    if instance is not None:
        instance.show_requested.connect(window._show_window)
    if sys.platform == "darwin":
        from core.app_macos import on_reopen
        # AppKit installs its own handler when the event loop starts
        QTimer.singleShot(0, lambda: on_reopen(window._show_window))

    # === 9) 윈도우 크기 + 화면 중앙 배치 ===
    window.resize(740, 840)
    window.setMinimumSize(600, 700)

    screen = app.primaryScreen()
    if screen:
        screen_geo = screen.availableGeometry()
        x = (screen_geo.width() - window.width()) // 2
        y = (screen_geo.height() - window.height()) // 2
        window.move(max(0, x), max(0, y))

    # === 10) startup 모드 처리 ===
    if start_to_tray:
        # ★ winId() / resize / move 등이 Qt 내부적으로 네이티브 윈도우를
        #   create하면서 WS_VISIBLE을 설정할 수 있음.
        #   이벤트 루프 첫 틱(singleShot(0))에서 강제로 숨김.
        #   추가로 Win32 API로 직접 SW_HIDE를 보내서 확실하게 처리.
        window.hide()
        def _ensure_hidden():
            window.hide()
            # Win32 API 직접 호출로 확실하게 숨김
            try:
                hwnd = int(window.winId())
                ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE = 0
            except Exception:
                pass
        QTimer.singleShot(0, _ensure_hidden)
    else:
        window.show()

    # === 11) 자동 엔진 시작 (Phase 8: auto_start_engine) ===
    #   기본값 토글 설정을 바탕으로 엔진을 자동 시작합니다.
    #   startup 모드(부팅 시 자동 실행)이거나 옵션에서 활성화된 경우.
    auto_start = config.get("options", {}).get(
        "auto_start_engine",
        config.get("options", {}).get("auto_start_mirror", False)  # 구 키 폴백
    )
    if auto_start:
        # startup 모드에서는 OS 부팅 직후이므로 USB 디바이스 등이
        # 아직 준비되지 않았을 수 있어 더 긴 지연을 줌.
        delay = 3000 if start_to_tray else 1000
        QTimer.singleShot(delay, lambda: window.start_engine())

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
