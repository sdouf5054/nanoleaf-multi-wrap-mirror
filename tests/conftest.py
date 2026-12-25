"""테스트가 사용자의 실제 config.json과 presets/를 건드리지 않게 격리

MainWindow는 종료할 때 설정을 자동 저장합니다. offscreen 환경에는 트레이가 없어
테스트에서 win.close()만 해도 저장이 실행되고, 저장소의 config.json(LED 배치 포함)이
기본값으로 덮어써집니다.
"""

import os
import sys

import pytest

# `pytest`로 바로 실행해도 core/ui를 찾을 수 있게 함
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import core.config
import core.startup_macos
import ui.tab_options


@pytest.fixture(autouse=True)
def isolated_config_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(core.config, "_resolved_config_dir", str(tmp_path))
    # OptionsTab reads and may rewrite this file or registry key when it is created
    monkeypatch.setattr(core.startup_macos, "PLIST_PATH", str(tmp_path / "startup.plist"))
    monkeypatch.setattr(ui.tab_options, "_REG_KEY", r"Software\NanoleafMirrorTest\None")
    monkeypatch.setattr(ui.tab_options, "_REG_APPROVED_KEY", r"Software\NanoleafMirrorTest\None")
