# 工具箱账号服务

**2026-12-24 已停用，数据已删除（用户要求去掉账号和同步），不要再启动。** 下面是当时的说明。

`https://www.zuicat.cn/toolbox/api/account/` → nginx → `127.0.0.1:8796`（`toolbox-account.service`，一次性用户，数据在 `/var/lib/toolbox-account`）。
设计和为什么这么做写在 `account_server.py` 开头。改线上要用户授权。

## 上线、更新（在 worker 上，root）
把这个目录传上去，`sudo bash deploy.sh`：放文件 → 建好已有用户（免得用户名被新注册的人占走）→ 给码境打补丁 → 加 nginx 路由 → 让 `vaultsync`、`tb-relay` 改认这里。每步有备份，出错改回去；可以重复跑。
第一次会重启码境、同步、中转各一次（几秒）。

只改了 `account_server.py`、数据库结构没变时，不用跑整套：备份线上那份 → 换文件 → `systemctl restart toolbox-account` → 看 `/health`。2026-12-24 就是这样上线了“用户名随时能改”（旧版备份 `account_server.py.bak-20261224-uname`）。

回滚：删掉 `vaultsync`、`tb-relay` 的 `service.d/toolbox-account.conf` 重启即可，老版本不受影响；新版本里只有工具箱账号、没走码境的人会登录不上同步。

## GitHub / Google
用户自己运行 `ssh -t worker sudo /opt/toolbox-account/set-oauth.sh github`（或 `google`），密钥只存在 `/etc/toolbox-account/oauth.env`。填好后工具箱里的按钮就会出现。
回调地址：`https://www.zuicat.cn/toolbox/api/account/oauth/github`、`…/oauth/google`。
