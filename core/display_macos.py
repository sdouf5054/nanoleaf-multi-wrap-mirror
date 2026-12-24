"""macOS 디스플레이 조회 — 어떤 모니터를 캡처할지 결정

Windows에서는 항상 주 모니터를 캡처하지만, 맥북 + 외장 모니터 환경에서는
주 모니터가 내장 화면인 경우가 많습니다. LED는 외장 모니터에 붙어 있으므로
캡처할 모니터를 따로 골라야 합니다.

[monitor_id]
  "auto"        — 외장 모니터 우선, 없으면 주 모니터
  "builtin"     — 내장 화면
  "05e3-2701"   — 제조사-모델 번호. 같은 모델이 여러 대면 "#2"가 붙음

CGDirectDisplayID는 재연결할 때 바뀔 수 있어 설정에 저장하지 않습니다.

이 모듈은 pyobjc(Quartz)가 필요하므로 core.platform을 통해서만 사용합니다.
"""

from dataclasses import dataclass

import Quartz

AUTO = "auto"
BUILTIN = "builtin"
_MAX_DISPLAYS = 16


@dataclass(frozen=True)
class Display:
    display_id: int      # CGDirectDisplayID — 현재 세션에서만 유효
    monitor_id: str      # 설정에 저장하는 식별자
    width: int           # 회전이 반영된 논리 해상도 (포인트)
    height: int
    is_main: bool
    is_builtin: bool


def list_displays():
    """현재 켜져 있는 디스플레이 목록. 미러링된 복제 화면은 제외됨."""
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
    """monitor_id와 일치하는 디스플레이. 연결되어 있지 않으면 None."""
    for d in displays:
        if d.monitor_id == monitor_id:
            return d
    return None


def _pick_auto(displays):
    """외장 모니터 우선(주 모니터면 더 우선), 없으면 주 모니터."""
    if not displays:
        return None
    return min(displays, key=lambda d: (d.is_builtin, not d.is_main))


def choose_target(displays, configured, current=None):
    """캡처 대상 monitor_id를 결정.

    자동 모드에서도 외장 모니터가 빠졌다고 내장 화면으로 옮겨가지 않습니다.
    LED는 그 외장 모니터에 붙어 있으므로, 다시 연결될 때까지 기다리는 게 맞습니다.
    반대로 내장 화면으로 시작한 뒤 외장 모니터가 나타나면 그쪽으로 옮깁니다.

    Args:
        displays: list[Display] — 현재 연결된 디스플레이
        configured: str — 설정값 ("auto" 또는 monitor_id)
        current: str 또는 None — 지금 캡처 중인 monitor_id

    Returns:
        str 또는 None (자동인데 켜진 디스플레이가 하나도 없을 때)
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
    """{display_id: 이름} — NSScreen을 쓰므로 UI(메인) 스레드에서만 호출."""
    from AppKit import NSScreen
    return {
        int(s.deviceDescription()["NSScreenNumber"]): str(s.localizedName())
        for s in NSScreen.screens()
    }
