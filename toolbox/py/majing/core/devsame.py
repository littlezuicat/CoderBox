# -*- coding: utf-8 -*-
"""手动加的主机，其实是某台同账号设备（2026-12-23 用户需求：622 从网线换成 WiFi，地址变了，列表里就成了两台）。

认：从设备通道（工具箱内置 SSH）进去连它自己的系统 sshd，主机公钥和手动那条记录的一致、登录用户也一样，才算同一台。
    只看内网 IP 不行，192.168.1.x 到处都有。
并：只留手动那条（名字、备注、置顶都不变）——
    · 新地址连得上（先照原来的跳板试，再直连），就把旧内网地址换成新的，同步给其它电脑；
    · 连不上（WiFi 常把设备互相隔开），就让它改走设备通道，原来的设置记在 devdisco.json 的 moved 里，
      对方换回来或换到连得上的地址时自动恢复。这期间它算自动发现的设备，不上云，云端那份原样留着。
devdisco._sync_hosts 里先调 restore、最后调 merge；都在它的锁里跑，st 由它保存。"""
import logging
import threading
import time

import paramiko

log = logging.getLogger("majing.devdisco")
RETRY = 600                               # 没成功的多久再试一次
RETRY_CLOSED = 6 * 3600                   # 对方没开系统 SSH
_T0 = time.time()
_NEXT = {}                                # 设备 ID -> (那时的内网地址, 下次可以再试的时间)
FIELDS = ("host", "port", "user", "jump", "identity", "addrs")


def _pub(k):
    return "%s %s" % (k.get_name(), k.get_base64())


def _key_via(client, host, port):
    """经一条已有的 SSH 连接转发到 host:port，拿那头的主机公钥；只握手不登录，不通返回 ""。"""
    t = None
    try:
        t = paramiko.Transport(client.get_transport().open_channel("direct-tcpip", (host, port), ("127.0.0.1", 0), timeout=6))
        t.set_log_channel("majing.probe")
        t.banner_timeout = 5
        t.start_client(timeout=6)
        return _pub(t.get_remote_server_key())
    except Exception:                                        # noqa: BLE001
        return ""
    finally:
        if t is not None:
            t.close()


def _reach(h, addrs, keys):
    """addrs 里哪个地址现在连得上、并且主机公钥就是 keys 里的。返回 (地址, 用不用跳板, 公钥) 或 None。"""
    from majing.core import sshconf, sshhosts, sshpool
    jump = h.get("jump") or ""
    if jump and any(x["alias"] == jump for x in sshhosts.list_hosts()):
        try:
            c = sshpool.exec_client(jump)
        except Exception as e:                               # noqa: BLE001
            log.info("核对新地址：跳板 %s 连不上：%s", jump, e)
        else:
            for a in addrs:
                k = _key_via(c, a["host"], a["port"])
                if k and k in keys:
                    return a, True, k
    for a in addrs:
        k = sshconf._probe_server_key(a["host"], a["port"], timeout=2)
        if k and k in keys:
            return a, False, k
    return None


def _candidates(h, p):
    """对方现在的内网地址，端口用主机原来的；和原来一样的排前面。"""
    old = {str(a.get("host") or "").lower() for a in h.get("addrs") or []}
    ips = [str(x) for x in p.get("lan_ips") or [] if x]
    return [{"host": ip, "port": int(h.get("port") or 22)} for ip in sorted(ips, key=lambda x: x.lower() not in old)]


def _with_new(h, a, by_jump):
    """把旧的内网地址换成 a（域名、公网地址不动）。"""
    from majing.core import sshconf
    rest = [x for x in h.get("addrs") or [] if sshconf.is_internal(x["host"]) is not True]
    addrs = [a] + [{k: x[k] for k in ("host", "port", "user") if x.get(k)} for x in rest]
    return {**{k: h.get(k) for k in FIELDS}, "host": a["host"], "port": a["port"], "addrs": addrs, "jump": (h.get("jump") or "") if by_jump else ""}


def _save(alias, h):
    from majing.core import sshhosts
    jump = h.get("jump") or ""
    if jump and not any(x["alias"] == jump for x in sshhosts.list_hosts()):
        jump = ""
    return sshhosts.save_host({"alias": alias, **{k: h.get(k) for k in FIELDS}, "jump": jump}, alias)


def moved(st):
    m = st.get("moved")
    return m if isinstance(m, dict) else st.setdefault("moved", {})


def moved_aliases(dev=None):
    """现在改走设备通道的手动主机在云端的名字（dev 不给就是全部）。这期间云端那份是旧地址，不能写回本机。"""
    from majing.core import devdisco
    return {o.get("cloud") for d, o in moved(devdisco._load_state()).items() if dev in (None, d)} - {None, ""}


def _changed_address(alias, a, key):
    from majing.core import hostsync, sshconf, sshhosts
    sshconf._remember_host_key(a["host"], a["port"], key)
    try:                                                     # 原生 ssh / VS Code 第一次连新地址不用再敲 yes
        sshhosts._trust_openssh_known_host(a["host"], a["port"], paramiko.hostkeys.HostKeyEntry.from_line("x " + key).key)
    except Exception as e:                                   # noqa: BLE001
        log.info("写 known_hosts 失败：%s", e)
    hostsync.mark_host_updated(alias)


def restore(peers, st):
    """改走设备通道的主机：对方有了连得上的地址就换回原来的连法。返回恢复了的设备 ID。"""
    from majing.core import devdisco, sshhosts
    done = set()
    hosts = sshhosts.list_hosts()
    by_dev = {devdisco.device_of_host(h): h for h in hosts if h.get("auto")}
    manual = {h["alias"] for h in hosts if not h.get("auto")}
    for dev, o in list(moved(st).items()):
        cur = by_dev.get(dev)
        if cur is None or o["alias"] in manual:              # 用户删掉了、手动改了地址，或者上次没改成
            moved(st).pop(dev)
            continue
        o["alias"] = cur["alias"]                            # 用户可能改了名
        p = next((x for x in peers if x.get("device_id") == dev), None)
        try:
            if p and _restore_one(dev, o, p):
                moved(st).pop(dev)
                done.add(dev)
        except Exception as e:                               # noqa: BLE001
            log.warning("恢复主机 %s 原来的连法失败：%s", o["alias"], e)
    return done


def _restore_one(dev, o, p):
    from majing.core import hostsync
    cands = _candidates(o, p)
    ips = [a["host"] for a in cands]
    if not cands or not _due(dev, ips):
        return False
    _later(dev, ips)
    hit = None if _in_use(o["alias"]) else _reach(o, cands, set(o.get("keys") or []))      # 正开着就先不换，等下次
    if not hit:
        return False
    a, by_jump, key = hit
    same = any(x["host"] == a["host"] for x in o["addrs"])
    _save(o["alias"], o if same else _with_new(o, a, by_jump))
    if o["alias"] != o["cloud"]:
        hostsync.mark_host_deleted(o["cloud"])
    if not same or o["alias"] != o["cloud"]:
        _changed_address(o["alias"], a, key)
    _NEXT.pop(dev, None)
    log.info("主机 %s 又能直接连了，恢复原来的连法（%s）", o["alias"], a["host"])
    return True


def _due(dev, ips):
    sig, t = _NEXT.get(dev) or (None, 0)
    return sig != ips or time.time() >= t


def _later(dev, ips):
    _NEXT[dev] = (ips, time.time() + RETRY)


def want_retry(devs):
    """在线的设备里有没有上次没成功、现在该再试的。"""
    return any(time.time() >= _NEXT[d][1] for d in devs if d in _NEXT)


def _in_use(alias):
    """这条主机正开着文件页或终端：不在用户眼皮底下删它。刚启动那会儿除外（还没来得及打开什么）。"""
    from majing.core import sshpool
    return time.time() - _T0 > 60 and alias in sshpool._POOL


def merge(peers, st, save):
    """自动加的设备和手动加的主机是同一台：只留手动那条。返回 [(去掉的名字, 留下的名字, 设备 ID, 是不是还走设备通道)]。
    save() 把 st 写进文件：原来的设置要先存好再动主机，中途退出也找得回来。"""
    from majing.core import sshconf
    out = []
    hk = sshconf._load_all_known_host_keys()
    for p in peers:
        try:
            r = _merge_one(p, st, save, hk)
            if r:
                out.append(r)
        except Exception as e:                               # noqa: BLE001
            log.warning("整理同账号设备 %s 和已有主机失败：%s", p.get("device_id"), e)
    return out


def _use_new(h, hit, dev):
    _save(h["alias"], _with_new(h, hit[0], hit[1]))
    _changed_address(h["alias"], hit[0], hit[2])
    log.info("主机 %s 就是同账号设备 %s，地址换成 %s", h["alias"], dev, hit[0]["host"])


def _merge_one(p, st, save, hk):
    from majing.core import devdisco, sshconf, sshhosts, sshpool
    dev = p.get("device_id") or ""
    hosts = sshhosts.list_hosts()
    auto = next((h for h in hosts if h.get("auto") and devdisco.device_of_host(h) == dev), None)
    if dev in moved(st):
        return None
    mine = []
    for h in hosts:
        if h.get("auto") or h.get("temp_share"):
            continue
        keys = set(sshconf._collect_host_keys(h["addrs"], hk))
        if keys:
            mine.append((h, keys))
    cands = [str(x) for x in p.get("lan_ips") or []]
    if not auto:                                             # 自动那条被用户删过：没有设备通道可用，只能看以前认出来的那条能不能换到新地址
        mine = [(h, k) for h, k in mine if (st.get("same") or {}).get(h["alias"]) == dev and not {a["host"] for a in h["addrs"]} & set(cands)]
    if not mine:
        _NEXT.pop(dev, None)
        return None
    if not _due(dev, cands):
        return None
    _later(dev, cands)
    if not auto:
        hit = _reach(mine[0][0], _candidates(mine[0][0], p), mine[0][1])
        if hit:
            _use_new(mine[0][0], hit, dev)
            _NEXT.pop(dev, None)
        return None
    if _in_use(auto["alias"]):
        return None
    try:
        c = sshpool.exec_client(auto["alias"])
        seen = {port: _key_via(c, "127.0.0.1", port) for port in sorted({int(h["port"]) for h, _ in mine} & {22} | {
            int(h["port"]) for h, _ in mine if (st.get("same") or {}).get(h["alias"]) == dev})}
        hits = [(h, keys) for h, keys in mine if seen.get(int(h["port"])) in keys]
        if not hits:
            # 都问到了、没有对得上的：对方换地址之前不再问；没开 SSH 的隔久一点再看
            _NEXT[dev] = (cands, float("inf") if all(seen.values()) else time.time() + RETRY_CLOSED)
            return None
        who = sshhosts._run(c, "whoami", timeout=15)[1].strip().replace("\\", "/").split("/")[-1].lower()
    except Exception as e:                                   # noqa: BLE001
        log.info("核对同账号设备 %s 是不是已有的主机：没连上：%s", dev, e)
        return None
    hits = [x for x in hits if (x[0].get("user") or "").lower() == who]
    if not hits:
        _NEXT[dev] = (cands, float("inf"))
        return None
    h, keys = min(hits, key=lambda x: (st.get("same") or {}).get(x[0]["alias"]) != dev)
    alias = h["alias"]
    hit = _reach(h, _candidates(h, p), keys)
    if hit:
        _use_new(h, hit, dev)
    elif _reach(h, h["addrs"][:4], keys):
        return None                                          # 原来的地址还通：别动它
    else:
        moved(st)[dev] = {"alias": alias, "cloud": alias, "keys": sorted(keys), **{k: h.get(k) for k in FIELDS}}
        save()
        _save(alias, {**{k: auto.get(k) for k in FIELDS}, "jump": ""})
        log.info("主机 %s 就是同账号设备 %s，新地址连不上，先走设备通道", alias, dev)
    for x in sshhosts.list_hosts():                          # 别的主机拿自动那条当跳板的，改指过来
        if x.get("jump") == auto["alias"] and x["alias"] != alias:
            _save(x["alias"], {**x, "jump": alias})
    sshhosts.delete_host(auto["alias"])
    _NEXT.pop(dev, None)
    return auto["alias"], alias, dev, not hit
