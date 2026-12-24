# -*- coding: utf-8 -*-
"""Windows 防火墙放行：安装时让管理员确认一次，主程序和远程桌面以后都不再弹“是否允许网络访问”（2026-12-24 用户要求）。

不确认就不安装；装好的旧版本没放行过的，打开时要求确认，明确拒绝就退出。只有人点了“否”才算拒绝：
没人理会、两分钟后自动消失的不算（无人看管的电脑一退出就再也连不上了）；加不上规则的（防火墙服务停了、系统不让弹确认）也不拦着用。"""
import logging
import os
import sys
import time

log = logging.getLogger("majing.firewall")
NAMES = {"claudetoolbox.exe": "码境工具箱", "rustdesk.exe": "码境工具箱远程桌面"}
_KEY = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy"
SKIP = "fw_skip"                          # 设置项：确认过但没加上，记下是哪几个程序，不再反复要


def targets(main_exe):
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
    return [main_exe, os.path.join(base, "MajingToolbox", "rustdesk_home", "AppData", "Local", "rustdesk", "rustdesk.exe")]


def _norm(p):
    return os.path.normcase(os.path.normpath(os.path.expandvars(p.strip('"'))))


def _read():
    """(防火墙开着没有, 全部规则的原文)。普通权限就能读，几毫秒。"""
    import winreg
    on, rules = False, []
    for prof in ("StandardProfile", "PublicProfile"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _KEY + "\\" + prof) as k:
                on = on or bool(winreg.QueryValueEx(k, "EnableFirewall")[0])
        except OSError:
            on = True
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _KEY + r"\FirewallRules") as k:
        for i in range(winreg.QueryInfoKey(k)[1]):
            rules.append(str(winreg.EnumValue(k, i)[1]))
    return on, rules


def allowed(exe, rules):
    """入站 TCP、UDP 在专用和公用网络上都放行了，也没有“阻止”规则（阻止优先于放行）。"""
    exe, got = _norm(exe), set()
    for text in rules:
        kv = [x.split("=", 1) for x in text.split("|") if "=" in x]
        r = dict(kv)
        if r.get("Active") != "TRUE" or r.get("Dir") != "In" or _norm(r.get("App", "")) != exe:
            continue
        if r.get("Action") == "Block":
            return False
        if r.get("Action") != "Allow" or any(k.startswith(("LPort", "RPort", "LA", "RA", "IF")) for k in r):
            continue                                         # 只放行部分端口、地址的不算
        profs = [v for k, v in kv if k == "Profile"] or ["Private", "Public"]
        got |= {(p, f) for p in ([r["Protocol"]] if "Protocol" in r else ["6", "17"]) for f in profs}
    return all((p, f) in got for p in ("6", "17") for f in ("Private", "Public"))


def missing(main_exe):
    """还没放行的程序；防火墙关着或读不到就当不用管。"""
    if sys.platform != "win32":
        return []
    try:
        on, rules = _read()
    except OSError as e:
        log.warning("读不到防火墙规则：%s", e)
        return []
    return [x for x in targets(main_exe) if not allowed(x, rules)] if on else []


def need(main_exe):
    from majing.settings import settings
    m = missing(main_exe)
    return m if m and settings.get(SKIP) != sorted(map(_norm, m)) else []


def add(exes):
    """加放行规则，要管理员权限。同一个程序的“阻止”规则（以前弹窗点了取消留下的）一起删掉。"""
    import win32com.client
    rules = win32com.client.Dispatch("HNetCfg.FwPolicy2").Rules
    want = {_norm(x): x for x in exes}
    old = [r for r in rules if r.Direction == 1 and r.ApplicationName and _norm(r.ApplicationName) in want
           and (r.Action == 0 or r.Name in NAMES.values())]
    for i, r in enumerate(old):
        r.Name = "majing-old-%d-%d" % (os.getpid(), i)       # 只能按名字删，而别的程序可能重名：先改成独一无二的
        rules.Remove(r.Name)
    for x in want.values():
        rules.Add(_rule(x))


def _rule(exe):
    import win32com.client
    r = win32com.client.Dispatch("HNetCfg.FWRule")
    r.Name, r.ApplicationName = NAMES[os.path.basename(exe).lower()], exe
    r.Protocol, r.Direction, r.Action = 256, 1, 1            # 任何协议、入站、放行
    r.Profiles, r.Enabled = 0x7FFFFFFF, True                 # 所有网络
    return r


def ask(main_exe):
    """弹管理员确认并放行。返回 ok / refused（点了否）/ timeout（没人理）/ failed（没加上，以后不再要）。"""
    from majing.cli import setup
    from majing.settings import settings
    todo = need(main_exe)
    if not todo:
        return "ok"
    t = time.time()
    r = setup.run_admin(["self", "firewall"] + todo)
    dt = time.time() - t
    if r.get("cancelled") and dt > 0.5:                      # 不到半秒的不是人点的：系统策略直接拒绝了，根本没弹
        res = "refused" if dt < 110 else "timeout"           # 确认框两分钟没人理会自动消失，也报“已取消”
    else:
        left = missing(main_exe)
        res = "failed" if left else "ok"
        if left:
            settings.set(SKIP, sorted(map(_norm, left)))
    log.info("防火墙放行：%s（%.1f 秒，%s）", res, dt, r)
    return res
