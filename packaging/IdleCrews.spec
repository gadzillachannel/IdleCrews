# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir build spec for standalone Windows IdleCrews.exe.

Uses --onedir (not --onefile) to keep cold-start instant and dramatically reduce
Antivirus false positives while bundling zero bloat from developer environments.
"""

from pathlib import Path

SPEC_DIR = Path(SPECPATH).resolve()
REPO_ROOT = SPEC_DIR.parent

datas = [
    (str(REPO_ROOT / "ui"), "ui"),
    (str(REPO_ROOT / "examples" / "*.py"), "examples"),
    (str(REPO_ROOT / "examples" / "*.json"), "examples"),
    (str(REPO_ROOT / "examples" / "*.sh"), "examples"),
    (str(REPO_ROOT / "examples" / "*.ps1"), "examples"),
    (str(REPO_ROOT / "src" / "idlecrews" / "sync_titles.py"), "hooks"),
    (str(REPO_ROOT / "LICENSE"), "."),
    (str(REPO_ROOT / "README.md"), "."),
    (str(REPO_ROOT / "README.th.md"), "."),
    (str(REPO_ROOT / "SECURITY.md"), "."),
]

hiddenimports = [
    "idlecrews",
    "idlecrews.__main__",
    "idlecrews.overlay_win",
    "idlecrews.blank_finder",
    "idlecrews.sync_titles",
    "idlecrews.adapters.lmstudio_chat",
    "pystray",
    "pystray._win32",
    "pystray._util.win32",
    "PIL",
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL.ImageGrab",
    "win32api",
    "win32con",
    "win32gui",
    "win32process",
    "pywintypes",
    "psutil",
]

# Strictly exclude heavy optional packages commonly present on developer PCs
excludes = [
    "tkinter",
    "_tkinter",
    "unittest",
    "pytest",
    "numpy",
    "scipy",
    "pandas",
    "polars",
    "matplotlib",
    "cv2",
    "torch",
    "torchvision",
    "torchaudio",
    "ultralytics",
    "tensorflow",
    "keras",
    "sklearn",
    "sympy",
    "pygame",
    "OpenGL",
    "selenium",
    "seleniumbase",
    "playwright",
    "lxml",
    "bs4",
    "flask",
    "werkzeug",
    "jinja2",
    "aiohttp",
    "httpx",
    "requests",
    "cryptography",
    "OpenSSL",
    "moviepy",
    "imageio",
    "mediapipe",
    "numba",
    "llvmlite",
    "pyaudio",
    "sounddevice",
    "pynput",
    "keyboard",
    "pyautogui",
    "pywinauto",
    "IPython",
    "jupyter",
    "notebook",
    "sphinx",
    "docutils",
    "lib2to3",
    "pydoc",
    "test",
    "PIL.ImageQt",
    "PIL.ImageTk",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "wx",
]

icon_file = SPEC_DIR / "IdleCrews.ico"
version_file = SPEC_DIR / "version_info.txt"

a = Analysis(
    [str(SPEC_DIR / "launcher_entry.py")],
    pathex=[str(REPO_ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="IdleCrews",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(icon_file) if icon_file.is_file() else None,
    version=str(version_file) if version_file.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="IdleCrews",
)
