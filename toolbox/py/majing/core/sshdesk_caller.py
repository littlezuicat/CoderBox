# -*- coding: utf-8 -*-
"""告诉对方是谁在控制它：身份、头像、防回环登记。"""
import base64
import json
import re
import time

from majing.core import myname
from majing.core.sshconn import _run


_CALLER_AVATAR_CACHE = {"ts": 0.0, "url": "", "b64": "", "size": 0}


def _check_remote_loopback_file(c, os_name, my_ident):
    """快速读取远端主机的 rdesk_outbound.json，判断远端主机当前是否正在远程控制本机（防止经过独立 Agent 或 OpenSSH 绕过回环拦截）。"""
    from majing.core import rdesk
    try:
        if os_name == "Windows" or os_name.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
            cmd = (
                'if exist "%LOCALAPPDATA%\\MajingToolbox\\rdesk_outbound.json" ('
                'type "%LOCALAPPDATA%\\MajingToolbox\\rdesk_outbound.json"'
                ')'
            )
            _rc, out, _er = _run(c, cmd, timeout=4)
        elif os_name == "Darwin":
            cmd = 'P="$HOME/Library/Application Support/MajingToolbox/rdesk_outbound.json"; [ -f "$P" ] && cat "$P"'
            _rc, out, _er = _run(c, cmd, timeout=4)
        else:
            cmd = 'P="$HOME/.local/share/MajingToolbox/rdesk_outbound.json"; [ -f "$P" ] && cat "$P"'
            _rc, out, _er = _run(c, cmd, timeout=4)
        raw = (out or "").strip()
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            return None
        doc = json.loads(m.group(0))
        return rdesk.check_remote_outbound_doc(doc, my_ident=my_ident)
    except Exception:                                        # noqa: BLE001
        return None


def _write_remote_win_incoming(c, my_ident, chain):
    """给走独立 Agent 的 Windows 被控端同步写入 rdesk_incoming.json（用于被控端打开工具箱时立刻识别上游控制链）。"""
    try:
        payload = json.dumps({
            "chain": list(chain or []),
            "lan_ips": list(my_ident.get("lan_ips") or []),
            "rd_ids": [my_ident["rd_id"]] if my_ident.get("rd_id") else [],
            "hostnames": [my_ident["hostname"]] if my_ident.get("hostname") else [],
            "ts": time.time(),
        }, separators=(",", ":"))
        b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
        ps = (
            "$d = Join-Path $env:LOCALAPPDATA 'MajingToolbox'; "
            "New-Item -ItemType Directory -Force -Path $d | Out-Null; "
            "$b = [System.Convert]::FromBase64String('%s'); "
            "[IO.File]::WriteAllBytes((Join-Path $d 'rdesk_incoming.json'), $b)"
        ) % b64
        enc = base64.b64encode(ps.encode("utf-16-le")).decode("ascii")
        _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc, timeout=6)
    except Exception:                                        # noqa: BLE001
        pass


def _local_caller_identity():
    """本机显示给别人看的名字，供被控端右下角控制悬浮栏展示。返回 (名字, 头像)，头像现在总是空的（用首字母）。"""
    return myname.get(), ""


def _local_caller_avatar_rgb(avatar_url, size=0):
    """预先在本机下载并渲染圆形抗锯齿头像（默认 128×128 RGB24，约 48 KB，被控端按自己的缩放下采样才清晰），
    随 /prep 直接发给远端轻量组件，即使远端断网也能显示真实头像。"""
    url = str(avatar_url or "").strip()
    if not url:
        return "", 0
    from majing.core import rdesk_hud
    size = int(size or rdesk_hud.AVATAR_SEND_SIZE)
    now = time.time()
    if (_CALLER_AVATAR_CACHE["url"] == url and _CALLER_AVATAR_CACHE.get("want") == size
            and now - _CALLER_AVATAR_CACHE["ts"] < 1800.0):
        return _CALLER_AVATAR_CACHE["b64"], _CALLER_AVATAR_CACHE["size"]
    try:
        from majing.core import rdesk_hud
        raw = rdesk_hud.fetch_avatar_bytes(url)
        if raw:
            rgb = rdesk_hud.build_circle_rgb(raw, size=size)
            if rgb:
                b64 = base64.b64encode(rgb).decode("ascii")
                _CALLER_AVATAR_CACHE.update({"ts": now, "url": url, "b64": b64, "size": size, "want": size})
                return b64, size
    except Exception:                                        # noqa: BLE001
        pass
    _CALLER_AVATAR_CACHE.update({"ts": now, "url": url, "b64": "", "size": 0, "want": size})
    return "", 0
