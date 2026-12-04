# -*- coding: utf-8 -*-
"""日志。三档（设置 → 日志，存在设置项 log_level）：关闭 / 日志(info，打包版默认) / 调试(debug，源码版默认)。
· 日志：启动信息、SSH 连接成败、各接口返回失败、前端 JS 报错、异常堆栈。
· 调试：再加上每个前端→后端的接口调用（参数、耗时、结果）、paramiko 的握手细节。
源码版写 toolbox\\logs\\debug.log；打包版写 %APPDATA%\\MajingToolbox\\app.log（单个 3MB，留 2 份旧的）。
密码、令牌之类的字段一律写成 ***，不会进日志；上传时（core/logupload.py）还会再过一遍打码。"""
import functools
import inspect
import json
import logging
import logging.handlers
import os
import sys
import time

_SECRET = ("password", "passwd", "token", "secret", "pw")
_SKIP = {"term_input", "term_resize", "log_js", "busy_text"}            # 太吵的接口不记
_started = False


def is_source():
    return not getattr(sys, "frozen", False)


def log_path():
    if is_source():
        here = os.path.dirname(os.path.abspath(__file__))
        d = os.path.abspath(os.path.join(here, "..", "..", "logs"))
        name = "debug.log"
    else:
        d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "MajingToolbox")
        name = "app.log"
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, name)


LEVELS = {"off": None, "info": logging.INFO, "debug": logging.DEBUG}
_handler = None


def current_level():
    """设置里选的档位；没选过：源码版 debug，打包版 info。"""
    try:
        from majing.settings import settings
        v = settings.get("log_level")
    except Exception:                                              # noqa: BLE001
        v = None
    return v if v in LEVELS else ("debug" if is_source() else "info")


def apply_level(v):
    """立即生效（不用重启）：关闭 = 什么都不写；日志 = INFO；调试 = DEBUG（并带上 paramiko 的握手细节）。"""
    if v not in LEVELS:
        v = "info"
    lvl = LEVELS[v]
    root = logging.getLogger("majing")
    pm = logging.getLogger("paramiko")
    if lvl is None:
        root.setLevel(logging.CRITICAL + 10)
        pm.setLevel(logging.CRITICAL + 10)
    else:
        root.setLevel(lvl)
        pm.setLevel(logging.INFO if v == "debug" else logging.ERROR)
    if _handler is not None:
        if v == "debug":
            if _handler not in pm.handlers:
                pm.addHandler(_handler)
        elif _handler in pm.handlers:
            pm.removeHandler(_handler)


def setup():
    global _started, _handler
    if _started:
        return
    _started = True
    root = logging.getLogger("majing")
    try:
        h = logging.handlers.RotatingFileHandler(log_path(), maxBytes=5_000_000 if is_source() else 3_000_000, backupCount=4 if is_source() else 2, encoding="utf-8")
    except OSError:
        return
    h.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d %(levelname)-5s [%(threadName)s] %(name)s: %(message)s", "%m-%d %H:%M:%S"))
    _handler = h
    root.addHandler(h)
    root.propagate = False
    lv = current_level()
    apply_level(lv)
    try:
        from majing import APP_VERSION
    except Exception:                                              # noqa: BLE001
        APP_VERSION = "?"
    root.info("==== 启动 v%s pid=%s %s python=%s 日志档位=%s ====", APP_VERSION, os.getpid(), "源码版" if is_source() else "打包版", sys.version.split()[0], lv)


def clean(v, depth=0):
    """把参数/结果变成适合写日志的样子：藏掉密码，截断长字符串和长列表。"""
    if depth > 4:
        return "…"
    if isinstance(v, dict):
        return {k: ("***" if any(s in str(k).lower() for s in _SECRET) and isinstance(v[k], str) and v[k] else clean(v[k], depth + 1)) for k in list(v)[:40]}
    if isinstance(v, (list, tuple)):
        out = [clean(x, depth + 1) for x in list(v)[:12]]
        if len(v) > 12:
            out.append("…共%d项" % len(v))
        return out
    if isinstance(v, str):
        return v if len(v) <= 300 else v[:300] + "…(%d字)" % len(v)
    return v


def _fmt(v):
    try:
        return json.dumps(clean(v), ensure_ascii=False, default=str)
    except Exception:
        return repr(v)[:300]


def wrap_api(api):
    """给 Api 实例的所有公开方法套上日志：调试档记每次调用；任何档位下，返回 ok:false 和抛异常都会记（关闭档除外）。"""
    lg = logging.getLogger("majing.api")
    for name, fn in inspect.getmembers(api, inspect.ismethod):
        if name.startswith("_") or name in _SKIP:
            continue

        def make(name, fn):
            @functools.wraps(fn)
            def w(*a, **k):
                t0 = time.time()
                dbg = lg.isEnabledFor(logging.DEBUG)
                if dbg:
                    lg.debug("→ %s(%s)", name, ", ".join([_fmt(x) for x in a] + ["%s=%s" % (kk, _fmt(vv)) for kk, vv in k.items()]))
                try:
                    r = fn(*a, **k)
                except Exception:
                    lg.exception("✗ %s 抛出异常（%.0f ms）", name, (time.time() - t0) * 1000)
                    raise
                bad = isinstance(r, dict) and r.get("ok") is False
                if bad:
                    lg.warning("← %s %.0f ms %s", name, (time.time() - t0) * 1000, _fmt(r))
                elif dbg:
                    lg.debug("← %s %.0f ms %s", name, (time.time() - t0) * 1000, _fmt(r)[:400])
                return r
            return w
        setattr(api, name, make(name, fn))
