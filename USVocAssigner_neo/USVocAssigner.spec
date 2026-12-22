# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['executor/main.py'],
    pathex=['.'],
    binaries=[('vendor/uv.exe', 'vendor')],
    datas=[('ui/style.qss', 'ui'), ('video/dlc_superanimal_worker.py', 'video'), ('audio/USVSEG_LICENSE.txt', 'audio')],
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
    [],
    exclude_binaries=True,
    name='USVocAssigner',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='USVocAssigner',
)
