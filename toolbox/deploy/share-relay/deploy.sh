#!/bin/bash
# 更新公网中转，在 worker 上运行：sudo bash deploy.sh（relay.py、hardening.conf 和它放在同一个目录）。
# 先备份；起不来或登录不正常就自动改回去。重启时在线设备会断一下，工具箱自己重连。
#   sudo bash deploy.sh            换程序和限制
#   sudo bash deploy.sh proxy-on   SakuraFrp 面板里给 tb_share_ssh 设好 proxy_protocol_version = v2 之后再跑：两边一起切到真实 IP
#   sudo bash deploy.sh proxy-off  切回来（面板里的设置也要去掉）
set -euo pipefail
cd "$(dirname "$0")"
D=/etc/systemd/system/tb-relay.service.d; T=$(date +%Y%m%d-%H%M%S); PORT=22301
banner() {   # 能不能说上话：$1=1 时先发一段 PROXY 头
  python3 - "$1" "$PORT" <<'PY'
import socket, sys, time
for _ in range(30):
    try:
        s = socket.create_connection(("127.0.0.1", int(sys.argv[2])), 3)
        if sys.argv[1] == "1": s.sendall(b"PROXY TCP4 127.0.0.1 127.0.0.1 1 2\r\n")
        if s.recv(4) == b"SSH-": sys.exit(0)
    except OSError: pass
    time.sleep(0.5)
sys.exit(1)
PY
}
ready() { systemctl daemon-reload; systemctl restart tb-relay; banner "$1" && sleep 3 && systemctl is-active -q tb-relay; }
now=0; grep -qs PROXY_PROTOCOL=1 "$D/proxy.conf" && now=1
case "${1:-}" in
proxy-on|proxy-off)
  want=0; [ "$1" = proxy-on ] && want=1
  if [ $want = 1 ]; then printf '[Service]\nEnvironment=PROXY_PROTOCOL=1\n' > "$D/proxy.conf"; else rm -f "$D/proxy.conf"; fi
  ready $want || { echo "中转没起来，改回去"; if [ $now = 1 ]; then printf '[Service]\nEnvironment=PROXY_PROTOCOL=1\n' > "$D/proxy.conf"; else rm -f "$D/proxy.conf"; fi; ready $now; exit 1; }
  systemctl restart natfrp-share
  echo "切好了，要马上从公网试连一次；连不上就跑 proxy-$([ $want = 1 ] && echo off || echo on)";;
"")
  cp -p /opt/tb-relay/relay.py "/opt/tb-relay/relay.py.bak-$T"
  had=0; [ -f "$D/hardening.conf" ] && { had=1; cp -p "$D/hardening.conf" "/opt/tb-relay/hardening.conf.bak-$T"; }
  install -d -m 755 "$D"; install -m 644 relay.py /opt/tb-relay/relay.py; install -m 644 hardening.conf "$D/hardening.conf"
  if ready $now; then echo "更新好了，备份在 /opt/tb-relay/relay.py.bak-$T"; else
    echo "起不来，改回去"; journalctl -u tb-relay -n 20 --no-pager || true
    cp -p "/opt/tb-relay/relay.py.bak-$T" /opt/tb-relay/relay.py
    if [ $had = 1 ]; then cp -p "/opt/tb-relay/hardening.conf.bak-$T" "$D/hardening.conf"; else rm -f "$D/hardening.conf"; fi
    ready $now; exit 1
  fi;;
*) echo "不认识的参数：$1"; exit 2;;
esac
