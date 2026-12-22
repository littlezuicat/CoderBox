# -*- coding: utf-8 -*-
"""更新包签名：发布时用只在开发者电脑上的私钥签，客户端用下面写死的公钥验。
只有 SHA-256 挡不住服务器被入侵：文件和校验值在同一台服务器上，能一起换掉；签名的私钥不在服务器上，换不了。
签的是“类型、版本、运行时 id、大小、SHA-256”，所以旧包也不能冒充新版本。（和 Windows 的 Authenticode 数字签名无关。）"""
import base64

PUBKEY = "OVpyRAOuCCD6Y/Xqr0dpD9F3wzwA31CLoJIr55XG/9Q="            # Ed25519 公钥（base64，32 字节）；私钥由 tools/sign_update.py 生成和使用


class BadSignature(ValueError):
    pass


def message(kind, version, runtime, size, sha256):
    """kind：payload（负载包）或 exe（整包）。"""
    return ("majing-update-v1\n%s\n%s\n%s\n%d\n%s\n" % (kind, version, runtime, int(size), str(sha256).lower())).encode("utf-8")


def verify(sig, kind, version, runtime, size, sha256):
    from cryptography.hazmat.primitives.asymmetric import ed25519         # 照 sshhosts 的写法导入：多出新的导入名会让运行时 id 变，所有人都要重下整包
    if not sig:
        raise BadSignature("更新包没有签名，为安全起见没有安装。")
    try:
        ed25519.Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBKEY)).verify(base64.b64decode(str(sig)), message(kind, version, runtime, size, sha256))
    except Exception:                                        # noqa: BLE001  验不过、公钥或签名格式不对，都当作不可信
        raise BadSignature("更新包的签名不对，可能被人动过，没有安装。") from None
