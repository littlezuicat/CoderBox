#!/bin/bash
# 填 GitHub / Google 的密钥（输入时不显示），然后重启账号服务：sudo /opt/toolbox-account/set-oauth.sh github|google [Client ID]
set -euo pipefail
case "${1:-}" in github) K=GITHUB;; google) K=GOOGLE;; *) echo "用法：set-oauth.sh github|google [Client ID]"; exit 1;; esac
F=/etc/toolbox-account/oauth.env
ID=${2:-}; [ -n "$ID" ] || read -rp "Client ID：" ID
read -rsp "Client secret（粘贴后回车，不会显示）：" SEC; echo
ID=$(tr -d '[:space:]' <<<"$ID"); SEC=$(tr -d '[:space:]' <<<"$SEC")
[[ "$ID" =~ ^[A-Za-z0-9._-]+$ && "$SEC" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "内容不对，没有保存"; exit 1; }
umask 077; touch $F
{ grep -v "^${K}_CLIENT_" $F || true; echo "${K}_CLIENT_ID=$ID"; echo "${K}_CLIENT_SECRET=$SEC"; } > $F.new && mv $F.new $F
systemctl restart toolbox-account; sleep 2
curl -s -m 5 http://127.0.0.1:8796/providers; echo
