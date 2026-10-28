# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['C:/Users/Ata/Downloads/Pyton projects/Bale_Bot/v 8.5.9/packaging/launcher.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=['_thread', 'base64', 'binascii', 'collections', 'concurrent.futures', 'contextlib', 'csv', 'ctypes', 'dataclasses', 'datetime', 'difflib', 'hashlib', 'hmac', 'html', 'http.cookies', 'http.server', 'io', 'ipaddress', 'json', 'logging', 'math', 'os', 'pathlib', 're', 'requests', 'secrets', 'shlex', 'shutil', 'signal', 'socket', 'sqlite3', 'ssl', 'subprocess', 'sys', 'threading', 'time', 'typing', 'urllib.parse', 'uuid', 'webbrowser'],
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
    name='SupportBot',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
