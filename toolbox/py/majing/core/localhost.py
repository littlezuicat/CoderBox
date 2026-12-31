# -*- coding: utf-8 -*-
"""主机列表里的第一项“本机”：就是这台电脑自己，和别的主机一样用（文件、编辑器、终端、显卡、训练）。

别的功能都是按 SSH 写的，所以本机也给它们一条 SSH 连接，但两头都在这个进程里，中间是一对内部套接字：
- 不监听端口，不用系统的 sshd，不动 ~/.ssh 里的任何东西，也不占用共享那边的名额。
- 主机密钥和登录密码都是启动后随机生成的，只在内存里；别的程序就算抢到套接字也对不上。
sshconf.list_hosts() 里没有它（那是 ssh config），所以改名、置顶、分享、自动配密钥、装组件这些都碰不到本机。

SSH 做不好的几件事在这里直接做：进系统回收站、跨盘移动、复制、搜索（Windows 没有 find / grep）。"""
import fnmatch
import logging
import os
import re
import secrets
import shutil
import socket
import stat as statmod
import sys
import threading
import time

import paramiko

from majing.core import linkwatch, sshserver, winopen

log = logging.getLogger("majing.local")

ALIAS = "本机"                  # save_host 的别名只许字母数字和 . _ -，不会和用户加的主机重名
WIN = sys.platform == "win32"
ADDR = {"host": "127.0.0.1", "port": 22}
OS_NAME = {"win32": "Windows", "darwin": "Darwin"}.get(sys.platform, "Linux")          # 和 uname -s 一样的叫法

_LOCK = threading.Lock()
_KEY = []


def is_local(alias):
    return alias == ALIAS


def params():
    return {"alias": ALIAS, "host": ADDR["host"], "port": ADDR["port"], "user": "", "identity": "", "cert": "", "jump": "", "password": "",
            "has_password": False, "managed": False, "addrs": [dict(ADDR)], "local": True}


def entry():
    """给界面的主机列表用。"""
    h = params()
    h.pop("password")
    h["os"] = {"family": {"Windows": "windows", "Darwin": "macos"}.get(OS_NAME, "linux"), "name": {"Darwin": "macOS"}.get(OS_NAME, OS_NAME)}
    return h


def status():
    return {"ok": True, "via": "key", "ms": 0, "internal": True, "addr": dict(ADDR)}


class _Runner(sshserver.Runner):
    def _win_env(self):
        return winopen.clean_env()


_RUN = _Runner()


class _Iface(sshserver.SessionIface):
    def __init__(self, pw):
        super().__init__(_RUN)
        self._pw = pw

    def get_allowed_auths(self, username):
        return "password"

    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL if secrets.compare_digest(password.encode("utf-8"), self._pw.encode("utf-8")) else paramiko.AUTH_FAILED


def _host_key():
    with _LOCK:
        if not _KEY:
            _KEY.append(paramiko.ECDSAKey.generate())
        return _KEY[0]


def connect():
    """新开一条到本机的连接，用法和 sshconn.connect 拿到的一样。"""
    key = _host_key()
    pw = secrets.token_hex(32)
    a, b = socket.socketpair()
    t = None
    c = linkwatch.Client()
    try:
        t = sshserver._Transport(b)
        t.add_server_key(key)
        t.set_subsystem_handler("sftp", paramiko.SFTPServer, sshserver._SFTP)
        t.start_server(event=threading.Event(), server=_Iface(pw))           # 给了 event 就不在这里等握手
        c.get_host_keys().add(ALIAS, key.get_name(), key)                    # 只认自己这把，不读也不写 known_hosts
        c.set_missing_host_key_policy(paramiko.RejectPolicy())
        c.connect(ALIAS, 22, username="local", password=pw, sock=a, allow_agent=False, look_for_keys=False, timeout=10, banner_timeout=10, auth_timeout=10)
    except Exception as e:                                   # noqa: BLE001
        log.warning("连不上本机：%s: %s", type(e).__name__, e)
        c.close()
        if t is not None:
            t.close()
        for s in (a, b):
            s.close()
        raise ConnectionError("打不开本机：%s" % e) from e
    c.tb_local = c.tb_lan = c.tb_internal = True
    c.tb_addr, c.tb_via, c.tb_prio, c.tb_ip = dict(ADDR), "key", 0, ADDR["host"]
    return c


# ------------------------------------------------------------------ 路径

def real(p):
    """界面里的路径 → 系统的路径（/C:/Users/x → C:\\Users\\x）。"""
    if not WIN:
        return p
    r = sshserver._win_path(p)
    if r is None:
        raise ValueError("路径不对。")
    return os.path.normpath(r)


def shown(p):
    return "/" + p.replace("\\", "/") if WIN else p


def _drive(p):
    return os.path.splitdrive(p)[0].upper()


# ------------------------------------------------------------------ 复制、移动

def _wipe(p):
    """删掉一个文件或文件夹；链接和目录联接只删它自己。"""
    st = os.lstat(p)
    if not statmod.S_ISDIR(st.st_mode) or getattr(st, "st_reparse_tag", 0) == 0xA0000003:
        try:
            os.remove(p)
        except PermissionError:
            os.chmod(p, statmod.S_IWRITE)
            os.remove(p)
        return
    for n in os.listdir(p):
        _wipe(os.path.join(p, n))
    os.rmdir(p)


def copy(src, dst):
    """src、dst 是界面里的路径，dst 不能已经存在。没复制完就把半成品清掉。"""
    s, d = real(src), real(dst)
    if os.path.lexists(d):
        raise ValueError("已经有同名的文件或文件夹了。")
    try:
        if os.path.isdir(s):
            shutil.copytree(s, d, symlinks=True)
        else:
            shutil.copy2(s, d)
    except BaseException as e:
        try:
            if os.path.lexists(d):
                _wipe(d)
        except OSError:
            pass
        if isinstance(e, shutil.Error) and e.args and isinstance(e.args[0], list) and e.args[0]:
            raise OSError("有 %d 个文件复制不了，比如 %s" % (len(e.args[0]), os.path.basename(str(e.args[0][0][0])))) from e
        raise


def move(src, dst):
    """不同盘之间没法直接改名：先完整复制过去，再删原来的。"""
    s, d = real(src), real(dst)
    if os.path.lexists(d):
        raise ValueError("已经有同名的文件或文件夹了。")
    if _drive(s) == _drive(d):
        os.rename(s, d)
        return
    copy(src, dst)
    try:
        _wipe(s)
    except OSError as e:
        raise OSError("已经复制过去了，但原来的没删干净：%s" % (e.strerror or e)) from e


# ------------------------------------------------------------------ 回收站（Windows）

def _bin_ok(drive):
    """这个盘的东西能不能进回收站：U 盘、网络盘没有回收站，用户也可能把它关了。"""
    import ctypes
    import winreg
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    if k.GetDriveTypeW(ctypes.c_wchar_p(drive + "\\")) != 3:                 # DRIVE_FIXED
        return False
    buf = ctypes.create_unicode_buffer(64)
    if not k.GetVolumeNameForVolumeMountPointW(ctypes.c_wchar_p(drive + "\\"), buf, 64):
        return False
    base = r"Software\Microsoft\Windows\CurrentVersion"

    def val(path, name):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base + path) as h:
                return winreg.QueryValueEx(h, name)[0]
        except OSError:
            return None
    guid = buf.value[buf.value.find("{"):buf.value.find("}") + 1]
    vol = r"\Explorer\BitBucket\Volume" + "\\" + guid
    cap = val(vol, "MaxCapacity")
    return not (val(r"\Policies\Explorer", "NoRecycleFiles") or val(vol, "NukeOnDelete") or (isinstance(cap, int) and cap < 100))


def _recycle(paths):
    """放进系统回收站。放不进去就报错，绝不直接删。"""
    import ctypes
    from ctypes import wintypes

    class Op(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort),
                    ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
    buf = ctypes.create_unicode_buffer("\0".join(paths) + "\0")              # 自己会再补一个 \0，正好两个结尾
    # FO_DELETE；ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI | WANTNUKEWARNING（进不了回收站时不许默默删掉）
    op = Op(None, 3, ctypes.addressof(buf), None, 0x40 | 0x10 | 0x4 | 0x400 | 0x4000, False, None, None)
    code = ctypes.WinDLL("shell32").SHFileOperationW(ctypes.byref(op))
    left = [p for p in paths if os.path.lexists(p)]
    if left:
        raise OSError("“%s”没能放进回收站，可能正被别的程序占用。" % os.path.basename(left[0]))
    if code or op.fAnyOperationsAborted:
        log.warning("回收站返回 %s，但东西已经不在原处了", code)


def _bin_entries(drive, since):
    """回收站里 since 之后新增的：{原路径小写: [$R 路径, 时间]}。$I 文件：版本 8 字节、大小 8、删除时间 8，v2 再有 4 字节长度，然后是 UTF-16 原路径。"""
    out = {}
    root = drive + "\\$Recycle.Bin"
    try:
        users = os.listdir(root)
    except OSError:
        return out
    for u in users:
        d = os.path.join(root, u)
        try:
            names = os.listdir(d)                            # 别人的那份没有权限看，跳过
        except OSError:
            continue
        for n in names:
            if not n.upper().startswith("$I"):
                continue
            f = os.path.join(d, n)
            try:
                if os.path.getmtime(f) < since - 3:
                    continue
                with open(f, "rb") as h:
                    b = h.read(70000)
            except OSError:
                continue
            ver = int.from_bytes(b[:8], "little")
            orig = (b[28:] if ver >= 2 else b[24:]).decode("utf-16-le", "ignore").split("\0", 1)[0]
            when = int.from_bytes(b[16:24], "little")
            old = out.get(orig.lower())
            if not old or when > old[1]:
                out[orig.lower()] = [os.path.join(d, "$R" + n[2:]), when]
    return out


def trash(parent, names, limit, walk_max):
    """和 sshfs.fs_trash 一样的结果；pairs 里是 [原路径, 回收站里的路径]，撤销时 restore 搬回来。"""
    ps = [real(parent.rstrip("/") + "/" + n) for n in names]
    size = count = 0
    todo = list(ps)
    while todo:
        p = todo.pop()
        st = os.lstat(p)
        count += 1
        if statmod.S_ISDIR(st.st_mode) and getattr(st, "st_reparse_tag", 0) != 0xA0000003:
            todo += [os.path.join(p, n) for n in os.listdir(p)]
        elif statmod.S_ISREG(st.st_mode):
            size += st.st_size
        if size > limit or count > walk_max:
            return {"big": True, "count": 0}
    drives = {_drive(p) for p in ps}
    if not all(_bin_ok(d) for d in drives):
        return {"big": True, "nobin": True, "count": 0}
    t = time.time()
    _recycle(ps)
    got = {}
    for d in drives:
        got.update(_bin_entries(d, t))
    pairs = [[shown(p), shown(got[p.lower()][0])] for p in ps if p.lower() in got]
    if len(pairs) < len(ps):
        log.warning("有 %d 项在回收站里没对上，不能撤销，只能去回收站里还原", len(ps) - len(pairs))
    return {"count": len(ps), "pairs": pairs, "big": False}


def in_bin(p):
    return WIN and "/$recycle.bin/" in p.lower()


def forget(trashed):
    """东西已经从回收站搬走了：把它的登记也删掉，不然回收站里会留一条打不开的。"""
    d, n = os.path.split(real(trashed))
    try:
        os.remove(os.path.join(d, "$I" + n[2:]))
    except OSError:
        pass


# ------------------------------------------------------------------ 搜索（Windows）

SECS = 20
_NOW = [None]                   # 最近一次内容搜索：又搜了新的，旧的马上停


def _files(root, skip, until, stop=lambda: False):
    """一层层往下列文件，近的先出来；链接、目录联接不进去。产出 (完整路径, 相对路径, 大小)；到点就停，最后产出 None。"""
    todo, i = [(root, "")], 0
    while i < len(todo):
        d, rel = todo[i]
        i += 1
        if time.monotonic() > until or stop():
            yield None
            return
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                        if statmod.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == 0xA0000003:
                            continue
                        r = rel + "/" + e.name if rel else e.name
                        if statmod.S_ISDIR(st.st_mode):
                            if e.name not in skip:
                                todo.append((e.path, r))
                        else:
                            yield e.path, r, st.st_size
                    except OSError:
                        continue
        except OSError:                                      # 没权限的文件夹
            if not rel:
                raise ValueError("打不开这个文件夹。") from None


def search_files(root, skip, limit):
    out, partial = [], False
    for x in _files(real(root), skip, time.monotonic() + SECS):
        if x is None:
            partial = True
            break
        out.append(x[1])
        if len(out) > limit:
            break
    return {"ok": True, "files": out[:limit], "limitHit": len(out) > limit, "partial": partial}


def _text(path):
    with open(path, "rb") as f:
        b = f.read()
    if b"\0" in b[:8192]:
        return ""
    try:
        return b.decode("utf-8-sig")
    except UnicodeDecodeError:
        return b.decode("gb18030", "replace")


def search_text(root, pattern, regex, case, word, includes, excludes, skip, limit):
    me = _NOW[0] = object()
    src = pattern if regex else re.escape(pattern)
    if word:
        src = r"(?<!\w)(?:%s)(?!\w)" % src
    try:
        rx = re.compile(src, 0 if case else re.I)
    except re.error as e:
        raise ValueError("正则表达式不对：%s" % e) from None
    until = time.monotonic() + SECS
    res, partial = [], False
    for x in _files(real(root), skip, until, lambda: _NOW[0] is not me):
        if x is None or time.monotonic() > until or _NOW[0] is not me:
            partial = True
            break
        path, rel, size = x
        name = rel.rsplit("/", 1)[-1]
        if size > 2 << 20 or (includes and not any(fnmatch.fnmatch(name, g) for g in includes)) or any(fnmatch.fnmatch(name, g) for g in excludes or []):
            continue
        try:
            text = _text(path)
        except OSError:
            continue
        if not regex and not rx.search(text):                # 普通文字先整个看一眼，没有就不用一行行找
            continue
        n = 0
        for i, line in enumerate(text.split("\n"), 1):
            if rx.search(line):
                res.append({"path": rel, "line": i, "text": line.rstrip("\r")[:2000]})
                n += 1
                if n >= 200 or len(res) > limit:
                    break
        if len(res) > limit:
            break
    return {"ok": True, "matches": res[:limit], "limitHit": len(res) > limit, "partial": partial}
