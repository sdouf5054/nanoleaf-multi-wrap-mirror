"""Question of the first start: take over the settings of an older version?

offer_import(): side effect: may write config.json and presets/ through core/config.py
"""

import os

from PySide6.QtWidgets import QFileDialog

from core.config import get_config_dir, import_settings
from ui.dialogs import msg_question, msg_warning


def offer_import():
    """Asks again until the settings were copied or the user starts without them."""
    while msg_question(
            None, "Nanoleaf Mirror",
            "이전 버전에서 쓰던 설정을 가져올까요?\n"
            "이전 버전의 폴더를 고르면 LED 설정, 옵션, 프리셋을 복사합니다.\n\n"
            "처음 사용한다면 '새로 시작'을 누르세요.",
            "가져오기", "새로 시작"):
        # New versions are often unpacked next to the old one
        folder = QFileDialog.getExistingDirectory(None, "이전 버전의 폴더 선택", os.path.dirname(get_config_dir()))
        if not folder:
            continue
        try:
            import_settings(folder)
            return
        except (OSError, ValueError):
            msg_warning(None, "설정 가져오기",
                        "이 폴더에서 설정을 가져올 수 없습니다. NanoleafMirror.exe와 config.json이 함께 있는 폴더를 고르세요.")
