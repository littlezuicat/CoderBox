# -*- mode: python ; coding: utf-8 -*-
# macOS 两层打包配置（对应 Windows 的 MajingToolbox.spec）：
#   · .app 运行时层：Python + 第三方库 + PyObjC/WebKit + 引导程序 py/boot.py
#   · 内置负载包：stage/payload.zip（py 源码 + web/dist）
# 使用方式：bash tools/build_mac.sh（或在生成 stage/ 后执行 pyinstaller --noconfirm --clean MajingToolbox-mac.spec）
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

# 过滤掉仅限 Windows 的模块名，避免 PyInstaller 在 macOS 上产生大量无意义缺失告警
WIN_ONLY_PREFIXES = (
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
)


def _is_win_only(mod_name):
    for p in WIN_ONLY_PREFIXES:
        if mod_name == p or mod_name.startswith(p + '.'):
            return True
    return False


raw_hidden = json.load(open(os.path.join(STAGE, 'hiddenimports.json'), encoding='utf-8'))
hiddenimports = [m for m in raw_hidden if not _is_win_only(m)]

# macOS pywebview 依赖的 PyObjC 框架（boot.py 不直接 import webview，需显式收齐）
hiddenimports += [
    'objc',
    'Foundation',
    'AppKit',
    'Cocoa',
    'WebKit',
    'Quartz',
    'Security',
    'UniformTypeIdentifiers',
    'PyObjCTools',
    'PyObjCTools.AppHelper',
    'plistlib',
]

# fontTools 按表名动态 import（glyf/head/OS_2/CFF 等），静态 AST 扫不到，必须显式收全
for sub in ('fontTools.ttLib.tables', 'fontTools.encodings', 'fontTools.cffLib', 'fontTools.pens'):
    hiddenimports += collect_submodules(sub)

datas = [
    (os.path.join(STAGE, 'payload.zip'), '.'),
    (os.path.join(STAGE, 'runtime.txt'), '.'),
]
binaries = []

for pkg in ('webview', 'pillow_heif'):
    tmp_ret = collect_all(pkg)
    datas += tmp_ret[0]
    binaries += tmp_ret[1]
    hiddenimports += tmp_ret[2]

# 预留：后续适配内置远程桌面 macOS 版时，如 stage/rustdesk/ 存在二进制会自动收进运行时层
rustdesk_dir = os.path.join(STAGE, 'rustdesk')
if os.path.isdir(rustdesk_dir) and os.listdir(rustdesk_dir):
    datas.append((rustdesk_dir, 'rustdesk'))

icon_path = os.path.join(STAGE, 'app.icns')
if not os.path.exists(icon_path):
    icon_path = None

# 去重保序
hiddenimports = list(dict.fromkeys(hiddenimports))

a = Analysis(
    ['py/boot.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'setuptools', 'pkg_resources', 'distutils', 'pydoc_data', 'PyInstaller', 'pefile'],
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
    argv_emulation=False,
    target_arch=os.environ.get('MAC_TARGET_ARCH') or None,
    codesign_identity=os.environ.get('APPLE_SIGN_IDENTITY') or None,
    entitlements_file=None,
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

app = BUNDLE(
    coll,
    name='MajingToolbox.app',
    icon=icon_path,
    bundle_identifier='cn.zuicat.coderbox',
    version=APP_VER,
    info_plist={
        'CFBundleName': 'MajingToolbox',
        'CFBundleDisplayName': '码境工具箱',
        'CFBundleShortVersionString': APP_VER,
        'CFBundleVersion': APP_VER,
        'NSHighResolutionCapable': True,
        'LSMinimumSystemVersion': '12.0',
        'NSRequiresAquaSystemAppearance': False,
        'NSLocalNetworkUsageDescription': '码境工具箱用于连接局域网内的 SSH 主机与远程设备',
    },
)
