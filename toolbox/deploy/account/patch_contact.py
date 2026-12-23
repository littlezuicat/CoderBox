# -*- coding: utf-8 -*-
"""给 CoderLand 的 server.py 加一个只给工具箱账号服务用的内部接口 GET /api/internal/toolbox/contact（2026-12-23）。
在服务器上运行：python3 patch_contact.py /opt/coderland/server.py，然后重启 coderland。
会先备份成 server.py.bak-toolboxcontact；重复运行是安全的。回滚：把备份放回去再重启。

用途：用户把码境账号绑到工具箱账号时，把码境上验证过的手机号、邮箱带过去。
要同时满足两样才给：用户自己的会话 cookie + 请求头 X-Toolbox-Secret（环境变量 CODERLAND_TOOLBOX_SECRET，两边同一份，32 位以上）。
没配密钥就等于没有这个接口（404）。只返回这个用户自己的、已验证的号码。"""
import shutil
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "/opt/coderland/server.py"
s = open(path, encoding="utf-8").read()
if "/api/internal/toolbox/contact" in s:
    print("已经打过补丁，不处理")
    sys.exit(0)

ANCHOR = '        if path == "/api/auth/me":\n            with connect_db() as connection:\n                user = current_user(connection, self.headers.get("Cookie"))\n'
ROUTE = '''        if path == "/api/internal/toolbox/contact":
            import hmac as _hmac
            wanted = os.environ.get("CODERLAND_TOOLBOX_SECRET", "")
            if len(wanted) < 32 or not _hmac.compare_digest(self.headers.get("X-Toolbox-Secret", "").encode(), wanted.encode()):
                return self.send_error(HTTPStatus.NOT_FOUND)
            with connect_db() as connection:
                user = current_user(connection, self.headers.get("Cookie"))
                row = connection.execute(
                    "SELECT phone_number, phone_number_ciphertext, phone_verified_at, contact_email, contact_email_ciphertext, email_verified_at "
                    "FROM users WHERE id = ?", (user["id"],),
                ).fetchone() if user else None
            if not row:
                return self.send_json({"error": "未登录。"}, HTTPStatus.UNAUTHORIZED)
            return self.send_json({
                "phone": decrypt_contact_value(row["phone_number_ciphertext"], row["phone_number"]) if row["phone_verified_at"] else "",
                "email": decrypt_contact_value(row["contact_email_ciphertext"], row["contact_email"]) if row["email_verified_at"] else "",
            })
'''
assert s.count(ANCHOR) == 1, ("锚点不唯一或不存在", s.count(ANCHOR))
shutil.copy2(path, path + ".bak-toolboxcontact")
s = s.replace(ANCHOR, ROUTE + ANCHOR, 1)
compile(s, path, "exec")
open(path, "w", encoding="utf-8").write(s)
print("补丁已写入（备份：%s.bak-toolboxcontact）" % path)
