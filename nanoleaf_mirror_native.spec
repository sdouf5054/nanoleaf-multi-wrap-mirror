# -*- mode: python ; coding: utf-8 -*-
"""
Nanoleaf Screen Mirror — PyInstaller spec (Windows)

빌드:
    pyinstaller nanoleaf_mirror_native.spec

출력:
    dist/NanoleafMirror/NanoleafMirror.exe  (--onedir 모드)

참고:
    - fast_capture.dll 포함 → 네이티브 DXGI 캡처 (CPU ~1%)
    - DLL로 캡처할 수 없으면 mss로 자동 폴백
    - winrt 패키지는 optional → 누락 시 미디어 연동 비활성 (graceful)
    - --onedir 권장: --onefile은 시작이 느리고 임시 폴더 문제 있음
"""

import sys
import os

block_cipher = None

# ── 프로젝트 루트 ──
PROJECT_ROOT = os.path.dirname(os.path.abspath(SPEC))

a = Analysis(
    [os.path.join(PROJECT_ROOT, 'main.py')],
    pathex=[PROJECT_ROOT],
    binaries=[
        # ★ 네이티브 캡처 DLL — 프로젝트 루트의 fast_capture.dll을 포함
        (os.path.join(PROJECT_ROOT, 'fast_capture.dll'), '.'),
    ],
    datas=[
        # assets: 아이콘, SVG chevron
        (os.path.join(PROJECT_ROOT, 'assets', 'icon.ico'), 'assets'),
        (os.path.join(PROJECT_ROOT, 'assets', '*.svg'), 'assets'),
        # styles: theme.qss
        (os.path.join(PROJECT_ROOT, 'styles', 'theme.qss'), 'styles'),
    ],
    hiddenimports=[
        # ── 필수 ──
        'pyaudiowpatch',
        'hid',                   # hidapi
        'PIL',
        'PIL.Image',
        'numpy',
        'psutil',
        'mss',

        # ── PySide6 플러그인 (누락 방지) ──
        'PySide6.QtSvg',

        # ── winrt (optional — 없어도 앱은 동작) ──
        # 아래 주석을 해제하면 미디어 연동이 exe에서도 동작함.
        # 'winrt.windows.media.control',
        # 'winrt.windows.storage.streams',
        # 'winrt.windows.foundation',
        # 'winrt.windows.media',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 불필요한 대형 모듈 제외 (빌드 크기 절감)
        'matplotlib',
        'scipy',
        'pandas',
        'tkinter',
        'unittest',
        'pytest',
        'cv2',                   # only for core/capture_macos.py
        'PySide6.QtNetwork',     # only for core/single_instance.py, which Windows does not use
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# Qt parts that PyInstaller adds although the app only uses widgets and SVG
UNUSED_QT = (
    'opengl32sw', 'qt6opengl', 'qt6quick', 'qt6qml', 'qt6pdf', 'qt6network', 'qt6virtualkeyboard',
    'qpdf', 'qtvirtualkeyboardplugin', 'qtuiotouchplugin', 'qdirect2d',
)
a.binaries = [f for f in a.binaries if not os.path.basename(f[0]).lower().startswith(UNUSED_QT)]
a.datas = [f for f in a.datas if 'translations' not in f[0]]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,    # --onedir 모드
    name='NanoleafMirror',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,            # --windowed (콘솔 창 없음)
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(PROJECT_ROOT, 'assets', 'icon.ico'),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='NanoleafMirror',
)
