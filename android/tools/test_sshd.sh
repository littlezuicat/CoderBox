#!/bin/bash
# 在 WSL / Linux 里起一个临时 sshd 给 SshLiveTests 用，要 root。用法：test_sshd.sh 端口 密码 [秒数]
# 临时用户只存在于这个进程自己的挂载空间里，系统的 /etc/passwd 不动；到时间自己退出并删干净。
set -e
if [ -z "$MJ_NS" ]; then MJ_NS=1 exec unshare -m --propagation private "$0" "$@"; fi
D=$(mktemp -d /tmp/majing-sshd.XXXXXX); trap 'rm -rf "$D"' EXIT
mkdir -p "$D/home" /run/sshd; chmod 755 "$D"
cp /etc/passwd "$D/passwd"; cp /etc/shadow "$D/shadow"; chmod 600 "$D/shadow"; cp /etc/group "$D/group"
echo "mjtest:x:54321:54321::$D/home:/bin/bash" >> "$D/passwd"; echo "mjtest:x:54321:" >> "$D/group"
echo "mjtest:$(openssl passwd -6 "$2"):19000:0:99999:7:::" >> "$D/shadow"
chown 54321:54321 "$D/home"; chmod 700 "$D/home"
for f in passwd shadow group; do mount --bind "$D/$f" "/etc/$f"; done
ssh-keygen -q -t ed25519 -N '' -f "$D/key"
cat > "$D/conf" <<C
Port $1
HostKey $D/key
PidFile none
UsePAM no
PasswordAuthentication yes
AllowUsers mjtest
Subsystem sftp internal-sftp
C
echo "ready"
timeout "${3:-300}" /usr/sbin/sshd -D -e -f "$D/conf" || true
