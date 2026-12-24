# -*- coding: utf-8 -*-
"""盯着文件树里展开的文件夹、编辑器里开着的文件，服务器上一有变化就告诉界面。

有小助手的主机由它在服务器上每秒看一眼修改时间，变了才把新内容推过来，平时没有流量；没有小助手的（Windows、没 python3）由这里隔几秒
列一次。界面每 20 秒来报一次到，不来了（切走、最小化、关掉）就停。只用现成的连接，断了就等着，绝不为这个去新建连接。
"""
import logging
import posixpath
import threading
import time

from majing.core import sshagent, sshfs, sshpool

log = logging.getLogger("majing.ssh")
LEASE = 50                     # 这么久没来报到就不盯了
POLL = 4                       # 没有小助手时多久列一次
_W, _LOCK = {}, threading.Lock()


def _live(alias):
    c = (sshpool._POOL.get(alias) or (None,))[0]
    t = c.get_transport() if c is not None else None
    return c if t is not None and t.is_active() else None


def watch(alias, dirs=None, files=None):
    """dirs / files 为 None 表示这一项不变。两样都空就停。"""
    with _LOCK:
        w = _W.get(alias)
        if w is None:
            if not dirs and not files:
                return
            w = _W[alias] = {"d": [], "f": [], "ev": threading.Event()}
            threading.Thread(target=_loop, args=(alias, w), daemon=True).start()
        if dirs is not None:
            w["d"] = [d for d in dirs if isinstance(d, str) and d.startswith("/")][:200]
        if files is not None:
            w["f"] = [f for f in files if isinstance(f, str) and f.startswith("/")][:40]
        w["ts"] = time.time()
        w["ev"].set()


def _loop(alias, w):
    armed, old = None, {}
    while True:
        w["ev"].clear()
        with _LOCK:
            d, f = w["d"], w["f"]
            if not (d or f) or time.time() - w["ts"] > LEASE:
                if armed and not armed[0].dead:
                    armed[0].call("watch", ds=[], fs=[])
                _W.pop(alias, None)
                return
        c = _live(alias)
        ag = sshagent.of(c)
        if ag:
            if armed is None or armed[0] is not ag or armed[1] != (d, f) or time.time() - armed[2] > 25:
                armed = (ag, (d, f), time.time()) if ag.call("watch", ds=d, fs=f) else None
            old = {}
        elif c is not None:
            try:
                old = _poll(alias, d, f, old)
            except Exception as e:                               # noqa: BLE001
                log.debug("%s 看文件变化没成：%s", alias, e)
        w["ev"].wait(POLL)


def _poll(alias, dirs, files, old):
    new, gone, chg = {}, [], []
    for d in list(dict.fromkeys(dirs[:12] + [posixpath.dirname(f) for f in files[:12]])):
        if _live(alias) is None:
            return old
        r = sshfs.fs_list(alias, d)
        if r.get("ok"):
            new[d] = r["entries"]
        elif not r.get("conn") and r.get("error") == "目录不存在。":
            gone.append(d)
    if sshagent.on_sub:
        sub = {d: e for d, e in new.items() if d in dirs and d in old and old[d] != e}
        if sub:
            sshagent.on_sub(alias, sub)
    was, lost = old.get("", set()), set()                       # 没了的文件记在 "" 下面，只在变的那一次报
    for f in files[:12]:
        d, n = posixpath.split(f)
        a, b = (next(((e["mtime"], e["size"]) for e in x.get(d, ()) if e["name"] == n), None) for x in (old, new))
        if b and ((a and a != b) or f in was):
            chg.append([f, *b])
        elif not b and (d in new or d in gone):              # 文件夹读到了、里面没有它，或者文件夹整个没了
            lost.add(f)
        elif f in was:
            lost.add(f)
    chg += [[f, 0, -1] for f in sorted(lost - was)]
    if (chg or gone) and sshagent.on_change:
        sshagent.on_change(alias, chg, gone)
    return {"": lost, **new, **{d: old[d] for d in dirs if d not in new and d not in gone and d in old}}
