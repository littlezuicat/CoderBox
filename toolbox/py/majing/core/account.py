# -*- coding: utf-8 -*-
"""工具箱账号（服务端见 deploy/account/account_server.py）。

登录方式：用户名 + 密码、手机或邮箱验证码、码境、GitHub、Google。后三种在浏览器里授权，密码不经过工具箱：
- 码境：打开码境的授权页，领到码境的凭证后马上换成工具箱自己的，码境那条随即作废；
- GitHub / Google：浏览器最后跳回本机一个临时端口，把一次性的凭据交给工具箱（只有发起授权的这台电脑收得到）。
凭证单独存放在 %APPDATA%\\MajingToolbox\\account.bin，Windows 上用 DPAPI 加密（只有当前系统用户能解开）。
2.1 以前存的是码境的凭证，第一次读到时自动换成工具箱的（migrate），账号编号不变，同步接着用。
没登录也有个随机名字（guest_name），每台电脑固定一个，可以改；登录后显示的就是用户名（没有单独的昵称）。"""
import base64
import json
import os
import random
import socket
import sys
import threading
import time
import urllib.parse

import requests

CL = os.environ.get("MAJING_ACCOUNT_BASE") or "https://code.zuicat.cn"       # 码境。环境变量只给本地测试用
API = os.environ.get("MAJING_TBACCOUNT_BASE") or "https://www.zuicat.cn/toolbox/api/account"
COOKIE = "coderland_session"
_MIG = threading.Lock()


def _path():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "MajingToolbox")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "account.bin")


# ---------------------------------------------------------------- DPAPI
def _protect(data):
    if sys.platform != "win32":
        return b"P0" + data
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    src = Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
    out = Blob()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(src), "majing", None, None, None, 0, ctypes.byref(out)):
        raise OSError("CryptProtectData failed")
    try:
        return b"W1" + ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _unprotect(blob):
    tag, body = blob[:2], blob[2:]
    if tag == b"P0":
        return body
    if tag != b"W1" or sys.platform != "win32":
        raise ValueError("bad blob")
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    src = Blob(len(body), ctypes.cast(ctypes.create_string_buffer(body, len(body)), ctypes.POINTER(ctypes.c_char)))
    out = Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


# ---------------------------------------------------------------- 凭证文件
def _save(token):
    with open(_path(), "wb") as f:
        f.write(_protect(token.encode("utf-8")))


def _load():
    try:
        with open(_path(), "rb") as f:
            return _unprotect(f.read()).decode("utf-8")
    except Exception:
        return None


def _forget(tok=None):
    """删掉本机凭证。给了 tok 就只在存的还是它时才删：界面和命令行是两个进程，别把对方刚换好的新凭证删了。"""
    if tok and _load() != tok:
        return
    try:
        os.remove(_path())
    except OSError:
        pass


# ---------------------------------------------------------------- 没登录时的名字
_ADJ = "happy lucky sunny sleepy brave gentle clever cozy merry jolly fluffy quiet witty nimble cheery mellow".split()      # 和服务端自动建账号用的是同一套（happypotato27）
_NOUN = "potato panda otter mango kitten koala peach penguin pumpkin rabbit hedgehog dumpling walnut squirrel lemon cookie".split()
# 2.1.50 以前随机起的是中文名（快乐的土豆），只留着用来认出它们、换成英文；用户自己起的中文名不动
_OLD_ADJ = "快乐 机灵 慵懒 勇敢 安静 好奇 淡定 认真 迷糊 热心 害羞 神气 贪睡 灵巧 乐观 温柔 调皮 沉稳 爱笑 发光 圆滚滚 蹦跳 吃饱 早起 熬夜 晒太阳 会飞 戴帽子 爱唱歌 不困".split()
_OLD_NOUN = "土豆 番茄 南瓜 豆包 年糕 汤圆 蘑菇 玉米 柚子 荔枝 芒果 栗子 花卷 布丁 曲奇 松饼 刺猬 水獭 企鹅 海豹 树懒 柯基 橘猫 仓鼠 熊猫 考拉 鲸鱼 河马 狐狸 小鹿".split()


def guest_name():
    from majing.settings import settings
    n = str(settings.get("nickname") or "").strip()
    a, _, b = n.partition("的")
    return roll_guest_name() if not n or (a in _OLD_ADJ and b in _OLD_NOUN) else n


def roll_guest_name():
    from majing.settings import settings
    n = "%s%s%d" % (random.choice(_ADJ), random.choice(_NOUN), random.randint(10, 999))
    settings.set("nickname", n)
    return n


def set_guest_name(name):
    from majing.settings import settings
    n = " ".join(str(name or "").split())[:24]
    if n:
        settings.set("nickname", n)
    return n or guest_name()


# ---------------------------------------------------------------- 接口
_NET = "连不上账号服务器，请检查网络。"


def _json(r):
    try:
        j = r.json()
        return j if isinstance(j, dict) else {}
    except ValueError:
        return {}


def _http(method, path, ua, body=None, tok=None, timeout=20):
    """调账号服务。返回 {ok, ...} 或 {ok: False, code, error}；连不上时 code 是 network。"""
    h = {"User-Agent": "MajingToolbox/" + ua, "Accept": "application/json"}
    if tok:
        h["Authorization"] = "Bearer " + tok
    try:
        r = requests.request(method, API + path, json=body, headers=h, timeout=timeout)
    except requests.RequestException:
        return {"ok": False, "code": "network", "error": _NET}
    j = _json(r)
    if r.ok and j.get("ok"):
        return j
    if r.status_code in (502, 503, 504) or not j:
        return {"ok": False, "code": "network", "error": j.get("error") or "账号服务暂时不可用（%d），过一会儿再试。" % r.status_code}
    return {"ok": False, "code": j.get("code") or "error", "error": j.get("error") or "操作失败（%d）。" % r.status_code}


def _me():
    """登录时带上的：这台电脑叫什么（以后能看出是哪台登录的）、随机名字、限频用的设备标识。"""
    try:
        from majing.core import sharetunnel, sshserver
        did = sharetunnel.device_id(sshserver._host_key())
    except Exception:                                        # noqa: BLE001
        did = ""
    return {"device": socket.gethostname(), "device_id": did or socket.gethostname()}


def _pub(u):
    return {"bound": True, "name": u.get("username") or "", "username": u.get("username") or "", "avatar": u.get("avatar_url") or ""}


def _guest(**kw):
    return {"bound": False, "name": guest_name(), **kw}


def _enter(r):
    """登录类接口的回答：存好凭证，换成给界面用的样子。"""
    if not r.get("ok"):
        return r
    if r.get("token"):
        _save(r["token"])
    return {"ok": True, "status": _pub(r.get("user") or {}), "created": bool(r.get("created")), "skipped": r.get("skipped") or []}


def _drop_cl(tok):
    """码境的凭证换完就用不着了，让码境作废它（没通知到也没关系，它两周后自己过期）。"""
    def run():
        try:
            h, ck = {"Origin": CL, "Accept": "application/json"}, {COOKIE: tok}
            u = _json(requests.get(CL + "/api/auth/me", timeout=10, headers=h, cookies=ck)).get("user") or {}
            if u:
                requests.post(CL + "/api/auth/logout", timeout=10, cookies=ck, headers={**h, "X-CSRF-Token": u.get("csrf_token") or ""})
        except requests.RequestException:
            pass
    threading.Thread(target=run, daemon=True).start()


def migrate(ua):
    """本机存的还是码境凭证：换成工具箱的。返回 (可用的凭证或 None, 出错时的回答)。"""
    with _MIG:
        tok = _load()
        if not tok or tok.startswith("tb_"):
            return tok, None
        r = _http("POST", "/coderland", ua, {**_me(), "token": tok})
        if r.get("ok"):
            _enter(r)
            _drop_cl(tok)
            return r["token"], None
        if r.get("code") == "cl_expired":
            _forget(tok)
            return _load(), {"ok": False, "code": "expired", "error": "登录已过期，请重新登录。"}
        return None, r


def _call(method, path, ua, body=None, timeout=20):
    """带登录凭证调用。没登录 code=unbound，失效 code=expired（顺手删掉本机凭证）。"""
    tok, err = migrate(ua)
    if not tok:
        return err or {"ok": False, "code": "unbound", "error": "还没有登录。"}
    r = _http(method, path, ua, body, tok, timeout)
    if r.get("code") == "expired" and path != "/oauth/finish":
        _forget(tok)
    return r


def status(ua):
    """当前登录状态。联网失败时只说“暂时无法确认”，不当成已退出（凭证留着）。"""
    if not _load():
        return _guest()
    r = _call("GET", "/me", ua, timeout=10)
    if r.get("ok"):
        return _pub(r["user"])
    if r.get("code") in ("expired", "unbound"):
        return _guest(expired=True)
    return {"bound": True, "offline": True}


def token():
    """本机保存的登录凭证（没登录返回 None）。只带在请求头里用，别写日志。"""
    return _load()


def providers(ua):
    return _http("GET", "/providers", ua, timeout=10)


def register(ua, username, password):
    return _enter(_http("POST", "/register", ua, {**_me(), "username": (username or "").strip(), "password": password or ""}))


def login(ua, username, password):
    return _enter(_http("POST", "/login", ua, {**_me(), "username": (username or "").strip(), "password": password or ""}))


def code_send(ua, kind, target):
    return _http("POST", "/code/send", ua, {**_me(), "kind": kind, "target": target}, timeout=30)


def code_login(ua, kind, target, code):
    return _enter(_http("POST", "/code/login", ua, {**_me(), "kind": kind, "target": target, "code": code}, timeout=30))


# ---------------------------------------------------------------- 码境：跳转授权
def start(ua):
    """发起授权：{ok, device_code, user_code, url}。浏览器里打开 url，用户在码境点“授权”。"""
    try:
        r = requests.post(CL + "/api/auth/device/start", json={"name": "码境工具箱 · " + socket.gethostname()}, timeout=10,
                          headers={"User-Agent": "MajingToolbox/" + ua, "Accept": "application/json", "Origin": CL})
    except requests.RequestException:
        return {"ok": False, "error": "连不上码境，请检查网络。"}
    j = _json(r)
    if not r.ok or not j.get("device_code"):
        return {"ok": False, "error": j.get("error") or "码境暂时不能授权（%d）。" % r.status_code}
    return {"ok": True, "device_code": j["device_code"], "user_code": j["user_code"], "url": j["verification_url"], "expires_in": j.get("expires_in", 600)}


def poll(device_code, ua, bind=False):
    """轮询一次：pending / denied / expired / error / ok（ok 时已登录或已绑定，带回 status）。"""
    try:
        r = requests.post(CL + "/api/auth/device/poll", json={"device_code": device_code}, timeout=10,
                          headers={"User-Agent": "MajingToolbox/" + ua, "Accept": "application/json", "Origin": CL})
    except requests.RequestException:
        return {"state": "pending"}          # 网络抖动：继续等
    j = _json(r)
    if r.status_code == 429:
        return {"state": "pending"}
    st = j.get("status")
    if st == "ok" and j.get("token"):
        body = {**_me(), "token": j["token"]}
        out = _enter(_call("POST", "/coderland", ua, body) if bind else _http("POST", "/coderland", ua, body))
        _drop_cl(j["token"])
        return {"state": "ok", **out} if out.get("ok") else {"state": "error", "error": out.get("error") or "授权失败。"}
    if st in ("pending", "denied", "expired"):
        return {"state": st}
    return {"state": "error", "error": j.get("error") or "授权失败。"}


# ---------------------------------------------------------------- GitHub / Google：跳回本机端口
_DONE = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>码境工具箱</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;'
         'font:600 18px/1.7 system-ui,"Microsoft YaHei",sans-serif;background:#f5f6fa;color:#2b2d3a}@media(prefers-color-scheme:dark){body{background:#2e303d;color:#e6e6ef}}</style>%s</html>')


def oauth_start(ua, provider, bind=False):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    s.listen(4)
    s.settimeout(0.5)
    body = {**_me(), "provider": provider, "port": s.getsockname()[1]}
    r = _call("POST", "/oauth/start", ua, body) if bind else _http("POST", "/oauth/start", ua, body)
    if not r.get("ok"):
        s.close()
        return r
    return {"ok": True, "url": r["url"], "ticket": r["ticket"], "sock": s, "expires_in": r.get("expires_in", 600), "bind": bind}


def oauth_wait(rec, ua, alive):
    """等浏览器带着结果跳回来。alive() 变 False 就不等了（用户取消）。返回和 poll 一样的样子。"""
    s, end = rec["sock"], time.time() + rec["expires_in"]
    try:
        while alive() and time.time() < end:
            try:
                c, _ = s.accept()
            except socket.timeout:
                continue
            with c:
                q = _read_query(c)
                if not (q.get("grant") or q.get("error")):
                    _answer(c, "404 Not Found", "")
                    continue
                if q.get("error"):
                    denied = q["error"][0] == "denied"
                    _answer(c, "200 OK", "已取消，可以关掉这个页面。" if denied else "没成功，回到工具箱再试一次。")
                    return {"state": "denied"} if denied else {"state": "error", "error": "没能从对方网站取到账号信息，请重试。"}
                body = {**_me(), "ticket": rec["ticket"], "grant": q["grant"][0]}
                r = _enter(_call("POST", "/oauth/finish", ua, body, 40) if rec["bind"] else _http("POST", "/oauth/finish", ua, body, timeout=40))
                _answer(c, "200 OK", ("绑好了" if rec["bind"] else "登录好了") + "，回到工具箱吧。" if r.get("ok") else "没成功，回到工具箱看原因。")
                return {"state": "ok", **r} if r.get("ok") else {"state": "error", "error": r.get("error") or "授权失败。"}
        return {"state": "expired"} if alive() else {"state": "cancel"}
    finally:
        s.close()


def _read_query(c):
    try:
        c.settimeout(5)
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < 32768:
            d = c.recv(4096)
            if not d:
                break
            buf += d
        first = buf.split(b"\r\n", 1)[0].decode("latin-1").split(" ")
        return urllib.parse.parse_qs(urllib.parse.urlsplit(first[1]).query) if len(first) == 3 and first[0] == "GET" and first[1].startswith("/?") else {}
    except (OSError, ValueError):
        return {}


def _answer(c, code, text):
    raw = (_DONE % text).encode("utf-8") if text else b""
    try:
        c.sendall(("HTTP/1.1 %s\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: %d\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n" % (code, len(raw))).encode() + raw)
    except OSError:
        pass


# ---------------------------------------------------------------- 退出、资料、绑定
def unbind(ua):
    """退出登录：通知中转和账号服务，删掉本机凭证。"""
    try:
        from majing.core import sshhosts
        sshhosts.unbind_relay_key()
    except Exception:                                        # noqa: BLE001
        pass
    tok = _load()
    if tok and tok.startswith("tb_"):
        _http("POST", "/logout", ua, {}, tok, 10)            # 没通知到也没关系，本地凭证照删
    elif tok:
        _drop_cl(tok)
    _forget()
    return {"ok": True, "status": _guest()}


def _view(r):
    """资料类接口的回答：展开成界面要的字段。"""
    if not r.get("ok"):
        return r
    u = r.get("user") or {}
    return {"ok": True, **_pub(u), "bio": u.get("bio") or "", "has_password": bool(u.get("has_password")), "need_old": bool(u.get("need_old")),
            "links": u.get("links") or {}}


def detail(ua):
    return _view(_call("GET", "/me", ua))


def set_username(ua, name):
    return _view(_call("POST", "/profile", ua, {"username": (name or "").strip()}))


def set_bio(ua, bio):
    return _view(_call("POST", "/profile", ua, {"bio": (bio or "").strip()}))


def set_password(ua, old, new):
    return _view(_call("POST", "/password", ua, {"old": old or "", "password": new or ""}))


def link(ua, kind, target, code):
    return _view(_call("POST", "/bind", ua, {**_me(), "kind": kind, "target": target, "code": code}, 30))


def unlink(ua, kind):
    return _view(_call("POST", "/unlink", ua, {"kind": kind}))


def set_avatar(ua, path):
    """选一张图片当头像：居中裁成正方形、缩到 256 像素、压到 300KB 以内再传。"""
    import io
    try:
        from PIL import Image
        with Image.open(path) as im:
            im = im.convert("RGB")
            w, h = im.size
            side = min(w, h)
            im = im.crop(((w - side) // 2, (h - side) // 2, (w - side) // 2 + side, (h - side) // 2 + side)).resize((256, 256), Image.LANCZOS)
        for q in (90, 80, 70, 55):
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=q)
            if buf.tell() <= 280_000:
                break
    except Exception as e:                       # noqa: BLE001
        return {"ok": False, "code": "bad_image", "error": "无法读取这张图片：%s" % e}
    return _view(_call("POST", "/avatar", ua, {"image": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()}))
