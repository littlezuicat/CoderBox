# -*- coding: utf-8 -*-
"""把最近的日志抹掉密码后存成一个文本文件（设置 → 日志），由用户自己发给开发者，用来排查“等一会儿/重启就好了”这类说不清的问题。
日志里可能有主机地址、用户名、本机路径；密码/令牌/私钥内容不会写进日志，这里还会按关键字再抹一遍。"""
import glob
import logging
import os
import platform
import re
import sys
import time

from majing import log as mlog

log = logging.getLogger("majing.logsave")

START_CHARS = 2_000_000           # 只取最近这么多
_SECRET_KV = re.compile(r"""(?ix)\b(password|passwd|pwd|token|secret|api[_-]?key|authorization|cookie|csrf)\b(["']?\s*[:=]\s*["']?)([^\s"',;}]{3,})""")
_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)


def scrub(text):
    text = re.sub(r"MJ1-[A-Za-z0-9_-]{43}", "[分享码已抹去]", text)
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
    """最近的日志（已打码）。note：用户附的一句话，写在日志开头。"""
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
    return head + scrub(body)


def save(app_version, folder, note=""):
    """存一份给开发者看的日志到 folder。返回 {ok, path?, chars?, error?}。"""
    if not _files():
        return {"ok": False, "error": "还没有日志。"}
    try:
        text = collect(app_version, note)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "码境工具箱日志-%s.txt" % time.strftime("%Y%m%d-%H%M%S"))
        with open(path, "wb") as f:
            f.write(text.encode("utf-8"))
    except OSError as e:
        return {"ok": False, "error": "保存日志失败：%s" % e}
    log.info("日志已保存：%d 字符", len(text))
    return {"ok": True, "path": path, "chars": len(text)}
