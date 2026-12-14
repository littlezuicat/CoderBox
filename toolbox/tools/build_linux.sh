#!/usr/bin/env bash
# Linux 一键构建脚本（供 GitHub Actions 或 Ubuntu/Debian 本机调用）：
#   1. 前端类型检查与构建（可加 --skip-web 跳过）
#   2. 编译 Linux 原生无头远控核心 majing_rdesk_core（可加 --skip-rdesk-core 跳过）
#   3. 运行 tools/build_payload.py 生成 stage/payload.zip、runtime.txt、hiddenimports.json
#   4. PyInstaller 按 MajingToolbox-linux.spec 打出 dist/MajingToolbox/
#   5. 运行 --selftest 生成模块导入兼容性报告（加 --strict-selftest 则任一模块失败即退出非 0）
#   6. 打出 Debian/Ubuntu 安装包 CoderBox-<ver>-linux-<arch>.deb 与 .sha256
#   7. 若存在 appimagetool，打出通用便携版 CoderBox-<ver>-linux-<arch>.AppImage 与 .sha256
set -euo pipefail

SKIP_WEB=0
SKIP_RDESK_CORE=0
STRICT_SELFTEST=0
SKIP_DEB=0
SKIP_APPIMAGE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --skip-web) SKIP_WEB=1; shift ;;
    --skip-rdesk-core) SKIP_RDESK_CORE=1; shift ;;
    --strict-selftest) STRICT_SELFTEST=1; shift ;;
    --skip-deb) SKIP_DEB=1; shift ;;
    --skip-appimage) SKIP_APPIMAGE=1; shift ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON_BIN:-python3}"
RAW_ARCH="$(uname -m)"
case "$RAW_ARCH" in
  x86_64|amd64) ARCH="x86_64"; DEB_ARCH="amd64" ;;
  aarch64|arm64) ARCH="arm64"; DEB_ARCH="arm64" ;;
  *) ARCH="$RAW_ARCH"; DEB_ARCH="$RAW_ARCH" ;;
esac

VER="$("$PYTHON_BIN" -c 'import re; print(re.search(r"APP_VERSION\s*=\s*\"(\d+\.\d+\.\d+)\"", open("py/majing/__init__.py", encoding="utf-8").read()).group(1))')"
echo "== CoderBox Linux build: v${VER} (${ARCH}) =="

if [ "$SKIP_WEB" -eq 0 ]; then
  echo "== [1/7] 前端类型检查与构建 =="
  (
    cd "$ROOT/web"
    if [ ! -d node_modules ]; then
      npm ci
    fi
    npx tsc --noEmit -p .
    npm run build
  )
else
  echo "== [1/7] 跳过前端构建（使用已有 web/dist） =="
  if [ ! -f "$ROOT/web/dist/index.html" ]; then
    echo "缺少 web/dist/index.html" >&2
    exit 1
  fi
fi

mkdir -p "$ROOT/stage/linux-bin"

if [ "$SKIP_RDESK_CORE" -eq 0 ] && command -v cargo >/dev/null 2>&1 && [ -f "$ROOT/rdesk_core/Cargo.toml" ]; then
  echo "== [2/7] 编译 Linux 原生内置远控核心 (majing_rdesk_core) =="
  (
    cd "$ROOT/rdesk_core"
    cargo build --release
  )
  cp -f "$ROOT/rdesk_core/target/release/majing_rdesk_core" "$ROOT/stage/linux-bin/majing_rdesk_core"
  chmod 755 "$ROOT/stage/linux-bin/majing_rdesk_core"
  ls -lh "$ROOT/stage/linux-bin/majing_rdesk_core"
else
  echo "== [2/7] 跳过 majing_rdesk_core 编译（未安装 cargo 或指定 --skip-rdesk-core） =="
fi

echo "== [3/7] 生成负载包 (stage/payload.zip) =="
"$PYTHON_BIN" "$ROOT/tools/build_payload.py"

echo "== [4/7] PyInstaller 打包 MajingToolbox =="
"$PYTHON_BIN" -m PyInstaller --noconfirm --clean "$ROOT/MajingToolbox-linux.spec"

APP_DIR="$ROOT/dist/MajingToolbox"
APP_BIN="$APP_DIR/MajingToolbox"
if [ ! -x "$APP_BIN" ]; then
  echo "未找到打包后的可执行文件: $APP_BIN" >&2
  exit 1
fi

# 关键兼容性清理：避免捆绑宿主机 glibc/GL/Mesa/Wayland/X11/WebKit2GTK 核心系统库导致跨发行版符号冲突
# （依赖目标系统自带的 GTK3 + WebKit2GTK 4.1 + Mesa/NVIDIA 驱动，.deb 里已声明 Depends）
INTERNAL_DIR="$APP_DIR/_internal"
if [ -d "$INTERNAL_DIR" ]; then
  for pat in \
    'libstdc++.so*' 'libgcc_s.so*' 'libdrm*.so*' 'libGL*.so*' 'libEGL*.so*' 'libgbm*.so*' \
    'libvulkan*.so*' 'libwayland*.so*' 'libX11*.so*' 'libxcb*.so*' 'libxkbcommon*.so*' \
    'libwebkit2gtk*.so*' 'libjavascriptcoregtk*.so*' 'libgtk-3*.so*' 'libgdk-3*.so*' \
    'libglib-2.0*.so*' 'libgobject-2.0*.so*' 'libgio-2.0*.so*' 'libgmodule-2.0*.so*' \
    'libcairo*.so*' 'libpango*.so*' 'libharfbuzz*.so*' 'libfontconfig*.so*' 'libfreetype*.so*' \
    'libpixman*.so*' 'libsoup*.so*' 'libgstreamer*.so*' 'libgst*.so*' 'libsystemd*.so*' \
    'libdbus-1*.so*' 'libpulse*.so*' 'libasound*.so*' 'libnss*.so*' 'libnspr*.so*'
  do
    find "$INTERNAL_DIR" -maxdepth 1 -name "$pat" -delete 2>/dev/null || true
  done
fi

echo "== [5/7] 运行 Linux 自检 (--selftest) =="
SELFTEST_OUT="$ROOT/stage/linux-selftest-${ARCH}.txt"
rm -f "$SELFTEST_OUT"
TMP_HOME="$(mktemp -d "${RUNNER_TEMP:-/tmp}/coderbox-selftest-XXXXXX")"
trap 'rm -rf "$TMP_HOME"' EXIT

set +e
HOME="$TMP_HOME" MAJING_PORTABLE=1 "$APP_BIN" --selftest="$SELFTEST_OUT"
ST_CODE=$?
set -e

if [ ! -f "$SELFTEST_OUT" ]; then
  echo "自检未生成输出文件（退出码 $ST_CODE），说明 Linux 运行时未能正常启动！" >&2
  exit 1
fi

echo "--- selftest 结果 (exit=$ST_CODE) ---"
cat "$SELFTEST_OUT"
echo "-------------------------------------"

OK_CNT="$(grep -c '^ok ' "$SELFTEST_OUT" || true)"
FAIL_CNT="$(grep -c '^FAIL ' "$SELFTEST_OUT" || true)"
echo "模块导入统计: 通过 ${OK_CNT}，失败 ${FAIL_CNT}"

if [ "$STRICT_SELFTEST" -eq 1 ] && [ "$ST_CODE" -ne 0 ]; then
  echo "严格自检模式开启，存在失败模块，中止打包。" >&2
  exit "$ST_CODE"
fi

ICON_SRC="$ROOT/py/res/app-256.png"

if [ "$SKIP_DEB" -eq 0 ] && command -v dpkg-deb >/dev/null 2>&1; then
  echo "== [6/7] 打包 Debian/Ubuntu 安装包 (.deb) =="
  DEB_NAME="CoderBox-${VER}-linux-${ARCH}.deb"
  DEB_OUT="$ROOT/dist/${DEB_NAME}"
  DEB_STAGE="$(mktemp -d "${RUNNER_TEMP:-/tmp}/coderbox-deb-XXXXXX")"
  mkdir -p \
    "$DEB_STAGE/DEBIAN" \
    "$DEB_STAGE/opt/coderbox" \
    "$DEB_STAGE/usr/bin" \
    "$DEB_STAGE/usr/share/applications" \
    "$DEB_STAGE/usr/share/icons/hicolor/256x256/apps"

  cp -a "$APP_DIR/." "$DEB_STAGE/opt/coderbox/"
  chmod 755 "$DEB_STAGE/opt/coderbox/MajingToolbox"

  cat > "$DEB_STAGE/usr/bin/coderbox" <<'EOF'
#!/usr/bin/env bash
exec /opt/coderbox/MajingToolbox "$@"
EOF
  chmod 755 "$DEB_STAGE/usr/bin/coderbox"

  if [ -f "$ICON_SRC" ]; then
    cp -f "$ICON_SRC" "$DEB_STAGE/usr/share/icons/hicolor/256x256/apps/coderbox.png"
    chmod 644 "$DEB_STAGE/usr/share/icons/hicolor/256x256/apps/coderbox.png"
  fi

  cat > "$DEB_STAGE/usr/share/applications/cn.zuicat.coderbox.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=码境工具箱
Name[en]=CoderBox
GenericName=Developer & Research Toolbox
Comment=SSH 主机管理、内嵌远程桌面、文件转换与实验记录工具箱
Exec=/usr/bin/coderbox %F
Icon=coderbox
Terminal=false
Categories=Development;Utility;Network;
StartupWMClass=MajingToolbox
EOF
  chmod 644 "$DEB_STAGE/usr/share/applications/cn.zuicat.coderbox.desktop"

  INSTALLED_KB="$(du -sk "$DEB_STAGE/opt" "$DEB_STAGE/usr" | awk '{s+=$1} END {print s}')"
  cat > "$DEB_STAGE/DEBIAN/control" <<EOF
Package: coderbox
Version: ${VER}
Section: utils
Priority: optional
Architecture: ${DEB_ARCH}
Installed-Size: ${INSTALLED_KB}
Maintainer: zuicat <hi@zuicat.cn>
Homepage: https://zuicat.cn/
Depends: libc6, libgtk-3-0t64 | libgtk-3-0, libwebkit2gtk-4.1-0, gir1.2-gtk-3.0, gir1.2-webkit2-4.1
Recommends: gir1.2-ayatanaappindicator3-0.1 | gir1.2-appindicator3-0.1, xdg-utils, openssh-client
Description: 码境工具箱 (CoderBox)
 面向开发者与科研人员的轻量级桌面工具箱：SSH 主机管理与三端同步、
 内嵌远程桌面、实验指标监控、文件转换与 PDF/Word 预览。
EOF

  cat > "$DEB_STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database -q /usr/share/applications || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
fi
EOF
  chmod 755 "$DEB_STAGE/DEBIAN/postinst"

  cat > "$DEB_STAGE/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database -q /usr/share/applications || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
fi
EOF
  chmod 755 "$DEB_STAGE/DEBIAN/postrm"

  rm -f "$DEB_OUT"
  dpkg-deb --build --root-owner-group "$DEB_STAGE" "$DEB_OUT"
  rm -rf "$DEB_STAGE"
  (cd "$ROOT/dist" && sha256sum "$DEB_NAME" > "${DEB_NAME}.sha256")
  ls -lh "$DEB_OUT" "${DEB_OUT}.sha256"
else
  echo "== [6/7] 跳过 .deb 打包（缺少 dpkg-deb 或指定 --skip-deb） =="
fi

APPIMAGETOOL_BIN="${APPIMAGETOOL:-$(command -v appimagetool || true)}"
if [ "$SKIP_APPIMAGE" -eq 0 ] && [ -n "$APPIMAGETOOL_BIN" ] && [ -x "$APPIMAGETOOL_BIN" ]; then
  echo "== [7/7] 打包通用便携版 (.AppImage) =="
  AI_NAME="CoderBox-${VER}-linux-${ARCH}.AppImage"
  AI_OUT="$ROOT/dist/${AI_NAME}"
  AI_STAGE="$(mktemp -d "${RUNNER_TEMP:-/tmp}/coderbox-appdir-XXXXXX")"
  APPDIR="$AI_STAGE/CoderBox.AppDir"
  mkdir -p "$APPDIR/usr/lib/coderbox" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
  cp -a "$APP_DIR/." "$APPDIR/usr/lib/coderbox/"
  chmod 755 "$APPDIR/usr/lib/coderbox/MajingToolbox"

  if [ -f "$ICON_SRC" ]; then
    cp -f "$ICON_SRC" "$APPDIR/coderbox.png"
    cp -f "$ICON_SRC" "$APPDIR/.DirIcon"
    cp -f "$ICON_SRC" "$APPDIR/usr/share/icons/hicolor/256x256/apps/coderbox.png"
  fi

  cat > "$APPDIR/cn.zuicat.coderbox.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=码境工具箱
Name[en]=CoderBox
Comment=SSH 主机管理、内嵌远程桌面、文件转换与实验记录工具箱
Exec=AppRun %F
Icon=coderbox
Terminal=false
Categories=Development;Utility;Network;
StartupWMClass=MajingToolbox
EOF

  cat > "$APPDIR/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/coderbox/MajingToolbox" "$@"
EOF
  chmod 755 "$APPDIR/AppRun"

  rm -f "$AI_OUT"
  ARCH="$ARCH" APPIMAGE_EXTRACT_AND_RUN=1 "$APPIMAGETOOL_BIN" --no-appstream "$APPDIR" "$AI_OUT"
  rm -rf "$AI_STAGE"
  chmod 755 "$AI_OUT"
  (cd "$ROOT/dist" && sha256sum "$AI_NAME" > "${AI_NAME}.sha256")
  ls -lh "$AI_OUT" "${AI_OUT}.sha256"
else
  echo "== [7/7] 跳过 .AppImage 打包（未找到 appimagetool 或指定 --skip-appimage） =="
fi

echo "== Linux 构建完成 =="
