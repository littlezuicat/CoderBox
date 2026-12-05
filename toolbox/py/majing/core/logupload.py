# -*- coding: utf-8 -*-
"""把本机日志打包上传到码境服务器（设置 → 日志 → 上传日志），用来排查“等一会儿/重启就好了”这类说不清的问题。
只在用户点按钮时上传，不会在后台偷偷发。流程：取最近的日志（最多约 2MB 文本）→ 再打码一遍 → 加一个说明头 → gzip → base64 →
POST /api/toolbox/log（需要登录码境账号；服务器侧接口见 deploy/account-api/patch_logs.py）。
日志里可能有主机地址、用户名、本机路径；密码/令牌/私钥内容不会写进日志，这里还会按关键字再抹一遍。"""
import base64
import glob
import gzip
import logging
import os
import platform
import re
import sys
import time

from majing import log as mlog

log = logging.getLogger("majing.logupload")

MAX_B64 = 190_000                 # 服务器默认的请求体上限约 220KB，留点余量
START_CHARS = 2_000_000           # 先取最近这么多字符，压不下去再逐步减少
_SECRET_KV = re.compile(r"""(?ix)\b(password|passwd|pwd|token|secret|api[_-]?key|authorization|cookie|csrf)\b(["']?\s*[:=]\s*["']?)([^\s"',;}]{3,})""")
_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)


def scrub(text):
    text = _PEM.sub("[私钥已抹去]", text)
    return _SECRET_KV.sub(lambda m: m.group(1) + m.group(2) + "***", text)


def _files():
    """日志文件，旧→新：app.log.2, app.log.1, app.log（或源码版的 debug.log 系列）。"""
    base = mlog.log_path()
    older = sorted(glob.glob(base + ".*"), key=lambda p: -int(p.rsplit(".", 1)[-1]) if p.rsplit(".", 1)[-1].isdigit() else 0)
    return [p for p in older + [base] if os.path.isfile(p)]


def size():
    return sum(os.path.getsize(p) for p in _files())


def _tail(path, nbytes):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        n = f.tell()
        f.seek(max(0, n - nbytes))
        return f.read().decode("utf-8", "replace")


def collect(app_version, note=""):
    """返回 (gzip 字节, 文本字符数, 说明)。note：用户附的一句话，写在日志开头。"""
    parts = []
    need = START_CHARS
    for p in reversed(_files()):                       # 从最新的开始拿，够了就停
        t = _tail(p, need)
        parts.append(t)
        need -= len(t.encode("utf-8", "ignore"))
        if need <= 0:
            break
    body = "".join(reversed(parts))
    head = "# 码境工具箱日志 v%s · 档位 %s · %s · python %s · Windows %s · %s\n" % (
        app_version, mlog.current_level(), "源码版" if mlog.is_source() else "打包版", sys.version.split()[0], platform.version(), time.strftime("%Y-%m-%d %H:%M:%S"))
    note = " ".join(str(note or "").split())[:300]
    if note:
        head += "# 用户说明：%s\n" % scrub(note)
    text = head + scrub(body)
    while True:
        gz = gzip.compress(text.encode("utf-8"), 9)
        if len(base64.b64encode(gz)) <= MAX_B64 or len(text) < 20_000:
            break
        text = head + text[int(len(text) * 0.35):]      # 压完还太大：砍掉最旧的 35% 再试
    return gz, len(text), head.strip()


def upload(app_version, note=""):
    """上传。返回 {ok, id?, chars?, error?, code?}。"""
    from majing.core import account
    if not _files():
        return {"ok": False, "error": "还没有日志可上传。"}
    try:
        gz, chars, head = collect(app_version, note)
    except OSError as e:
        return {"ok": False, "error": "读日志失败：%s" % e}
    payload = {"version": app_version, "level": mlog.current_level(), "chars": chars, "note": head[:300], "log_gz_b64": base64.b64encode(gz).decode("ascii")}
    r = account._call("POST", "/api/toolbox/log", app_version, payload, timeout=60)
    if r.get("ok"):
        log.info("日志已上传：%d 字符，压缩后 %d 字节，编号 %s", chars, len(gz), r.get("id"))
        return {"ok": True, "id": r.get("id", ""), "chars": chars}
    code = r.get("code")
    err = r.get("error") or "上传失败。"
    if code == "unsupported":
        err = "服务器还没开通日志接收功能。"
    elif code == "unbound":
        err = "请先在设置里登录码境账号，再上传日志。"
    log.warning("日志上传失败：%s %s", code, err)
    return {"ok": False, "error": err, "code": code}
