# SSH 主机配置同步

服务保存桌面与 Android 客户端上传的密文。现有客户端使用 \`/toolbox/api/vault\`，部署时保留 URL、systemd 单元名和数据目录，避免同步中断。

## 它做什么
- 只存密文（工具箱本机加密后上传），服务器看不到保险库内容，也不知道主密码。
- 身份用 CoderLand 账号：请求头 `Authorization: Bearer <登录凭证>`，本服务拿它向**本机** CoderLand（`http://127.0.0.1:8787/api/auth/me`，带 `Cookie: coderland_session=…` 和 `Origin: https://code.zuicat.cn`）核对用户，每个用户一个文件；核对结果缓存 60 秒。
- 只用 Python 3 标准库。

## 线上布局（和这台机器上其它服务的约定一致）
| 东西 | 位置 |
|---|---|
| 脚本 | `/opt/vaultsync/vault_sync_server.py`（线上文件名；内容 = 本目录 `host_sync_server.py`） |
| systemd | `/etc/systemd/system/vaultsync.service`（= 本目录 `vaultsync.service`）：DynamicUser、只读系统、只允许回环网络，监听 127.0.0.1:8795 |
| 数据 | `/var/lib/vaultsync/`（StateDirectory，0700；实际在 `/var/lib/private/vaultsync/`）。每个账号 `<哈希>.json`（全是密文），上传时留 `.prev`，工具箱里“删除服务器副本”只会改名 `.deleted` |
| nginx 限流 | `/etc/nginx/conf.d/vaultsync-limits.conf`（2026-12-16 改：`vaultsync` 区按来源 IP 兜底 600 次/分钟、burst 100；`vaultsync_tok` 区按 `Authorization` 令牌每设备 90 次/分钟、burst 40）。**原来是 60 次/分钟/IP，但经隧道进来来源 IP 都是 127.0.0.1，所有设备共用一份，常 429** |
| nginx 路由 | `/etc/nginx/snippets/toolbox.conf` 里，在 `location ^~ /toolbox/` 之前加了 `location = /toolbox/api/vault`（内容见 `vaultsync-nginx.txt`；精确匹配优先于前缀匹配）。改动前的备份：`toolbox.conf.bak-vaultsync-20261124015735` |

## 运维
```bash
systemctl status vaultsync            # 状态
sudo journalctl -u vaultsync -f       # 日志（只记方法和状态，不含内容和凭证）
curl -s https://www.zuicat.cn/toolbox/api/vault   # 应返回 {"error": "没有登录凭证。"}（JSON），不是 404/502
```
- 回滚：`sudo systemctl disable --now vaultsync`，再把 `toolbox.conf.bak-vaultsync-*` 拷回 `snippets/toolbox.conf` 并 `nginx -t && systemctl reload nginx`。数据文件不要删，那是用户的密文。
- 这个 location 里 `access_log off`：请求头里有登录凭证，别开日志。
- 账号标识取 `/api/auth/me` 返回的 `user.id`，没有才用 `username`。

## 重新部署（改了脚本以后）
`scp host_sync_server.py` 到服务器 → `sudo install -m 644 … /opt/vaultsync/vault_sync_server.py`（先 `cp -a` 留 `.bak-<说明>-<时间>`）→ `sudo systemctl restart vaultsync`。
- 2026-12-14：加了同账号设备在线表（`?ns=presence`，长轮询，带系统 sshd 上报），`TasksMax` 64→512；备份 `vault_sync_server.py.bak-presence-20261214171033`、`vaultsync.service.bak-presence-20261214171033`。
- 2026-12-14 20:03：有设备 PUT `ns=hosts` 后经在线表长轮询推 `{type:"hosts",rev}` 事件（对端秒级同步）；备份 `vault_sync_server.py.bak-hostspush-20261214200314`。

## 限流改动（2026-12-16，用户授权）
- 改了 `/etc/nginx/conf.d/vaultsync-limits.conf`（见 `vaultsync-limits.conf`）和 `/etc/nginx/snippets/toolbox.conf` 里 `location = /toolbox/api/vault` 的 `limit_req`（见 `vaultsync-nginx.txt`），`nginx -t` 后 `systemctl reload nginx`。备份：`/etc/nginx/conf.d/vaultsync-limits.conf.bak-ratelimit-20261216193852.disabled`（故意不以 .conf 结尾，不会被 include）和 `/etc/nginx/snippets/toolbox.conf.bak-ratelimit-20261216193852`。
- 回滚：把两个备份拷回原名（去掉 `.disabled`），`sudo nginx -t && sudo systemctl reload nginx`。
- 验证：70 个不同令牌各发 1 次全部通过；同一令牌 70 次快速请求前 41 次通过（burst 40），符合设计。
