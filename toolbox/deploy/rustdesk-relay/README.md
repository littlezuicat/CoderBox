# RustDesk 中转守门程序

`relay-guard.py` 监听 :21117，转给 hbbr（地址用 `GUARD_UPSTREAM_HOST` 指定，不设就用本机网卡地址）。

- 不限制单人同时连接条数，仅保留总数上限 `MAX_RELAY_SESSIONS`。
- 被拒的 uuid 记 2 分钟，`GET /relaycheck?uuid=` 返回 `{"state": full|active|unknown}`，核心握手失败后用它判断要不要提示“占线”。
- 中转连着但 15 秒没数据算残留，同一人再连或线路满时清掉。
- 第二条腿等第一条腿的上游送达再等 0.15 秒才接 hbbr：两条腿毫秒级同时到达时 hbbr 两边都当“新请求”、永远配不上（2026-12-15 实测）。
- 状态：访问本机的 `GUARD_STATS_PORT`。

部署、备份、回滚见本机的 `~\.majing-release\ops\`，不进仓库。
