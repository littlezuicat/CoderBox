# -*- coding: utf-8 -*-
"""建立 SSH 连接：内网优先、多地址竞速、跳板、共享中转、错误翻译，以及在连接上跑命令。
对外统一从 majing.core.sshhosts 引用。"""
import getpass
import json
import logging
import os
import queue
import socket
import threading
import time

import paramiko
from majing.core import lanpath, linkwatch, localhost, sharelan, sharelink
from majing.core.sshconf import (
    _LOCK, _at, _key_candidates, _known_hosts, _load_pw, _norm_addrs, _put_status, is_internal, key_path, list_hosts,
    ssh_dir)

log = logging.getLogger("majing.ssh")


# ------------------------------------------------------------------ 连接


class _TOFU(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):
        client.get_host_keys().add(hostname, key.get_name(), key)


def _load_key(path, cert_path=None):
    try:
        pk = paramiko.PKey.from_path(path)
    except paramiko.PasswordRequiredException:
        raise ValueError("私钥 %s 有密码短语，暂时不支持，请用没有密码短语的私钥。" % os.path.basename(path))
    if cert_path:
        cp = os.path.expanduser(cert_path)
        if not os.path.isfile(cp):
            raise ValueError("找不到公钥或证书文件：%s" % os.path.basename(cp))
        try:
            pk.load_certificate(cp)
        except Exception:                                    # noqa: BLE001
            raise ValueError("公钥或证书 %s 与私钥不匹配，或格式无效。" % os.path.basename(cp))
    return pk


def _cert_for(p, kp):
    """只有加载主机自己配置的那把私钥时才带上配套的公钥/证书，回退通用密钥时不带。"""
    cert = (p.get("cert") or "").strip()
    ident = (p.get("identity") or "").strip()
    if not (cert and ident and kp):
        return None
    if os.path.normcase(os.path.abspath(os.path.expanduser(ident))) == os.path.normcase(os.path.abspath(kp)):
        return cert
    return None


def _winerr(e):
    """从各种包装过的异常里取 Windows 套接字错误码（没有就 None）。"""
    seen = 0
    while e is not None and seen < 5:
        w = getattr(e, "winerror", None)
        if w:
            return w
        if isinstance(e, paramiko.ssh_exception.NoValidConnectionsError):
            for sub in (getattr(e, "errors", None) or {}).values():
                w = getattr(sub, "winerror", None)
                if w:
                    return w
        e = e.__cause__ or e.__context__
        seen += 1
    return None


def _explain(e, host, port):
    if _winerr(e) == 10013:
        return ("本机的网络访问被拦截了（WinError 10013）：Windows 防火墙、杀毒/VPN（如 aTrust）或 Clash 虚拟网卡不让工具箱连 %s:%d。"
                "请把“码境工具箱”加进防火墙/代理软件的放行名单，或退出冲突的 VPN 后重试。") % (host, port)
    if isinstance(e, paramiko.SSHException) and "banner" in str(e).lower():
        if isinstance(e.__cause__ or e.__context__, (socket.timeout, TimeoutError)):
            return "连接 %s:%d 超时，请检查 IP、端口和网络。" % (host, port)
        return "%s:%d 的 SSH 握手被中途断开了（中转或网络不稳，已自动重试仍失败），请稍后再试。" % (host, port)
    if isinstance(e, paramiko.BadHostKeyException):
        return "主机“%s”的身份和上次记录的不一致（可能被冒充，也可能重装过系统）。如果确认是重装，请删掉应用数据目录里 known_hosts 对应的行。" % host
    if isinstance(e, paramiko.AuthenticationException):
        return "认证失败：密码或密钥不对。"
    if isinstance(e, (socket.timeout, TimeoutError)) or (isinstance(e, paramiko.SSHException) and "no existing session" in str(e).lower()):
        return "连接 %s:%d 超时，请检查 IP、端口和网络。" % (host, port)
    if isinstance(e, socket.gaierror):
        return "找不到主机“%s”，请检查 IP 或域名。" % host
    if isinstance(e, (ConnectionRefusedError, paramiko.ssh_exception.NoValidConnectionsError)):
        return "%s:%d 拒绝了连接，对方可能没开 SSH 服务或端口不对。" % (host, port)
    if isinstance(e, ValueError):
        return str(e)
    return "连接失败：%s" % (e,)


class AuthError(ConnectionError):
    """认证失败（密码/密钥不对）或没有凭据：换地址也没用，不再往下试。"""


class BlockedError(ConnectionError):
    """前面登录失败了好几次，现在连都连不上：多半是对方暂时把本机挡住了。"""


def _tag(c, a, via, prio):
    c.tb_addr = a
    c.tb_via = via
    c.tb_prio = prio                    # 在地址池里的序号，越小优先级越高
    if getattr(c, "tb_jump", None):                     # 经跳板：对端是跳板转发出来的，目标的地址对本机来说不算“内网”
        c.tb_ip, c.tb_internal = a["host"], False
        return
    try:
        c.tb_ip = c.get_transport().getpeername()[0]
        c.tb_internal = bool(getattr(c, "tb_lan", False)) or (is_internal(c.tb_ip) is True)
    except Exception:
        c.tb_ip, c.tb_internal = a["host"], bool(getattr(c, "tb_lan", False) or is_internal(a["host"]))


def ordered_addrs(p):
    """连接用的地址顺序：内网 IP（10.x/172.16–31.x/192.168.x）排前面，其余保持地址池里的顺序。"""
    addrs = _norm_addrs(p["addrs"]) if p.get("addrs") else _norm_addrs([{"host": p.get("host"), "port": p.get("port")}])
    inner = [a for a in addrs if is_internal(a["host"]) is True]
    return inner + [a for a in addrs if is_internal(a["host"]) is not True]


INNER_RETRY = 120                         # 内网地址没连上：同一个网络里这么久不再先试它
_INNER_BAD = {}                           # (地址, 端口) -> (什么时候再试, 当时本机的内网地址)


def _skip_inner(a):
    """刚试过连不上、本机也没换网：直接走公网，别每开一个终端都先白等 2 秒。换了网、到了时间就重新试；
    后台检测每次都会把所有地址真测一遍，内网一通就清掉这条记录（见 probe_all）。"""
    bad = _INNER_BAD.get((a["host"], int(a["port"])))
    return bool(bad) and time.time() < bad[0] and bad[1] == lanpath.my_lan_ips()


def connect(p, timeout=10, use_password=True, use_key=True, on_better=None):
    """p: {host,port,user,identity,password,addrs?}。**内网优先，内网不行再走公网**（2026-12-06 用户要求）：
    1) 先试内网地址：不做单独的 TCP 探测（Clash/Mihomo TUN 会对任何地址假成功，且会给对方 sshd 多造一条未认证连接），
       直接连且把 TCP/banner 超时收短到 2 秒——真在内网时毫秒级拿到 banner，握手偶发被 sshd 掐断（<1 秒）会快重试；
       不在内网（含开着 Clash TUN）时约 2 秒放弃，立刻改走公网；
    2) 内网都不行，才去连其余地址（多个时同时连，谁先连上用谁；后面优先级更高的连上了就调 on_better(client, via)，没给回调就关掉）。
    认证失败（密码/密钥不对）换地址也没用，直接报错（内网 IP 的认证失败除外：可能是别的局域网里同 IP 的另一台机器，还会再试公网）。
    返回 (client, via)；via 是 'key' 或 'password'。client.tb_addr / tb_ip / tb_internal / tb_prio 记录实际用的是哪个地址、对端 IP、是不是内网、优先级序号（按 ordered_addrs 的顺序）。"""
    if p.get("local"):                                           # 本机：进程里自己连自己，见 localhost.py
        return localhost.connect(), "key"
    addrs = ordered_addrs(p)
    if not addrs:
        raise ConnectionError("没有可用的地址。")
    inner = [i for i, a in enumerate(addrs) if is_internal(a["host"]) is True]
    if inner and len(inner) < len(addrs):
        inner_err, skipped = None, []
        for i in inner:
            if _skip_inner(addrs[i]):
                skipped.append(addrs[i])
                continue
            a = addrs[i]
            jump = (_at(p, a).get("jump") or "").strip().lower() not in ("", "none")
            t0 = time.time()
            # 经跳板时要等跳板建连，超时放宽；直连内网时收短 TCP/banner 超时，不在内网或经 Clash TUN 时 ~2s 快速切公网
            t_conn = min(timeout, 6) if jump else min(timeout, 2.0)
            t_banner = min(timeout, 4) if jump else min(timeout, 2.0)
            t_auth = min(timeout, 6)
            try:
                c, via = _connect_one(_at(p, a), t_conn, use_password, use_key,
                                      retry_slow=False, banner_timeout=t_banner, auth_timeout=t_auth)
            except Exception as e:                                   # noqa: BLE001
                log.info("内网 %s:%s 没连上（%.1fs），改走公网：%s", a["host"], a["port"], time.time() - t0, e)
                if isinstance(e, AuthError):
                    inner_err = e
                elif not isinstance(e, JumpError):
                    _INNER_BAD[(a["host"], int(a["port"]))] = (time.time() + INNER_RETRY, lanpath.my_lan_ips())
                continue
            log.info("连接 %s:%s 成功（内网，%.1fs，%s 登录）", a["host"], a["port"], time.time() - t0, via)
            _tag(c, a, via, i)
            return c, via
        try:
            return _race(p, addrs, [i for i in range(len(addrs)) if i not in inner], timeout, use_password, use_key, on_better)
        except AuthError:
            raise
        except Exception:
            if skipped:                                              # 公网也不行，刚才跳过的内网地址还是要试
                for a in skipped:
                    _INNER_BAD.pop((a["host"], int(a["port"])), None)
                return connect({**p, "addrs": skipped}, timeout, use_password, use_key)
            if inner_err is not None:                                # 公网连不上、内网是密码不对：报密码不对更有用
                raise inner_err
            raise
    return _race(p, addrs, list(range(len(addrs))), timeout, use_password, use_key, on_better)


def _race(p, addrs, idx, timeout, use_password, use_key, on_better):
    """addrs 里序号在 idx 中的地址同时去连，谁先连上先用谁。"""
    n = len(idx)
    q = queue.Queue()

    def one(i, a):
        t = timeout if i == idx[-1] else min(timeout, 4)        # 前面的地址连不上要快点放弃
        t0 = time.time()
        try:
            c, via = _connect_one(_at(p, a), t, use_password, use_key)
        except AuthError as e:
            log.warning("连接 %s:%s 认证失败（%.1fs）：%s", a["host"], a["port"], time.time() - t0, e)
            q.put((i, None, None, e))
            return
        except Exception as e:                                   # noqa: BLE001
            log.info("连接 %s:%s 没连上（%.1fs，超时设 %ss）：%s", a["host"], a["port"], time.time() - t0, t, e)
            q.put((i, None, None, e))
            return
        log.info("连接 %s:%s 成功（%.1fs，%s 登录）", a["host"], a["port"], time.time() - t0, via)
        _tag(c, a, via, i)
        q.put((i, c, via, None))

    for i in idx:
        threading.Thread(target=one, args=(i, addrs[i]), daemon=True).start()
    pending = set(idx)
    last = None
    got = None                                                   # (i, c, via)
    while pending:
        i, c, via, err = q.get()
        pending.discard(i)
        if c is not None:
            got = (i, c, via)
            break
        if isinstance(err, AuthError):
            if pending:
                threading.Thread(target=_drain, args=(q, pending, n, None, None), daemon=True).start()
            raise err
        last = err
    if got is None:
        if n > 1:
            raise ConnectionError("所有地址都连不上（共 %d 个）。最后一个：%s" % (n, last))
        raise last
    # 剩下还在连的：优先级更高的连上了就换过去，其余关掉
    if pending:
        threading.Thread(target=_drain, args=(q, pending, n, got[0], on_better), daemon=True).start()
    return got[1], got[2]


def _drain(q, pending, n, cur, on_better):
    """收尾：把还没出结果的连接处理掉。cur 是已经在用的那个连接的序号（None=没有）。"""
    best = cur
    while pending:
        i, c, via, err = q.get()
        pending.discard(i)
        if c is None:
            continue
        if on_better is not None and (best is None or i < best) and cur is not None:
            best = i
            try:
                on_better(c, via)
                continue
            except Exception as e:                               # noqa: BLE001
                log.info("换到优先级更高的地址失败：%s", e)
        try:
            c.close()
        except Exception:                                        # noqa: BLE001
            pass


def is_share_relay(host, port):
    """这个地址是不是码境工具箱的共享中转（默认 code.zuicat.cn:41764，支持 MAJING_RELAY_HOST/PORT 测试覆盖）。"""
    from majing.core import sharetunnel
    return (host or "").strip().lower() == sharetunnel.CFG["host"].lower() and int(port or 22) == int(sharetunnel.CFG["port"])


_KH_LOCK = threading.Lock()


def _listed(line, spec):
    """known_hosts 的这一行是不是在说 spec（地址可能是哈希过的，Linux 上的 ssh 默认就这么存）。"""
    parts = line.split()
    if parts and parts[0].startswith("@"):                   # @cert-authority / @revoked
        parts = parts[1:]
    if not parts or parts[0].startswith("#"):
        return False
    if parts[0].startswith("|1|"):
        try:
            return paramiko.HostKeys.hash_host(spec, parts[0]) == parts[0]
        except Exception:                                    # noqa: BLE001
            return False
    return spec in parts[0].lower().split(",")


def _trust_openssh_known_host(host, port, key):
    """把工具箱认过的主机指纹写进 ~/.ssh/known_hosts，原生 ssh / VS Code / Claude 首次直连就不用手工确认 yes。
    只在这台主机一条记录都没有时追加：不覆盖，也不在旧记录旁边添新的（那等于放过指纹变化）。"""
    host = (host or "").strip().lower()
    if not host or key is None or host in ("localhost", "::1") or host.startswith("127."):
        return                                               # 回环地址是临时转发端口，记了也没用
    try:
        if is_share_relay(host, port):
            return
        spec = "[%s]:%d" % (host, int(port)) if int(port) != 22 else host
        kh = os.path.join(ssh_dir(), "known_hosts")
        with _KH_LOCK:                                       # 几条连接常常同时连上
            lines = []
            if os.path.exists(kh):
                with open(kh, encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()
            if any(_listed(ln, spec) for ln in lines):
                return
            with open(kh, "a", encoding="utf-8", newline="\n") as f:
                if lines and not lines[-1].endswith("\n"):
                    f.write("\n")
                f.write("%s %s %s\n" % (spec, key.get_name(), key.get_base64()))
    except Exception as e:                                   # noqa: BLE001
        log.debug("写入 ~/.ssh/known_hosts 跳过：%s", e)


def share_name(code):
    """共享设备在 known_hosts 里的名字（ssh config 里写成 HostKeyAlias）。"""
    return "tb-" + code


def _pinned(code):
    """第一次连的时候核对过、记下来的对方主机公钥；没有就是 None。"""
    try:
        hk = paramiko.HostKeys(_known_hosts()) if os.path.exists(_known_hosts()) else {}
        return next(iter((hk.get(share_name(code)) or {}).values()), None)
    except Exception as e:                                   # noqa: BLE001
        log.warning("读对方电脑的公钥记录失败：%s", e)
        return None


def _pin(code, key):
    with _LOCK:
        hk = paramiko.HostKeys(_known_hosts()) if os.path.exists(_known_hosts()) else paramiko.HostKeys()
        hk.add(share_name(code), key.get_name(), key)
        hk.save(_known_hosts())
    _trust_openssh_known_host(share_name(code), 22, key)


class _ShareClient(paramiko.SSHClient):
    """里层 SSH；关的时候把到中转的外层连接一起关掉。"""
    tb_outer = None

    def close(self):
        super().close()
        if self.tb_outer is not None:
            self.tb_outer.close()


_DIAL_WHY = {
    2: "对方不在线，或设备 ID 不对。",
    3: "对方的工具箱版本太旧啦～求求让对方去官网 https://www.zuicat.cn/download/ 更新一下吧（这次更新之后就自带自动更新了，以后不用再手动折腾重装）！",
    4: "连得太频繁了，请过一分钟再试。",
}


_SHARE_LIVE = []                          # 正连着的共享设备，改名时要告诉它们


def _tell_name(t):
    """告诉对方我现在叫什么，他那边的成员名单跟着改。不等回话。"""
    from majing.core import myname
    try:
        t.global_request(sharelink.REQ_NAME, (myname.get(),), wait=False)
    except Exception as e:                                   # noqa: BLE001
        log.info("没能把名字告诉对方：%s", e)


def tell_name_all():
    """改名后调用：正连着的马上告诉，没连着的下次连上时会报。"""
    with _LOCK:
        _SHARE_LIVE[:] = live = [t for t in _SHARE_LIVE if t.is_active()]
        live = list(live)
    for t in live:                                           # 断了还没发现的连接上发送会卡住，各发各的
        threading.Thread(target=_tell_name, args=(t,), daemon=True).start()


def _handshake_share(c, sock, code, key, pinned, ask, password, timeout, via_lan=False):
    """在已建好的通道（局域网直连 TCP 或公网中转 Channel）上跑同一套端到端加密 SSH 握手与身份核对。"""
    c._transport = t = paramiko.Transport(sock)
    t.banner_timeout = t.auth_timeout = max(timeout, 12)
    t.start_client(timeout=max(timeout, 12))
    sk = t.get_remote_server_key()
    from majing.core import sharetunnel
    if sharetunnel.device_id(sk) != code or (pinned is not None and pinned != sk):
        raise AuthError("对方电脑的身份和设备 ID 对不上，已停止连接，可能有人在中间冒充。")
    join = None
    if not ask:
        t.auth_publickey(code, key)
        via = "key"
    else:
        from majing.core import myname
        join = sharelink.ClientJoin(t, key, myname.get(), password, pinned is not None)
        t.auth_timeout = 75
        t.auth_interactive(sharelink.USER, join)
        if not join.verified:
            raise AuthError("对方电脑没有完成身份核对，已停止连接。")
        via = "share"
    if pinned is None:
        _pin(code, sk)
    with _LOCK:
        _SHARE_LIVE[:] = [x for x in _SHARE_LIVE if x.is_active()] + [t]
    _tell_name(t)
    linkwatch.watch(t, "共享设备 %s%s" % (code, "（局域网直连）" if via_lan else ""))
    return c, via, join


def _raise_share_err(e, join, host, port, ask, password, cancel_ev):
    if cancel_ev is not None and cancel_ev.is_set():
        raise ConnectionError("已取消连接")
    if join is not None and join.error:
        raise AuthError(join.error)
    if isinstance(e, ConnectionError) and type(e).__module__ == __name__ or type(e) is ConnectionError:
        raise e
    if isinstance(e, paramiko.AuthenticationException):
        if password:
            raise AuthError("密码不对或已经用过（一个密码只能用一次），或者对方没在共享。")
        raise AuthError("对方没有点「开始共享」、没有允许，或等待超时。" if ask else "对方没在共享，或这次的一小时已经用完。")
    raise ConnectionError(_explain(e, host, port))


def _try_share_lan(code, key, pinned, ask, password, timeout, cancel_ev, socks, cands):
    """按候选局域网地址直连目标共享设备。TCP 连通并完成/拒绝鉴权就结束；仅当 TCP 建连失败时返回 None 让外层回退公网中转。"""
    for lip, lport in cands:
        if cancel_ev is not None and cancel_ev.is_set():
            raise ConnectionError("已取消连接")
        try:
            sock = socket.create_connection((lip, lport), timeout=min(timeout, 1.5))
        except OSError as e:
            log.info("局域网直连共享设备 %s（%s:%d）TCP 未通：%s", code, lip, lport, e)
            continue
        if socks is not None:
            socks.append(sock)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        c, join = _ShareClient(), None
        try:
            c, via, join = _handshake_share(c, sock, code, key, pinned, ask, password, timeout, via_lan=True)
            c.tb_lan = True
            sharelan.remember(code, lip, lport)
            log.info("局域网直连共享设备 %s 成功（%s:%d，%s）", code, lip, lport, via)
            return c, via
        except Exception as e:                               # noqa: BLE001
            c.close()
            try:
                sock.close()
            except OSError:
                pass
            if (cancel_ev is not None and cancel_ev.is_set()) or (join is not None and join.error) or isinstance(e, (AuthError, paramiko.AuthenticationException)):
                _raise_share_err(e, join, lip, lport, ask, password, cancel_ev)
            log.info("局域网直连共享设备 %s（%s:%d）握手失败，继续尝试其他路径：%s", code, lip, lport, e)
    return None


def _connect_share(p, timeout):
    """连共享设备：同一局域网下优先直接发现并直连（彻底不依赖 DNS 与外网）；否则经公网中转与对方协商同一套端到端加密 SSH（sharelink.py）。
    平时（没有 allow_ask）只用公钥登录，而且对方的主机公钥必须是第一次连上时记下的那把。返回 (client, via)。"""
    host, port, code = p["host"], int(p.get("port") or 22), (p.get("user") or "").strip()
    ask, password = bool(p.get("allow_ask")), (p.get("unattended_pw") or "").strip()
    cancel_ev, socks = p.get("_cancel_ev"), p.get("_cancel_socks")
    pinned = _pinned(code)
    if pinned is None and not ask:
        raise AuthError("还没有连过这台电脑，请用设备 ID 重新连接一次。")
    key = _load_key(key_path())

    # 1) 优先局域网直连发现：完全摆脱外网与 DNS，同路由器下直接连目标的本地监听端口
    tried_fresh_lan = False
    if sharelan.ENABLED:
        hit = sharelan.cached(code)
        if hit is not None:
            got = _try_share_lan(code, key, pinned, ask, password, timeout, cancel_ev, socks, [hit])
            if got is not None:
                return got
            sharelan.forget(code)
        if ask or not sharelan.is_recent_miss(code):
            tried_fresh_lan = True
            cands = sharelan.discover(code, timeout=0.45)
            if cands:
                got = _try_share_lan(code, key, pinned, ask, password, timeout, cancel_ev, socks, cands)
                if got is not None:
                    return got

    # 2) 不在同一局域网（或局域网直连不可达）：走公网中转
    c, join, reached = _ShareClient(), None, False
    try:
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
            if socks is not None:
                socks.append(sock)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            c.tb_outer = outer = paramiko.Transport(sock)
            outer.banner_timeout = outer.auth_timeout = max(timeout, 10)
            outer.start_client(timeout=max(timeout, 10))
            outer.auth_publickey("_dial", key)               # 中转是谁不重要：它只搬字节，对方的身份在里层核对
            chan = outer.open_channel("direct-tcpip", (code, 1), ("127.0.0.1", 0), timeout=max(timeout, 12))
        except paramiko.ChannelException as e:
            raise AuthError(_DIAL_WHY.get(e.code, "中转没有接通（%s）。" % e.code))
        except paramiko.AuthenticationException:
            raise ConnectionError("中转拒绝了连接，请更新工具箱后再试。")
        reached = True                                       # 之后再失败是对方拒绝了，不能换条路拿同一个密码再试一遍
        c, via, join = _handshake_share(c, chan, code, key, pinned, ask, password, timeout, via_lan=False)
        if sharelan.ENABLED and tried_fresh_lan:
            sharelan.mark_miss(code)                         # 已确认走公网可达且刚才局域网没找到：短时间内不再重复广播等待
        return c, via
    except Exception as e:                                   # noqa: BLE001
        c.close()
        # 公网连不上（对方断网、DNS 坏了，或刚切回同一路由器）：再找一次局域网。人在等着连的多等一会，DNS 坏了的旧版本回话要好几秒
        if sharelan.ENABLED and (ask or not tried_fresh_lan) and not reached and not (cancel_ev is not None and cancel_ev.is_set()):
            cands = sharelan.discover(code, timeout=4.0 if ask else 0.6)
            if cands:
                got = _try_share_lan(code, key, pinned, ask, password, timeout, cancel_ev, socks, cands)
                if got is not None:
                    return got
        _raise_share_err(e, join, host, port, ask, password, cancel_ev)


def find_share_host(code):
    """查找已保存的指向指定共享设备码的主机条目。"""
    low = (code or "").strip().lower()
    if not low:
        return None
    for h in list_hosts():
        if is_share_relay(h.get("host"), h.get("port")) and (h.get("user") or "").partition("+")[0].lower() == low:
            return h
    return None


class JumpError(ConnectionError):
    """跳板主机这一段出了问题（连不上跳板 / 跳板不让转发 / 配置写错）：换密钥、换密码都没用，直接报错。"""


_JUMPING = threading.local()                                     # 本线程正在经过的跳板别名，防止 A→B→A 的循环设置把自己卡死


def _jump_channel(p, host, port, timeout):
    """经 p["jump"]（另一台主机的别名）开一条到 host:port 的转发通道（等同 ssh -J / ProxyJump），当作 socket 交给 paramiko。
    私钥/密码都只在本机用，跳板上看到的只是加密后的 SSH 流量（direct-tcpip 转发，没有 agent 转发）。"""
    from majing.core.sshpool import exec_client                        # 放在函数里：连接池本身又要用这个模块，写在开头会循环导入
    jump = (p.get("jump") or "").strip()
    stack = getattr(_JUMPING, "s", None)
    if stack is None:
        stack = _JUMPING.s = []
    if jump in stack or jump == p.get("alias") or len(stack) >= 4:
        raise JumpError("跳板主机的设置绕成了一圈（%s），请检查各主机的“跳板主机”。" % " → ".join(stack + [jump]))
    if not any(h["alias"] == jump for h in list_hosts()):
        raise JumpError("跳板主机“%s”不在主机列表里（ssh config 的 ProxyJump 目前只支持写另一台主机的别名）。" % jump)
    stack.append(jump)
    try:
        for again in (True, False):
            try:
                jc = exec_client(jump)
            except Exception as e:                               # noqa: BLE001
                raise JumpError("连不上跳板主机“%s”：%s" % (jump, e))
            try:
                return _transport(jc).open_channel("direct-tcpip", (host, port), ("127.0.0.1", 0), timeout=timeout)
            except Exception as e:                               # noqa: BLE001
                if isinstance(e, paramiko.ChannelException):
                    raise JumpError("跳板主机“%s”没能转发到 %s:%d（对方端口没开、不通，或跳板的 sshd 禁止了端口转发 AllowTcpForwarding）。" % (jump, host, port))
                if again and not linkwatch.alive(jc.get_transport()):       # 到跳板的老连接已经死了（换网、睡眠之后）：换一条再来
                    log.info("到跳板 %s 的连接断了，重连再试", jump)
                    jc.close()
                    continue
                raise JumpError("经跳板主机“%s”转发到 %s:%d 失败：%s" % (jump, host, port, e))
    finally:
        stack.pop()


# ---- 密码不对时别反复去登：文件栏、终端、状态检测会同时连同一台主机，每处再各自重试，一个错密码几秒就能攒出十来次失败登录，
# 对方（fail2ban、OpenSSH 的 PerSourcePenalties）会把本机挡住一阵，之后输对了也连不上。
REFUSED_GAP = 15                          # 同一组账号密码刚被拒绝过，这么多秒内不再真的去登
BLOCK_WINDOW, BLOCK_FAILS = 900, 4        # 15 分钟内被拒绝过这么多次，随后又连不上 → 提示可能被挡住了
_REFUSED = {}                             # 登录信息指纹 -> (时间, 错误文字)；只在内存里
_REFUSALS = {}                            # (host, port) -> [被拒绝的时间…]
_GOOD = set()                             # 登录成功过的指纹：可以同时开多条
_LOGIN_LOCKS = {}                         # 指纹 -> 锁：没成功过的先让一条去试，别的等它的结果


def _login_sig(p):
    return hash((p["host"], int(p.get("port") or 22), p.get("user"), p.get("jump"), p.get("identity"), p.get("cert"), p.get("password")))


def _login_stop(e):
    """这个错误再试一遍也没用（账号密码不对、被对方挡住）。"""
    return isinstance(e, (AuthError, BlockedError))


def _fresh_fail(e):
    """是“新建连接没成功”，不是“用着的长连接断了”。前者 _connect_one 里已经重试过，外层不用再来一遍。"""
    return type(e) is ConnectionError or isinstance(e, (AuthError, BlockedError, JumpError))


def _connect_one(p, timeout=10, use_password=True, use_key=True, retry_slow=True, banner_timeout=None, auth_timeout=None):
    """连一个地址（见 _connect_try）。带密码登录时：同样的账号密码刚被拒绝过就直接报错；几处同时要连、又还没登录成功过，就等第一条的结果。
    只用私钥的不拦：自动配密钥时会“试一次、写进去、马上再试”。"""
    host, port = p["host"], int(p.get("port") or 22)
    args = (p, timeout, use_password, use_key, retry_slow, banner_timeout, auth_timeout)
    if is_share_relay(host, port):
        return _connect_share(p, timeout)
    guard = bool(use_password and p.get("password"))
    sig = _login_sig(p) if guard else None

    def recent():
        r = _REFUSED.get(sig)
        if r and time.time() - r[0] < REFUSED_GAP:
            raise AuthError(r[1])

    lock = None
    if guard:
        recent()
        if sig not in _GOOD:
            with _LOCK:
                lock = _LOGIN_LOCKS.setdefault(sig, threading.Lock())
            if not lock.acquire(timeout=6):
                lock = None
    try:
        if guard:
            recent()
        try:
            r = _connect_try(*args)
        except AuthError as e:
            now = time.time()
            with _LOCK:
                _REFUSALS[(host, port)] = [t for t in _REFUSALS.get((host, port), []) if now - t < BLOCK_WINDOW] + [now]
                if guard:
                    _GOOD.discard(sig)
                    _REFUSED[sig] = (now, str(e))
            raise
        except JumpError:
            raise
        except ConnectionError as e:
            now = time.time()
            n = len([t for t in _REFUSALS.get((host, port), []) if now - t < BLOCK_WINDOW])
            if n >= BLOCK_FAILS:
                raise BlockedError("%s:%d 没有响应。刚才登录失败了 %d 次，对方可能暂时把本机挡住了，请过十几分钟再试。" % (host, port, n)) from e
            raise
        with _LOCK:
            _REFUSALS.pop((host, port), None)
            if guard:
                _REFUSED.pop(sig, None)
                _GOOD.add(sig)
        return r
    finally:
        if lock is not None:
            lock.release()


def _connect_try(p, timeout=10, use_password=True, use_key=True, retry_slow=True, banner_timeout=None, auth_timeout=None):
    """连一个地址。握手被掐断这类偶发错误会重试；retry_slow=False 时只重试“很快就被断开”的（sshd 的 MaxStartups 拒绝是立刻断，共试 4 次），
    等满超时才失败的不重试（多半是这个地址根本到不了，比如经 Clash TUN 的假连接），好让调用方快点换地址。"""
    host, port = p["host"], int(p.get("port") or 22)
    bt = banner_timeout if banner_timeout is not None else timeout
    at = auth_timeout if auth_timeout is not None else timeout
    jump = (p.get("jump") or "").strip()
    if jump.lower() == "none":
        jump = ""
        p = {**p, "jump": ""}
    user = p.get("user") or getpass.getuser()
    attempts = []
    combo_pw = use_password and bool(p.get("password"))
    if use_key and combo_pw:
        # 有密码的普通主机：私钥和密码放在同一条连接里依次试（paramiko 支持）。原来每种方式各开一条连接，
        # 私钥没配上的主机每次检测都多出一两次“认证失败就断开”，OpenSSH 9.8+ 的 PerSourcePenalties 会把来源 IP
        # 拉黑一阵（直接回 “Not allowed at this time” 再断开 → banner 错误）。经跳板时所有主机共用跳板的 IP，
        # 后台每 45 秒的检测很快就把它攒满（2026-12-15 msh2 连了一分钟才连上）
        keys = _key_candidates(p)
        if keys:
            attempts.append(("key+password", keys))
    elif use_key:
        for kp in _key_candidates(p):
            attempts.append(("key", kp))
    if use_password and p.get("password") and not attempts:
        attempts.append(("password", None))
    if not attempts:
        raise AuthError("这个主机还没有密码，也没有可用的私钥。")
    last = None
    max_tries = 4 if not retry_slow else 3
    for via, kp in attempts:
        for tries in range(max_tries):
            c = paramiko.SSHClient()
            kh = _known_hosts()
            if os.path.exists(kh):
                try:
                    c.load_host_keys(kh)
                except Exception:
                    pass
            c.set_missing_host_key_policy(_TOFU())
            chan = None
            t_try = time.time()
            try:
                kw = dict(hostname=host, port=port, username=user, timeout=timeout, banner_timeout=bt, auth_timeout=at,
                          allow_agent=False, look_for_keys=False)
                if jump:
                    chan = _jump_channel(p, host, port, timeout)       # 每次登录尝试要一条新通道（通道只能用一次）
                    kw["sock"] = chan
                if via == "key":
                    kw["pkey"] = _load_key(kp, _cert_for(p, kp))
                elif via == "key+password":
                    kw["password"] = p["password"]
                    try:
                        kw["pkey"] = _load_key(kp[0], _cert_for(p, kp[0]))
                    except ValueError:
                        pass                                       # 有密码短语或证书不匹配的钥跳过，改试密码
                    if len(kp) > 1:
                        kw["key_filename"] = list(kp[1:])
                else:
                    kw["password"] = p["password"]
                c.connect(**kw)
                try:
                    c.save_host_keys(kh)
                except Exception:
                    pass
                tr = c.get_transport()
                linkwatch.watch(tr, "%s:%s" % (host, port))
                _trust_openssh_known_host(host, port, tr.get_remote_server_key())
                if jump:
                    c.tb_jump = jump                                   # _tag / probe_all 据此不把“跳板的 IP”当成这台主机的对端 IP
                try:
                    # Windows 默认的 TCP 发送缓冲很小，上传（本机→服务器）只能到 ~28MB/s（CPU 不忙、在等对端）；
                    # 放大到 8MB 后内网可达 ~95MB/s（实测 622：28 → 94）。只影响发送，几乎不占内存
                    tr.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8 * 1024 * 1024)
                except Exception:                                    # noqa: BLE001
                    pass
                if via == "key+password":
                    via = "key" if getattr(getattr(tr, "auth_handler", None), "auth_method", "") == "publickey" else "password"
                return c, via
            except Exception as e:
                c.close()
                if chan is not None:
                    try:
                        chan.close()
                    except Exception:                                # noqa: BLE001
                        pass
                if isinstance(e, JumpError):
                    raise
                last = e
                msg = str(e).lower()
                transient = (isinstance(e, paramiko.SSHException) and ("banner" in msg or "negotiation" in msg)) or _winerr(e) in (10013, 10048, 10053, 10054)
                # 握手被掐断这类偶发错误要留在“日志”档（排查“等一会儿/重启就好了”的问题靠它）：第几次尝试、经没经跳板、具体异常
                log.log(logging.INFO if transient else logging.DEBUG, "  %s:%s %s登录%s失败（第%d次%s）：%s: %s", host, port, via,
                        ("(%s)" % (",".join(os.path.basename(x) for x in kp) if isinstance(kp, list) else os.path.basename(kp))) if kp else "", tries + 1, "，经跳板 " + jump if jump else "", type(e).__name__, e)
                if tries < max_tries - 1 and transient and (retry_slow or time.time() - t_try < min(1.0, bt * 0.5)):
                    # 中转（frp 等）或 sshd MaxStartups 偶尔在握手时掐掉连接；Windows 的 10013/10048 多半是防火墙/代理软件（TUN、aTrust…）或临时端口一时被占，隔一会儿再来
                    time.sleep((0.35 if not retry_slow else 0.8) * (tries + 1))
                    continue
                break
        e = last
        if isinstance(e, paramiko.AuthenticationException) or (isinstance(e, ValueError) and via == "key"):
            continue            # 换下一种方式
        raise ConnectionError(_explain(e, host, port))
    raise AuthError(_explain(last, host, port))


def _params(alias):
    if localhost.is_local(alias):
        return localhost.params()
    h = next((x for x in list_hosts() if x["alias"] == alias), None)
    if not h:
        raise ConnectionError("没有这个主机。")
    return {**h, "password": _load_pw().get(alias, "")}


# 有的 Windows 主机登录进去 PATH 是残缺的（对方工具箱启动时环境就没带全），powershell、nvidia-smi 都“找不到”，其实就在系统目录里
_WIN_PATH_FIX = ('set "PATH=%PATH%;%SystemRoot%\\System32;%SystemRoot%;%SystemRoot%\\System32\\Wbem;'
                 '%SystemRoot%\\System32\\WindowsPowerShell\\v1.0;%SystemRoot%\\System32\\OpenSSH" & ')
_WIN_TOOLS = ("powershell", "nvidia-smi")


def _win_cmd(c, cmd):
    """这条连接已知 PATH 残缺时，给系统命令补上系统目录。"""
    return _WIN_PATH_FIX + cmd if getattr(c, "tb_bad_path", False) is True and cmd.startswith(_WIN_TOOLS) else cmd


def _path_broken(c, cmd, once, code, err):
    """命令没跑起来，是不是因为对方 PATH 残缺（还没补过的时候才问）。先看报错：cmd.exe 找不到命令时，各语言的提示里都有带单引号的命令名。
    报错里没有也不能就当 PATH 是好的——经中转时报错文字约有一成会丢，所以直接问一次对方的 PATH，每条连接最多问一次。"""
    tool = cmd.split(None, 1)[0] if cmd.startswith(_WIN_TOOLS) else ""
    if not tool or code == 0 or getattr(c, "tb_bad_path", False) is True:
        return False
    if "'%s'" % tool in err:
        return True
    if getattr(c, "tb_path_ok", False) is True:
        return False
    out = once("echo %SystemRoot% %PATH%")[1].strip().lower()
    broken = bool(out) and "%systemroot%" not in out and "\\system32" not in out       # 没展开 = 默认 shell 是 PowerShell 或不是 Windows，不管
    if out and not broken:
        c.tb_path_ok = True
    return broken


def _with_path_fix(c, cmd, once):
    """跑一条命令；是 PATH 残缺害的就补上系统目录再跑一次，管用的话记在这条连接上，之后直接补。"""
    r = once(_win_cmd(c, cmd))
    if not _path_broken(c, cmd, once, r[0], r[2]):
        return r
    r2 = once(_WIN_PATH_FIX + cmd)
    if "'%s'" % cmd.split(None, 1)[0] in r2[2]:
        return r                                                 # 真的没有这个命令
    c.tb_bad_path = True
    log.info("这台 Windows 主机的 PATH 不完整，已自动补上系统目录")
    return r2


def _transport(c):
    t = c.get_transport()
    if t is None:                                            # 连接刚被关掉
        raise paramiko.SSHException("连接已断开")
    return t


def _run(c, cmd, timeout=20):
    def once(line):
        _transport(c)
        _, o, e = c.exec_command(line, timeout=timeout)
        out = o.read().decode("utf-8", "replace")
        err = e.read().decode("utf-8", "replace")
        return o.channel.recv_exit_status(), out, err
    return _with_path_fix(c, cmd, once)


_OS_CACHE = {}  # id(transport) -> os_name


def detect_os(c):
    if getattr(c, "tb_local", False) is True:                # 装了 Git 的 Windows 上 uname 会回 MINGW64，不能去问
        return localhost.OS_NAME
    tr = None
    try:
        tr = c.get_transport()
    except Exception:
        tr = None
    if tr is not None:
        tid = id(tr)
        cached = _OS_CACHE.get(tid)
        if cached:
            return cached
        rver = str(getattr(tr, "remote_version", "") or "").lower()
        if "openssh_for_windows" in rver:
            if len(_OS_CACHE) > 64:
                _OS_CACHE.clear()
            _OS_CACHE[tid] = "Windows"
            return "Windows"
    res = "Windows"
    try:
        code, out, _ = _run(c, "uname -s", 8)
        if code == 0 and out.strip():
            res = out.strip()
    except Exception:
        pass
    if tr is not None:
        if len(_OS_CACHE) > 64:
            _OS_CACHE.clear()
        _OS_CACHE[id(tr)] = res
    return res


def probe_all(p, timeout=6):
    """IP 池里的每个地址同时测一遍（互不等待）。返回 (总体结果, 每个地址的结果列表)。
    总体 ok = 任意一个地址连得上；via/addr/internal 内网优先，同类取地址池里排最前的那个连得上的。"""
    addrs = _norm_addrs(p["addrs"]) if p.get("addrs") else _norm_addrs([{"host": p.get("host"), "port": p.get("port")}])
    if not addrs:
        return {"ok": False, "error": "请先填主机的 IP 或域名。"}, []
    rows = [None] * len(addrs)
    clients = [None] * len(addrs)

    def one(i, a):
        t0 = time.time()
        jump = (_at(p, a).get("jump") or "").strip().lower() not in ("", "none")
        try:
            if len(addrs) > 1 and not jump and is_internal(a["host"]) is True:
                c, via = _connect_one(_at(p, a), min(timeout, 2.0),
                                      retry_slow=False, banner_timeout=min(timeout, 2.0), auth_timeout=timeout)
            else:
                c, via = _connect_one(_at(p, a), timeout)
        except AuthError as e:
            rows[i] = {**a, "ok": False, "reachable": True, "error": str(e)}
            return
        except ConnectionError as e:
            rows[i] = {**a, "ok": False, "reachable": False, "error": str(e)}
            return
        except Exception as e:
            rows[i] = {**a, "ok": False, "reachable": False, "error": str(e)}
            return
        if getattr(c, "tb_jump", None):
            internal = False
        else:
            try:
                ip = c.get_transport().getpeername()[0]
                internal = is_internal(ip) is True
            except Exception:
                internal = bool(is_internal(a["host"]))
        c.tb_internal, c.tb_addr = internal, a
        _INNER_BAD.pop((a["host"], int(a["port"])), None)
        clients[i] = c
        rows[i] = {**a, "ok": True, "via": via, "ms": int((time.time() - t0) * 1000), "internal": internal}

    ths = [threading.Thread(target=one, args=(i, a), daemon=True) for i, a in enumerate(addrs)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    order = sorted(range(len(addrs)), key=lambda i: is_internal(addrs[i]["host"]) is not True)      # 和 connect 一样内网优先
    # 实际对端是内网的优先（同账号设备的反向直连地址字面上不是 IP，但连上的对端是内网）
    order = sorted(order, key=lambda i: not (rows[i] and rows[i].get("ok") and rows[i].get("internal")))
    first = next((i for i in order if rows[i] and rows[i]["ok"]), None)
    if first is None:
        errs = [r["error"] for r in rows if r]
        # 认证失败比连不上更有信息量：地址通了，只是密码/密钥不对
        auth = next((r["error"] for r in rows if r and r.get("reachable")), None)
        msg = auth or (errs[0] if len(errs) == 1 else "所有地址都连不上（共 %d 个）。" % len(errs))
        need_login = any(r and r.get("need_login") for r in rows)
        return {"ok": False, "error": msg, **({"need_login": True} if need_login else {})}, rows
    res = {"ok": True, "via": rows[first]["via"], "ms": rows[first]["ms"], "internal": rows[first]["internal"], "addr": addrs[first], "_client": clients[first]}
    for i, c in enumerate(clients):
        if c is not None and i != first:
            try:
                c.close()
            except Exception:
                pass
    return res, rows


def test(p):
    """测试一组参数（还没保存的也行）。每个地址同时测。返回 {ok, via, os, error, addr, internal, rows}。"""
    try:
        res, rows = probe_all(p, timeout=8)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    c = res.pop("_client", None)
    res["rows"] = [{k: v for k, v in r.items()} for r in rows if r]
    if c is not None:
        try:
            res["os"] = detect_os(c)
        finally:
            c.close()
    return res


def share_state(c):
    """问对方工具箱这条连接算什么：{mode: temp（一小时后断）| member（长期成员）, left: 还剩几秒}。"""
    try:
        code, out, _ = _run(c, "__MAJING_SHARE_MODE__", timeout=5)
        d = json.loads(out.strip()) if code == 0 and (out or "").strip().startswith("{") else {}
        if d.get("auth_mode") in ("temp", "member"):
            return {"mode": d["auth_mode"], "left": int(d.get("left") or 0)}
    except Exception:                                        # noqa: BLE001
        pass
    return {}


def share_until(c, addr):
    """连的是别人限时共享的电脑时，返回 {"share_until": 本机时间的到点时刻}；不限时的、不是共享的都返回空的。"""
    if not is_share_relay((addr or {}).get("host"), (addr or {}).get("port")) or getattr(c, "tb_no_limit", False):
        return {}
    left = share_state(c).get("left") or 0
    if left <= 0:
        c.tb_no_limit = True                                 # 长期成员：这条连接上不用再问
        return {}
    return {"share_until": time.time() + left}


def check(alias):
    """快速测一台已保存主机的连通性（IP 池里的地址同时测）：{ok, via, ms, error, internal, addr, rows}。via=key 说明用密钥就能登录。"""
    try:
        p = _params(alias)
    except ConnectionError as e:
        return {"ok": False, "error": str(e)}
    if p.get("local"):
        return {**localhost.status(), "rows": []}
    res, rows = probe_all(p, timeout=6)
    c = res.pop("_client", None)
    if c is not None:
        if res.get("ok"):
            res.update(share_until(c, res.get("addr")))
        c.close()
    res["rows"] = [r for r in rows if r]
    _put_status(alias, {k: v for k, v in res.items() if k != "rows"})
    return res


def _run_stdin(c, cmd, stdin_bytes, timeout=62):
    return _with_path_fix(c, cmd, lambda line: _run_stdin_once(c, line, stdin_bytes, timeout))


def _run_stdin_once(c, cmd, stdin_bytes, timeout):
    """通过 SSH exec 通道执行命令并从 stdin 喂入数据（规避 Windows cmd.exe 8191 字符命令行限制与引号转义问题）。"""
    chan = _transport(c).open_session()
    chan.settimeout(timeout)
    try:
        chan.exec_command(cmd)
        if stdin_bytes:
            chan.sendall(stdin_bytes)
        chan.shutdown_write()
        out_chunks, err_chunks = [], []
        deadline = time.monotonic() + float(timeout or 60)
        while True:
            got = False
            while chan.recv_ready():
                chunk = chan.recv(16384)
                if not chunk:
                    break
                got = True
                out_chunks.append(chunk)
            while chan.recv_stderr_ready():
                chunk = chan.recv_stderr(4096)
                if not chunk:
                    break
                got = True
                err_chunks.append(chunk)
            if chan.exit_status_ready() and not chan.recv_ready() and not chan.recv_stderr_ready():
                break
            if time.monotonic() > deadline:
                break
            if not got:
                time.sleep(0.03)
        code = chan.recv_exit_status() if chan.exit_status_ready() else -1
        return (
            code,
            b"".join(out_chunks).decode("utf-8", "replace"),
            b"".join(err_chunks).decode("utf-8", "replace"),
        )
    finally:
        try:
            chan.close()
        except Exception:                                    # noqa: BLE001
            pass


def _run_long(c, cmd, timeout=3600, cap=0, partial=False, stop=None):
    """跑一条可能很久的命令（压缩/解压大文件）：边跑边把输出读走，免得缓冲区塞满卡住。返回 (退出码, 标准输出, 错误输出)。
    输出太长时默认只留最后 30KB（给提示用）；cap>0 表示要完整输出（搜索），最多收 cap 字节，超出就停。
    partial：到时间不报错，把已经收到的交出去，退出码给 -1。stop：返回真就不等了，同样给 -1（换了关键词，上一次搜索不用再跑）。"""
    chan = _transport(c).open_session()
    chan.exec_command(cmd)
    out, err = bytearray(), bytearray()
    t0 = time.time()
    nap = 0.005
    while True:
        got = False
        while chan.recv_ready():
            out += chan.recv(65536)
            got = True
        while chan.recv_stderr_ready():
            err += chan.recv_stderr(65536)
            got = True
        if cap:
            if len(out) > cap:
                chan.close()
                break
        elif len(out) > 60000:
            del out[:-30000]
        if len(err) > 60000:
            del err[:-30000]
        if chan.exit_status_ready() and not chan.recv_ready() and not chan.recv_stderr_ready():
            break
        if time.time() - t0 > timeout:
            chan.close()
            if partial:
                return -1, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
            raise TimeoutError("操作超时（%d 分钟）。" % (timeout // 60))
        if stop and stop():
            chan.close()
            return -1, "", ""
        nap = 0.005 if got else min(nap * 1.5, 0.1)                # 短命令别白等 0.1 秒
        if not got:
            time.sleep(nap)
    return chan.recv_exit_status(), out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
