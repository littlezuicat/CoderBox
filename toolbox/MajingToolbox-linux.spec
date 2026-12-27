# -*- mode: python ; coding: utf-8 -*-
# Linux 两层打包配置（对应 Windows 的 MajingToolbox.spec 与 macOS 的 MajingToolbox-mac.spec）：
#   · onedir 运行时层：Python + 第三方库 + GTK3/WebKit2GTK 绑定 + 引导程序 py/boot.py
#   · 内置负载包：stage/payload.zip（py 源码 + web/dist）
#   · 内置无头远控核心：stage/linux-bin/majing_rdesk_core（如已编译）
# 使用方式：bash tools/build_linux.sh
import json
import os
import re

from PyInstaller.utils.hooks import collect_all, collect_submodules

HERE = os.path.abspath(SPECPATH)
STAGE = os.path.join(HERE, 'stage')
for need in ('payload.zip', 'runtime.txt', 'hiddenimports.json'):
    if not os.path.exists(os.path.join(STAGE, need)):
        raise SystemExit('缺少 stage/%s：先运行 python3 tools/build_payload.py' % need)


def _app_version():
    p = os.path.join(HERE, 'py', 'majing', '__init__.py')
    m = re.search(r'APP_VERSION\s*=\s*"(\d+\.\d+\.\d+)"', open(p, encoding='utf-8').read())
    return m.group(1) if m else '0.0.0'


APP_VER = _app_version()

# 过滤掉仅限 Windows 与 macOS 的模块名，避免 PyInstaller 在 Linux 上产生大量无意义缺失告警
OTHER_OS_PREFIXES = (
    'winreg',
    'msvcrt',
    'pythoncom',
    'pywintypes',
    'win32',
    'winpty',
    'clr',
    'clr_loader',
    'System',
    'ctypes.wintypes',
    'ntsecuritycon',
    'objc',
    'Foundation',
    'AppKit',
    'Cocoa',
    'WebKit',
    'Quartz',
    'Security',
    'UniformTypeIdentifiers',
    'PyObjCTools',
)


def _is_other_os(mod_name):
    for p in OTHER_OS_PREFIXES:
        if mod_name == p or mod_name.startswith(p + '.'):
            return True
    return False


raw_hidden = json.load(open(os.path.join(STAGE, 'hiddenimports.json'), encoding='utf-8'))
hiddenimports = [m for m in raw_hidden if not _is_other_os(m)]

# Linux pywebview (GTK3 + WebKit2GTK 4.1) 与托盘依赖
hiddenimports += [
    'gi',
    'gi.repository',
    'gi.repository.Gtk',
    'gi.repository.Gdk',
    'gi.repository.GLib',
    'gi.repository.GObject',
    'gi.repository.Gio',
    'gi.repository.WebKit2',
    'cairo',
    'webview.platforms.gtk',
    'fcntl',
    'termios',
    'pty',
]

# fontTools 按表名动态 import（glyf/head/OS_2/CFF 等），静态 AST 扫不到，必须显式收全
for sub in ('fontTools.ttLib.tables', 'fontTools.encodings', 'fontTools.cffLib', 'fontTools.pens'):
    hiddenimports += collect_submodules(sub)

datas = [
    (os.path.join(STAGE, 'payload.zip'), '.'),
    (os.path.join(STAGE, 'runtime.txt'), '.'),
]
binaries = []

for pkg in ('webview', 'pillow_heif', 'cryptography'):
    tmp_ret = collect_all(pkg)
    datas += tmp_ret[0]
    binaries += tmp_ret[1]
    hiddenimports += tmp_ret[2]

# 自编译的 Linux 无头 RustDesk 1.5.5 远控核心（majing_rdesk_core）
rdesk_core_bin = os.path.join(STAGE, 'linux-bin', 'majing_rdesk_core')
if os.path.isfile(rdesk_core_bin):
    binaries.append((rdesk_core_bin, os.path.join('majing', 'bin')))

hiddenimports = list(dict.fromkeys(hiddenimports))

a = Analysis(
    ['py/boot.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={
        'gi': {
            'themes': [],
            'icons': [],
            'languages': ['zh_CN', 'en_US'],
            'module-versions': {
                'Gtk': '3.0',
                'Gdk': '3.0',
                'WebKit2': '4.1',
            },
        },
    },
    runtime_hooks=[],
    # 后四个是打包工具：系统 cairo、cffi 里只有编译扩展时才用到它们，带上的话启动就载入，白占约 9 MB
    excludes=['tkinter', 'pydoc_data', 'PyInstaller', 'pefile', 'pkg_resources', 'setuptools', 'distutils', '_distutils_hack'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='MajingToolbox',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='MajingToolbox',
)
