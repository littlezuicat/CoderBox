# -*- coding: utf-8 -*-
"""跨主机复制：从一台主机读、往另一台主机写，数据只在本机内存里过一下，不落盘。两台主机互相连不通也能复制。

小文件多的走一条 tar 流（两边都是 Linux 才行）：先解到目标里的临时目录，两头都说完整了再改名放到位。
大文件、Windows 主机、tar 不成的，逐个文件多通道传：写成临时名 → 核对大小 → 改名。
两条路都不覆盖已有的东西（同名自动加序号），也从不改动源主机。"""
import logging
import posixpath
import re
import shlex
import stat as statmod
import threading
import time

from majing.core import sshfs, sshhosts, xfer

log = logging.getLogger("majing.hostcopy")

_WIN = re.compile(r"^/?[A-Za-z]:")
BEAT = 20                          # 隔这么久没动静也报一次进度：界面 90 秒收不到就当传输没了


class _TarFailed(Exception):
    """tar 这条路没走通（目标上的临时目录已经清掉），可以换逐个文件的办法再来。"""


FULL = "目标主机的磁盘满了，写不进去。"


def _said(ch):
    """对方已经退出后，它在错误输出里说的话。磁盘满了换个办法也一样写不进去，直接报出来。"""
    out = b""
    while ch.recv_stderr_ready():
        out += ch.recv_stderr(65536)
    text = out.decode("utf-8", "replace").strip()
    if re.search(r"No space left|quota exceeded", text, re.I):
        raise ValueError(FULL)
    return text[:300]


def _plan(c, sftp, items, denied):
    """[(路径, 名字, 是目录, 大小, [(相对路径, 是目录, 大小)])]。文件名是对方主机给的，不能让它跑到目标文件夹外面去。"""
    out = []
    for path in sshfs._tops([i["path"] for i in items]):
        name = posixpath.basename(path)
        if sshhosts._bad_old(posixpath.dirname(path), name):
            raise ValueError("名字不合法：%s" % name)
        st = sftp.stat(path)
        if not statmod.S_ISDIR(st.st_mode or 0):
            out.append((path, name, False, st.st_size or 0, []))
            continue
        rows = [(rel, isdir, size) for rel, isdir, size, _mt in xfer._remote_tree(c, sftp, path, denied)]
        for rel, _d, _s in rows:
            if "\0" in rel or any(p in ("", ".", "..") for p in rel.split("/")):
                raise ValueError("名字不合法：%s" % rel)
        out.append((path, name, True, sum(r[2] for r in rows), rows))
    return out


# ---------------------------------------------------------------- 一条 tar 流
def _by_tar(cs, cd, ag, plan, dest, total, emit, stop):
    names = [p[1] for p in plan]
    rows = [n for p in plan for n in [p[1]] + [p[1] + "/" + r[0] for r in p[4]]]
    out = inp = None
    tmp = ""
    try:
        inp = cd.get_transport().open_session(timeout=15)
        inp.settimeout(120)
        inp.exec_command('d=$(mktemp -d %s/.mj-up.XXXXXXXX) || exit 1; echo "$d"; exec tar -xmf - --no-same-owner --no-same-permissions -C "$d"' % shlex.quote(dest))
        head = b""
        while not head.endswith(b"\n"):
            b = inp.recv(1)
            if not b:
                inp.recv_exit_status()
                raise _TarFailed(_said(inp) or "建不了临时目录")
            head += b
        tmp = head.decode("utf-8", "replace").strip()
        out = cs.get_transport().open_session(timeout=15)
        out.settimeout(120)
        # 名单自己给（和算大小时是同一份），不让 tar 自己往下翻；./ 开头，免得 - 开头的名字被当成选项
        out.exec_command("cd %s && exec tar -chf - --no-recursion --null -T -" % shlex.quote(posixpath.dirname(plan[0][0])))

        def feed():
            try:
                out.sendall(b"".join(b"./" + r.encode("utf-8", "surrogateescape") + b"\0" for r in rows))
                out.shutdown_write()
            except (OSError, EOFError):
                pass                                             # 对方先退了：下面读退出码
        threading.Thread(target=feed, daemon=True).start()
        sent, t0, last = 0, time.time(), 0.0
        while True:
            if stop.is_set():
                raise sshfs.Cancelled()
            b = out.recv(131072)
            if not b:
                break
            if inp.exit_status_ready():                          # 目标先退了（磁盘满）：别再往里灌
                break
            inp.sendall(b)
            sent += len(b)
            now = time.time()
            if now - last >= 0.25:
                last = now
                emit({"sent": min(sent, total), "total": total, "speed": sent / max(now - t0, 0.001), "file": ""})
        if inp.exit_status_ready():
            raise _TarFailed(_said(inp) or "目标主机没有写完")
        if out.recv_exit_status() != 0:                          # 断线是 -1，也算没读完整
            raise _TarFailed(_said(out) or "没有读完整")
        inp.shutdown_write()
        while inp.recv(4096):
            pass
        if inp.recv_exit_status() != 0:
            raise _TarFailed(_said(inp) or "目标主机没有写完")
        r = ag.call("mv", ps=[posixpath.join(tmp, n) for n in names], d=dest)
        h = r[0] if r else {}
        if h.get("err1") or len(h.get("pairs", ())) != len(names):
            for _a, b in h.get("pairs", ()):                     # 放了一半：收回临时目录里一起清掉，不留半份
                sshhosts._run(cd, "mv -- %s %s/" % (shlex.quote(b), shlex.quote(tmp)), 20)
            raise _TarFailed(h["err1"][2] if h.get("err1") else "没能放到目标文件夹")
        return [b for _a, b in h["pairs"]]
    except (OSError, EOFError, xfer.paramiko.SSHException) as e:
        raise _TarFailed("%s: %s" % (type(e).__name__, e)) from None
    finally:
        for ch in (out, inp):
            if ch is not None:
                ch.close()
        if re.search(r"/\.mj-up\.\w{8}$", tmp):
            threading.Thread(target=lambda: sshhosts._run(cd, "rm -rf -- " + shlex.quote(tmp), 60), daemon=True).start()


# ---------------------------------------------------------------- 逐个文件
def _free(sftp, dest, name, isdir, taken):
    """目标里没人用的名字。问对方有没有，不拿列表比：Windows 和 macOS 不分大小写。"""
    base, ext = (name, "") if isdir else posixpath.splitext(name)
    if posixpath.splitext(base)[1].lower() == ".tar":
        base, ext = base[:-4], base[-4:] + ext
    cand, k = name, 2
    while cand.lower() in taken or _there(sftp, posixpath.join(dest, cand)):
        cand = "%s (%d)%s" % (base, k, ext)
        k += 1
    taken.add(cand.lower())
    return posixpath.join(dest, cand)


def _there(sftp, p):
    try:
        sftp.lstat(p)
        return True
    except IOError:
        return False


def _by_files(src, dst, plan, dest, emit, stop, made):
    """made：边做边记下目标里新出现的最外层路径，中途失败也能告诉界面、能撤销。"""
    conns = xfer._Conns(src, 1)
    win = bool(_WIN.match(dest))
    plain = win or bool(_WIN.match(plan[0][0]))                    # 有一头是 Windows：权限位没有意义，不带
    tops, full = set(), threading.Event()

    def prepare(_c, sftp):
        try:
            return lay(sftp)
        except IOError as e:
            if getattr(e, "errno", None) == 13:
                raise xfer._Fatal("目标文件夹没有写入权限。") from None
            raise

    def lay(sftp):
        jobs, taken = [], set()
        for path, name, isdir, size, rows in plan:
            fix = xfer._Names() if win else str                  # 冒号在 Windows 上是“附加数据流”：10:20.log 会写成一个空的 10
            name = xfer._safe_name(name) if win else name
            top = _free(sftp, dest, name, isdir, taken)
            if not isdir:
                tops.add(top)
                jobs.append(xfer.Job(path, top, size, 0))
                continue
            sftp.mkdir(top)
            made.append(top)
            for rel, d, sz in sorted(rows):
                to = posixpath.join(top, fix(rel))
                if d:
                    sftp.mkdir(to)
                else:
                    jobs.append(xfer.Job(posixpath.join(path, rel), to, sz, 0))
        return jobs

    def stuck(chan, size, n):
        """连接好好的却写不进去。刚开始的大文件可能是对方不收大写请求，退回小的再试（xfer._run 会调小）；其余就是磁盘满了。"""
        if size > xfer.SAFE_SZ and chan.wsz > xfer.SAFE_SZ and n < 1 << 20:
            raise IOError("写不进目标主机")
        full.set()
        raise xfer._Fatal(FULL)

    def put(chan, job, meter, stop):
        if full.is_set():
            raise xfer._Fatal(FULL)                                # 满了就别一个个再去碰壁
        peer = getattr(chan, "peer", None)
        if peer is None:
            peer = chan.peer = xfer._Chan(conns, 0, 8)
        sftp, tmp, n, whole = chan.get(), job.dst + xfer.PART, 0, False
        try:
            try:
                st = peer.get().stat(job.src)
                fi = peer.sftp.open(job.src, "rb")
            except IOError as e:
                if getattr(e, "errno", None) in (2, 13):
                    raise xfer._Fatal("没有权限读" if e.errno == 13 else "文件已经不在了") from None
                raise
            with fi:
                fi.MAX_REQUEST_SIZE = xfer.SAFE_SZ                 # 读请求别太大：有的服务器一次给不满，预取会落空
                size = st.st_size or 0
                with meter.lock:
                    meter.total += size - job.size
                job.size = size
                try:
                    fo = sftp.open(tmp, "wb", bufsize=0)
                except IOError as e:
                    if getattr(e, "errno", None) == 13:
                        raise xfer._Fatal("目标文件夹没有写入权限") from None
                    raise
                with fo:
                    mode = (st.st_mode or 0) & 0o755
                    if not plain and mode and mode != 0o644:       # 先收好权限再写内容：私钥这类 600 的不能先敞开一会儿
                        try:
                            sftp.chmod(tmp, mode)
                        except IOError:
                            pass
                    fo.set_pipelined(True)
                    fo.MAX_REQUEST_SIZE = chan.wsz
                    if size:
                        fi.prefetch(size, max_concurrent_requests=peer.prefetch)
                    while True:
                        if stop.is_set():
                            raise xfer.Cancelled()
                        b = fi.read(chan.wsz)
                        if not b:
                            break
                        try:
                            fo.write(b)
                        except IOError as e:
                            if str(e) != "Failure":                # OpenSSH 写不进去只回一句 Failure
                                raise
                            stuck(chan, size, n)
                        n += len(b)
                        meter.add(len(b), posixpath.basename(job.src))
            got = sftp.stat(tmp).st_size                           # 管道写入遇到磁盘满不报错，只能核对大小
            if n != size:
                raise IOError("读到 %d 字节，应为 %d，源文件可能正在变" % (n, size))
            if got != size:
                stuck(chan, size, n)
            try:
                sftp.rename(tmp, job.dst)                          # 目标已存在时会失败，不会盖掉
            except IOError:
                if _there(sftp, job.dst):
                    raise xfer._Fatal("目标里已经有同名文件（可能只差大小写）") from None
                raise
            whole = True
            if job.dst in tops:
                made.append(job.dst)
            return "done"
        finally:
            if not whole:
                meter.credit(-n)
                peer.reset()
                try:
                    sftp.remove(tmp)
                except Exception:                                  # noqa: BLE001  连接已经断了，或者还没建
                    pass
    try:
        return xfer._run(dst, prepare, put, "upload", 8, 1, emit, stop)
    finally:
        conns.close()


def _full(count, made, denied):
    if denied:
        return {"ok": False, "count": count, "created": made, "error": "有 %d 个文件夹没有权限读，没复制过去，其余的已复制。" % len(denied)}
    return {"ok": True, "count": count, "created": made}


def copy(src, items, dst, dest, emit, cancelled):
    """把 src 主机上的 items（[{path}]）复制到 dst 主机的 dest 文件夹里。返回 {ok, count, created, error?, cancelled?}；created 是新出现的最外层路径。"""
    dest = posixpath.normpath(dest or "")
    if src == dst or not dest.startswith("/") or not items or any(not str(i.get("path", "")).startswith("/") for i in items):
        return {"ok": False, "error": "路径不对。"}
    stop, done, made, denied = threading.Event(), threading.Event(), [], []
    now = {"d": {"sent": 0, "total": 0, "speed": 0, "file": ""}, "t": time.time()}

    def tell(d):
        now.update(d=d, t=time.time())
        emit(d)

    def watch():
        while not done.wait(0.2):
            if cancelled():
                stop.set()
            if time.time() - now["t"] >= BEAT:
                tell(now["d"])
    threading.Thread(target=watch, daemon=True).start()
    try:
        with sshhosts._lease(src) as (c, sftp):
            plan = _plan(c, sftp, items, denied)
        if stop.is_set():
            raise sshfs.Cancelled()
        files = sum(1 if not p[2] else sum(not r[1] for r in p[4]) for p in plan)
        total = sum(p[3] for p in plan)
        small = total <= 4 << 20 or (files > 1 and total / files < 1 << 20)
        same_dir = len({posixpath.dirname(p[0]) for p in plan}) == 1
        if small and same_dir:
            (cs, a1), (cd, a2) = sshfs._agent(src), sshfs._agent(dst)
            if a1 and a2:                                          # 两边都有小助手 = 都不是 Windows
                try:
                    made = _by_tar(cs, cd, a2, plan, dest, total, tell, stop)
                    return _full(files, made, denied)
                except _TarFailed as e:
                    log.info("跨主机复制的 tar 没走通，改成逐个文件：%s", e)
        r = _by_files(src, dst, plan, dest, tell, stop, made)
    except sshfs.Cancelled:
        return {"ok": False, "error": "已取消。", "cancelled": True, "created": made}
    except (ConnectionError, sshhosts.NoSftp) as e:
        return {"ok": False, "error": str(e), "created": made}
    except FileNotFoundError:
        return {"ok": False, "error": "要复制的文件已经不在了。", "created": made}
    except PermissionError:
        return {"ok": False, "error": "没有权限读要复制的文件。", "created": made}
    except ValueError as e:
        return {"ok": False, "error": str(e), "created": made}
    except Exception as e:                                         # noqa: BLE001
        log.warning("跨主机复制失败", exc_info=True)
        return {"ok": False, "error": "复制失败：%s" % e, "created": made}
    finally:
        done.set()
    if stop.is_set():
        return {"ok": False, "error": "已取消。", "cancelled": True, "created": made}
    if not r["ok"]:
        bad = r["failed"]
        if any(b["error"] == FULL for b in bad):
            return {"ok": False, "count": r["done"], "created": made, "error": FULL}
        return {"ok": False, "count": r["done"], "created": made,
                "error": r.get("error") or "%d 个文件没复制过去：%s：%s" % (len(bad), posixpath.basename(bad[0]["file"]), bad[0]["error"])}
    return _full(r["done"], made, denied)
