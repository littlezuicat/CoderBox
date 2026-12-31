# -*- coding: utf-8 -*-
"""看着每条 SSH 连接：发出去的东西没有回音就问一句，还没回音就关掉，让用它的地方马上重连。

只靠系统发现不了断线：本机开着 Clash 这类虚拟网卡时，它会替对方应答 TCP，换网、睡眠之后老连接一直“好好的”，
列目录、终端就永远等下去；paramiko 自己的 set_keepalive 只管发、不看有没有回。
收到对方任何数据都算活着，所以传大文件、跑长命令不会被误关。"""
import logging
import threading
import time

import paramiko

log = logging.getLogger("majing.ssh")

TICK = 1
IDLE = 20                                 # 这么久没动静就问一次（也起到保活的作用）
WAIT = 2.5                                # 发了东西这么久还没回音，不等到 IDLE，马上问
GRACE = 8                                 # 问了之后最多再等这么久
GRACE_TERM = 30                           # 终端里可能跑着程序，断了就没了：多等一会儿，网络抖一下不算断

_LOCK = threading.Lock()
_ALL = {}                                 # id(transport) -> _Link
_RUN = [False]
_FRESH = {}                               # 名字 -> 最近一次新连通的时间
_ANSWERS = set()                          # 回答过问话的服务器版本：下次连同样的就不用先摸底


class Client(paramiko.SSHClient):
    """关掉以后还留着 transport。paramiko 原来的 close() 会把它置空，别的线程正要用这条连接时就报
    “'NoneType' object has no attribute …”，认不出是断线，也就不会重连重试。"""

    def close(self):
        t = self._transport
        super().close()
        self._transport = t


class _Link:
    def __init__(self, t, name, grace, now):
        self.t, self.name, self.grace = t, name, grace
        self.n_in = self.n_out = -1
        self.at = now                     # 最近一次收到东西
        self.sent = 0.0                   # 收到之后又发了东西的时间
        self.asked = 0.0
        self.ev = threading.Event()       # 第一次问话有没有答复
        self.ver = str(getattr(t, "remote_version", "") or "")
        self.answers = True if self.ver in _ANSWERS else None      # 它答不答这种问话：None 还没问过。个别服务器不答，那就不能凭没回音断定它断了


def _counts(t):
    p = t.packetizer
    return p._Packetizer__sequence_number_in, p._Packetizer__sequence_number_out


def _ask(t, ev=None):
    if ev is not None:
        t.completion_event = ev                              # paramiko 收到这类问话的答复时会点亮它
    m = paramiko.Message()
    m.add_byte(paramiko.common.cMSG_GLOBAL_REQUEST)
    m.add_string("keepalive@openssh.com")
    m.add_boolean(True)
    try:
        t._send_user_message(m)
    except Exception:                                        # noqa: BLE001
        pass


def _spawn(fn, *a):                                          # 死连接上发送、关闭都可能卡住，不能耽误别的连接
    threading.Thread(target=fn, args=a, daemon=True).start()


def _close(t):
    try:
        t.close()
    except Exception:                                        # noqa: BLE001
        pass


def step(k, now):
    """看一眼这条连接。返回 False 表示不用再看了。"""
    if not k.t.is_active():
        return False
    n_in, n_out = _counts(k.t)
    if n_in != k.n_in:
        if k.answers is None and k.ev.is_set():
            k.answers = True
            _ANSWERS.add(k.ver)
        waiting = k.asked if k.answers is None else 0.0      # 第一次问话还没答：别的数据不算数，接着等
        # 同一秒里又收又发：分不清发的那条是不是在回音之后，当它还没有回音。收到的是我们自己问话的答复就不算，不然会一直问下去
        sent = now if n_out != k.n_out and not k.asked else 0.0
        k.n_in, k.n_out, k.at, k.sent, k.asked = n_in, n_out, now, sent, waiting
        if k.answers is not None:
            return True
    if k.asked:
        new = _FRESH.get(k.name, 0)
        if now - k.asked > k.grace or (now - k.asked > GRACE and new > k.asked and now - new > 2):       # 同一地址新开的都通了，老的还没回音：不用再等
            if k.answers:
                log.info("%s 没有回应（%.0f 秒），断开重连", k.name, now - k.at)
                _spawn(_close, k.t)
                return False
            k.answers, k.asked, k.at, k.sent, k.n_out = False, 0.0, now, 0.0, n_out
        return True
    if n_out != k.n_out and not k.sent:
        k.sent = now
    if k.answers is None or now - k.at > IDLE or (k.answers and k.sent and now - k.sent > WAIT):
        k.asked = now
        _spawn(_ask, k.t, k.ev if k.answers is None else None)
    return True


def _loop():
    last = time.monotonic()
    while True:
        time.sleep(TICK)
        now = time.monotonic()
        with _LOCK:
            links = list(_ALL.items())
            if not links:
                _RUN[0] = False
                return
        if now - last > 10:                                  # 电脑刚睡醒：从现在重新算，给它机会回答
            for _, k in links:
                k.asked, k.sent = (now if k.asked else 0.0), (now if k.sent else 0.0)
        last = now
        for key, k in links:
            try:
                keep = step(k, now)
            except Exception as e:                           # noqa: BLE001
                log.warning("看护连接 %s 出错：%s", k.name, e)
                keep = False
            if not keep:
                with _LOCK:
                    _ALL.pop(key, None)


def alive(t, wait=3.0):
    """现在就问一次，等到回音才算活着（最多等 wait 秒）。"""
    if t is None or not t.is_active():
        return False
    n = _counts(t)[0]
    _spawn(_ask, t)
    end = time.monotonic() + wait
    while time.monotonic() < end and t.is_active():
        if _counts(t)[0] != n:
            return True
        time.sleep(0.02)
    return False


def watch(t, name="", grace=GRACE):
    """开始看着这条连接（要已经登录成功）。重复调用只改等多久。name 用 地址:端口，同一地址的连接互相参考。"""
    if t is None:
        return
    with _LOCK:
        k = _ALL.get(id(t))
        if k is not None and k.t is t:
            k.grace = grace
            return
        _FRESH[name] = time.monotonic()
        _ALL[id(t)] = _Link(t, name, grace, time.monotonic())
        if _RUN[0]:
            return
        _RUN[0] = True
    threading.Thread(target=_loop, daemon=True, name="linkwatch").start()
