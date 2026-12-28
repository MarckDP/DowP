# -*- mode: python ; coding: utf-8 -*-
import os

SRC = os.path.abspath(os.path.join(SPECPATH, '..', 'src'))


a = Analysis(
    ['dowp_quick.py'],
    pathex=[SRC],
    binaries=[],
    datas=[(f'{SRC}/gui/themes/*.json', 'src/gui/themes'), (f'{SRC}/assets/premiere/*.xml', 'src/assets/premiere'), (f'{SRC}/assets/icons/app/DowP_Logo.ico', 'src/assets/icons/app')] + [(f'{SRC}/assets/icons/svg/{n}.svg', 'src/assets/icons/svg') for n in ('star', 'content_cut', 'music_note', 'image', 'folder', 'folder_open', 'play_arrow', 'pause', 'edit', 'volume_up', 'volume_down', 'volume_off', 'tune', 'arrow_upward_alt', 'close', 'download', 'login', 'repeat', 'more_horiz', 'refresh', 'magic_button', 'transition', 'arrow_right', 'add', 'arrow_back', 'curve', 'error', 'stacks', 'undo')] + [(f'{SRC}/assets/translations/*.qm', 'src/assets/translations')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['numpy', 'PIL', 'tkinter'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='DowP_Quick',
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
    version=os.environ.get('DOWP_QUICK_VERSION_FILE'),
    icon=[f'{SRC}/assets/icons/app/DowP_Quick.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='DowP_Quick',
)
