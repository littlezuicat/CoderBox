#!/usr/bin/env bash
# 把官网发布到服务器（ssh 主机别名 worker）：先备份当前站点，再只覆盖官网自己的文件。
# 不会动 agg/ me/ pay/ birthday/ assets/ 等其它目录，也不改 nginx。
set -euo pipefail
cd "$(dirname "$0")"
npm run build:demo
npx astro build
STAMP=$(date +%Y%m%d-%H%M%S)
ssh worker "tar czf ~/zuicat-www-backup-$STAMP.tgz -C /var/www zuicat && echo backup: ~/zuicat-www-backup-$STAMP.tgz"
tar -C dist -cf - index.html download privacy demo _astro robots.txt sitemap-index.xml sitemap-0.xml \
  | ssh worker 'tar -C /var/www/zuicat -xf -'
echo done
