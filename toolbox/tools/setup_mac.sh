#!/usr/bin/env bash
# CoderBox (码境工具箱) macOS 一键环境部署脚本（适配 Intel x86_64 & Apple Silicon arm64）
# 专为多次临时租用 1 小时 macOS 云主机优化：跳过冗余 Homebrew 更新、幂等可重跑、2~4 分钟就绪。
#
# 用法（自动测速选直连或国内加速镜像，全程带超时防卡死）：
#   curl -fsSL --max-time 15 https://gh-proxy.com/https://raw.githubusercontent.com/littlezuicat/CoderBox/main/toolbox/tools/setup_mac.sh | bash
# 或直连 GitHub：
#   curl -fsSL --max-time 15 https://raw.githubusercontent.com/littlezuicat/CoderBox/main/toolbox/tools/setup_mac.sh | bash
# 可选环境变量：
#   CODERBOX_DIR=~/CoderBox   安装目录
#   BRANCH=main               拉取分支
#   CN=1                      强制国内镜像（清华 Homebrew / PyPI / npmmirror / GitHub 代理）
#   SKIP_FFMPEG=1             跳过安装 ffmpeg（再省 ~30s）
#   SKIP_WEB_BUILD=1          跳过前端首次 build
set -euo pipefail

CODERBOX_DIR="${CODERBOX_DIR:-$HOME/CoderBox}"
BRANCH="${BRANCH:-main}"
CN="${CN:-0}"
SKIP_FFMPEG="${SKIP_FFMPEG:-0}"
SKIP_WEB_BUILD="${SKIP_WEB_BUILD:-0}"
RUSTDESK_VER="1.5.5"

ARCH="$(uname -m)"
if [ "$ARCH" = "arm64" ]; then
  BREW_PREFIX="/opt/homebrew"
  RD_ARCH="aarch64"
else
  BREW_PREFIX="/usr/local"
  RD_ARCH="x86_64"
fi

log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m[提示] %s\033[0m\n' "$*"; }

echo "================================================================"
echo "  码境工具箱 (CoderBox) macOS 调试环境一键部署"
echo "  系统: $(sw_vers -productName 2>/dev/null || echo macOS) $(sw_vers -productVersion 2>/dev/null || true) (${ARCH})"
echo "  目录: ${CODERBOX_DIR} (分支: ${BRANCH})"
echo "================================================================"

# 自动探测 GitHub 连通性（必须带 --max-time，避免国内 TLS 握手卡死）
echo "正在探测网络线路…"
GH_PREFIX=""
if [ "$CN" = "0" ]; then
  if ! curl -fsSI --connect-timeout 2 --max-time 4 https://github.com >/dev/null 2>&1; then
    warn "直连 GitHub 较慢/不可达，自动启用国内镜像加速 (CN=1)"
    CN="1"
  fi
fi

if [ "$CN" = "1" ]; then
  export HOMEBREW_BREW_GIT_REMOTE="https://mirrors.tuna.tsinghua.edu.cn/git/homebrew/brew.git"
  export HOMEBREW_CORE_GIT_REMOTE="https://mirrors.tuna.tsinghua.edu.cn/git/homebrew/homebrew-core.git"
  export HOMEBREW_API_DOMAIN="https://mirrors.tuna.tsinghua.edu.cn/homebrew-bottles/api"
  export HOMEBREW_BOTTLE_DOMAIN="https://mirrors.tuna.tsinghua.edu.cn/homebrew-bottles"
  export PIP_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple"
  export NPM_CONFIG_REGISTRY="https://registry.npmmirror.com"
  for px in "https://cdn.gh-proxy.com/" "https://gh-proxy.com/" "https://edgeone.gh-proxy.com/" ""; do
    if curl -fsSI --connect-timeout 2 --max-time 5 "${px}https://raw.githubusercontent.com/littlezuicat/CoderBox/main/LICENSE" >/dev/null 2>&1; then
      GH_PREFIX="$px"
      echo "已选择 GitHub 线路: ${px:-直连}"
      break
    fi
  done
fi

# 禁止 brew 自动更新索引，1 小时云主机能省下 3~5 分钟
export HOMEBREW_NO_AUTO_UPDATE=1
export HOMEBREW_NO_INSTALL_CLEANUP=1
export HOMEBREW_NO_ENV_HINTS=1

log "[1/6] 检查基础工具与 Homebrew"
if [ -x "${BREW_PREFIX}/bin/brew" ]; then
  eval "$("${BREW_PREFIX}/bin/brew" shellenv)"
elif command -v brew >/dev/null 2>&1; then
  eval "$(brew shellenv)"
else
  warn "未检测到 Homebrew，正在静默安装…"
  if [ "$CN" = "1" ]; then
    NONINTERACTIVE=1 /bin/bash -c "$(curl -fsSL https://mirrors.tuna.tsinghua.edu.cn/git/homebrew/install.git/raw/master/install.sh || curl -fsSL "${GH_PREFIX}https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh")"
  else
    NONINTERACTIVE=1 /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  fi
  eval "$("${BREW_PREFIX}/bin/brew" shellenv)"
fi

# 写入 shell 配置，确保新开 SSH / 终端也能找到 brew / python3.11 / node
for rc in "$HOME/.zprofile" "$HOME/.zshrc"; do
  if ! grep -qs 'brew shellenv' "$rc" 2>/dev/null; then
    printf '\neval "$(%s/bin/brew shellenv)"\n' "$BREW_PREFIX" >> "$rc"
  fi
done

log "[2/6] 安装 Python 3.11、Node 及常用依赖"
PY311=""
for cand in "${BREW_PREFIX}/opt/python@3.11/bin/python3.11" "${BREW_PREFIX}/bin/python3.11" "$(command -v python3.11 2>/dev/null || true)"; do
  if [ -n "$cand" ] && [ -x "$cand" ]; then
    PY311="$cand"
    break
  fi
done
if [ -z "$PY311" ]; then
  brew install python@3.11
  PY311="${BREW_PREFIX}/opt/python@3.11/bin/python3.11"
fi
echo "Python: $("$PY311" --version)"

NEED_NODE=1
if [ "$SKIP_WEB_BUILD" = "1" ]; then
  NEED_NODE=0
elif command -v node >/dev/null 2>&1; then
  NODE_MAJOR="$(node -v | sed -E 's/^v([0-9]+).*/\1/')"
  if [ "${NODE_MAJOR:-0}" -ge 20 ]; then
    NEED_NODE=0
  fi
fi
if [ "$NEED_NODE" -eq 1 ]; then
  brew install node || brew install node@22
  if [ -d "${BREW_PREFIX}/opt/node@22/bin" ] && ! command -v node >/dev/null 2>&1; then
    export PATH="${BREW_PREFIX}/opt/node@22/bin:$PATH"
    for rc in "$HOME/.zprofile" "$HOME/.zshrc"; do
      if ! grep -qs 'opt/node@22/bin' "$rc" 2>/dev/null; then
        printf 'export PATH="%s/opt/node@22/bin:$PATH"\n' "$BREW_PREFIX" >> "$rc"
      fi
    done
  fi
fi
command -v node >/dev/null 2>&1 && echo "Node:   $(node -v)  npm: $(npm -v)" || echo "Node:   已跳过 (SKIP_WEB_BUILD=1)"

if [ "$SKIP_FFMPEG" != "1" ] && ! command -v ffmpeg >/dev/null 2>&1; then
  brew install ffmpeg
fi
command -v ffmpeg >/dev/null 2>&1 && echo "ffmpeg: $(ffmpeg -version | head -n 1)" || true

log "[3/6] 拉取 CoderBox 源码 (${CODERBOX_DIR})"
REPO_URL="${GH_PREFIX}https://github.com/littlezuicat/CoderBox.git"
if [ -d "${CODERBOX_DIR}/.git" ]; then
  git -C "$CODERBOX_DIR" fetch origin "$BRANCH"
  git -C "$CODERBOX_DIR" checkout "$BRANCH"
  git -C "$CODERBOX_DIR" pull --ff-only origin "$BRANCH" || warn "当前工作区有本地改动，已跳过 fast-forward"
else
  git clone --depth 1 --branch "$BRANCH" "$REPO_URL" "$CODERBOX_DIR"
fi

TOOLBOX="${CODERBOX_DIR}/toolbox"

log "[4/6] 配置 Python 3.11 虚拟环境与 macOS 依赖"
VENV="${TOOLBOX}/.venv"
if [ ! -x "${VENV}/bin/python" ]; then
  "$PY311" -m venv "$VENV"
fi
"${VENV}/bin/python" -m pip install --upgrade pip wheel >/dev/null
"${VENV}/bin/python" -m pip install -r "${TOOLBOX}/requirements-mac.txt" pyinstaller

log "[5/6] 安装前端依赖并构建 web/dist"
if [ "$SKIP_WEB_BUILD" != "1" ]; then
  (
    cd "${TOOLBOX}/web"
    npm ci
    npm run build
  )
else
  echo "已跳过前端构建 (SKIP_WEB_BUILD=1)"
fi

log "[6/6] 准备内置远程桌面组件 (RustDesk ${RUSTDESK_VER} · ${RD_ARCH})"
STAGE_RD="${TOOLBOX}/stage/rustdesk"
mkdir -p "$STAGE_RD"
RD_DMG_NAME="rustdesk-${RUSTDESK_VER}-${RD_ARCH}.dmg"
RD_DMG="${STAGE_RD}/${RD_DMG_NAME}"
RD_URL="${GH_PREFIX}https://github.com/rustdesk/rustdesk/releases/download/${RUSTDESK_VER}/${RD_DMG_NAME}"

if [ ! -f "$RD_DMG" ] || [ "$(stat -f%z "$RD_DMG" 2>/dev/null || echo 0)" -lt 20000000 ]; then
  DL_OK=0
  for px in "$GH_PREFIX" "https://cdn.gh-proxy.com/" "https://gh-proxy.com/" ""; do
    RD_TRY="${px}https://github.com/rustdesk/rustdesk/releases/download/${RUSTDESK_VER}/${RD_DMG_NAME}"
    echo "下载: ${RD_TRY}"
    if curl -fL -# --connect-timeout 8 --speed-time 15 --speed-limit 100000 -o "${RD_DMG}.part" "$RD_TRY"; then
      mv -f "${RD_DMG}.part" "$RD_DMG"
      DL_OK=1
      break
    fi
    rm -f "${RD_DMG}.part"
  done
  if [ "$DL_OK" -ne 1 ]; then
    echo "下载 RustDesk 失败，请检查网络后重试。" >&2
    exit 1
  fi
fi
echo "已就绪: ${RD_DMG} ($(du -h "$RD_DMG" | awk '{print $1}'))"

# 预解压一份隔离 RustDesk.app 到工具箱专用目录（不污染系统 /Applications，路径不含 Application Support 以避开 RustDesk replace 缺陷）
RD_HOME="$HOME/.local/share/MajingToolbox/rustdesk_home"
RD_APP="${RD_HOME}/RustDesk.app"
if [ ! -d "$RD_APP" ]; then
  mkdir -p "$RD_HOME"
  MNT="$(mktemp -d /tmp/coderbox-rd-mnt-XXXXXX)"
  if hdiutil attach -nobrowse -readonly -mountpoint "$MNT" "$RD_DMG" >/dev/null 2>&1; then
    if [ -d "${MNT}/RustDesk.app" ]; then
      ditto "${MNT}/RustDesk.app" "$RD_APP"
      xattr -dr com.apple.quarantine "$RD_APP" 2>/dev/null || true
      printf '%s' "$RUSTDESK_VER" > "${RD_HOME}/.rdesk_ver"
      echo "已预解压隔离客户端: ${RD_APP}"
    fi
    hdiutil detach "$MNT" -quiet 2>/dev/null || hdiutil detach "$MNT" -force -quiet 2>/dev/null || true
  fi
  rmdir "$MNT" 2>/dev/null || true
fi

LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || hostname)"

echo ""
echo "================================================================"
echo "  部署完成！常用调试命令："
echo "================================================================"
echo "  1) 启动源码真窗口调试："
echo "     ${VENV}/bin/python ${TOOLBOX}/py/main.py --portable --no-update"
echo ""
echo "  2) 打包本机架构 (${ARCH}) .app 与 .dmg："
echo "     PYTHON_BIN=${VENV}/bin/python bash ${TOOLBOX}/tools/build_mac.sh"
echo ""
echo "  3) 拉取最新调试提交："
echo "     git -C ${CODERBOX_DIR} pull --ff-only"
echo ""
echo "  4) 当前本机信息（用于 Windows SSH 联调）："
echo "     用户: $(whoami)    内网 IP: ${LAN_IP}"
echo "     SSH 状态: $(launchctl list 2>/dev/null | grep -q com.openssh.sshd && echo '已开启 (22)' || echo '未开启（可在 系统设置 -> 通用 -> 共享 -> 远程登录 开启）')"
echo ""
echo "  [注意] macOS 作为远程桌面被控端时，需在"
echo "  「系统设置 -> 隐私与安全性」中为 RustDesk / 终端 / MajingToolbox"
echo "  开启「屏幕录制」与「辅助功能」权限。"
echo "================================================================"
