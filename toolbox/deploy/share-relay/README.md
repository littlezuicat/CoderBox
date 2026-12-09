# 共享本机 SSH 的公网中转（tb-relay）

跑在 code.zuicat.cn 背后的服务器（worker）上。一个公网端口服务所有人。

- 链路：主控 → SakuraFrp 节点 46 的 TCP 隧道 `tb_share_ssh`（id 29963994，code.zuicat.cn:41764）→ 服务器 `127.0.0.1:22301`（本程序）← 被控设备（工具箱）主动连来。
- **被控端（无需登录码境账号）**：用户名 `_device`、用本机持久化 Ed25519 主机密钥做公钥认证上线，中转由公钥算出固定设备码（`d` + 8 位小写十六进制，如 `d8f3a2c1`），`tcpip-forward` 时顺带登记本次会话的随机内部 `secret`（`s:<secret>`）。同一设备码只留最新一台（兼容旧版码境凭证上线）。
- **主控端（必须登录码境账号）**：
  - 首次密码连接：客户端把码境凭证与共享密码打包发给中转（`\x00cl1\x00<token>\x00<password>`），中转向 `code.zuicat.cn/api/auth/me` 核对主控身份后才用共享密码连被控端，并把真实核实后的码境用户名传给被控端；裸原生 ssh 密码连接直接拒绝。
  - 配置密钥后免密连接：客户端先以 `_bindkey` 公钥认证并执行 `bind <token>`，把公钥绑定到主控的码境账号（存 `/var/lib/tb-relay/bound_keys.json`）；之后主控用该密钥（工具箱、原生 `ssh`、VS Code、Claude）连 `<设备码>@code.zuicat.cn` 时，中转核验私钥签名和账号绑定，再由被控端核对本机 `authorized_keys`。被控端关闭共享后会自动删除本次新增的公钥。
- 限制：不支持 `ssh -L/-J`（设备端内置 SSH 不支持端口转发）；中转处会解开会话再转发，不是端到端加密；同一设备码连错 8 次锁 5 分钟。

## 部署（服务器上，已部署）
```
sudo useradd -r -m -d /var/lib/tb-relay -s /usr/sbin/nologin tbrelay
sudo install -d -m 755 /opt/tb-relay && sudo install -m 644 relay.py /opt/tb-relay/relay.py
sudo python3 -m venv /opt/tb-relay/venv && sudo /opt/tb-relay/venv/bin/pip install paramiko cryptography
# /etc/systemd/system/tb-relay.service：User=tbrelay，ExecStart=/opt/tb-relay/venv/bin/python /opt/tb-relay/relay.py，
#   Environment=LISTEN_HOST=127.0.0.1 LISTEN_PORT=22301 DATA_DIR=/var/lib/tb-relay，NoNewPrivileges/ProtectSystem=strict/ReadWritePaths=/var/lib/tb-relay
sudo systemctl enable --now tb-relay
```
更新程序：`scp relay.py` 到服务器后备份旧版，再 `sudo install -m 644 … /opt/tb-relay/relay.py && sudo systemctl restart tb-relay`（重启会让在线设备掉线，工具箱会自动重连）。
