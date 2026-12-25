# -*- coding: utf-8 -*-
"""日志。开关保存在 log_level：off 关闭，debug 记录调试日志。
调试日志记录启动、连接、错误、接口调用及 paramiko 握手细节。
源码版写 toolbox\\logs\\debug.log；打包版写 %APPDATA%\\MajingToolbox\\app.log（单个 3MB，留 2 份旧的）。
密码、令牌之类的字段一律写成 ***，不会进日志；存出来发给开发者时（core/logsave.py）还会再过一遍打码。"""
import functools
import inspect
import json
import logging
import logging.handlers
import os
import re
import sys
import time

_SECRET = ("password", "passwd", "token", "secret", "pw")
_SKIP = {"term_input", "term_resize", "log_js", "busy_text", "ssh_check", "gpu_sample_now"}            # 太吵的接口不记
_started = False


def is_source():
    return not getattr(sys, "frozen", False)


def log_path():
    if is_source():
        here = os.path.dirname(os.path.abspath(__file__))
        d = os.path.abspath(os.path.join(here, "..", "..", "logs"))
        name = "debug.log"
    else:
        d = os.path.join(os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config"), "MajingToolbox")
        name = "app.log"
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, name)


class _QuietParamiko(logging.Filter):
    """paramiko 每次握手失败都把整个调用栈一行一条地按 ERROR 打出来，两小时就能刷掉一整份日志。
    失败的原因 majing.ssh 自己会记（带第几次、是否经跳板），这里只留 paramiko 的首行，同一句话 10 分钟内只记一次。"""
    _NOISE = re.compile(r"^\s*$|^\s|^Traceback |^During handling |^The above exception |^[\w.]*(?:Error|Exception|EOFError|timeout)\b(?::|$)")

    def __init__(self):
        super().__init__()
        self._seen = {}

    def filter(self, record):
        if not record.name.startswith("paramiko") or record.levelno < logging.ERROR:
            return True
        msg = record.getMessage()
        if self._NOISE.match(msg):
            return False
        now = time.time()
        if now - self._seen.get(msg, 0) < 600:
            return False
        if len(self._seen) > 200:
            self._seen.clear()
        self._seen[msg] = now
        return True


LEVELS = {"off": None, "debug": logging.DEBUG}
_handler = None


def normalize_level(value):
    """兼容旧版的 info 设置。"""
    return "debug" if value == "info" else value


def current_level():
    """返回生效的档位。源码版默认调试，打包版默认关闭。"""
    try:
        from majing.settings import settings
        v = normalize_level(settings.get("log_level"))
    except Exception:                                              # noqa: BLE001
        v = None
    return v if v in ("off", "debug") else ("debug" if is_source() else "off")


def apply_level(v):
    """立即启用调试日志或关闭日志。"""
    enabled = normalize_level(v) == "debug"
    root = logging.getLogger("majing")
    pm = logging.getLogger("paramiko")
    root.setLevel(logging.DEBUG if enabled else logging.CRITICAL + 10)
    pm.setLevel(logging.INFO if enabled else logging.CRITICAL + 10)
    if _handler is not None:
        if enabled:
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
    h.addFilter(_QuietParamiko())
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
        if name.startswith(("_", "host_share_")) or name in _SKIP:  # 分享码和预览数据不能进日志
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
