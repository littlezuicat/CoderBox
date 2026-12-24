# -*- coding: utf-8 -*-
"""系统类命令：doctor、account、log、feedback、settings、update、self、version。"""
import os
import sys
import time

from majing import APP_VERSION
from majing.cli.base import CliError, kv, size_h, table, time_h

_SECRET_WORDS = ("key", "token", "secret", "pw", "pass", "cookie")
_SETTABLE = {"download_dir": "文件保存位置（PPT 定图 / 格式转换 / 下载的输出目录；写空字符串恢复默认=系统的下载文件夹）", "log_level": "日志档位 off / debug"}


# ---------------------------------------------------------------- doctor
def cmd_doctor(ctx, a):
    from majing import installer, log as mlog
    from majing.cli import setup
    from majing.core import ffsetup, sshhosts
    from majing.settings import settings
    checks = []

    def add(cid, label, state, text, **extra):
        checks.append({"id": cid, "label": label, "state": state, "text": text, **extra})
    frozen = bool(getattr(sys, "frozen", False))
    mode = "安装版" if installer.is_installed_run() else ("绿色运行" if frozen else "源码版")
    add("version", "版本", "ok", "码境工具箱 %s · %s · 运行时 %s" % (APP_VERSION, mode, os.environ.get("MAJING_PAYLOAD_VERSION", "?")), exe=sys.executable)
    st = setup.status()
    if st.get("supported"):
        ok = st["exe_exists"] and st["up_to_date"] and st["on_path"]
        add("cli", "coderland 命令", "ok" if ok else "warn", "已安装，在 PATH 里" if ok else "还没装好或不是最新（%s）：运行 coderland self install" % ("没有 exe" if not st["exe_exists"] else "不在 PATH" if not st["on_path"] else "版本旧"), **{k: st[k] for k in ("dir", "exe_exists", "up_to_date", "on_path")})
    else:
        add("cli", "coderland 命令", "ok", st["reason"])
    try:
        hs = sshhosts.list_hosts()
        cfg = os.path.join(sshhosts.ssh_dir(), "config")
        add("hosts", "SSH 主机", "ok" if hs else "warn", "%d 台（配置文件 %s）" % (len(hs), cfg) if hs else "还没有主机：coderland hosts add", count=len(hs))
        ks = sshhosts.key_status()
        add("key", "通用密钥", "ok" if ks["exists"] else "warn", ("有（%s）" % ks.get("fingerprint", "")) if ks["exists"] else "还没有：coderland hosts key <主机> 会自动生成并配上")
    except Exception as e:                                   # noqa: BLE001
        add("hosts", "SSH 主机", "fail", "读取失败：%s" % e)
    d = ffsetup.find()
    add("ffmpeg", "转换组件 ffmpeg", "ok" if d else "warn", d or "没装（音视频转换要用）：coderland ffmpeg install")
    try:
        from majing.core import ppt_engine
        eng = ppt_engine.detect()
        add("ppt", "PPT 引擎", "ok" if eng else "warn", ("可用：%s" % eng) if eng else "没检测到 PowerPoint/WPS（PPT 定图要用）")
    except Exception as e:                                   # noqa: BLE001
        add("ppt", "PPT 引擎", "warn", "检测失败：%s" % e)
    from majing.core import account
    try:
        tok = account.token()
    except Exception:                                        # noqa: BLE001
        tok = None
    add("account", "工具箱账号", "ok" if tok else "warn", "已登录（本机有凭证；--online 可确认是否有效）" if tok else "没登录：coderland account login（同步主机、连别人的电脑、上传日志要用）")
    try:
        n = sum(os.path.getsize(p) for p in __import__("glob").glob(mlog.log_path() + "*"))
    except OSError:
        n = 0
    add("log", "日志", "ok" if mlog.current_level() != "off" else "warn", "档位 %s · %s（共 %s）" % (mlog.current_level(), mlog.log_path(), size_h(n)))
    add("outdir", "输出目录", "ok", settings.get("download_dir", "") or "系统的下载文件夹（默认）")
    if a.online:
        ctx.note("联网检查…")
        try:
            from majing.core import updater
            info = updater.check(APP_VERSION)
            add("update", "更新", "warn" if info else "ok", ("有新版 %s（工具箱会自动更新）" % info.version) if info else "已是最新")
        except Exception as e:                               # noqa: BLE001
            add("update", "更新", "warn", "检查失败：%s" % e)
        if tok:
            s = account.status(APP_VERSION)
            add("account_online", "工具箱账号（联网）", "ok" if s.get("bound") and not s.get("offline") else "warn", ("有效：%s" % (s.get("username") or s.get("name") or "")) if s.get("bound") and not s.get("offline") else "无法确认或已过期")
    mark = {"ok": "✓", "warn": "!", "fail": "✗"}
    ctx.out({"version": APP_VERSION, "mode": mode, "checks": checks}, lambda: "\n".join(" %s %s：%s" % (mark[c["state"]], c["label"], c["text"]) for c in checks))
    return 1 if any(c["state"] == "fail" for c in checks) else 0


# ---------------------------------------------------------------- account
def cmd_account_status(ctx, a):
    from majing.core import account
    s = account.status(APP_VERSION)
    if not s.get("bound"):
        ctx.out({"bound": False, "expired": bool(s.get("expired"))}, "没有登录。" + ("（登录已过期）" if s.get("expired") else "运行 coderland account login。"))
        return 0
    if s.get("offline"):
        ctx.out({"bound": True, "offline": True}, "本机有登录凭证，但现在连不上账号服务器，没法确认是否有效。")
        return 0
    ctx.out({"bound": True, "account": {k: v for k, v in s.items() if k not in ("bound",)}}, lambda: kv([("用户名", s.get("username")), ("状态", "已登录")]))


def cmd_account_detail(ctx, a):
    from majing.core import account
    d = account.detail(APP_VERSION)
    if not d.get("ok"):
        raise CliError("E_NOT_BOUND" if d.get("code") in ("unbound", "expired") else "E_SERVER", str(d.get("error") or "读不到账号信息。"), "先运行 coderland account login。")
    names = {"phone": "手机号", "email": "邮箱", "coderland": "码境", "github": "GitHub", "google": "Google"}
    links = d.get("links") or {}
    ctx.out({"detail": {k: v for k, v in d.items() if k not in ("ok", "bound")}}, lambda: kv([("用户名", d.get("username")), ("密码", "已设置" if d.get("has_password") else "没设")] + [(t, links.get(k) or "未绑定") for k, t in names.items()] + [("签名", d.get("bio"))]))


def cmd_account_login(ctx, a):
    from majing.core import account
    if a.user:
        import getpass
        if a.password_stdin:
            pw = sys.stdin.readline().rstrip("\r\n")
        elif sys.stdin and sys.stdin.isatty():
            pw = getpass.getpass("密码：")
        else:
            raise CliError("E_USAGE", "没法询问密码。", "加 --password-stdin，从标准输入给密码。")
        r = account.login(APP_VERSION, a.user, pw)
        if not r.get("ok"):
            raise CliError("E_NETWORK" if r.get("code") == "network" else "E_NOT_BOUND", str(r.get("error") or "登录失败。"), "")
        s = r["status"]
        ctx.out({"bound": True, "account": {k: v for k, v in s.items() if k != "bound"}}, "登录成功：%s" % (s.get("username") or ""))
        return 0
    web = a.via != "coderland"
    r = account.oauth_start(APP_VERSION, a.via) if web else account.start(APP_VERSION)
    if not r.get("ok"):
        raise CliError("E_NETWORK", str(r.get("error") or "发起授权失败。"), "检查网络。")
    msg = ("请在这台电脑的浏览器里打开下面的地址完成授权：\n  %s" % r["url"]) if web else "请在浏览器里打开下面的地址，核对授权码 %s 后点“授权”：\n  %s" % (r["user_code"], r["url"])
    print(msg, file=sys.stderr, flush=True)
    if not a.no_browser:
        try:
            import webbrowser
            webbrowser.open(r["url"])
        except Exception:                                    # noqa: BLE001
            pass
    if a.no_wait and not web:
        ctx.out({"user_code": r["user_code"], "url": r["url"], "device_code_hidden": True}, "")
        return 0
    deadline = time.time() + min(int(r.get("expires_in", 600)), a.timeout)
    p = {"state": "pending"}
    if web:
        p = account.oauth_wait(r, APP_VERSION, lambda: time.time() < deadline)
    while not web and time.time() < deadline and p["state"] == "pending":
        time.sleep(2)
        p = account.poll(r["device_code"], APP_VERSION)
    if p["state"] == "ok":
        s = p["status"]
        ctx.out({"bound": True, "account": {k: v for k, v in s.items() if k != "bound"}}, "登录成功：%s" % (s.get("username") or s.get("name") or ""))
        return 0
    if p["state"] in ("pending", "cancel"):
        raise CliError("E_TIMEOUT", "等了 %d 秒还没完成授权。" % a.timeout, "重新运行 coderland account login，并在浏览器里完成授权。")
    raise CliError("E_NOT_BOUND", {"denied": "授权被拒绝。", "expired": "授权已过期。"}.get(p["state"], p.get("error") or "授权失败。"), "重新运行 coderland account login。")


def cmd_account_logout(ctx, a):
    from majing.core import signout
    ctx.confirm("退出工具箱账号（账号里的主机会留在本机）")
    signout.leave(APP_VERSION)
    ctx.out({"bound": False}, "已退出登录。")


# ---------------------------------------------------------------- log / feedback / settings
def cmd_log_path(ctx, a):
    from majing import log as mlog
    from majing.core import logupload
    p = mlog.log_path()
    ctx.out({"path": p, "dir": os.path.dirname(p), "size": logupload.size(), "level": mlog.current_level()}, p)


def cmd_log_tail(ctx, a):
    from majing import log as mlog
    from majing.core import logupload
    files = logupload._files()
    if not files:
        raise CliError("E_NOT_FOUND", "还没有日志。", "运行过工具箱或命令行之后才有；档位是 off 的话不记录（coderland log level info）。")
    with open(files[-1], "rb") as f:
        f.seek(0, os.SEEK_END)
        n = f.tell()
        f.seek(max(0, n - 400000))
        lines = f.read().decode("utf-8", "replace").splitlines()
    lines = lines[-a.lines:]
    if a.grep:
        lines = [x for x in lines if a.grep.lower() in x.lower()]
    ctx.out({"path": files[-1], "lines": lines}, "\n".join(lines))


def cmd_log_level(ctx, a):
    from majing import log as mlog
    from majing.settings import settings
    if a.level:
        level = mlog.normalize_level(a.level)
        settings.set("log_level", level)
        mlog.apply_level(level)
        note = "已设为 %s（本次命令立即生效，正在运行的工具箱重启后生效）。" % level
    else:
        note = "当前档位：%s（off 关闭 / debug 开启）" % mlog.current_level()
    ctx.out({"level": mlog.current_level()}, note)


def cmd_log_upload(ctx, a):
    from majing.core import logupload
    r = logupload.upload(APP_VERSION, a.note or "")
    if not r.get("ok"):
        code = r.get("code")
        raise CliError("E_NOT_BOUND" if code in ("unbound", "expired") else "E_NETWORK" if code == "network" else "E_SERVER", str(r.get("error") or "上传失败。"),
                       "先运行 coderland account login 登录。" if code in ("unbound", "expired") else "稍后重试；或把 coderland log path 里的日志文件直接发给开发者。")
    ctx.out({"id": r.get("id"), "chars": r.get("chars")}, "已上传日志（编号 %s，%s 字符，已抹掉密码）。把这个编号告诉开发者即可。" % (r.get("id"), r.get("chars")))


def cmd_feedback(ctx, a):
    a.note = " ".join(a.message) if a.message else ""
    return cmd_log_upload(ctx, a)


def cmd_settings_show(ctx, a):
    from majing.settings import settings
    d = {k: v for k, v in settings.data.items() if not any(w in k.lower() for w in _SECRET_WORDS)}
    ctx.out({"settings": d, "settable": list(_SETTABLE)}, lambda: kv(sorted((k, str(v)[:120]) for k, v in d.items())) + "\n\n可用 coderland settings set 修改的项：\n" + kv(list(_SETTABLE.items())))


def cmd_settings_set(ctx, a):
    from majing import log as mlog
    from majing.settings import settings
    if a.key not in _SETTABLE:
        raise CliError("E_USAGE", "不能通过命令行修改“%s”。" % a.key, "可修改的项：%s。其它设置请在工具箱界面里改。" % "、".join(_SETTABLE))
    v = a.value
    if a.key == "log_level":
        v = mlog.normalize_level(v)
        if v not in mlog.LEVELS:
            raise CliError("E_USAGE", "log_level 只能是 off / debug。")
    if a.key == "download_dir" and v:
        try:
            os.makedirs(v, exist_ok=True)
        except OSError as e:
            raise CliError("E_IO", "不能创建这个目录：%s" % e, exit_code=1)
    settings.set(a.key, v)
    if a.key == "log_level":
        mlog.apply_level(v)
    ctx.out({"key": a.key, "value": v}, "已设置 %s = %s" % (a.key, v or "（默认）"))


# ---------------------------------------------------------------- update / self / version
def cmd_update_check(ctx, a):
    from majing.core import updater
    try:
        info = updater.check(APP_VERSION)
    except Exception as e:                                   # noqa: BLE001
        raise CliError("E_NETWORK", "检查更新失败：%s" % e, "检查网络（需要能访问 www.zuicat.cn）。")
    if not info:
        ctx.out({"current": APP_VERSION, "latest": APP_VERSION, "update_available": False}, "已是最新版本（%s）。" % APP_VERSION)
        return 0
    how = updater.plan(info, APP_VERSION)
    ctx.out({"current": APP_VERSION, "latest": info.version, "update_available": True, "notes": info.notes, "download": how},
            "有新版本 %s（当前 %s）：%s\n工具箱运行时会自动下载并更新，不需要手动处理。" % (info.version, APP_VERSION, info.notes))


def cmd_self_status(ctx, a):
    from majing.cli import setup
    st = setup.status()
    ctx.out({"cli": st}, lambda: ("命令行工具：%s\n目录：%s\n在 PATH 里：%s\n是最新的：%s" % ("已安装" if st["exe_exists"] else "未安装", st["dir"], "是" if st["on_path"] else "否", "是" if st["up_to_date"] else "否")) if st.get("supported") else st["reason"])


def cmd_self_install(ctx, a):
    from majing.cli import setup
    from majing.settings import settings
    if not setup.install_dir():
        raise CliError("E_UNSUPPORTED", "不是安装版，没有可装的位置。", "命令行工具只随安装版自动安装；源码里直接用 python py\\coderland.py。", exit_code=1)
    settings.set("cli_enabled", True)
    r = setup.ensure(force=a.force)
    if not r.get("ok"):
        raise CliError("E_IO", "安装失败：%s" % r.get("reason"), "关掉占用的程序后重试。", exit_code=1)
    ctx.out({"installed": True, **r}, "已安装：%s%s。新开的终端里直接敲 coderland 就行（已打开的终端要重开才认 PATH）。" % (r["exe"], "（刚刚更新）" if r.get("changed") else "（已是最新）"))


def cmd_self_firewall(ctx, a):
    from majing import firewall
    if any(os.path.basename(x).lower() not in firewall.NAMES or not os.path.isabs(x) for x in a.exe):
        raise CliError("E_USAGE", "只能放行工具箱自己的程序。", "由工具箱自动调用，一般不用手动跑。")
    try:
        firewall.add(a.exe)
    except Exception as e:                                    # noqa: BLE001
        raise CliError("E_PERMISSION", "没能加上防火墙规则：%s" % e, "需要管理员权限，并且 Windows 防火墙服务开着。", exit_code=1)
    ctx.out({"allowed": a.exe}, "已放行。")
    return 0


def cmd_self_admin_shim(ctx, a):
    from majing.cli import setup
    if a.remove:
        try:
            ok = setup.shim_cmd_remove()
        except Exception as e:                                # noqa: BLE001
            raise CliError("E_PERMISSION", "删除失败：%s" % e, "需要管理员权限：用“以管理员身份运行”的终端再试。", exit_code=1)
        ctx.out({"removed": ok}, "已删除 %s。" % setup.shim_cmd_path() if ok else "没有可删的转发文件。")
        return 0
    if not setup.install_dir():
        raise CliError("E_UNSUPPORTED", "不是安装版，没有安装目录可转发。", "只有安装版需要这一步。", exit_code=1)
    try:
        setup.shim_cmd_install()
    except PermissionError:
        raise CliError("E_PERMISSION", "没有权限写入 %s。" % setup.shim_cmd_path(), "要管理员权限：在工具箱设置页点「修复」按钮，或用“以管理员身份运行”的终端重试。", exit_code=1)
    ctx.out({"installed": True, "path": setup.shim_cmd_path()}, "已写入 %s；现在任何终端（包括已打开的）都能直接敲 coderland。" % setup.shim_cmd_path())


def cmd_self_uninstall(ctx, a):
    from majing.cli import setup
    from majing.settings import settings
    ctx.confirm("卸载 coderland 命令（删除 coderland.exe 并从用户 PATH 去掉；工具箱本身不受影响）")
    settings.set("cli_enabled", False)
    r = setup.uninstall()
    ctx.out(r, "已卸载 coderland 命令；以后启动工具箱不会再自动装。想装回来：运行安装目录里的 coderland.exe self install 之前它已被删，改用工具箱设置页或重新开启（coderland 已不在时，用设置页「命令行工具」开关）。")


def cmd_version(ctx, a):
    ctx.out({"version": APP_VERSION, "python": sys.version.split()[0], "executable": sys.executable, "frozen": bool(getattr(sys, "frozen", False))}, "coderland %s（码境工具箱 %s）" % (APP_VERSION, APP_VERSION))


# ---------------------------------------------------------------- 注册
def register(sub, parent, Fmt):
    q = sub.add_parser("doctor", help="自检：版本、主机、密钥、组件、账号、日志……一眼看环境", formatter_class=Fmt, parents=[parent],
                       description="检查工具箱和命令行的运行环境，并指出缺什么、怎么补。Agent 遇到奇怪问题时先跑这个。--online 还会联网检查更新和账号。",
                       epilog="--json 输出：{\"ok\":true,\"version\",\"mode\",\"checks\":[{id,label,state:ok|warn|fail,text,...}]}；有 fail 时退出码 1。\n")
    q.add_argument("--online", action="store_true", help="同时联网检查更新、账号是否有效")
    q.set_defaults(func=cmd_doctor)

    p = sub.add_parser("account", help="工具箱账号：status / detail / login / logout", formatter_class=Fmt, parents=[parent],
                       description="工具箱账号用于：在自己的几台电脑之间同步主机、连别人的电脑、上传日志。默认在浏览器里用码境授权（打印网址和授权码）；也可以 --user 用账号密码，或 --via github / google。",
                       epilog="示例：\n  coderland account status\n  coderland account login\n")
    p.set_defaults(_group=p)
    s = p.add_subparsers(dest="sub", metavar="<子命令>", parser_class=type(p))
    q = s.add_parser("status", help="是否已登录", formatter_class=Fmt, parents=[parent], description="显示登录状态（会联网确认凭证是否有效）。",
                     epilog="--json 输出：{\"ok\":true,\"bound\":bool,\"account\":{username,...}}\n")
    q.set_defaults(func=cmd_account_status)
    q = s.add_parser("detail", help="账号详情（用户名、绑定情况）", formatter_class=Fmt, parents=[parent], description="读账号详情：用户名、绑定了哪些登录方式（号码已打码）、签名。需要已登录。",
                     epilog="--json 输出：{\"ok\":true,\"detail\":{...}}\n")
    q.set_defaults(func=cmd_account_detail)
    q = s.add_parser("login", help="登录（浏览器授权，或账号密码）", formatter_class=Fmt, parents=[parent],
                     description="发起登录：打印授权网址和授权码并尝试打开浏览器，然后等你在网页上点“授权”（默认最多等 300 秒）。\n没有浏览器的环境加 --no-browser，把网址转给用户去点。",
                     epilog="--json 输出（成功后）：{\"ok\":true,\"bound\":true,\"account\":{...}}；授权被拒/过期/超时分别报错。\n")
    q.add_argument("--user", metavar="账号", help="用账号密码登录：用户名、手机号或邮箱（密码会单独询问，不要写在命令里）")
    q.add_argument("--password-stdin", action="store_true", help="配合 --user：从标准输入读密码")
    q.add_argument("--via", choices=("coderland", "github", "google"), default="coderland", help="在浏览器里用哪家授权（默认码境；github / google 要在本机的浏览器里打开）")
    q.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    q.add_argument("--no-wait", action="store_true", help="只打印网址和授权码就退出（不等授权结果，不建议）")
    q.add_argument("--timeout", type=int, default=300, metavar="秒", help="最多等多少秒（默认 300）")
    q.set_defaults(func=cmd_account_login)
    q = s.add_parser("logout", help="退出登录", formatter_class=Fmt, parents=[parent], description="删除本机的登录凭证。需要 --yes。", epilog="示例：coderland account logout --yes\n")
    q.set_defaults(func=cmd_account_logout)

    p = sub.add_parser("log", help="日志：path / tail / level / upload", formatter_class=Fmt, parents=[parent],
                       description="工具箱和命令行共用同一份日志（%APPDATA%\\MajingToolbox\\app.log）。出问题时先看日志，或上传给开发者。\n档位：off 关闭 / debug 开启调试日志。",
                       epilog="示例：\n  coderland log tail -n 50 --grep 握手\n  coderland log level debug\n  coderland log upload\n")
    p.set_defaults(_group=p)
    s = p.add_subparsers(dest="sub", metavar="<子命令>", parser_class=type(p))
    q = s.add_parser("path", help="日志文件位置", formatter_class=Fmt, parents=[parent], description="打印日志文件路径。", epilog="--json 输出：{\"ok\":true,\"path\",\"dir\",\"size\",\"level\"}\n")
    q.set_defaults(func=cmd_log_path)
    q = s.add_parser("tail", help="看日志最后几行", formatter_class=Fmt, parents=[parent], description="打印日志的最后 N 行（可用 --grep 过滤）。", epilog="--json 输出：{\"ok\":true,\"path\",\"lines\":[...]}\n")
    q.add_argument("-n", "--lines", type=int, default=100, help="最后多少行（默认 100）")
    q.add_argument("--grep", metavar="文字", help="只保留含这段文字的行（不区分大小写）")
    q.set_defaults(func=cmd_log_tail)
    q = s.add_parser("level", help="查看 / 设置日志档位", formatter_class=Fmt, parents=[parent], description="不带参数显示当前档位；带 off/debug 设置。", epilog="示例：coderland log level debug\n--json 输出：{\"ok\":true,\"level\"}\n")
    q.add_argument("level", nargs="?", choices=["off", "info", "debug"], help="要设置的档位")
    q.set_defaults(func=cmd_log_level)
    q = s.add_parser("upload", help="把日志（已打码）上传给开发者", formatter_class=Fmt, parents=[parent],
                     description="把最近的日志上传到服务器（先抹掉密码/令牌）。需要已登录。上传成功会给出编号，告诉开发者就行。\n日志里可能有主机地址、用户名、文件路径，不含密码。",
                     epilog="示例：coderland log upload --note \"gpu4 连不上，握手被断开\"\n--json 输出：{\"ok\":true,\"id\",\"chars\"}\n")
    q.add_argument("--note", metavar="说明", help="附一句说明（会写在日志开头）")
    q.set_defaults(func=cmd_log_upload)

    q = sub.add_parser("feedback", help="报错反馈：把日志和一句话说明上传给开发者", formatter_class=Fmt, parents=[parent],
                       description="遇到工具箱自身的错误（错误代码 E_INTERNAL）或搞不懂的问题时用：附上你的描述，把日志上传到服务器。\n等同于 coderland log upload --note ...。需要已登录（coderland account login）。",
                       epilog="示例：coderland feedback \"fs upload 到 gpu4 总是卡在 99%\"\n")
    q.add_argument("message", nargs="*", help="说明出了什么问题、你在做什么")
    q.set_defaults(func=cmd_feedback)

    p = sub.add_parser("settings", help="设置：show / set（只开放少数几项）", formatter_class=Fmt, parents=[parent],
                       description="查看工具箱设置（密钥类的不显示）。命令行只能修改：download_dir（输出目录）、log_level（日志档位）；其它请在界面里改。",
                       epilog="示例：\n  coderland settings show\n  coderland settings set download_dir D:\\out\n")
    p.set_defaults(_group=p)
    s = p.add_subparsers(dest="sub", metavar="<子命令>", parser_class=type(p))
    q = s.add_parser("show", help="显示全部设置", formatter_class=Fmt, parents=[parent], description="显示设置项（已隐藏密钥类）。", epilog="--json 输出：{\"ok\":true,\"settings\":{...},\"settable\":[键]}\n")
    q.set_defaults(func=cmd_settings_show)
    q = s.add_parser("set", help="修改一项设置", formatter_class=Fmt, parents=[parent], description="修改 download_dir 或 log_level。", epilog="示例：coderland settings set log_level debug\n")
    q.add_argument("key", help="设置项：download_dir / log_level")
    q.add_argument("value", help="新的值")
    q.set_defaults(func=cmd_settings_set)

    p = sub.add_parser("update", help="检查更新", formatter_class=Fmt, parents=[parent], description="检查有没有新版本。更新本身由运行中的工具箱自动完成（只下载 0.5~4MB 的更新包），命令行不负责安装。",
                       epilog="示例：coderland update check\n")
    p.set_defaults(_group=p)
    s = p.add_subparsers(dest="sub", metavar="<子命令>", parser_class=type(p))
    q = s.add_parser("check", help="有没有新版本", formatter_class=Fmt, parents=[parent], description="联网查看最新版本。", epilog="--json 输出：{\"ok\":true,\"current\",\"latest\",\"update_available\",\"notes\"}\n")
    q.set_defaults(func=cmd_update_check)

    p = sub.add_parser("self", help="管理 coderland 命令本身：status / install / admin-shim / uninstall", formatter_class=Fmt, parents=[parent],
                       description="coderland 命令随安装版工具箱自动安装（安装目录里的 coderland.exe + 用户 PATH）。这里可以查看状态、重装、卸载。\n只有安装版有；源码版直接 python py\\coderland.py。",
                       epilog="示例：coderland self status\n")
    p.set_defaults(_group=p)
    s = p.add_subparsers(dest="sub", metavar="<子命令>", parser_class=type(p))
    q = s.add_parser("status", help="安装状态", formatter_class=Fmt, parents=[parent], description="显示 coderland.exe 在哪、是否最新、是否在 PATH 里。", epilog="--json 输出：{\"ok\":true,\"cli\":{supported,dir,exe,exe_exists,up_to_date,on_path,enabled}}\n")
    q.set_defaults(func=cmd_self_status)
    q = s.add_parser("install", help="（重新）安装", formatter_class=Fmt, parents=[parent], description="装好或刷新 coderland.exe 并加进 PATH。", epilog="--json 输出：{\"ok\":true,\"installed\":true,\"changed\",\"path_added\",\"exe\"}\n")
    q.add_argument("--force", action="store_true", help="即使已是最新也重做")
    q.set_defaults(func=cmd_self_install)
    q = s.add_parser("admin-shim", help="（需管理员）在 Windows 目录放转发文件，让任何终端都找得到 coderland", formatter_class=Fmt, parents=[parent],
                     description="在 C:\\Windows 里放一个很小的 coderland.cmd，转调安装目录里的 coderland.exe。用于“新开的终端仍提示找不到 coderland”（资源管理器环境过旧）。\n写 Windows 目录要管理员权限；工具箱设置页的「修复」按钮会自动弹出管理员确认并调用它。",
                     epilog="示例：coderland self admin-shim            # 写入\n      coderland self admin-shim --remove   # 删除\n--json 输出：{\"ok\":true,\"installed\":true,\"path\"}\n")
    q.add_argument("--remove", action="store_true", help="删除转发文件")
    q.set_defaults(func=cmd_self_admin_shim)
    q = s.add_parser("firewall", help="（需管理员）让 Windows 防火墙放行工具箱", formatter_class=Fmt, parents=[parent],
                     description="给工具箱主程序和远程桌面加入站放行规则。安装时由工具箱自动调用。", epilog="--json 输出：{\"ok\":true,\"allowed\":[...]}\n")
    q.add_argument("exe", nargs="+", help="程序的完整路径")
    q.set_defaults(func=cmd_self_firewall)
    q = s.add_parser("uninstall", help="卸载 coderland 命令", formatter_class=Fmt, parents=[parent], description="删除 coderland.exe，从用户 PATH 去掉，并让工具箱以后不再自动安装。需要 --yes。", epilog="示例：coderland self uninstall --yes\n")
    q.set_defaults(func=cmd_self_uninstall)

    q = sub.add_parser("version", help="显示版本", formatter_class=Fmt, parents=[parent], description="显示版本信息。", epilog="--json 输出：{\"ok\":true,\"version\",\"python\",\"executable\",\"frozen\"}\n")
    q.set_defaults(func=cmd_version)
