# 工具箱账号服务

`https://www.zuicat.cn/toolbox/api/account/` → nginx → `127.0.0.1:8796`（`toolbox-account.service`，一次性用户，数据在 `/var/lib/toolbox-account`）。
设计和为什么这么做写在 `account_server.py` 开头。改线上要用户授权。

## 上线（在 worker 上）
1. 放文件：`/opt/toolbox-account/account_server.py`、`/etc/systemd/system/toolbox-account.service`。
2. 约定密钥：`/etc/toolbox-account/internal.env` 写一行 `CODERLAND_TOOLBOX_SECRET=<随机 48 位>`（0600 root）；码境用 `/etc/systemd/system/coderland.service.d/toolbox.conf` 里的 `EnvironmentFile=` 读同一个文件。
3. 码境补丁：`python3 patch_contact.py /opt/coderland/server.py`，重启 `coderland`。
4. 先建好已有用户，免得用户名被新注册的人占走：停服务，`sudo DATA_DIR=<临时目录> python3 account_server.py --seed <users_index.json>`，再把数据放进 `/var/lib/toolbox-account`。
5. nginx：把 `toolbox-account-nginx.txt` 加进 `snippets/toolbox.conf`，`nginx -t` 后 reload。
6. 同步和中转改认这里：`vaultsync`、`tb-relay` 各加一个 drop-in，`Environment=AUTH_ME_URL=http://127.0.0.1:8796/api/auth/me`，重启。老版本工具箱的码境令牌照样认。

回滚：删掉第 6 步的 drop-in 重启即可，老版本不受影响；新版本里只有工具箱账号、没走码境的人会登录不上同步。

## GitHub / Google
`/etc/toolbox-account/oauth.env`（0600 root）四行：`GITHUB_CLIENT_ID`、`GITHUB_CLIENT_SECRET`、`GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`，填好重启服务，工具箱里的按钮就会出现。
回调地址：`https://www.zuicat.cn/toolbox/api/account/oauth/github`、`…/oauth/google`。
