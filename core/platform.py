"""플랫폼 추상화 — OS별 디스플레이 API 호출 격리

엔진과 UI는 OS를 직접 확인하지 않고 이 모듈의 함수만 사용합니다.
지원하지 않는 환경(Linux CI, pyobjc가 없는 macOS 등)에서는 안전한 폴백을
반환하여 테스트와 import가 실패하지 않습니다.

  get_monitor_count()       — 연결된 모니터 수
  get_primary_resolution()  — 주 모니터 해상도 (w, h)

[캡처 대상 모니터]
Windows는 주 모니터만 캡처하므로 monitor_id를 무시합니다.
macOS는 외장 모니터를 골라야 하므로 monitor_id로 대상을 지정합니다.

  resolve_target_monitor()   — 설정값 → 실제 캡처할 monitor_id
  get_monitor_resolution()   — 대상 모니터 해상도 (w, h)
  count_target_monitors()    — 모니터 분리 감지용 카운트
  list_monitor_choices()     — UI 선택 목록 (미지원 OS는 빈 목록)
"""

import sys

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"

AUTO_MONITOR = "auto"


def _mac_displays():
    """macOS 디스플레이 목록. 조회할 수 없으면 None."""
    try:
        from core.display_macos import list_displays
        return list_displays()
    except Exception:
        return None


def get_monitor_count():
    """연결된 모니터 수를 반환.

    Windows: GetSystemMetrics(SM_CMONITORS = 80)
    macOS: CGGetActiveDisplayList

    Returns:
        int — 모니터 수. 실패 시 -1.
    """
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
    """주 모니터 해상도를 반환.

    Windows: GetSystemMetrics(SM_CXSCREEN = 0), GetSystemMetrics(SM_CYSCREEN = 1)
    macOS: 주 디스플레이의 논리 해상도

    Returns:
        (width, height) — 해상도. 실패 시 (0, 0).
    """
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


# ══════════════════════════════════════════════════════════════════
#  캡처 대상 모니터
# ══════════════════════════════════════════════════════════════════

def resolve_target_monitor(configured=AUTO_MONITOR, current=None):
    """캡처할 monitor_id를 결정. macOS가 아니면 current를 그대로 반환.

    규칙은 core.display_macos.choose_target 참고.
    """
    if not IS_MACOS:
        return current
    displays = _mac_displays()
    if displays is None:
        return current
    from core.display_macos import choose_target
    return choose_target(displays, configured, current)


def get_monitor_resolution(monitor_id=None):
    """대상 모니터 해상도. 연결되어 있지 않으면 (0, 0)."""
    if not IS_MACOS:
        return get_primary_resolution()
    displays = _mac_displays()
    if not displays:
        return (0, 0)
    from core.display_macos import find_display
    d = find_display(displays, monitor_id)
    return (d.width, d.height) if d else (0, 0)


def count_target_monitors(monitor_id=None):
    """모니터 분리 감지용 카운트 — 값이 줄면 분리된 것으로 판단.

    Windows는 전체 모니터 수를 사용합니다. macOS는 대상 모니터만 셉니다.
    맥북 덮개를 닫으면 전체 수는 줄지만 LED가 붙은 외장 모니터는 그대로이기 때문입니다.
    """
    if not IS_MACOS:
        return get_monitor_count()
    displays = _mac_displays()
    if displays is None:
        return -1
    from core.display_macos import find_display
    return 1 if find_display(displays, monitor_id) else 0


def list_monitor_choices():
    """UI 모니터 선택 목록 — UI 스레드에서만 호출.

    Returns:
        list[(label, monitor_id)] — 모니터 선택을 지원하지 않으면 빈 목록
    """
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
