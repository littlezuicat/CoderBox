# -*- coding: utf-8 -*-
"""退出工具箱账号：账号里的主机留在本机，还是从本机删掉（云端那份都还在）。界面和命令行共用。规则见 docs/共享与同步.md。"""
import logging
import threading
import time

from majing.core import account, devdisco, hostsync, sshhosts, sshkeys

log = logging.getLogger("majing.signout")
KEY_WAIT = 20                             # 一批主机撤密钥最多等多久


def summary():
    """退出时会问要不要删的主机（本机自己不算，列表里看不到它）。置顶的在前。"""
    hosts = [h for h in hostsync.leaving() if not devdisco.is_self_host(h)]
    hosts.sort(key=lambda h: (-int(h.get("pinned_at") or 0), h["alias"].lower()))
    return [{"alias": h["alias"], "name": h.get("remark") or h["alias"]} for h in hosts]


def _spots(h):
    return {(str(a["host"]).lower(), int(a.get("port") or 22)) for a in h.get("addrs") or [h] if a.get("host")}      # 同一个 IP 不同端口多半是几个容器，不算一台


def _revoke(going, staying):
    """从这些主机上撤掉本机的免密登录，免得账号退了、这台电脑还能登。返回没撤成的。
    留在本机的主机也在用的那台服务器不撤。当跳板的放到最后，不然它后面的主机就连不过去了。"""
    keep = set().union(*[_spots(h) for h in staying]) if staying else set()
    todo = {h["alias"]: h for h in going if h.get("common_key") and not (_spots(h) & keep) and not sshhosts.is_share_relay(h["host"], h["port"])}
    if not todo or not sshhosts.key_status()["exists"]:
        return []
    failed, lock = set(todo), threading.Lock()

    def one(alias):
        try:
            sshkeys.revoke_key(sshhosts._params(alias))
            with lock:
                failed.discard(alias)
        except Exception as e:                               # noqa: BLE001
            log.warning("没能撤掉 %s 上的免密登录：%s", alias, e)

    left = dict(todo)
    while left:
        jumps = {h.get("jump") for h in left.values()}
        batch = [a for a in left if a not in jumps] or list(left)
        ts = [threading.Thread(target=one, args=(a,), daemon=True) for a in batch]
        for t in ts:
            t.start()
        end = time.time() + KEY_WAIT
        for t in ts:
            t.join(max(0, end - time.time()))
        for a in batch:
            left.pop(a)
    with lock:
        return sorted(failed)


def _wipe():
    going = hostsync.leaving()
    left = hostsync.unsaved([h["alias"] for h in going])     # 没存到云端的删了就真没了
    going = [h for h in going if h["alias"] not in left]
    # 留下的主机还要经它中转的，也不能删
    jumps = []
    while True:
        names = {h["alias"] for h in going}
        need = {h.get("jump") for h in sshhosts.list_hosts() if h["alias"] not in names} & names
        if not need:
            break
        jumps += sorted(need)
        going = [h for h in going if h["alias"] not in need]
    names = {h["alias"] for h in going}
    keys = _revoke(going, [h for h in sshhosts.list_hosts() if h["alias"] not in names])
    gone = []
    for h in going:
        try:
            sshhosts.delete_host(h["alias"])
            gone.append(h["alias"])
        except Exception as e:                               # noqa: BLE001
            log.warning("从本机删除 %s 失败：%s", h["alias"], e)
            left.append(h["alias"])
    hostsync.forget_hosts(gone)
    log.info("退出登录：从本机删掉 %d 台，留下 %s，密钥没撤成 %s", len(gone), left + jumps, keys)
    return {"gone": gone, "left": left, "jumps": jumps, "keys": keys}


def leave(ua, wipe=False):
    """退出登录。返回 {ok, status, gone 删掉的, left 没存到云端所以没删的, jumps 别的主机还要经它中转所以没删的, keys 免密登录没撤成的}。"""
    out = {"gone": [], "left": [], "jumps": [], "keys": []}
    try:
        devdisco.monitor.bye()                               # 退出前先下线（退出后就没有凭证了）
        devdisco.leave()
    except Exception:                                        # noqa: BLE001
        log.exception("收走同账号设备失败")
    if wipe:
        hostsync.monitor._run_once(wait=True)                # 先把还没传的传上去
    with hostsync.monitor._run_lock:                         # 退完之前不许后台再同步，不然刚删掉的又从云端下来了
        if wipe:
            try:
                out = _wipe()
            except Exception:                                # noqa: BLE001
                log.exception("删除账号里的主机失败")
                out["left"] = [h["alias"] for h in hostsync.leaving()]
        r = account.unbind(ua)
        hostsync.monitor.on_account_unbind()
    return {**r, **out}
