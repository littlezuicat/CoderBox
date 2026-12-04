# -*- coding: utf-8 -*-
"""给 CoderLand 的 server.py 加「接收码境工具箱上传的日志」接口 POST /api/toolbox/log（2026-12-05）。
在服务器上运行：python3 patch_logs.py /opt/coderland/server.py
会先备份成 server.py.bak-toolboxlog；重复运行是安全的（已打过补丁就退出）。然后 sudo systemctl restart coderland。

接口约定（会话 cookie + X-CSRF-Token + Origin，和别的写接口一样；要登录码境账号）：
  请求体 JSON：{version, level, chars, note, log_gz_b64}
    log_gz_b64 = 日志文本（工具箱已打码）gzip 后再 base64，上限 260000 个字符（服务器默认的请求体上限约 220KB，工具箱发的更小）。
  成功：{"ok": true, "id": "<文件名>"}；错误码 code：bad_request / rate_limited。
存放：/opt/coderland/data/toolbox-logs/<用户名>-<账号id>/<时间>-<版本>.log.gz（权限 0600，服务以 zuicat 运行、UMask 0077）；
每个账号只留最近 40 份；限频每账号每小时 12 次；解压后超过 12MB 或不是 gzip 一律拒收。
看日志：zcat /opt/coderland/data/toolbox-logs/<目录>/<文件>.log.gz | less
回滚：把 server.py.bak-toolboxlog 放回 server.py 后重启；已收到的日志在上面那个目录，想删直接删。"""
import shutil
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "/opt/coderland/server.py"
s = open(path, encoding="utf-8").read()
if "save_toolbox_log" in s:
    print("已经打过补丁，不处理")
    sys.exit(0)
shutil.copy2(path, path + ".bak-toolboxlog")


def sub(a, b):
    global s
    assert s.count(a) == 1, ("锚点不唯一或不存在", a[:60], s.count(a))
    s = s.replace(a, b, 1)


# 1. 限频配置（紧跟在上一个补丁加的 exp_notify 后面）
sub('"exp_notify": (3600.0, 40),', '"exp_notify": (3600.0, 40), "toolbox_log": (3600.0, 12),')

# 2. 保存函数（放在 send_email_verification 前面）
FUNC = '''TOOLBOX_LOG_DIR = ROOT / "data" / "toolbox-logs"
TOOLBOX_LOG_KEEP = 40
TOOLBOX_LOG_MAX_TEXT = 12_000_000


def save_toolbox_log(account: object, body: dict) -> tuple[dict, int]:
    """码境工具箱的「上传日志」：把用户点按钮上传的、已打码的 gzip 日志存到磁盘，只留最近 TOOLBOX_LOG_KEEP 份。返回 (响应, HTTP 状态码)。"""
    import base64
    import zlib

    if not isinstance(body, dict):
        return {"error": "请求内容无效。", "code": "bad_request"}, 400
    raw = body.get("log_gz_b64")
    if not isinstance(raw, str) or not raw or len(raw) > 260_000:
        return {"error": "日志内容为空或过大。", "code": "bad_request"}, 400
    try:
        gz = base64.b64decode(raw, validate=True)
    except (ValueError, TypeError):
        return {"error": "日志编码无效。", "code": "bad_request"}, 400
    if gz[:2] != b"\\x1f\\x8b":
        return {"error": "日志格式无效。", "code": "bad_request"}, 400
    try:
        text = zlib.decompressobj(31).decompress(gz, TOOLBOX_LOG_MAX_TEXT + 1)
    except zlib.error:
        return {"error": "日志无法解压。", "code": "bad_request"}, 400
    if not text or len(text) > TOOLBOX_LOG_MAX_TEXT:
        return {"error": "日志为空或解压后过大。", "code": "bad_request"}, 400
    try:
        username = str(account["username"] or "")
    except (KeyError, IndexError, TypeError):
        username = ""
    who = re.sub(r"[^A-Za-z0-9._-]", "_", username)[:32] or "user"
    folder = TOOLBOX_LOG_DIR / f"{who}-{re.sub(r'[^A-Za-z0-9_-]', '_', str(account['id']))[:40]}"
    version = re.sub(r"[^A-Za-z0-9._-]", "_", str(body.get("version") or ""))[:24] or "unknown"
    level = re.sub(r"[^a-z]", "", str(body.get("level") or ""))[:8]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"{stamp}-v{version}" + (f"-{level}" if level else "")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (name + ".log.gz")
    n = 1
    while target.exists():
        n += 1
        target = folder / f"{name}-{n}.log.gz"
    target.write_bytes(gz)
    try:
        target.chmod(0o600)
    except OSError:
        pass
    for old in sorted(folder.glob("*.log.gz"), key=lambda p: p.stat().st_mtime)[:-TOOLBOX_LOG_KEEP]:
        try:
            old.unlink()
        except OSError:
            pass
    print(f"[toolbox-log] saved user={who} file={target.name} bytes={len(gz)} text={len(text)}", file=sys.stderr, flush=True)
    return {"ok": True, "id": target.name[: -len(".log.gz")]}, 200


'''
sub("def send_email_verification(user_id: str, email: str) -> None:", FUNC + "def send_email_verification(user_id: str, email: str) -> None:")

# 3. 路由（放在 /api/profile/bio 前面，已经过 csrf_user 校验）
ROUTE = '''        if path == "/api/toolbox/log":
            if not allow_rate("toolbox_log", f"ip:{self.client_ip()}", f"account:{account_for_write['id']}"):
                return self.send_json({"error": "上传过于频繁，请稍后再试。", "code": "rate_limited"}, HTTPStatus.TOO_MANY_REQUESTS)
            payload, code = save_toolbox_log(account_for_write, body)
            return self.send_json(payload, code)
'''
sub('        if path == "/api/profile/bio":', ROUTE + '        if path == "/api/profile/bio":')
open(path, "w", encoding="utf-8").write(s)
print("补丁已写入（备份：%s.bak-toolboxlog）" % path)
