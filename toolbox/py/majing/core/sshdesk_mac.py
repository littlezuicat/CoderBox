# -*- coding: utf-8 -*-
"""macOS 被控端：装 RustDesk、画悬浮栏。"""
import base64
import json
import shlex
import time

from . import sshdesk_caller
from majing.core.sshconn import _run_stdin


def _launch_mac_rdesk_hud(c, caller_name, caller_avatar):
    """在远端 macOS 图形会话后台拉起码境原生 Cocoa 悬浮控制栏并隐藏 RustDesk 原生 --cm 弹窗（纯系统自带 sh + base64 + osascript，无需 Xcode/Python）。"""
    try:
        from majing.core import rdesk_hud
        av_b64, av_sz = sshdesk_caller._local_caller_avatar_rgb(caller_avatar)
        bmp_b64 = ""
        if av_b64 and av_sz > 0:
            try:
                bmp = rdesk_hud.rgb_to_bmp_bytes(base64.b64decode(av_b64), av_sz)
                if bmp:
                    bmp_b64 = base64.b64encode(bmp).decode("ascii")
            except Exception:                                # noqa: BLE001
                bmp_b64 = ""
        brand_b64 = rdesk_hud.brand_logo_png_b64()
        info_b64 = base64.b64encode(json.dumps({
            "name": str(caller_name or "码境用户").strip() or "码境用户",
            "ts": time.time(),
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).decode("ascii")
        script_b64 = base64.b64encode(rdesk_hud.MAC_HUD_SCRIPT.encode("utf-8")).decode("ascii")
        tag = "// MAJING_MAC_HUD_VER=" + str(rdesk_hud.MAC_HUD_VER)
        sh = (
            "set -e; "
            "CD=\"$HOME/.cache\"; /bin/mkdir -p \"$CD\"; "
            "IP=\"$CD/majing_rdesk_hud.json\"; BP=\"$CD/majing_rdesk_hud.bmp\"; BRP=\"$CD/majing_rdesk_brand.png\"; SP=\"$CD/majing_rdesk_hud.js\"; PP=\"$CD/majing_rdesk_hud.pid\"; "
            "printf '%s' %s | /usr/bin/base64 -D > \"$IP.tmp\" && /bin/mv -f \"$IP.tmp\" \"$IP\"; "
            "if [ -n %s ]; then printf '%s' %s | /usr/bin/base64 -D > \"$BP.tmp\" && /bin/mv -f \"$BP.tmp\" \"$BP\"; fi; "
            "if [ -n %s ]; then printf '%s' %s | /usr/bin/base64 -D > \"$BRP.tmp\" && /bin/mv -f \"$BRP.tmp\" \"$BRP\"; fi; "
            "NEED=1; if [ -f \"$SP\" ] && /usr/bin/grep -qF %s \"$SP\" 2>/dev/null; then NEED=0; fi; "
            "if [ \"$NEED\" = \"1\" ]; then printf '%s' %s | /usr/bin/base64 -D > \"$SP.tmp\" && /bin/mv -f \"$SP.tmp\" \"$SP\"; fi; "
            "ALIVE=0; if [ \"$NEED\" = \"0\" ] && [ -f \"$PP\" ]; then PID=$(/bin/cat \"$PP\" 2>/dev/null || true); [ -n \"$PID\" ] && /bin/kill -0 \"$PID\" 2>/dev/null && ALIVE=1; fi; "
            "if [ \"$ALIVE\" = \"0\" ]; then "
            "  UIDN=$(/usr/bin/id -u); "
            "  if /bin/launchctl print \"gui/$UIDN\" >/dev/null 2>&1; then "
            "    /usr/bin/nohup /bin/launchctl asuser \"$UIDN\" /usr/bin/osascript -l JavaScript \"$SP\" </dev/null >/dev/null 2>&1 & "
            "  else "
            "    /usr/bin/nohup /usr/bin/osascript -l JavaScript \"$SP\" </dev/null >/dev/null 2>&1 & "
            "  fi; "
            "fi"
        ) % (
            shlex.quote(info_b64),
            shlex.quote(bmp_b64), shlex.quote(bmp_b64),
            shlex.quote(brand_b64), shlex.quote(brand_b64),
            shlex.quote(tag),
            shlex.quote(script_b64),
        )
        _run_stdin(c, "/bin/sh -s", sh.encode("utf-8"), timeout=10)
    except Exception:                                        # noqa: BLE001
        pass


_MAC_APP_FIND = """
for app in "$HOME/Applications/MajingToolbox.app" /Applications/MajingToolbox.app; do
    if [ -x "$app/Contents/MacOS/MajingToolbox" ]; then
        printf '%s\\n' "$app"
        break
    fi
done
"""
_MAC_INSTALL = """
set -eu
umask 077
dest="$HOME/Applications/MajingToolbox.app"
mkdir -p "$HOME/Applications"
stage=$(/usr/bin/mktemp -d "$HOME/Applications/.coderbox-install.XXXXXXXX")
mounted=
cleanup() {
    if [ -n "$mounted" ]; then
        /usr/bin/hdiutil detach "$stage/mount" -quiet || return
    fi
    /bin/rm -f "$stage/setup.dmg"
    /bin/rmdir "$stage/mount" "$stage" 2>/dev/null || true
}
trap cleanup EXIT
/usr/bin/curl --proto '=https' -fLsS --connect-timeout 15 --max-time 220 -o "$stage/setup.dmg" "$1"
printf '%s  %s\\n' "$2" "$stage/setup.dmg" | /usr/bin/shasum -a 256 -c - >&2
mkdir "$stage/mount"
/usr/bin/hdiutil attach "$stage/setup.dmg" -readonly -nobrowse -quiet -mountpoint "$stage/mount"
mounted=yes
app="$stage/mount/MajingToolbox.app"
test -x "$app/Contents/MacOS/MajingToolbox"
/usr/bin/ditto "$app" "$stage/MajingToolbox.app"
if [ ! -e "$dest" ]; then
    /bin/mv "$stage/MajingToolbox.app" "$dest"
fi
test -x "$dest/Contents/MacOS/MajingToolbox"
"""
