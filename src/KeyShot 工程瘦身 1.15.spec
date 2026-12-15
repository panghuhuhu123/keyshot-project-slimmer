# -*- mode: python ; coding: utf-8 -*-


from pathlib import Path
import tkinterdnd2
src = Path(SPECPATH)
dnd = Path(tkinterdnd2.__file__).parent / 'tkdnd/win-x64'

a = Analysis(
    [str(src / 'app.py')],
    pathex=[str(src)],
    binaries=[(str(src / 'native/meshopt.dll'), 'native')],
    datas=[(str(src / 'native/meshopt-license.md'), 'native'), (str(src / 'assets'), 'assets'), (str(dnd), 'tkinterdnd2/tkdnd/win-x64')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='KeyShot 工程瘦身 1.15',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(src / 'assets/logo.ico')],
)
