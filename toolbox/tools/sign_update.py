# -*- coding: utf-8 -*-
"""给更新包签名（release.ps1 自动调用）。
  sign_update.py init                                     第一次：生成密钥，私钥放在 ~/.majing-release/，公钥写进 py/majing/core/updatesig.py
  sign_update.py payload <zip> <版本> <运行时id>            输出签名（base64）
  sign_update.py exe <exe> <版本> <运行时id>
私钥绝不能进仓库、上服务器。丢了就发不了更新（旧客户端只认这把公钥），请另存一份到 U 盘或密码管理器。"""
import base64
import hashlib
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "py"))
from cryptography.hazmat.primitives import serialization as ser  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from majing.core import updatesig  # noqa: E402

KEY = os.environ.get("MAJING_SIGN_KEY") or os.path.join(os.path.expanduser("~"), ".majing-release", "update_ed25519.pem")
MOD = os.path.join(HERE, "..", "py", "majing", "core", "updatesig.py")


def pub_b64(k):
    return base64.b64encode(k.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw)).decode()


def init():
    if os.path.exists(KEY):
        sys.exit("已经有私钥了：%s（不会覆盖）" % KEY)
    os.makedirs(os.path.dirname(KEY), exist_ok=True)
    k = Ed25519PrivateKey.generate()
    fd = os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(k.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
    if sys.platform == "win32":                               # 只留当前用户能读；按 SID 授权（用户名和电脑名相同时按名字会授错）
        sid = re.search(r"S-1-5-[\d-]+", subprocess.run(["whoami", "/user"], capture_output=True, text=True).stdout).group(0)
        subprocess.run(["icacls", KEY, "/inheritance:r", "/grant:r", "*%s:F" % sid], check=True, capture_output=True)
    with open(MOD, encoding="utf-8") as f:
        s = f.read()
    with open(MOD, "w", encoding="utf-8", newline="\n") as f:
        f.write(re.sub(r'^PUBKEY = "[^"]*"', 'PUBKEY = "%s"' % pub_b64(k), s, count=1, flags=re.M))
    print("私钥：%s\n公钥已写进 updatesig.py。请把私钥另存一份到别处。" % KEY)


def sign(kind, path, version, runtime):
    if not os.path.isfile(KEY):
        sys.exit("没有签名私钥 %s：不签名的更新客户端会拒绝安装。" % KEY)
    with open(KEY, "rb") as f:
        k = ser.load_pem_private_key(f.read(), None)
    if pub_b64(k) != updatesig.PUBKEY:
        sys.exit("私钥和 updatesig.py 里的公钥不是一对，签出来客户端也不认。")
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    size, sha = os.path.getsize(path), h.hexdigest()
    sig = base64.b64encode(k.sign(updatesig.message(kind, version, runtime, size, sha))).decode()
    updatesig.verify(sig, kind, version, runtime, size, sha)
    print(sig)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a == ["init"]:
        init()
    elif len(a) == 4 and a[0] in ("payload", "exe"):
        sign(*a)
    else:
        sys.exit(__doc__)
