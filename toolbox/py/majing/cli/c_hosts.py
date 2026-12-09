# -*- coding: utf-8 -*-
"""coderland hosts：主机管理（和工具箱「SSH 管理」、~/.ssh/config 是同一份数据）。"""
import getpass
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from majing.cli.base import CliError, kv, need_host, table, time_h, unwrap


# ---------------------------------------------------------------- 解析 ssh 命令（和界面里“使用命令添加”同一套规则）
def parse_ssh_cmd(text):
    """ssh -p 2222 -i ~/.ssh/k user@host → {host, port, user, identity}；也认 -l、-o Port=/User=/HostName=/IdentityFile=、-p2222 连写。认不出主机返回 None。"""
    toks = [t.strip("\"'") if (t[:1] in "\"'" and t[-1:] == t[:1] and len(t) > 1) else t for t in re.findall(r"\"[^\"]*\"|'[^']*'|\S+", text.strip())]
    if not toks:
        return None
    i = 1 if re.match(r"^(.*[/\\])?ssh(\.exe)?$", toks[0], re.I) else 0
    host = user = identity = ""
    port = 0
    with_arg = {"-b", "-c", "-D", "-E", "-e", "-F", "-I", "-J", "-L", "-m", "-O", "-Q", "-R", "-S", "-W", "-w"}
    while i < len(toks):
        t = toks[i]
        if t.startswith("-"):
            flag, rest = t[:2], t[2:]

            def val():
                nonlocal i
                if rest:
                    return rest
                i += 1
                return toks[i] if i < len(toks) else ""
            if flag == "-p":
                port = int(re.match(r"\d*", val()).group(0) or 0)
            elif flag == "-l":
                user = val()
            elif flag == "-i":
                identity = val()
            elif flag == "-o":
                m = re.match(r"^(\w+)[= ]\s*(.*)$", val())
                if m:
                    k = m.group(1).lower()
                    if k == "port":
                        port = int(re.match(r"\d*", m.group(2)).group(0) or 0) or port
                    elif k == "user":
                        user = m.group(2)
                    elif k == "hostname":
                        host = host or m.group(2)
                    elif k == "identityfile":
                        identity = m.group(2)
            elif flag in with_arg and not rest:
                i += 1
            i += 1
            continue
        if not host:
            m = re.match(r"^(?:([^@]+)@)?(\[[^\]]+\]|[^:@\s]+)(?::(\d+))?$", t)
            if not m:
                return None
            if m.group(1):
                user = m.group(1)
            host = m.group(2).strip("[]")
            if m.group(3) and not port:
                port = int(m.group(3))
        break                                              # 主机后面是要在远端执行的命令，不管它
    return {"host": host, "port": port or 22, "user": user, "identity": identity} if host else None


def _addr_of(s):
    """'host' / 'host:port' / '[v6]:port' → {host, port}"""
    m = re.match(r"^(\[[^\]]+\]|[^:]+)(?::(\d+))?$", s.strip())
    if not m:
        raise CliError("E_USAGE", "地址“%s”格式不对。" % s, "写成 主机 或 主机:端口，比如 192.168.1.5:22。")
    return {"host": m.group(1).strip("[]"), "port": int(m.group(2) or 22)}


def _password(a):
    """密码来源：--password-stdin（读一行）> --password-env 变量名 > --password（会出现在进程列表里，不推荐）。"""
    if getattr(a, "password_stdin", False):
        line = sys.stdin.readline() if sys.stdin else ""
        pw = line.rstrip("\r\n")
        if not pw:
            raise CliError("E_USAGE", "--password-stdin 没读到密码。", "例如：echo 密码 | coderland hosts add ... --password-stdin")
        return pw
    env = getattr(a, "password_env", None)
    if env:
        pw = os.environ.get(env, "")
        if not pw:
            raise CliError("E_USAGE", "环境变量 %s 没有设置或为空。" % env)
        return pw
    return getattr(a, "password", None) or ""


def _status_of(h, st):
    s = st.get(h["alias"]) or {}
    if not s:
        return {"state": "unknown"}
    return {"state": "online" if s.get("ok") else "offline", "via": s.get("via"), "ms": s.get("ms"), "error": s.get("error"), "checked_at": s.get("t")}


def _host_json(h, st):
    return {"alias": h["alias"], "host": h["host"], "port": h["port"], "user": h["user"], "jump": h.get("jump", ""), "identity": h["identity"],
            "has_password": h["has_password"], "common_key": h["common_key"], "addrs": [{"host": x["host"], "port": x["port"]} for x in h["addrs"]],
            "status": _status_of(h, st)}


def _state_text(s):
    if s["state"] == "unknown":
        return "未检测"
    if s["state"] == "online":
        return "在线(%s)" % ("密钥" if s.get("via") == "key" else "密码")
    return "离线"


def _target(h):
    return "%s%s%s" % ((h["user"] + "@") if h["user"] else "", h["host"], (":%d" % h["port"]) if h["port"] != 22 else "")


def _check_many(aliases, ctx):
    from majing.core import sshhosts

    def one(al):
        try:
            return al, sshhosts.check(al)
        except Exception as e:                               # noqa: BLE001
            return al, {"ok": False, "error": str(e)}
    with ThreadPoolExecutor(max_workers=6) as ex:
        return dict(ex.map(one, aliases))


# ---------------------------------------------------------------- 命令
def cmd_list(ctx, a):
    from majing.core import sshhosts
    hs = sshhosts.list_hosts()
    if a.check and hs:
        ctx.note("正在检测 %d 台主机的连通性…" % len(hs))
        _check_many([h["alias"] for h in hs], ctx)
    st = sshhosts.load_status()
    rows = [_host_json(h, st) for h in hs]
    ctx.out({"hosts": rows, "count": len(rows)}, lambda: table(
        [{"alias": r["alias"], "target": _target({**r}), "jump": r["jump"] or "-", "status": _state_text(r["status"]),
          "checked": time_h(r["status"].get("checked_at")) if r["status"].get("checked_at") else ""} for r in rows],
        [("alias", "别名"), ("target", "地址"), ("jump", "跳板"), ("status", "状态"), ("checked", "上次检测")]) + "\n\n共 %d 台。状态是上次检测的结果，加 --check 现在重新检测。" % len(rows))


def cmd_show(ctx, a):
    from majing.core import sshhosts
    h = need_host(a.alias)
    st = sshhosts.load_status()
    j = _host_json(h, st)
    key = sshhosts.key_status()

    def text():
        s = j["status"]
        return kv([
            ("别名", j["alias"]), ("地址", "、".join("%s:%d" % (x["host"], x["port"]) for x in j["addrs"])), ("用户名", j["user"] or "（未写，用本机用户名）"),
            ("跳板", j["jump"] or "无（直连）"), ("私钥", j["identity"] or "无"), ("通用密钥", "是" if j["common_key"] else "否"),
            ("已存密码", "是" if j["has_password"] else "否"), ("状态", _state_text(s) + ((" · 上次检测 " + time_h(s["checked_at"])) if s.get("checked_at") else "")),
            ("最近错误", s.get("error"))])
    ctx.out({"host": j, "key": key}, text)


def _base_dict(a):
    return {}


def cmd_add(ctx, a):
    from majing.core import sshhosts
    h = {"user": "", "identity": "", "password": ""}
    if a.cmd_line:
        r = parse_ssh_cmd(a.cmd_line)
        if not r:
            raise CliError("E_USAGE", "没认出这条 ssh 命令里的主机：%s" % a.cmd_line, "格式像：--cmd \"ssh -p 2222 root@1.2.3.4\"")
        h.update(user=r["user"], identity=r["identity"])
        host, port = r["host"], r["port"]
    else:
        host, port = "", 22
    if a.host:
        ad = _addr_of(a.host)
        host, port = ad["host"], (a.port or ad["port"])
    if a.port:
        port = a.port
    if not host:
        raise CliError("E_USAGE", "没有给主机地址。", "用 --host 1.2.3.4（可带 :端口），或 --cmd \"ssh -p 22 用户@主机\"。")
    if a.user:
        h["user"] = a.user
    if a.identity:
        h["identity"] = a.identity
    pw = _password(a)
    if pw:
        h["password"] = pw
    addrs = [{"host": host, "port": int(port)}] + [_addr_of(x) for x in (a.addr or [])]
    alias = a.alias or re.sub(r"[^A-Za-z0-9._-]", "-", host if int(port) == 22 else "%s-%s" % (host, port))[:64]
    if any(x["alias"] == alias for x in sshhosts.list_hosts()):
        raise CliError("E_USAGE", "别名“%s”已经存在。" % alias, "换个别名，或用 coderland hosts edit %s 修改它。" % alias)
    h.update(alias=alias, user=h["user"] or "root", addrs=addrs)
    if a.jump:
        need_host(a.jump)
        h["jump"] = a.jump
    tested = None
    if not a.no_test:
        ctx.note("正在测试连接 %s…" % _target({"user": h["user"], "host": host, "port": int(port)}))
        t = sshhosts.test({**h, "port": int(port)})
        tested = {"ok": bool(t.get("ok")), "via": t.get("via"), "os": t.get("os"), "error": t.get("error")}
        if not t.get("ok") and not a.save_anyway:
            msg = t.get("error") or "连接失败。"
            auth = "认证" in msg or "密码或密钥" in msg or "没有密码" in msg
            raise CliError("E_AUTH" if auth else "E_CONNECT", msg,
                           ("补上密码（--password-stdin / --password-env）或私钥（--identity），" if auth else "检查地址、端口、网络（或 --jump 经跳板），") + "再试一次；只想先存下来就加 --save-anyway。")
    try:
        saved = sshhosts.save_host(h)
    except ValueError as e:
        raise CliError("E_USAGE", str(e))
    except OSError as e:
        raise CliError("E_IO", "写入 ssh 配置失败：%s" % e, "检查 %s 是否被占用或没有写权限。" % os.path.join(sshhosts.ssh_dir(), "config"), exit_code=1)
    ctx.out({"host": {"alias": saved["alias"], "host": saved["host"], "port": saved["port"], "user": saved["user"]}, "test": tested},
            lambda: "已添加主机 %s（%s）。%s" % (saved["alias"], _target(saved), (" 连接测试：" + ("成功" if tested["ok"] else "失败（已按 --save-anyway 保存）")) if tested else " 没有测试连接。"))


def cmd_edit(ctx, a):
    from majing.core import sshhosts
    cur = need_host(a.alias)
    addrs = [{"host": x["host"], "port": x["port"]} for x in cur["addrs"]]
    if a.host or a.port:
        ad = _addr_of(a.host) if a.host else {"host": addrs[0]["host"], "port": addrs[0]["port"]}
        if a.port:
            ad["port"] = a.port
        addrs[0] = ad
    if a.addr is not None:
        addrs = [addrs[0]] + [_addr_of(x) for x in a.addr]
    h = {"alias": a.rename or cur["alias"], "user": cur["user"] if a.user is None else a.user, "identity": cur["identity"] if a.identity is None else a.identity,
         "addrs": addrs}
    if a.no_jump:
        h["jump"] = ""
    elif a.jump:
        need_host(a.jump)
        h["jump"] = a.jump
    elif cur.get("jump"):
        h["jump"] = cur["jump"]
        if not any(x["alias"] == cur["jump"] for x in sshhosts.list_hosts()):
            h["keep_jump"] = True                              # ssh config 里手写的 ProxyJump（不是别名）：原样保留
    pw = _password(a)
    if pw:
        h["password"] = pw
    try:
        saved = sshhosts.save_host(h, cur["alias"])
    except ValueError as e:
        raise CliError("E_USAGE", str(e))
    except OSError as e:
        raise CliError("E_IO", "写入 ssh 配置失败：%s" % e, exit_code=1)
    res = None
    if a.test:
        r = sshhosts.check(saved["alias"])
        res = {"ok": bool(r.get("ok")), "via": r.get("via"), "error": r.get("error")}
    ctx.out({"host": {"alias": saved["alias"], "host": saved["host"], "port": saved["port"], "user": saved["user"], "jump": saved.get("jump", "")}, "test": res},
            lambda: "已更新主机 %s（%s）。%s" % (saved["alias"], _target(saved), (" 连接测试：" + ("成功" if res["ok"] else "失败：" + str(res["error"]))) if res else ""))


def cmd_rm(ctx, a):
    from majing.core import sshhosts
    need_host(a.alias)
    ctx.confirm("删除主机 %s（只删工具箱和 ~/.ssh/config 里的这一项，不动服务器，也不删私钥文件）？" % a.alias)
    sshhosts.delete_host(a.alias)
    ctx.out({"removed": a.alias}, "已删除主机 %s。" % a.alias)


def cmd_check(ctx, a):
    from majing.core import sshhosts
    aliases = a.aliases or [h["alias"] for h in sshhosts.list_hosts()]
    for al in aliases:
        need_host(al)
    if not aliases:
        raise CliError("E_NOT_FOUND", "还没有任何主机。", "先 coderland hosts add。")
    ctx.note("正在检测 %d 台主机…" % len(aliases))
    t0 = time.time()
    res = _check_many(aliases, ctx)
    rows = []
    for al in aliases:
        r = res.get(al) or {}
        rows.append({"alias": al, "ok": bool(r.get("ok")), "via": r.get("via"), "ms": r.get("ms"), "addr": ("%s:%s" % (r["addr"]["host"], r["addr"]["port"])) if r.get("addr") else None,
                     "error": None if r.get("ok") else (r.get("error") or "连接失败")})
    ok = sum(1 for r in rows if r["ok"])
    ctx.out({"results": rows, "online": ok, "total": len(rows), "seconds": round(time.time() - t0, 1)}, lambda: table(
        [{"alias": r["alias"], "st": ("在线(%s) %sms" % ("密钥" if r["via"] == "key" else "密码", r["ms"])) if r["ok"] else "离线", "addr": r["addr"] or "", "err": r["error"] or ""} for r in rows],
        [("alias", "别名"), ("st", "状态"), ("addr", "实际地址"), ("err", "原因")]) + "\n\n在线 %d / %d 台。" % (ok, len(rows)))
    return 0 if ok == len(rows) else 1


def cmd_key(ctx, a):
    from majing.core import sshhosts
    if a.all or a.aliases:
        targets = None
        if a.aliases:
            for al in a.aliases:
                need_host(al)
            targets = a.aliases
        results = []
        if targets is None:
            ctx.note("给所有主机配通用密钥（没有密码又连不上的会跳过）…")
            r = sshhosts.setup_key_all(lambda i, n, al: ctx.note("[%d/%d] %s" % (i + 1, n, al)))
            results = r["results"]
        else:
            for al in targets:
                ctx.note("给 %s 配通用密钥…" % al)
                r = sshhosts.setup_key_for(al)
                results.append({"alias": al, "ok": bool(r.get("ok")), "error": r.get("error", "")})
        bad = [x for x in results if not x["ok"]]
        ctx.out({"results": results, "failed": len(bad), "key": sshhosts.key_status()}, lambda: table(
            [{"alias": x["alias"], "st": "成功" if x["ok"] else "失败", "err": x["error"]} for x in results], [("alias", "别名"), ("st", "结果"), ("err", "原因")]))
        if bad and len(bad) == len(results):
            raise CliError("E_AUTH", "没有一台配成功。", "先让这些主机能登录（hosts edit --password-stdin 补密码，或检查网络），再重试。", failed=[x["alias"] for x in bad])
        return 1 if bad else 0
    st = sshhosts.key_status()
    pub = ""
    if st["exists"]:
        try:
            with open(st["path"] + ".pub", encoding="utf-8") as f:
                pub = f.read().strip()
        except OSError:
            pass
    ctx.out({"key": st, "public_key": pub}, lambda: (kv([("私钥", st["path"]), ("指纹", st.get("fingerprint")), ("公钥", pub)]) if st["exists"]
                                                    else "还没有通用密钥。运行 coderland hosts key <主机别名> 会自动生成并配到那台主机上。"))


# ---------------------------------------------------------------- coderland -ssh <设备码>（连接共享设备）
def _ensure_coderland_login(ctx, timeout=300, no_browser=False):
    """主控连接共享设备前校验码境账号登录；未登录时在交互终端里提示并 3 秒后自动跳浏览器授权。"""
    from majing import APP_VERSION
    from majing.core import account
    tok = account.token()
    st = account.status(APP_VERSION) if tok else {"bound": False}
    if st.get("bound") and not st.get("offline"):
        return st
    if st.get("bound") and st.get("offline"):
        raise CliError("E_NETWORK", "暂时连不上码境服务器，无法验证登录状态。", "检查网络后重试。")
    expired = bool(st.get("expired"))
    interactive = (not ctx.json) and bool(sys.stdin and sys.stdin.isatty())
    if not interactive:
        raise CliError("E_NOT_BOUND", "码境账号登录已过期。" if expired else "连接共享设备需要先登录码境账号。",
                       "先运行 coderland account login 登录码境账号。")
    tip = "码境账号登录已过期，3 秒后自动打开浏览器重新登录…（按 Ctrl+C 取消）" if expired else "未登录码境账号，3 秒后自动打开浏览器前往登录…（按 Ctrl+C 取消）"
    print(tip, file=sys.stderr, flush=True)
    time.sleep(3)
    r = account.start(APP_VERSION)
    if not r.get("ok"):
        raise CliError("E_NETWORK", str(r.get("error") or "发起登录授权失败。"), "检查网络（需要能访问 code.zuicat.cn）。")
    print("请在浏览器里核对授权码 %s 后点“授权”：\n  %s" % (r["user_code"], r["url"]), file=sys.stderr, flush=True)
    if not no_browser:
        try:
            import webbrowser
            webbrowser.open(r["url"])
        except Exception:                                    # noqa: BLE001
            pass
    deadline = time.time() + min(int(r.get("expires_in", 600)), int(timeout or 300))
    while time.time() < deadline:
        time.sleep(2)
        p = account.poll(r["device_code"], APP_VERSION)
        if p["state"] == "pending":
            continue
        if p["state"] == "ok":
            s = p["status"]
            print("✓ 登录成功：%s" % (s.get("username") or s.get("name") or ""), file=sys.stderr, flush=True)
            return s
        raise CliError("E_NOT_BOUND", {"denied": "授权被拒绝。", "expired": "授权码已过期。"}.get(p["state"], p.get("error") or "授权失败。"),
                       "重新运行 coderland -ssh 或 coderland account login。")
    raise CliError("E_TIMEOUT", "等待登录授权超时。", "重新运行并在浏览器里点“授权”。")


def cmd_share_ssh(ctx, a):
    from majing.core import sharetunnel, sshhosts
    code = (a.code or "").strip()
    if not code or not sharetunnel.NAME_RE.match(code):
        raise CliError("E_USAGE", "设备码“%s”格式不对。" % code, "请直接复制对方共享窗口里的命令，例如：coderland -ssh d8f3a2c1")

    _ensure_coderland_login(ctx, timeout=a.login_timeout, no_browser=a.no_browser)

    existing = sshhosts.find_share_host(code)
    interactive = (not ctx.json) and bool(sys.stdin and sys.stdin.isatty())
    pw = _password(a)

    # 若之前已保存且密钥仍有效（对方未关闭共享），无需重输密码
    key_ready = False
    if not pw and existing and sshhosts.key_status().get("exists"):
        ctx.note("检测到已保存主机「%s」，先尝试密钥连接…" % existing["alias"])
        t = sshhosts.test({"alias": existing["alias"], "host": sharetunnel.CFG["host"], "port": int(sharetunnel.CFG["port"]),
                           "user": code, "password": "", "identity": existing.get("identity") or sshhosts.key_path()})
        if t.get("ok"):
            key_ready = True

    alias = (a.alias or "").strip()
    if not alias:
        default_alias = existing["alias"] if existing else code
        if interactive:
            while True:
                try:
                    raw = input("主机备注/别名（用于 ssh <备注>，回车默认 %s）：" % default_alias).strip()
                except EOFError:
                    raw = ""
                cand = raw or default_alias
                if not sshhosts._ALIAS.match(cand):
                    print("备注只能用字母、数字、点、横线和下划线（最长 64 位），请重新输入。", file=sys.stderr)
                    continue
                conflict = next((h for h in sshhosts.list_hosts() if h["alias"] == cand and not (
                    sshhosts.is_share_relay(h.get("host"), h.get("port")) and (h.get("user") or "").partition("+")[0].lower() == code.lower())), None)
                if conflict:
                    print("备注“%s”已被另一台主机占用，请换一个。" % cand, file=sys.stderr)
                    continue
                alias = cand
                break
        else:
            alias = default_alias

    if not pw and not key_ready:
        if interactive:
            try:
                pw = getpass.getpass("请输入共享密码：").strip()
            except EOFError:
                pw = ""
        if not pw:
            raise CliError("E_USAGE", "需要提供共享密码。", "在终端里交互输入密码，或用 --password-env / --password-stdin 传入。")

    step_msg = {"test": "正在连接共享设备…", "save": "正在保存主机备注「%s」…" % alias, "key": "正在绑定并配置免密密钥…"}
    r = sshhosts.connect_share(code, alias=alias, password=pw, on_step=lambda s: ctx.note(step_msg.get(s, "")))
    if not r.get("ok"):
        err = r.get("error") or "连接失败。"
        if r.get("need_login"):
            raise CliError("E_NOT_BOUND", err, "运行 coderland account login 重新登录码境账号。")
        ecode = "E_AUTH" if ("认证" in err or "密码" in err) else "E_USAGE" if ("占用" in err or "格式" in err or "别名" in err) else "E_CONNECT"
        raise CliError(ecode, err, "确认对方已开启共享、密码正确且网络正常。")

    def text():
        head = "✓ 已连接共享设备「%s」（%s）%s" % (r["alias"], r["code"], "，已自动配置免密密钥" if r["key_ok"] else "（密钥配置未完成：%s）" % r["key_error"])
        lines = [head]
        if r.get("account"):
            lines.append("  主控账号：%s" % r["account"])
        if r["key_ok"]:
            lines.append("  之后可直接：")
            lines.append("    ssh %s" % r["alias"])
            lines.append("    coderland exec %s -- <命令>" % r["alias"])
        return "\n".join(lines)

    ctx.out({"alias": r["alias"], "code": r["code"], "account": r["account"], "key_ok": r["key_ok"],
             "key_error": r["key_error"], "host": r["host"], "note": r["note"]}, text)
    if a.shell and interactive:
        return subprocess.call(["ssh", r["alias"]])
    return 0


# ---------------------------------------------------------------- 注册
def register(sub, parent, Fmt):
    p = sub.add_parser("hosts", help="主机管理：列表 / 添加 / 修改 / 删除 / 检测 / 配密钥", formatter_class=Fmt, parents=[parent],
                       description="管理 SSH 主机。和工具箱「SSH 管理」页、~/.ssh/config 是同一份数据：这里加的主机界面里立刻能看到，反过来也一样。\n"
                                   "其它命令（exec、fs、gpu、sysinfo……）都用主机的“别名”指定主机。",
                       epilog="示例：\n  coderland hosts list --check\n  coderland hosts add --cmd \"ssh -p 30046 root@183.203.55.195\" gpu4\n"
                              "  echo 密码 | coderland hosts add n1 --host 10.0.0.5 --user ubuntu --password-stdin\n  coderland hosts key gpu4\n")
    p.set_defaults(_group=p)
    s = p.add_subparsers(dest="sub", metavar="<子命令>", parser_class=type(p))

    q = s.add_parser("list", help="列出所有主机和上次的连通状态", formatter_class=Fmt, parents=[parent],
                     description="列出主机。状态列是上次检测的结果（工具箱界面和这条命令都会更新它）；加 --check 先重新检测一遍（并行，约 5~20 秒）。",
                     epilog="--json 输出：{\"ok\":true,\"count\":N,\"hosts\":[{alias,host,port,user,jump,identity,has_password,common_key,addrs:[{host,port}],status:{state:online|offline|unknown,via,ms,error,checked_at}}]}\n"
                            "示例：coderland hosts list --json\n")
    q.add_argument("--check", action="store_true", help="先重新检测每台主机的连通性")
    q.set_defaults(func=cmd_list)

    q = s.add_parser("show", help="看一台主机的详细信息", formatter_class=Fmt, parents=[parent],
                     description="显示一台主机的地址、用户名、跳板、私钥、上次连通状态。不会显示密码（只说有没有存）。",
                     epilog="示例：coderland hosts show gpu4 --json\n")
    q.add_argument("alias", help="主机别名（hosts list 里的第一列）")
    q.set_defaults(func=cmd_show)

    q = s.add_parser("add", help="添加主机（默认先测试连接，连上才保存）", formatter_class=Fmt, parents=[parent],
                     description="添加主机。两种写法任选：\n  1) --cmd \"ssh -p 2222 -i ~/.ssh/k user@host\"（粘贴现成的 ssh 命令，自动拆出地址/端口/用户/私钥）\n"
                                 "  2) --host 地址[:端口] --user 用户 [--identity 私钥] [--password-stdin]\n"
                                 "默认会先测试连接，连上了才保存；连不上报错并说明原因，加 --save-anyway 可强制保存，--no-test 跳过测试。\n"
                                 "用户名不写默认 root。别名不写就用地址（非 22 端口再加端口号）。\n"
                                 "密码尽量用 --password-stdin 或 --password-env 传，别用 --password（会留在进程列表和 Agent 的命令记录里）；能用密钥就用密钥。",
                     epilog="示例：\n  coderland hosts add gpu4 --cmd \"ssh -p 30046 root@183.203.55.195\" --password-env GPU4_PW\n"
                            "  coderland hosts add n1 --host 10.0.0.5 --jump worker        # 经跳板主机 worker 连（目标只认跳板 IP 时用）\n"
                            "  coderland hosts add nas --host 192.168.1.9 --addr nas.example.com:2222   # 再加一个备用地址（地址池）\n"
                            "--json 输出：{\"ok\":true,\"host\":{alias,host,port,user},\"test\":{ok,via,os,error}|null}\n"
                            "常见错误：E_AUTH（密码/密钥不对）、E_CONNECT（连不上）、E_USAGE（别名已存在等）。\n")
    q.add_argument("alias", nargs="?", help="别名（可省略，默认用地址）")
    q.add_argument("--cmd", dest="cmd_line", metavar="'ssh ...'", help="一条现成的 ssh 命令")
    q.add_argument("--host", help="主机地址，可带端口：1.2.3.4 或 1.2.3.4:2222")
    q.add_argument("--port", type=int, help="端口（默认 22）")
    q.add_argument("--user", help="用户名（默认 root）")
    q.add_argument("--identity", metavar="私钥路径", help="私钥文件路径")
    q.add_argument("--jump", metavar="别名", help="经哪台已有主机跳转（相当于 ssh -J）")
    q.add_argument("--addr", action="append", metavar="地址[:端口]", help="备用地址（地址池，可重复）：前面的连不上才用后面的")
    pw = q.add_argument_group("密码（三选一，推荐前两种）")
    pw.add_argument("--password-stdin", action="store_true", help="从标准输入读一行密码")
    pw.add_argument("--password-env", metavar="变量名", help="从这个环境变量读密码")
    pw.add_argument("--password", help="直接写密码（不推荐：会留在进程列表里）")
    q.add_argument("--no-test", action="store_true", help="不测试连接，直接保存")
    q.add_argument("--save-anyway", action="store_true", help="测试失败也保存（比如主机暂时不在线）")
    q.set_defaults(func=cmd_add)

    q = s.add_parser("edit", help="修改主机（只改你给出的项）", formatter_class=Fmt, parents=[parent],
                     description="修改已有主机，没写的项保持原样。改密码用 --password-stdin / --password-env。",
                     epilog="示例：\n  coderland hosts edit gpu4 --user ubuntu --port 22022\n  coderland hosts edit gpu4 --jump worker --test\n  coderland hosts edit gpu4 --no-jump\n  coderland hosts edit gpu4 --rename gpu-4090\n"
                            "--json 输出：{\"ok\":true,\"host\":{alias,host,port,user,jump},\"test\":{ok,via,error}|null}\n")
    q.add_argument("alias", help="要修改的主机别名")
    q.add_argument("--rename", metavar="新别名", help="改别名")
    q.add_argument("--host", help="主机地址（改第一个地址），可带端口")
    q.add_argument("--port", type=int, help="端口（改第一个地址的端口）")
    q.add_argument("--user", help="用户名")
    q.add_argument("--identity", metavar="私钥路径", help="私钥文件路径（写空字符串 \"\" 清掉）")
    q.add_argument("--jump", metavar="别名", help="经哪台已有主机跳转")
    q.add_argument("--no-jump", action="store_true", help="取消跳板，改成直连")
    q.add_argument("--addr", action="append", metavar="地址[:端口]", help="用这些备用地址替换原有的地址池（可重复；不写 --addr 则不动）")
    q.add_argument("--password-stdin", action="store_true", help="从标准输入读一行新密码")
    q.add_argument("--password-env", metavar="变量名", help="从这个环境变量读新密码")
    q.add_argument("--password", help="直接写新密码（不推荐）")
    q.add_argument("--test", action="store_true", help="改完测试一次连接")
    q.set_defaults(func=cmd_edit)

    q = s.add_parser("rm", help="删除主机", formatter_class=Fmt, parents=[parent],
                     description="删除一台主机（从工具箱和 ~/.ssh/config 里去掉；不影响服务器，也不会删私钥文件）。需要 --yes 确认。",
                     epilog="示例：coderland hosts rm old-box --yes\n--json 输出：{\"ok\":true,\"removed\":\"别名\"}\n")
    q.add_argument("alias", help="要删除的主机别名")
    q.set_defaults(func=cmd_rm)

    q = s.add_parser("check", help="检测连通性（不写别名 = 全部）", formatter_class=Fmt, parents=[parent],
                     description="并行检测主机能不能连上、用的是密钥还是密码、耗时多少。结果同时写进工具箱的“上次状态”。\n退出码：全部在线 0，有离线的 1。",
                     epilog="示例：\n  coderland hosts check\n  coderland hosts check gpu4 gpu5 --json\n"
                            "--json 输出：{\"ok\":true,\"online\":N,\"total\":N,\"results\":[{alias,ok,via,ms,addr,error}]}\n")
    q.add_argument("aliases", nargs="*", help="主机别名（可多个；不写 = 全部）")
    q.set_defaults(func=cmd_check)

    q = s.add_parser("key", help="SSH 通用密钥：查看 / 生成并配到主机上", formatter_class=Fmt, parents=[parent],
                     description="所有主机共用一对密钥（~/.ssh/claude_toolbox_ed25519）。\n"
                                 "  不带参数：显示密钥信息和公钥。\n  带主机别名：没有密钥就先生成，把公钥写到那台主机的 authorized_keys，验证能用密钥登录，再改 ssh config 用它。\n"
                                 "  --all：给所有主机都配（没有密码又连不上的会失败，并在结果里列出）。\n配好以后就不再需要密码了，Agent 用起来更稳。",
                     epilog="示例：\n  coderland hosts key\n  coderland hosts key gpu4 gpu5\n  coderland hosts key --all\n"
                            "--json 输出：不带参数 {\"ok\":true,\"key\":{exists,path,fingerprint},\"public_key\":\"...\"}；配置时 {\"ok\":true,\"results\":[{alias,ok,error}],\"failed\":N}\n")
    q.add_argument("aliases", nargs="*", help="要配密钥的主机别名")
    q.add_argument("--all", action="store_true", help="给所有主机配")
    q.set_defaults(func=cmd_key)

    sp = sub.add_parser("ssh", help="连接共享设备（也支持简写：coderland -ssh <设备码>）", formatter_class=Fmt, parents=[parent],
                        description="连接对方用码境工具箱「共享本机 SSH」开放的设备。\n"
                                    "  · 主控必须登录码境账号：未登录时会提示并在 3 秒后自动打开浏览器登录；\n"
                                    "  · 连接成功后自动保存为你填的主机备注（别名），并自动配置免密密钥（同步到 ~/.ssh/config），\n"
                                    "    之后可直接 `ssh <备注>`、`coderland exec <备注> -- ...`，或让 Claude 直接操作。\n"
                                    "  · 对方关闭共享后，本次配置的临时密钥会在对方电脑上自动删除。",
                        epilog="示例：\n  coderland -ssh d8f3a2c1\n  coderland -ssh d8f3a2c1 --alias bro2 --password-env SHARE_PW\n"
                               "  coderland -ssh d8f3a2c1 --shell\n"
                               "--json 输出：{\"ok\":true,\"alias\":\"bro2\",\"code\":\"d8f3a2c1\",\"account\":\"...\",\"key_ok\":true,\"host\":{...}}\n")
    sp.add_argument("code", help="对方共享窗口里显示的设备码（如 d8f3a2c1）")
    sp.add_argument("-a", "--alias", help="主机备注/别名（如 bro2，用于 ssh bro2；留空交互输入）")
    sp.add_argument("--password-stdin", action="store_true", help="从标准输入读一行共享密码")
    sp.add_argument("--password-env", metavar="变量名", help="从这个环境变量读共享密码")
    sp.add_argument("--password", help="直接写共享密码（不推荐）")
    sp.add_argument("--shell", action="store_true", help="配置完成后直接进入交互式 ssh 终端")
    sp.add_argument("--no-browser", action="store_true", help="需要登录时不自动打开浏览器，只打印授权链接")
    sp.add_argument("--login-timeout", type=int, default=300, metavar="秒", help="等待浏览器登录授权的超时秒数（默认 300）")
    sp.set_defaults(func=cmd_share_ssh)
