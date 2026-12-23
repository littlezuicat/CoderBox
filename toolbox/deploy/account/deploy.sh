#!/bin/bash
# 账号服务上线，在 worker 上以 root 运行：sudo bash deploy.sh（和 account_server.py 等文件放在同一个目录里）。
# 每一步先备份，出错就停下并把那一步改回去；重复跑没关系（也用来更新 account_server.py）。
set -euo pipefail
cd "$(dirname "$0")"
T=$(date +%Y%m%d-%H%M%S)
say() { echo "== $*"; }
code() { curl -s -o /dev/null -m 5 -w '%{http_code}' "$@" || true; }
wait_code() { local want=$1; shift; for _ in $(seq 40); do [ "$(code "$@")" = "$want" ] && return 0; sleep 0.5; done; return 1; }

say "1/6 放文件和密钥"
install -d -m 755 /opt/toolbox-account
install -d -m 700 /etc/toolbox-account
install -m 644 account_server.py /opt/toolbox-account/account_server.py
install -m 755 set-oauth.sh /opt/toolbox-account/set-oauth.sh
install -m 644 toolbox-account.service /etc/systemd/system/toolbox-account.service
[ -s /etc/toolbox-account/internal.env ] || ( umask 077; echo "CODERLAND_TOOLBOX_SECRET=$(openssl rand -hex 32)" > /etc/toolbox-account/internal.env )

say "2/6 启动账号服务，先建好已有的用户"
systemctl daemon-reload
systemctl enable toolbox-account >/dev/null 2>&1
systemctl restart toolbox-account
wait_code 200 http://127.0.0.1:8796/health || { journalctl -u toolbox-account -n 20 --no-pager; exit 1; }
D=/var/lib/private/toolbox-account
IDX=/var/lib/private/vaultsync/users_index.json
if [ -s "$IDX" ]; then
  systemctl stop toolbox-account
  DATA_DIR=$D python3 /opt/toolbox-account/account_server.py --seed "$IDX"
  chown -R --reference="$D" "$D"
  systemctl start toolbox-account
  wait_code 200 http://127.0.0.1:8796/health
fi

say "3/6 码境：加一个只给账号服务用的内部接口"
if ! grep -q /api/internal/toolbox/contact /opt/coderland/server.py; then
  own=$(stat -c %u:%g /opt/coderland/server.py)
  install -d /etc/systemd/system/coderland.service.d
  printf '[Service]\nEnvironmentFile=/etc/toolbox-account/internal.env\n' > /etc/systemd/system/coderland.service.d/toolbox-account.conf
  python3 patch_contact.py /opt/coderland/server.py
  chown "$own" /opt/coderland/server.py /opt/coderland/server.py.bak-toolboxcontact
  systemctl daemon-reload
  systemctl restart coderland
  if ! wait_code 401 http://127.0.0.1:8787/api/auth/me; then
    cp -p /opt/coderland/server.py.bak-toolboxcontact /opt/coderland/server.py
    rm /etc/systemd/system/coderland.service.d/toolbox-account.conf
    systemctl daemon-reload; systemctl restart coderland
    echo "码境没起来，已改回原样"; exit 1
  fi
fi

say "4/6 nginx"
N=/etc/nginx/snippets/toolbox.conf
if ! grep -q 'location ^~ /toolbox/api/account/' $N; then
  cp -p $N /root/toolbox.conf.bak-$T
  python3 - "$N" <<'PY'
import sys
p = sys.argv[1]
s, mark = open(p, encoding="utf-8").read(), "location ^~ /toolbox/ {"
assert s.count(mark) == 1
open(p, "w", encoding="utf-8").write(s.replace(mark, open("toolbox-account-nginx.txt", encoding="utf-8").read().rstrip() + "\n\n" + mark))
PY
  if ! nginx -t 2>/tmp/nginx-t.$$; then cat /tmp/nginx-t.$$; cp -p /root/toolbox.conf.bak-$T $N; exit 1; fi
  systemctl reload nginx
fi

say "5/6 同步和中转改认账号服务"
for u in vaultsync tb-relay; do
  f=/etc/systemd/system/$u.service.d/toolbox-account.conf
  if [ ! -e "$f" ]; then
    install -d "$(dirname "$f")"
    printf '[Service]\nEnvironment=AUTH_ME_URL=http://127.0.0.1:8796/api/auth/me\n' > "$f"
    systemctl daemon-reload
    systemctl restart $u
    sleep 2
    if ! systemctl is-active -q $u; then rm "$f"; systemctl daemon-reload; systemctl restart $u; echo "$u 没起来，已改回原样"; exit 1; fi
  fi
done

say "6/6 检查"
for u in toolbox-account coderland vaultsync tb-relay nginx; do echo "$u: $(systemctl is-active $u)"; done
echo "公网: $(code https://www.zuicat.cn/toolbox/api/account/health)"
curl -s -m 8 https://www.zuicat.cn/toolbox/api/account/providers; echo
