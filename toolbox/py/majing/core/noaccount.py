# -*- coding: utf-8 -*-
"""2.2 起没有账号和主机同步了。老版本升上来的，第一次启动时收一次尾：
· 从云端来的主机都留在本机，当普通主机用；
· 自动加的“同账号设备”（地址是 .rev.majing，靠账号才连得上）从列表收走；其中有原来连法的（手动加的，后来改走设备通道）换回去；
· 登录凭证、同步状态删掉，名字接着用。动 ssh config 之前先留一份备份。云端的数据不在这里删。"""
import json
import logging
import os
import shutil
import time

import requests

from majing.core import sshconf, sshhosts
from majing.settings import settings

log = logging.getLogger("majing.ssh")
SUFFIX = ".rev.majing"
FILES = ("account.bin", "hostsync_meta.json", "hostsync_state.json", "hostsync.bin", "devdisco.json")
API = "https://www.zuicat.cn/toolbox/api/account"


def _device(h):
    return next((a["host"].lower()[:-len(SUFFIX)] for a in h.get("addrs") or [] if a["host"].lower().endswith(SUFFIX)), "")


def _read(name):
    try:
        with open(os.path.join(sshconf._data_dir(), name), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _backup():
    d = os.path.join(sshconf._data_dir(), "backup-account-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(d, exist_ok=True)
    for p in (os.path.join(sshhosts.ssh_dir(), "config"), os.path.join(sshconf._data_dir(), "devdisco.json"), sshconf._pool_path()):
        if os.path.isfile(p):
            shutil.copy2(p, d)


def _take_away():
    moved = _read("devdisco.json").get("moved") or {}
    hosts = sshhosts.list_hosts()
    names = {h["alias"] for h in hosts}
    for h in [x for x in hosts if _device(x)]:
        o = moved.get(_device(h))
        if o:
            jump = o.get("jump") or ""
            sshhosts.save_host({"alias": h["alias"], **{k: o.get(k) for k in ("host", "port", "user", "identity", "addrs")}, "jump": jump if jump in names else ""}, h["alias"])
        else:
            sshhosts.delete_host(h["alias"])
        log.info("去掉账号：主机 %s %s", h["alias"], "换回原来的连法" if o else "靠账号才连得上，已从列表收走")


def _sign_out():
    """接着用账号的名字，再让服务器作废这次登录。连不上就算了，本机的凭证照删。"""
    try:
        with open(os.path.join(sshconf._data_dir(), "account.bin"), "rb") as f:
            tok = sshconf._unprotect(f.read()).decode("utf-8")
        if not tok.startswith("tb_"):
            return
        h = {"Authorization": "Bearer " + tok, "Accept": "application/json"}
        name = ((requests.get(API + "/me", headers=h, timeout=8).json() or {}).get("user") or {}).get("username")
        if name:
            settings.set("nickname", name)
        requests.post(API + "/logout", json={}, headers=h, timeout=8)
    except Exception as e:                                   # noqa: BLE001
        log.info("去掉账号：没能通知服务器（%s）", type(e).__name__)


def run():
    """返回主机列表有没有动过。出错就整个留着，下次启动再试。"""
    have = [f for f in FILES if os.path.exists(os.path.join(sshconf._data_dir(), f))]
    auto = [h for h in sshhosts.list_hosts() if _device(h)]
    if not have and not auto:
        return False
    try:
        if auto:
            _backup()
            _take_away()
        _sign_out()
        for f in have:
            os.remove(os.path.join(sshconf._data_dir(), f))
    except Exception:                                        # noqa: BLE001
        log.exception("去掉账号的收尾没做完，下次启动再试")
    return bool(auto)
