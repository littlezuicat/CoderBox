# -*- coding: utf-8 -*-
"""主机连通性检测的节奏：什么时候真去连，什么时候用上次的结果。

主机页开着时界面每 45 秒问一遍所有主机。以前每次都给每台新建一条 SSH 连接，连不上的、密码不对的也照样每轮重试，
两小时能攒出上千次失败登录：对方 sshd 会把来源 IP 拉黑（经跳板时连累跳板后面的所有主机），日志也被失败堆栈刷满。现在：
  · 已经有长连接的：在那条连接上跑一条命令确认活着，不新建；
  · 连得上但没有长连接的：3 分钟内不重复连；
  · 连不上的：间隔逐次翻倍，45 秒 → 最长 15 分钟；
  · 密码或密钥不对的：不再自动重试，直到主机配置、密钥变了，或者用户自己点刷新。
用户点的（刷新、改了主机、打开文件）一律马上真测，并把退避清零。"""
import logging
import os
import socket
import sys
import threading
import time

from majing.core import sshhosts, sshserver

log = logging.getLogger("majing.ssh")

STEP, STEP_MAX = 45, 900
OK_GAP = 170                  # 比 4 轮 45 秒略短，第 4 轮正好轮到
ROUTE_GAP = 300               # 长连接走的是公网、但主机有内网地址：隔这么久完整测一次，看能不能换回内网
NEVER = float("inf")

_LOCK = threading.Lock()
_ST = {}                      # alias -> {sig, fails, next, res, full}
_NET = {"ips": None, "t": 0.0}


def _sig(alias, p):
    """主机配置（含密码、通用密钥文件）的指纹：变了就说明值得重新试。只在内存里比较，不落盘。"""
    try:
        k = os.path.getmtime(sshhosts.key_path())
    except OSError:
        k = 0
    return hash((repr(sorted((a, repr(b)) for a, b in p.items())), k))


def _net_changed(now):
    """本机 IP 变了（换了网、连上或断开 VPN）：之前连不上的可能又通了。"""
    if now - _NET["t"] < 20:
        return False
    _NET["t"] = now
    try:
        # Mac/Linux 上按主机名查自己的地址在 DNS 异常时可能卡几十秒，直接读网卡
        ips = tuple(sorted(sshserver.local_ips() if sys.platform != "win32" else socket.gethostbyname_ex(socket.gethostname())[2]))
    except OSError:
        return False
    old, _NET["ips"] = _NET["ips"], ips
    return old is not None and old != ips


def _live(alias):
    """这台主机现成的长连接（文件页或显卡采样用着的），没有就 None。"""
    with sshhosts._LOCK:
        ent = sshhosts._POOL.get(alias)
        for c in ((ent[0] if ent else None), sshhosts._EXEC.get(alias)):
            t = c.get_transport() if c else None
            if t and t.is_active():
                return c
    return None


def _from_live(alias, p):
    c = _live(alias)
    if c is None:
        return None
    t0 = time.time()
    if not sshhosts._alive(c):
        return None
    a = getattr(c, "tb_addr", None) or {"host": p.get("host"), "port": p.get("port")}
    return {"ok": True, "via": getattr(c, "tb_via", None) or "key", "ms": int((time.time() - t0) * 1000),
            "internal": bool(getattr(c, "tb_internal", False)), "addr": {"host": a["host"], "port": a["port"]}, "rows": [], **sshhosts.share_until(c, a)}


def _is_wrong_login(res):
    return str(res.get("error") or "").startswith(("认证失败", "这个主机还没有密码"))


def check(alias, auto=False):
    """测一台主机。auto=True 是界面的定时复测，按上面的规则能省就省；返回里 cached=True 表示这次没有真的去连。"""
    now = time.time()
    if _net_changed(now):
        with _LOCK:
            for st in _ST.values():
                if st["next"] != NEVER:
                    st.update(fails=0, next=0)
    try:
        p = sshhosts._params(alias)
    except ConnectionError as e:
        return {"ok": False, "error": str(e)}
    sig = _sig(alias, p)
    with _LOCK:
        st = _ST.get(alias)
        if st is None or st["sig"] != sig:
            st = _ST[alias] = {"sig": sig, "fails": 0, "next": 0, "res": None, "full": 0}
        hold = auto and st["res"] is not None and now < st["next"]
        last = st["res"]
    if auto:
        has_lan = any(sshhosts.is_internal(a["host"]) is True for a in p.get("addrs") or [])
        res = _from_live(alias, p)
        if res and (res["internal"] or sshhosts.is_internal(res["addr"]["host"]) is True or not has_lan or now - st["full"] < ROUTE_GAP):
            _note(alias, st, res, now)
            sshhosts._put_status(alias, {k: v for k, v in res.items() if k != "rows"})
            return res
        if hold and not res:
            return {**last, "cached": True}
    res = sshhosts.check(alias)
    if res.get("ok") and (res.get("internal") or sshhosts.is_internal((res.get("addr") or {}).get("host") or "") is True) and sshhosts.far(alias):
        threading.Thread(target=sshhosts.to_lan, args=(alias,), daemon=True).start()      # 内网通着，长连接却还走公网：换过来
    st["full"] = now
    _note(alias, st, res, time.time())
    return res


def _note(alias, st, res, now):
    with _LOCK:
        was = st["res"]
        st["res"] = res
        if res.get("ok"):
            st.update(fails=0, next=now + OK_GAP)
        elif _is_wrong_login(res):
            st.update(fails=st["fails"] + 1, next=NEVER)
        else:
            st.update(fails=st["fails"] + 1, next=now + min(STEP_MAX, STEP * 2 ** min(st["fails"], 5)))
        wait = st["next"] - now
    if was is None or bool(was.get("ok")) != bool(res.get("ok")):      # 只在状态变化时记一行，日志里才看得清
        log.info("主机 %s：%s", alias, "连得上（%s，%s ms）" % (res.get("via"), res.get("ms")) if res.get("ok") else
                 "连不上，%s：%s" % ("登录信息不对，不再自动重试" if wait == NEVER else "%d 秒后再试" % wait, res.get("error")))


def forget(alias):
    with _LOCK:
        _ST.pop(alias, None)
