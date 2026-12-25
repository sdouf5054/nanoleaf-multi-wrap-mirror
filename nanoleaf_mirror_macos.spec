# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the macOS app.

Build:  pyinstaller nanoleaf_mirror_macos.spec
Output: dist/NanoleafMirror.app, for the CPU type of the building Mac
"""

import os

PROJECT_ROOT = os.path.dirname(os.path.abspath(SPEC))

a = Analysis(
    [os.path.join(PROJECT_ROOT, 'main.py')],
    pathex=[PROJECT_ROOT],
    datas=[
        (os.path.join(PROJECT_ROOT, 'assets'), 'assets'),
        (os.path.join(PROJECT_ROOT, 'styles', 'theme.qss'), 'styles'),
    ],
    hiddenimports=['PySide6.QtSvg'],      # loads the SVG arrows named in theme.qss
    excludes=['tkinter', 'unittest', 'pytest'],
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name='NanoleafMirror',
    console=False,
)

coll = COLLECT(exe, a.binaries, a.datas, name='NanoleafMirror')

app = BUNDLE(
    coll,
    name='NanoleafMirror.app',
    icon=os.path.join(PROJECT_ROOT, 'assets', 'icon_macos.png'),
    bundle_identifier='nanoleaf-multi-wrap-mirror',
    info_plist={
        'CFBundleDisplayName': 'Nanoleaf Mirror',
        'LSMinimumSystemVersion': '15.0',     # from the opencv-python wheel
        'NSHighResolutionCapable': True,
    },
)
