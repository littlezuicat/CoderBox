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

_SECRET = ("password", "passwd", "token", "secret", "pw", "api_key", "apikey", "cookie")
_BODY = {"text", "data", "data_b64", "b64"}      # 文件内容、剪贴板：只记长度
# 2.1.84 及以前按位置传的密码、剪贴板和文件内容会原样进日志，旧日志里的要抹掉
_OLD_CALL = re.compile(r"(→ \w*(?:password|login|account|vault|token|secret|connect_share|clip_set|write_file)\w*\().*")
_OLD_RET = re.compile(r"(← (?:clip_|ssh_read|ssh_tail|ssh_search|ssh_password)\w* \d+ ms ).*")
_SKIP = {"term_input", "term_resize", "log_js", "busy_text", "ssh_check", "gpu_sample_now", "wall_tick"}            # 太吵的接口不记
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


def scrub_old():
    """把旧日志里留下的密码和内容抹掉，成功一次就不再做。"""
    from majing.settings import settings
    if settings.get("log_scrubbed"):
        return
    base, ok = log_path(), True
    for p in [base] + [base + ".%d" % i for i in range(1, 6)]:
        try:
            with open(p, encoding="utf-8", errors="replace", newline="") as f:
                old = f.read()
            new = _OLD_RET.sub(r"\1…", _OLD_CALL.sub(r"\1…)", old))
            if new != old:
                with open(p + ".tmp", "w", encoding="utf-8", newline="") as f:
                    f.write(new)
                os.replace(p + ".tmp", p)
        except FileNotFoundError:
            continue
        except OSError:                                            # 另一个工具箱正开着它：下次启动再来
            ok = False
    if ok:
        settings.set("log_scrubbed", True)


def setup():
    global _started, _handler
    if _started:
        return
    _started = True
    root = logging.getLogger("majing")
    try:
        scrub_old()
    except Exception:                                              # noqa: BLE001
        pass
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


def _hide(key, v, body):
    """按名字看要不要藏：密码写成 ***，文件和剪贴板的内容只留长度。不用藏就返回 None。"""
    key = str(key).lower()
    if v and isinstance(v, (str, bytes)):
        if any(s in key for s in _SECRET):
            return "***"
        if body and key in _BODY:
            return "（%d字）" % len(v)
    return None


def clean(v, depth=0, body=False):
    """把参数/结果变成适合写日志的样子：藏掉密码（body 时还有文件、剪贴板的内容），截断长字符串和长列表。"""
    if depth > 4:
        return "…"
    if isinstance(v, dict):
        return {k: _hide(k, v[k], body) or clean(v[k], depth + 1, body) for k in list(v)[:40]}
    if isinstance(v, (list, tuple)):
        out = [clean(x, depth + 1, body) for x in list(v)[:12]]
        if len(v) > 12:
            out.append("…共%d项" % len(v))
        return out
    if isinstance(v, str):
        return v if len(v) <= 300 else v[:300] + "…(%d字)" % len(v)
    return v


def _fmt(v, body=False):
    try:
        return json.dumps(clean(v, body=body), ensure_ascii=False, default=str)
    except Exception:
        return repr(v)[:300]


def _fmt_args(names, a, k):
    """前端按位置传参，得对上参数名才知道哪个是密码。settings_set("某某密码", 值) 这种看第一个参数。"""
    pairs = list(zip(names + [""] * len(a), a)) + list(k.items())
    if len(pairs) > 1 and pairs[0][0] == "key" and pairs[1][0] == "value":
        pairs[1] = (str(pairs[0][1]), pairs[1][1])
    return ", ".join(["%s%s" % (n + "=" if i >= len(a) else "", _hide(n, v, True) or _fmt(v, True)) for i, (n, v) in enumerate(pairs)])


def wrap_api(api):
    """给 Api 实例的所有公开方法套上日志：调试档记每次调用；任何档位下，返回 ok:false 和抛异常都会记（关闭档除外）。"""
    lg = logging.getLogger("majing.api")
    for name, fn in inspect.getmembers(api, inspect.ismethod):
        if name.startswith(("_", "host_share_")) or name in _SKIP:  # 分享码和预览数据不能进日志
            continue

        def make(name, fn):
            names, body = list(inspect.signature(fn).parameters), name.startswith(("ssh_", "clip_"))

            @functools.wraps(fn)
            def w(*a, **k):
                t0 = time.time()
                dbg = lg.isEnabledFor(logging.DEBUG)
                if dbg:
                    lg.debug("→ %s(%s)", name, _fmt_args(names, a, k))
                try:
                    r = fn(*a, **k)
                except Exception:
                    lg.exception("✗ %s 抛出异常（%.0f ms）", name, (time.time() - t0) * 1000)
                    raise
                bad = isinstance(r, dict) and r.get("ok") is False and r.get("error") != ""     # 空的 error 是“没找到”，不算出错
                if bad:
                    lg.warning("← %s %.0f ms %s", name, (time.time() - t0) * 1000, _fmt(r, body))
                elif dbg:
                    lg.debug("← %s %.0f ms %s", name, (time.time() - t0) * 1000, _fmt(r, body)[:400])
                return r
            return w
        setattr(api, name, make(name, fn))
