# RustDesk 中转守门程序（jing / todesk.zuicat.cn）

`relay-guard.py` 线上位置 `/opt/rustdesk-server/relay-guard.py`（服务 `rustdesk-relay-guard`，监听 :21117 → hbbr 10.2.0.6:21127）。

- 每人同时一条公网中转（按工具箱核心在 RequestRelay.token 里带的 `mj1:<设备ID>`；没带的旧版/官方客户端合算一个人），总数上限 `MAX_RELAY_SESSIONS`（drop-in `/etc/systemd/system/rustdesk-relay-guard.service.d/per-person.conf` 设为 3）。
- 被拒的 uuid 记 2 分钟，`GET /relaycheck?uuid=` 返回 `{"state": busy_person|full|active|unknown}`，核心握手失败后用它判断要不要提示“占线”。
- 中转连着但 15 秒没数据算残留，同一人再连或线路满时清掉。
- 第二条腿等第一条腿的上游送达再等 0.15 秒才接 hbbr：两条腿毫秒级同时到达时 hbbr 两边都当“新请求”、永远配不上（2026-12-15 实测）。
- 状态：`curl -s 127.0.0.1:21128`（服务器本机）。

部署（2026-12-15，用户授权）：备份 `/opt/rustdesk-server/relay-guard.py.bak-perperson-20261215`。
回滚：`sudo cp -p 备份 /opt/rustdesk-server/relay-guard.py && sudo rm /etc/systemd/system/rustdesk-relay-guard.service.d/per-person.conf && sudo systemctl daemon-reload && sudo systemctl restart rustdesk-relay-guard`。
登录：`ssh -i ~/.ssh/jing_ed25519 ubuntu@82.157.113.47`（通用密钥登不上 jing）。
