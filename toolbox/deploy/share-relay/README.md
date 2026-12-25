# 共享本机 SSH 的公网中转（tb-relay）

跑在 code.zuicat.cn 背后的服务器（worker）上。一个公网端口服务所有人。

主机分享使用单独的 `host-offer-v1@majing` 通道。每条已登记的 v2 设备连接最多保留一个 3 位随机路由，限时 180 秒，通道关闭或断线立即停止转发。只存在进程内存，不写入设备登记表或日志。接收方通过 `_dial` 申请 `hosts:<前3位>`，进入设备的专用领取入口（转发目的端口标记 2，不是监听端口）。后 5 位和主机数据由两端处理。无需新端口或修改代理。先更新中转，再发布客户端。

- 链路：主控 → SakuraFrp 节点 46 的 TCP 隧道 `tb_share_ssh`（id 29963994，code.zuicat.cn:41764）→ 服务器 `127.0.0.1:22301`（本程序）← 被控设备（工具箱）主动连来。
- **新版工具箱（2026-12-24 起，端到端加密）**：
  - 被控端以 `_device` + 本机主机密钥上线，登记 `j:{"v":2}`，不给 secret。
  - 主控以 `_dial` + 自己的公钥登录，不用账号，开 `direct-tcpip` 到 `<设备ID>:1`；中转把字节原样搬过去，看不到内容，放不放行由被控端定。一分钟里同一把公钥最多拨 60 次，同一个来源 IP 拨同一台设备最多 240 次、拨所有设备共 600 次；整台设备合计 3000 次只当保险。以前只按设备合计 240 次，陌生人换着公钥 0.5 秒就能刷满，正常的人也连不进来（2026-12-24 修，18:08 已上线，备份 `relay.py.bak-20261224-180811`；用户说以后中转测试通过就直接更新，不用再问）。和攻击者在同一个出口 IP 后面的人仍会受影响。
- 下面几条是给旧版工具箱留的，对新版设备一律不通；旧版都更新后可以删。
- **被控端（无需登录码境账号）**：用户名 `_device`、用本机持久化 Ed25519 主机密钥做公钥认证上线，中转由公钥算出固定 9 位数字用户 ID（如 `482910374`，同时兼容旧版 `d`+8位十六进制）。`tcpip-forward` 时上报本次会话随机 `secret` 及可选的码境凭证（`j:{"s":secret,"t":token}`）：若被控端也登录了码境账号，同时注册码境用户名别名，主控用「用户 ID」或「码境用户名」均可连接。
- **主控端（必须登录码境账号，无需共享密码）**：
  - 首次授权连接：客户端发送 `\x00cl2\x00<token>`（主动请求）或 `\x00cl2c\x00<token>`（静默检查，仅已授权放行不弹窗），中转向 `code.zuicat.cn/api/auth/me` 核对主控的 uid / 用户名 / 昵称 / 头像后转给被控端，由被控端弹窗请用户点击「允许」；裸原生 ssh 密码连接直接拒绝。
  - 配置密钥后免密连接：客户端先以 `_bindkey` 公钥认证并执行 `bind <token>`，把公钥绑定到主控的码境账号（存 `/var/lib/tb-relay/bound_keys.json`）；之后主控用该密钥（工具箱、原生 `ssh`、VS Code、Claude）连 `<ID或用户名>@code.zuicat.cn` 时，中转核验私钥签名和账号绑定，再由被控端核对“是否已授权且公钥有效”。被控端关闭共享后会自动删除 `~/.ssh/authorized_keys` 中本次新增的公钥。
- 限制：不支持 `ssh -L/-J`（设备端内置 SSH 不支持端口转发）；中转处会解开会话再转发，不是端到端加密；同一访客对同一目标连续 5 次被拒后限流 3 分钟，防弹窗骚扰。

## 部署（服务器上，已部署）
```
sudo useradd -r -m -d /var/lib/tb-relay -s /usr/sbin/nologin tbrelay
sudo install -d -m 755 /opt/tb-relay && sudo install -m 644 relay.py /opt/tb-relay/relay.py
sudo python3 -m venv /opt/tb-relay/venv && sudo /opt/tb-relay/venv/bin/pip install paramiko cryptography
# /etc/systemd/system/tb-relay.service：User=tbrelay，ExecStart=/opt/tb-relay/venv/bin/python /opt/tb-relay/relay.py，
#   Environment=LISTEN_HOST=127.0.0.1 LISTEN_PORT=22301 DATA_DIR=/var/lib/tb-relay，NoNewPrivileges/ProtectSystem=strict/ReadWritePaths=/var/lib/tb-relay
sudo systemctl enable --now tb-relay
```
更新：把 `relay.py`、`hardening.conf`、`deploy.sh` 传到服务器同一个目录，`sudo bash deploy.sh`（先备份，起不来自动改回；重启会让在线设备掉线，工具箱会自动重连）。

## 防攻击（2026-12-24，用户定）
已部署（2026-12-24 17:30，用户授权），备份 `/opt/tb-relay/relay.py.bak-20261224-173019`。真实 IP 17:36 已开：隧道 `tb_share_ssh` 的自定义设置是 `proxy_protocol_version = v2`，中转是 `PROXY_PROTOCOL=1`，按 IP 的限制都生效了。
**这两处必须一起改**，只改一边所有设备都连不上。要退回：面板里清空隧道的自定义设置，再 `sudo bash deploy.sh proxy-off`。隧道也能用接口改（`POST https://api.natfrp.com/v4/tunnel/edit`，只传 `id` 和 `extra`），访问密钥找用户要，不写进任何文件。
检查办法：用假凭证从公网登录，日志出现“拒绝无效码境凭证访客”，说明收紧权限后仍查得到账号服务。

- **设备 ID 认完整密钥**：ID 只有 9 位数字，16 核电脑半小时左右就能撞出别人的 ID，以前撞上就能顶掉原来的电脑、把连它的人引到自己这边。现在第一次上线时把完整公钥记进 `/var/lib/tb-relay/device_keys.txt`，之后同一个 ID 只认那把。**这个文件别删**，删了又回到先到先得；读不出来时中转不启动，也是这个原因。
- 用户名长得像设备 ID（9 位数字，或 `d` 加 8 位十六进制）的，不登记成别名。
- 上限：总连接 3000、没登录的 150（满了先关最早的闲置连接，在等对方点「允许」的不关）、单个 IP 150（没登录的 30）；连上 20 秒没有登录动作就断；一条连接最多 100 个通道。单个 IP 5 分钟里 120 条连接没登录成功，封 10 分钟，已经连着的不动。共享网络的一个出口后面有很多人，别调太小。都能用环境变量改，见 `Gate`。
- **真实 IP 要隧道带过来**：经 SakuraFrp 进来的都是 127.0.0.1，没有 PROXY 头时按 IP 的那几条不生效，只剩总数限制。在 SakuraFrp 面板给隧道加 `proxy_protocol_version = v2`，再 `sudo bash deploy.sh proxy-on`。开了以后不带头的连接一律不接：否则外面的人能自己编一个头冒充别的 IP。
- 本机实测（新旧各起一个）：一个 IP 登录 500 个假设备占着，旧版全收、180 MB 还会一直涨；新版只留 150 个、54 MB，别人照常上线。旧版扛得住 1500 条空连接，但要多吃约 200 MB。
- **中转被攻破会怎样**：新版工具箱之间是端到端加密，中转看不到内容、也放行不了自己；剩下的口子是不填密码、靠对方点「允许」的第一次连接，中转可以冒充对方。旧版工具箱仍然完全相信中转。
