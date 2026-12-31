# -*- coding: utf-8 -*-
"""长连接池：每台主机一条浏览用连接和一条跑命令的连接，SFTP 通道借还，SFTP 自动修复。
对外统一从 majing.core.sshhosts 引用。"""
import base64
import contextlib
import json
import logging
import re
import shlex
import sys
import threading
import time

import paramiko
from majing.core.sshconf import (
    MARK, _LOCK, _blocks, _load_host_meta, _load_pool, _load_pw, _put_status, _read_lines, _save_host_meta, _store_pool,
    _store_pw, _write_lines, load_status, unmark_temp_share)
from majing.core.sshconn import _fresh_fail, _params, _run, _run_long, connect, detect_os, is_internal

log = logging.getLogger("majing.ssh")


def delete_host(alias):
    with _LOCK:
        lines, _ = _read_lines()
        mine = [b for b in _blocks(lines) if b[2] == [alias]]      # 手写的配置里同一个名字可能有好几段，要一起删，不然删完又冒出来
        for s, e, _ in reversed(mine):
            if s > 0 and lines[s - 1].strip() == MARK:
                s -= 1
                if s > 0 and not lines[s - 1].strip():
                    s -= 1
            del lines[s:e]
        if mine:
            _write_lines(lines)
        data = _load_pw()
        if data.pop(alias, None) is not None:
            _store_pw(data)
        pool_d = _load_pool()
        if pool_d.pop(alias, None) is not None:
            _store_pool(pool_d)
        hm = _load_host_meta()
        if any([hm[k].pop(alias, None) is not None for k in ("remarks", "pinned", "envs", "certs", "providers")]):
            _save_host_meta(hm)
        _put_status(alias, None)
    unmark_temp_share(alias)
    drop_exec(alias)
    _drop(alias)
    return True


# ------------------------------------------------------------------ SFTP
_POOL = {}
_GEN = {}                                 # alias -> 主机信息改过几次
_ALOCKS = {}                              # alias -> RLock：同一台主机同一时刻只建一条连接（文件页/GPU 采样/终端同时要连时，后来的等着复用，别一起去敲中转的门）


def _alias_lock(alias):
    with _LOCK:
        return _ALOCKS.setdefault(alias, threading.RLock())


def host_changed(alias):
    """主机的地址、账号或密码改了：旧连接不再给新操作用，正在用旧信息连的也不用等它。
    只是从池子里摘掉、不关：正在传的文件用完就自然关闭。"""
    with _LOCK:
        _POOL.pop(alias, None)
        _EXEC.pop(alias, None)
        _ALOCKS.pop(alias, None)
        _GEN[alias] = _GEN.get(alias, 0) + 1


def _check_gen(alias, gen, c):
    """连接建好了，但期间主机信息改过：这条连的可能是旧地址，不能放进池子。"""
    with _LOCK:
        same = _GEN.get(alias, 0) == gen
    if not same:
        _close_quiet(c)
        raise ConnectionError("主机信息刚改过，请重新连接。")


def _link_lost(e):
    """是用着的连接断了，还是服务器正常答复的“没权限、不存在、失败”。后者连接好好的：不能关，别的功能正共用着它。"""
    if _fresh_fail(e):
        return False                                             # 新建连接就没连上，里面已经试过了
    return isinstance(e, (EOFError, paramiko.SSHException, ConnectionError, TimeoutError)) or isinstance(e, OSError) and str(e) == "Socket is closed"


def steady(alias, fn):
    """跑 fn()（只读、能重来的）；中途连接断了就重连再跑一遍，只一遍。"""
    try:
        return fn()
    except Exception as e:                                       # noqa: BLE001
        if not _link_lost(e) or isinstance(e, TimeoutError):     # 超时的不重来：对方可能还在跑，再来一遍只会更慢
            raise
        log.info("%s 的连接中途断了（%s），重连再试一次", alias, e)
        drop_exec(alias, soft=True)
        return fn()


def err_text(e, fallback=""):
    """给界面看的报错：断线时底层给的是英文内部说法。"""
    if isinstance(e, TimeoutError):
        return "对方太久没有回应，请稍后再试"
    return "连接断开了，请再试一次" if _link_lost(e) else str(e)[:200] or fallback


def _put_down(c, sftp, soft):
    """soft：出错的可能只是其中一条通道。连接还活着就别硬关（别的操作正用着它，会一起报“连接断开”），等它们做完再关。"""
    t = c.get_transport()
    if soft and t is not None and t.is_active():
        _retire(c, sftp)
    else:
        _close_quiet(c)


def _drop(alias, c=None, soft=False):
    """丢掉浏览用的长连接。给了 c 就只丢这一条：可能别的线程已经重新连好了，别把新的也关了。"""
    with _LOCK:
        ent = _POOL.get(alias)
        if ent and c is not None and ent[0] is not c:
            return
        ent = _POOL.pop(alias, None)
    if ent:
        _put_down(ent[0], ent[1], soft)


_EXEC = {}                                # 只跑命令的长连接（不开 SFTP）：有的服务器（容器里的 sshd）没装 sftp 子系统，open_sftp 会报 “EOF during negotiation”，但命令照样能跑


def exec_client(alias):
    """只用来跑命令的连接（GPU 采样等）。优先复用文件页的长连接，没有就自己连一条，不开 SFTP。"""
    with _LOCK:
        ent = _POOL.get(alias)
        if ent and ent[0].get_transport() and ent[0].get_transport().is_active():
            return ent[0]
        c = _EXEC.get(alias)
        if c and c.get_transport() and c.get_transport().is_active():
            return c
    with _alias_lock(alias):
        with _LOCK:
            ent = _POOL.get(alias)
            if ent and ent[0].get_transport() and ent[0].get_transport().is_active():
                return ent[0]
            c = _EXEC.get(alias)
            if c and c.get_transport() and c.get_transport().is_active():
                return c
        gen = _GEN.get(alias, 0)
        c, _ = connect(_params(alias))
        _check_gen(alias, gen, c)
        with _LOCK:
            _EXEC[alias] = c
        return c


_PYPATH = {}  # alias -> (时间, [路径…], 解释器)：远端 python 的 sys.path，给编辑器“跳到第三方库源码”找包用


def py_paths(alias, refresh=False):
    """远端 Python 的模块搜索路径（只读一次，缓存 10 分钟）。语义分析在本机做，这里只是问一句“你的包都装在哪”。"""
    env = str((_load_host_meta()["envs"].get(alias) or {}).get("id") or "")          # 用户给这台选过环境：直接问那个解释器，不用等登录脚本
    exe = env + "/bin/python" if env.startswith("/") else ""
    ent = _PYPATH.get(alias)
    if ent and not refresh and ent[2] == env and time.time() - ent[0] < 600:
        return {"ok": True, "paths": ent[1]}
    try:
        c = exec_client(alias)
        kind = detect_os(c)
        if kind == "Windows" or kind.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
            paths = _win_py_paths(alias, c)
            if paths:
                _PYPATH[alias] = (time.time(), paths, env)
            return {"ok": bool(paths), "paths": paths}
        # -lic：登录 + 交互，才会读 .bashrc 里的 conda 初始化；输出里可能混着欢迎语，只认以 [ 开头的最后一行
        cmd = ("bash -lic 'for p in python3 python; do command -v $p >/dev/null 2>&1 && "
               "{ $p -c \"import sys,json;print(json.dumps([x for x in sys.path if x]))\"; break; }; done' 2>/dev/null")
        if exe:
            cmd = "%s -c 'import sys,json;print(json.dumps([x for x in sys.path if x]))' 2>/dev/null" % shlex.quote(exe)
        _, out, _ = _run(c, cmd, 20)
        paths = [x for x in _last_list(out) if x.startswith("/")]
        if paths:                                                # 没问到就不记，下次再问
            _PYPATH[alias] = (time.time(), paths, env)
        return {"ok": bool(paths), "paths": paths}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e), "paths": []}


def _last_list(out):
    """输出里可能混着欢迎语，只认以 [ 开头的最后一行。"""
    for ln in reversed(out.splitlines()):
        ln = ln.strip()
        if ln.startswith("["):
            try:
                return [x for x in json.loads(ln) if isinstance(x, str)]
            except ValueError:
                return []
    return []


def _win_py_paths(alias, c):
    """Windows 上没有 bash -lic 那一套：问界面上选中的环境里的 python（没选就是系统默认的那个），
    路径换成文件栏的写法（/C:/…）。"""
    from majing.core import sshenv                                # sshenv 反过来要用这里的连接
    exe = sshenv.run_python(alias)
    if not exe:
        return []
    ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8\n"
          "& '%s' -c 'import sys,json;print(json.dumps([x for x in sys.path if x]))'" % exe.replace("'", "''"))
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    _, out, _ = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc, 20)
    return ["/" + x.replace("\\", "/").rstrip("/") for x in _last_list(out) if re.match(r"[A-Za-z]:[\\/]", x)]


def drop_exec(alias, soft=False):
    with _LOCK:
        c = _EXEC.pop(alias, None)
    if c:
        _put_down(c, None, soft)


_AUTOFIX = {}                             # alias -> {t, running, ok, error}：自动修复 SFTP 的记录


def _emit_sftp(alias, pct, text, done=False):
    cb = on_sftp_progress
    if cb:
        try:
            cb(alias, {"pct": int(pct), "text": str(text), "done": bool(done)})
        except Exception:                                        # noqa: BLE001
            pass


def _auto_fix_sftp(alias, client=None):
    """发现服务器没有 SFTP 就自动修（不弹提示、不用点按钮）。同一台 10 分钟内只自动试一次，免得反复改配置。返回 True=刚修好。
    client：手上已经连好的那条连接，修复直接用它，不再另起一条（再连一次容易撞上同一个偶发的断连）。"""
    now = time.time()
    with _LOCK:
        st = _AUTOFIX.get(alias)
        if st and (st["running"] or now - st["t"] < 600):
            return False
        st = _AUTOFIX[alias] = {"t": now, "running": True, "ok": None, "error": ""}
    log.info("%s 没有 SFTP，自动修复", alias)
    _emit_sftp(alias, 15, "正在检测文件服务（SFTP）…")
    try:
        r = fix_sftp(alias, client)
    except Exception as e:                                       # noqa: BLE001
        r = {"ok": False, "error": str(e)}
    with _LOCK:
        st.update(running=False, ok=bool(r.get("ok")), error=r.get("error", ""), conn=bool(r.get("conn")), t=time.time())
        if r.get("conn"):                                        # 是连接出的问题，不是服务器没 SFTP：别占掉 10 分钟的“只试一次”额度
            _AUTOFIX.pop(alias, None)
    if not r.get("ok"):
        log.warning("%s 自动修复 SFTP 没成功：%s", alias, r.get("error"))
        _emit_sftp(alias, 0, "", done=True)
    return bool(r.get("ok"))


def _alive(c):
    """连接是不是真的还能用（transport 显示活着不算数：中转掐掉后还要等一会儿才发现）：跑一条最简单的命令。"""
    try:
        t = c.get_transport()
        if t is None or not t.is_active():
            return False
        code, _, _ = _run(c, "echo 1", 8)
        return code == 0
    except Exception:                                            # noqa: BLE001
        return False


def _session(alias):
    """浏览用的长连接（断了自动重连）。返回 (client, sftp)。"""
    with _LOCK:
        ent = _POOL.get(alias)
        if ent and ent[0].get_transport() and ent[0].get_transport().is_active():
            return ent
    with _alias_lock(alias):
        with _LOCK:
            ent = _POOL.get(alias)
            if ent and ent[0].get_transport() and ent[0].get_transport().is_active():
                return ent                                       # 排队期间别的线程已经连好了
        return _open_session(alias)


_CHAN_MAX = 2                                                    # 每条连接最多缓存多少条空闲的 SFTP 通道
_CHAN_LIVE = 4                                                   # 每条连接同时最多借出多少条（sshd 默认 MaxSessions=10，终端/监控/共享也要占会话，别占满）


@contextlib.contextmanager
def _lease(alias):
    """借一条独立的 SFTP 通道来做一件事（返回 (client, sftp)），做完放回池子。
    paramiko 的 SFTPClient 不能被多个线程同时用（各线程抢读应答包，抢不到的永远等），而 VS Code 工作台一次会并发很多请求；
    所以同一条 SSH 连接上开多条通道，每个操作独占一条。"""
    c, _base = _session(alias)
    with _LOCK:
        sem = c.__dict__.setdefault("_tb_sem", threading.BoundedSemaphore(_CHAN_LIVE))
    if not sem.acquire(timeout=120):
        raise TimeoutError("文件操作排队太久，请稍后再试。")
    try:
        with _LOCK:
            free = c.__dict__.setdefault("_tb_free", [])
            s = free.pop() if free else None
        if s is None:
            s = c.open_sftp()
        try:
            yield c, s
        except BaseException:
            ch = getattr(s, "sock", None)
            tr = c.get_transport()
            if ch is None or getattr(ch, "closed", True) or tr is None or not tr.is_active():
                _close_quiet(s)                                  # 通道已经坏了，别放回池子
            else:
                _give_back(c, s)
            raise
        else:
            _give_back(c, s)
    finally:
        sem.release()


def _give_back(c, s):
    with _LOCK:
        free = c.__dict__.setdefault("_tb_free", [])
        if len(free) < _CHAN_MAX:
            free.append(s)
            return
    _close_quiet(s)


def _open_session(alias):
    """建连接并开 SFTP。开 SFTP 失败要分清三种情况：连接中途被掐断（重连再试）／偶发失败（同一条连接再试一次）／命令能跑但真的没有 SFTP 服务（自动修）。"""
    # 若已有活跃的命令长连接（_EXEC），先直接借它试开 SFTP 并升级到 _POOL，避免同时连两条被 sshd MaxStartups 限流
    with _LOCK:
        ex_c = _EXEC.get(alias)
    if ex_c is not None and ex_c.get_transport() and ex_c.get_transport().is_active():
        try:
            sftp = ex_c.open_sftp()
            with _LOCK:
                if _EXEC.get(alias) is ex_c:
                    _EXEC.pop(alias, None)
                _POOL[alias] = (ex_c, sftp)
            cb = on_session
            if cb:
                threading.Thread(target=lambda: cb(alias), daemon=True).start()
            return ex_c, sftp
        except Exception:                                        # noqa: BLE001
            pass

    last = None
    for attempt in range(3):
        if attempt > 0:
            _emit_sftp(alias, 20 + attempt * 20, "正在建立文件连接…")
        gen = _GEN.get(alias, 0)
        c, _ = connect(_params(alias), on_better=lambda nc, via: _upgrade(alias, nc))
        _check_gen(alias, gen, c)
        try:
            sftp = c.open_sftp()
        except (paramiko.SSHException, EOFError, OSError) as e:
            last = e
            log.info("%s 开 SFTP 失败（第 %d 次）：%s: %s", alias, attempt + 1, type(e).__name__, e)
            if not _alive(c):                                    # 连接本身已经被掐断（中转/代理/防火墙）：不是没有 SFTP，重连再来
                _close_quiet(c)
                time.sleep(0.6 * (attempt + 1))
                continue
            time.sleep(0.6)
            try:
                sftp = c.open_sftp()                             # 连接好好的，可能只是这一次握手偶发失败
            except (paramiko.SSHException, EOFError, OSError):
                fixed = _auto_fix_sftp(alias, c)                 # 命令能跑、SFTP 连开两次都不行：才当作服务器没有 SFTP，自动修
                _close_quiet(c)
                if fixed:
                    with _LOCK:
                        ent = _POOL.get(alias)
                    if ent and ent[0].get_transport() and ent[0].get_transport().is_active():
                        return ent
                    return _session(alias)                       # 修好后 fix_sftp 已经连上并放进池子了
                st = _AUTOFIX.get(alias) or {}
                if st.get("conn"):
                    raise ConnectionError("连接不稳定：%s" % st.get("error"))
                raise NoSftp("这台服务器没有开启 SFTP，自动修复也没成功：%s" % (st.get("error") or last))
        with _LOCK:
            _POOL[alias] = (c, sftp)
        _emit_sftp(alias, 100, "文件服务已就绪", done=True)
        cb = on_session
        if cb:                                                   # 长连接第一次建好：通知上层（自动给这台主机装 VS Code Server 等），不阻塞当前操作
            threading.Thread(target=lambda: cb(alias), daemon=True).start()
        return c, sftp
    _emit_sftp(alias, 0, "", done=True)
    raise ConnectionError("连接在握手中途被断开了（中转、代理或防火墙掐掉了连接），请稍后再试：%s" % last)


def _close_quiet(c):
    try:
        c.close()
    except Exception:                                            # noqa: BLE001
        pass


on_session = None          # 回调 alias：某台主机的长连接新建好了（api 里设置）
on_route = None            # 回调 (alias, {addr, internal, via})：长连接自动换到了优先级更高的地址时通知界面（api 里设置）
on_sftp_progress = None    # 回调 (alias, {pct, text, done})：SFTP 自动配置/重连进度（api 里设置）


def _retire(c, sftp=None):
    """换下来的旧连接：新操作已经不用它了，等手上的（传文件、压缩）干完再关。sftp 是它常开着的那条通道，20 秒没发过请求就不算在用。
    要按具体通道认，别数个数：没人引用的通道会先被回收，数着数着就把还在用的那条当成闲着的了（踩过，长命令被掐断）。"""
    def go():
        from majing.core import sshagent
        while True:
            sent = getattr(sftp, "request_number", 0)
            time.sleep(20)
            t = c.get_transport()
            if t is None or not t.is_active():
                return
            a = sshagent.of(c)
            if a is not None:
                a.close()
            with _LOCK:
                idle = {id(s.sock) for s in c.__dict__.get("_tb_free") or []}
            if sftp is not None and getattr(sftp, "request_number", 0) == sent:
                idle.add(id(sftp.sock))
            if all(ch.closed or id(ch) in idle for ch in t._channels.values()):
                return _close_quiet(c)
    threading.Thread(target=go, daemon=True).start()


def far(alias):
    """现成的长连接是不是走着公网（经借道的主机走内网的不算）。没有长连接返回 None。"""
    with _LOCK:
        ent = _POOL.get(alias)
        c = ent[0] if ent else _EXEC.get(alias)
    a = getattr(c, "tb_addr", None) if c is not None else None
    return None if not a else not (getattr(c, "tb_internal", False) or is_internal(a["host"]) is True)


def to_lan(alias):
    """长连接落在公网上（多半是换网那一下内网没通），现在内网通了：新建一条走内网的给之后的操作用。换成了返回 True。"""
    with _LOCK:
        ent, ex, gen = _POOL.get(alias), _EXEC.get(alias), _GEN.get(alias, 0)
    if not far(alias):
        return False
    nc = None
    try:
        nc, _ = connect(_params(alias))
        if is_internal(nc.tb_addr["host"]) is not True:
            raise ConnectionError("内网还是连不上")
        sftp = nc.open_sftp() if ent else None
    except Exception as e:                                   # noqa: BLE001
        log.info("%s 没换成内网：%s", alias, e)
        if nc is not None:
            _close_quiet(nc)
        return False
    with _LOCK:
        same = _POOL.get(alias) is ent and _EXEC.get(alias) is ex and _GEN.get(alias, 0) == gen
        if same:
            _EXEC.pop(alias, None)
            if ent:
                _POOL[alias] = (nc, sftp)
            else:
                _EXEC[alias] = nc
    if not same:                                             # 期间别的线程重连过，或者主机信息改了
        _close_quiet(nc)
        return False
    if ent:
        _retire(*ent)
    if ex is not None and not (ent and ex is ent[0]):
        _retire(ex)
    _moved(alias, nc)
    return True


def _upgrade(alias, nc):
    """先用公网连上了，内网随后也连通：把浏览用的长连接换成内网这条。旧的等一会儿再关，让正在进行的操作做完。"""
    for _ in range(40):                                      # 等 _session 把先连上的那条放进池子
        with _LOCK:
            ent = _POOL.get(alias)
        if ent:
            break
        time.sleep(0.05)
    else:
        raise ConnectionError("连接已经被丢弃")
    if getattr(ent[0], "tb_prio", 99) <= getattr(nc, "tb_prio", 99):
        raise ConnectionError("没有更优")
    sftp = nc.open_sftp()
    with _LOCK:
        if _POOL.get(alias) is not ent:
            sftp.close()
            raise ConnectionError("连接已经变了")
        _POOL[alias] = (nc, sftp)
    _retire(*ent)
    _moved(alias, nc)


def _moved(alias, nc):
    """长连接换了地址：记下状态，告诉界面。"""
    log.info("%s 已换到优先级更高的地址 %s:%s（%s）", alias, nc.tb_addr["host"], nc.tb_addr["port"], "内网" if is_internal(nc.tb_addr["host"]) else "公网")
    info = {"addr": {"host": nc.tb_addr["host"], "port": nc.tb_addr["port"]}, "internal": bool(nc.tb_internal), "via": nc.tb_via}
    _put_status(alias, {**load_status().get(alias, {}), "ok": True, **info})
    cb = on_route
    if cb:
        try:
            cb(alias, info)
        except Exception:                                    # noqa: BLE001
            pass


# ------------------------------------------------------------------ 服务器没开 SFTP：一键修复
# 常见情况：自己编译的 sshd（装在 /usr/local/openssh），配置里 Subsystem 还指着 /usr/lib/openssh/sftp-server，但这个文件根本不存在。
# 命令行、GPU 采样都不受影响（走的是命令通道），只有文件页（SFTP）打不开，报 “EOF during negotiation”。
_FIX_SFTP = r'''
set -u
if [ "$(id -u)" -ne 0 ]; then
  SUDO="sudo -n"
  $SUDO true 2>/dev/null || { echo "ERR 需要 root 权限：当前用户不是 root，也不能免密 sudo"; exit 2; }
else
  SUDO=""
fi
PID=$(pgrep -o -x sshd 2>/dev/null)
[ -n "$PID" ] || { echo "ERR 没找到正在运行的 sshd 进程"; exit 2; }
EXE=$(readlink /proc/$PID/exe 2>/dev/null)
case "$(basename "$EXE")" in sshd) ;; *) EXE=$(command -v sshd 2>/dev/null || ls /usr/sbin/sshd /usr/local/sbin/sshd /usr/local/openssh/sbin/sshd 2>/dev/null | head -1);; esac
[ -n "$EXE" ] && [ -x "$EXE" ] || { echo "ERR 找不到 sshd 程序"; exit 2; }
CFG=$(tr '\0' ' ' < /proc/$PID/cmdline 2>/dev/null | sed -n 's/.* -f \([^ ]*\).*/\1/p')
[ -n "$CFG" ] || CFG=/etc/ssh/sshd_config
[ -f "$CFG" ] || { echo "ERR 找不到 sshd 配置文件 $CFG"; exit 2; }
BIN=""
for p in "$(dirname "$(dirname "$EXE")")/libexec/sftp-server" "$(dirname "$(dirname "$EXE")")/libexec/openssh/sftp-server" /usr/lib/openssh/sftp-server /usr/lib/ssh/sftp-server /usr/libexec/openssh/sftp-server /usr/libexec/sftp-server /usr/local/libexec/sftp-server /usr/local/openssh/libexec/sftp-server; do
  if [ -x "$p" ]; then BIN="$p"; break; fi
done
TARGET=${BIN:-internal-sftp}
CUR=$($SUDO "$EXE" -T -f "$CFG" 2>/dev/null | grep -i '^subsystem' | head -1)
CURCMD=$(echo "$CUR" | awk '{print $3}')
if [ -n "$CURCMD" ] && { [ "$CURCMD" = "internal-sftp" ] || [ -x "$CURCMD" ]; }; then
  echo "ERR 服务器的 SFTP 配置没问题（$CUR），问题不在这里，可能是登录 shell 的启动脚本（.bashrc 等）往外输出了内容"; exit 3
fi
TS=$(date +%Y%m%d%H%M%S)
$SUDO cp -p "$CFG" "$CFG.bak-toolbox-$TS" || { echo "ERR 备份配置失败"; exit 2; }
TMP=$(mktemp)
sed -E '/^[[:space:]]*Subsystem[[:space:]]+sftp([[:space:]]|$)/d' "$CFG" | awk -v line="Subsystem\tsftp\t$TARGET" '/^[ \t]*Match[ \t]/ && !done {print line; done=1} {print} END{if(!done) print line}' > "$TMP"
$SUDO sh -c 'cat "$1" > "$2"' _ "$TMP" "$CFG"
rm -f "$TMP"
restore() { $SUDO sh -c 'cat "$1" > "$2"' _ "$CFG.bak-toolbox-$TS" "$CFG"; }
if ! $SUDO "$EXE" -t -f "$CFG" 2>/tmp/.mj_sshd_t; then restore; echo "ERR 改完的配置没通过 sshd -t 检查，已还原：$(head -c 200 /tmp/.mj_sshd_t)"; rm -f /tmp/.mj_sshd_t; exit 4; fi
rm -f /tmp/.mj_sshd_t
if ! $SUDO "$EXE" -T -f "$CFG" 2>/dev/null | grep -i '^subsystem' | grep -q -F "$TARGET"; then restore; echo "ERR 配置里别处（Include 的文件）还有 Subsystem 设置盖住了这一行，已还原，需要手动处理"; exit 4; fi
$SUDO kill -HUP "$PID" 2>/dev/null || { restore; echo "ERR 通知 sshd 重新读取配置失败，已还原"; exit 4; }
sleep 1
kill -0 "$PID" 2>/dev/null || pgrep -x sshd >/dev/null 2>&1 || { echo "ERR sshd 重新读取配置后没起来！请马上去服务器上检查（备份在 $CFG.bak-toolbox-$TS）"; exit 5; }
echo "OK $TARGET $CFG.bak-toolbox-$TS"
'''


class NoSftp(Exception):
    """能连上、能跑命令，但服务器没有可用的 SFTP 服务。"""


def fix_sftp(alias, client=None):
    """诊断并修复服务器的 SFTP：找得到 sftp-server 就指过去，找不到就用 sshd 自带的 internal-sftp（不用装任何包）；
    改之前备份配置，改完用 sshd -t 检查、没通过就还原，然后给 sshd 发 HUP 重新读取配置（已连上的会话不受影响）。需要 root。
    返回里 conn=True 表示是连不上/连接断了，不是服务器的问题。"""
    import shlex
    try:
        _emit_sftp(alias, 25, "正在检查服务器 SFTP 配置…")
        try:
            c = client or exec_client(alias)
        except ConnectionError as e:
            _emit_sftp(alias, 0, "", done=True)
            return {"ok": False, "conn": True, "error": str(e)}
        if not _alive(c):
            _emit_sftp(alias, 0, "", done=True)
            return {"ok": False, "conn": True, "error": "连接中途断开了"}
        sysname = detect_os(c)
        if sysname == "Windows":
            _emit_sftp(alias, 0, "", done=True)
            return {"ok": False, "error": "Windows 主机的 SFTP 要在系统设置里装“OpenSSH 服务器”，这里没法自动修。"}
        _emit_sftp(alias, 45, "正在自动配置 SFTP 文件服务…")
        code, out, err = _run_long(c, "sh -c " + shlex.quote(_FIX_SFTP), 120)
    except Exception as e:                                       # noqa: BLE001
        _emit_sftp(alias, 0, "", done=True)
        return {"ok": False, "error": "修复失败：%s" % e}
    lines = [x.strip() for x in out.splitlines() if x.strip()]
    last = lines[-1] if lines else ""
    if not last.startswith("OK "):
        _emit_sftp(alias, 0, "", done=True)
        return {"ok": False, "error": (last[4:] if last.startswith("ERR ") else (err or out).strip()[-300:] or "没有成功（退出码 %s）" % code)}
    _, target, backup = last.split(None, 2)
    _drop(alias)
    # sshd 收到 HUP 后重新加载可能需要 1~3 秒，这里直接带退避重试建立新 SFTP 连接（不再重入 _session 撞上 _AUTOFIX 锁）
    _emit_sftp(alias, 75, "正在重载 SFTP 服务并验证连接…")
    last_err = None
    for i, wait_s in enumerate((0.4, 0.9, 1.3, 1.8, 2.2)):
        if i > 0:
            time.sleep(wait_s)
            _emit_sftp(alias, min(95, 75 + i * 5), "等待 SFTP 服务就绪…")
        c2 = None
        try:
            c2, _ = connect(_params(alias), on_better=lambda nc, via: _upgrade(alias, nc))
            sftp2 = c2.open_sftp()
            with _LOCK:
                _POOL[alias] = (c2, sftp2)
            cb = on_session
            if cb:
                threading.Thread(target=lambda: cb(alias), daemon=True).start()
            _emit_sftp(alias, 100, "文件服务已就绪", done=True)
            log.info("%s 的 SFTP 已修复：%s（备份 %s）", alias, target, backup)
            how = "指到了已有的 sftp-server（%s）" % target if target != "internal-sftp" else "改用 sshd 自带的 internal-sftp（不需要安装任何东西）"
            return {"ok": True, "text": "已修复：SFTP 服务%s。原配置备份在服务器的 %s。" % (how, backup), "target": target, "backup": backup}
        except Exception as e:                                   # noqa: BLE001
            last_err = e
            if c2 is not None:
                _close_quiet(c2)
    _emit_sftp(alias, 0, "", done=True)
    return {"ok": False, "error": "已经改好配置（%s），但再连一次 SFTP 还是没成功：%s" % (target, last_err), "backup": backup}
