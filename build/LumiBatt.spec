# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包描述（onedir）。

用法（一般不用手敲，走 installer\\build_installer.ps1 或根目录 打包.bat）：
    python -m PyInstaller --noconfirm --clean build\\LumiBatt.spec

要点：
- PySide6 不在 site-packages 时，pathex 要给项目 libs 三处；pip 安装则不用；
- icons / data\models.json / 许可证 不打进 _internal，由构建脚本拷到 exe 旁边，
  和程序里 ICON_DIR = ROOT\icons 的约定一致；
- 产物 dist\LumiBatt\ 整个目录就是绿色版，安装包再把它收进去。
"""
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
LIBS = os.environ.get("LUMIBATT_LIBS")
_EXTRA = []
if LIBS and os.path.isdir(LIBS):
    _EXTRA = [LIBS, os.path.join(LIBS, "PySide6"), os.path.join(LIBS, "bin")]

a = Analysis(
    [os.path.join(ROOT, "PeripheralBatteryQt.pyw")],
    pathex=[
        ROOT,
        os.path.join(ROOT, "libs"),
        os.path.join(ROOT, "libs", "PySide6"),
        os.path.join(ROOT, "libs", "bin"),
    ] + _EXTRA,
    binaries=[],
    datas=[],
    hiddenimports=[
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "pydoc", "doctest", "qtawesome"],
    noarchive=False,
)

# ---- 体积裁剪：2D 托盘程序用不到的东西 ----
# opengl32sw 是软件 OpenGL 兜底（19.7MB），QtOpenGL/Network 没有任何 import，
# 翻译只留中文，qtawesome 只在预渲染图标缺失时兜底（icons/ui 里都有）。
_DROP = {
    "opengl32sw.dll", "qt6opengl.dll", "qt6openglwidgets.dll", "qt6network.dll",
    "qtopengl.pyd", "qtopenglwidgets.pyd", "qtnetwork.pyd",
}


def _keep_binary(dest):
    low = dest.replace("\\", "/").lower()
    name = low.rsplit("/", 1)[-1]
    if name in _DROP:
        return False
    if "/plugins/tls/" in low:          # 只有 QtNetwork 用得到
        return False
    return True


def _keep_data(entry):
    dest = entry[0].replace("\\", "/")
    if "/translations/" in dest:       # 只留简体中文，别的 6.8MB 全丢
        return dest.endswith(("qtbase_zh_CN.qm", "qt_zh_CN.qm"))
    return True


a.binaries = [b for b in a.binaries if _keep_binary(b[0])]
a.datas = [d for d in a.datas if _keep_data(d)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LumiBatt",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(ROOT, "icons", "light", "ring_100.ico"),
    version=os.path.join(ROOT, "build", "version_info.txt"),
    contents_directory="_internal",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="LumiBatt",
)
