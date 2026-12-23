#!/usr/bin/env bash
# macOS 一键构建脚本（供 GitHub Actions 或本机 Mac 调用）：
#   1. 前端构建（可加 --skip-web 跳过）
#   2. 从 py/res/app-256.png 生成 stage/app.icns
#   3. 运行 tools/build_payload.py 生成 stage/payload.zip、runtime.txt、hiddenimports.json
#   4. PyInstaller 按 MajingToolbox-mac.spec 打出 dist/MajingToolbox.app
#   5. 签名（配置了 APPLE_SIGN_IDENTITY 用正式证书，否则 ad-hoc 签名以保证 Apple Silicon 可执行）
#   6. 运行 --selftest 生成模块导入兼容性报告（加 --strict-selftest 则任一模块失败即退出非 0）
#   7. 用 hdiutil 打出拖拽安装版 .dmg 与 .sha256
set -euo pipefail

SKIP_WEB=0
STRICT_SELFTEST=0
while [ $# -gt 0 ]; do
  case "$1" in
    --skip-web) SKIP_WEB=1; shift ;;
    --strict-selftest) STRICT_SELFTEST=1; shift ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON_BIN:-python3}"
ARCH="$(uname -m)"
VER="$("$PYTHON_BIN" -c 'import re; print(re.search(r"APP_VERSION\s*=\s*\"(\d+\.\d+\.\d+)\"", open("py/majing/__init__.py", encoding="utf-8").read()).group(1))')"
echo "== CoderBox macOS build: v${VER} (${ARCH}) =="

if [ "$SKIP_WEB" -eq 0 ]; then
  echo "== [1/6] 前端类型检查与构建 =="
  (
    cd "$ROOT/web"
    if [ ! -d node_modules ]; then
      npm ci
    fi
    npx tsc --noEmit -p .
    npm run build
  )
else
  echo "== [1/6] 跳过前端构建（使用已有 web/dist） =="
  if [ ! -f "$ROOT/web/dist/index.html" ]; then
    echo "缺少 web/dist/index.html" >&2
    exit 1
  fi
fi

mkdir -p "$ROOT/stage"

echo "== [2/6] 生成 macOS 应用图标 (app.icns) =="
ICON_SRC="$ROOT/py/res/app-256.png"
if [ -f "$ICON_SRC" ] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
  ICONSET="$ROOT/stage/AppIcon.iconset"
  rm -rf "$ICONSET"
  mkdir -p "$ICONSET"
  sips -z 16 16     "$ICON_SRC" --out "$ICONSET/icon_16x16.png"      >/dev/null
  sips -z 32 32     "$ICON_SRC" --out "$ICONSET/icon_16x16@2x.png"   >/dev/null
  sips -z 32 32     "$ICON_SRC" --out "$ICONSET/icon_32x32.png"      >/dev/null
  sips -z 64 64     "$ICON_SRC" --out "$ICONSET/icon_32x32@2x.png"   >/dev/null
  sips -z 128 128   "$ICON_SRC" --out "$ICONSET/icon_128x128.png"    >/dev/null
  sips -z 256 256   "$ICON_SRC" --out "$ICONSET/icon_128x128@2x.png" >/dev/null
  sips -z 256 256   "$ICON_SRC" --out "$ICONSET/icon_256x256.png"    >/dev/null
  sips -z 512 512   "$ICON_SRC" --out "$ICONSET/icon_256x256@2x.png" >/dev/null
  sips -z 512 512   "$ICON_SRC" --out "$ICONSET/icon_512x512.png"    >/dev/null
  sips -z 1024 1024 "$ICON_SRC" --out "$ICONSET/icon_512x512@2x.png" >/dev/null
  iconutil -c icns "$ICONSET" -o "$ROOT/stage/app.icns"
  rm -rf "$ICONSET"
  echo "已生成 stage/app.icns"
else
  echo "跳过图标生成（缺少 app-256.png 或 sips/iconutil）"
fi

echo "== [3/6] 生成负载包 (stage/payload.zip) =="
"$PYTHON_BIN" "$ROOT/tools/build_payload.py"

echo "== [4/6] PyInstaller 打包 MajingToolbox.app =="
"$PYTHON_BIN" -m PyInstaller --noconfirm --clean "$ROOT/MajingToolbox-mac.spec"

APP_PATH="$ROOT/dist/MajingToolbox.app"
APP_BIN="$APP_PATH/Contents/MacOS/MajingToolbox"
if [ ! -x "$APP_BIN" ]; then
  echo "未找到打包后的可执行文件: $APP_BIN" >&2
  exit 1
fi

echo "== [4.5/6] 升级 Mach-O SDK 标记以启用 macOS 26+ 原生 Liquid Glass 窗体 =="
"$PYTHON_BIN" "$ROOT/tools/patch_macho_sdk.py" "$APP_BIN" --sdk "${MAC_LIQUID_GLASS_SDK:-26.0}"

echo "== [5/6] 代码签名 =="
if [ -n "${APPLE_SIGN_IDENTITY:-}" ]; then
  echo "使用 Developer ID 签名: $APPLE_SIGN_IDENTITY"
  codesign --force --deep --options runtime --timestamp --sign "$APPLE_SIGN_IDENTITY" "$APP_PATH"
else
  echo "未配置 APPLE_SIGN_IDENTITY，执行 ad-hoc 签名（供 Apple Silicon 测试运行）"
  codesign --force --deep --sign - "$APP_PATH"
fi
codesign --verify --deep --strict "$APP_PATH"
echo "签名校验通过"

echo "== [6/6] 运行 macOS 自检 (--selftest) =="
SELFTEST_OUT="$ROOT/stage/mac-selftest-${ARCH}.txt"
rm -f "$SELFTEST_OUT"
TMP_HOME="$(mktemp -d "${RUNNER_TEMP:-/tmp}/coderbox-selftest-XXXXXX")"
trap 'rm -rf "$TMP_HOME"' EXIT

set +e
HOME="$TMP_HOME" MAJING_PORTABLE=1 "$APP_BIN" --selftest="$SELFTEST_OUT"
ST_CODE=$?
set -e

if [ ! -f "$SELFTEST_OUT" ]; then
  echo "自检未生成输出文件（退出码 $ST_CODE），说明 .app 运行时未能正常启动！" >&2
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

echo "== 打包 DMG 安装镜像 =="
DMG_NAME="CoderBox-${VER}-macos-${ARCH}.dmg"
DMG_OUT="$ROOT/dist/${DMG_NAME}"
DMG_STAGE="$(mktemp -d "${RUNNER_TEMP:-/tmp}/coderbox-dmg-XXXXXX")"
cp -R "$APP_PATH" "$DMG_STAGE/MajingToolbox.app"
ln -s /Applications "$DMG_STAGE/Applications"
rm -f "$DMG_OUT"

# macOS CI 上 Spotlight 偶发占用临时镜像，做最多 3 次重试
CREATED=0
for attempt in 1 2 3; do
  if hdiutil create -volname "码境工具箱" -srcfolder "$DMG_STAGE" -ov -format UDZO "$DMG_OUT"; then
    CREATED=1
    break
  fi
  echo "hdiutil create 第 ${attempt} 次失败，等待重试…" >&2
  sleep 3
done
rm -rf "$DMG_STAGE"
if [ "$CREATED" -ne 1 ]; then
  echo "创建 DMG 失败" >&2
  exit 1
fi

# 可选公证（仅在同时配置了证书与 Apple ID Secrets 时执行）
if [ -n "${APPLE_SIGN_IDENTITY:-}" ] && [ -n "${APPLE_ID:-}" ] && [ -n "${APPLE_APP_PASSWORD:-}" ] && [ -n "${APPLE_TEAM_ID:-}" ]; then
  echo "== 提交 Apple 公证 (notarytool) =="
  xcrun notarytool submit "$DMG_OUT" \
    --apple-id "$APPLE_ID" \
    --password "$APPLE_APP_PASSWORD" \
    --team-id "$APPLE_TEAM_ID" \
    --wait
  xcrun stapler staple "$DMG_OUT"
  echo "公证与装订完成"
fi

(cd "$ROOT/dist" && shasum -a 256 "$DMG_NAME" > "${DMG_NAME}.sha256")
ls -lh "$DMG_OUT" "${DMG_OUT}.sha256"
echo "完成: $DMG_OUT"
