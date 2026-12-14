#!/usr/bin/env python3
"""RustDesk hbbr 中转守门程序：每人一条、总数封顶（jing：/opt/rustdesk-server/relay-guard.py）。

监听 TCP :21117，转发到 <非回环地址>:21127 的 hbbr（hbbr 把 127.0.0.1 当内部管理口，所以上游必须走内网地址）。
- 每人同时一条中转：码境工具箱的核心在 RequestRelay.token 里带 "mj1:<设备ID>"；同一人已有一条活着的中转时，
  新的拒绝（记进 rejects，核心握手失败后用 GET /relaycheck?uuid= 问原因，界面提示“你已有一条”）。
  没带标识的（旧版工具箱 / 官方客户端）合在一起算一个人 "anon"。
- 总数封顶 MAX_RELAY_SESSIONS（服务器出口 5 Mbps，公网档每条 1.2 Mbps）。
- 残留：中转连着但 IDLE_DEAD 秒没有任何数据（RustDesk 会话每秒都有视频/心跳），同一人再连时直接清掉旧的。
- hbbr 配对竞态：两条腿几乎同时（毫秒级）到达 hbbr 时，它两边都当“新请求”、永远配不上（2026-12-15 实测）。
  所以第二条腿等第一条腿的上游连好、首包送达、再等 PAIR_GAP 秒后才接上游。
- hbbs（21115/21116）不经过这里：P2P / 内网直连不受限。
"""
import asyncio
import json
import logging
import os
import re
import signal
import socket
import time


def _default_upstream_host():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "10.2.0.6"


LISTEN_HOST = os.environ.get("GUARD_LISTEN_HOST", "0.0.0.0")
LISTEN_PORT = int(os.environ.get("GUARD_LISTEN_PORT", "21117"))
UPSTREAM_HOST = os.environ.get("GUARD_UPSTREAM_HOST") or _default_upstream_host()
UPSTREAM_PORT = int(os.environ.get("GUARD_UPSTREAM_PORT", "21127"))
STATS_PORT = int(os.environ.get("GUARD_STATS_PORT", "21128"))
MAX_SESSIONS = int(os.environ.get("MAX_RELAY_SESSIONS", "3"))
UNPAIRED_TTL = float(os.environ.get("UNPAIRED_TTL", "20"))
IDLE_DEAD = float(os.environ.get("IDLE_DEAD", "15"))
PAIR_GAP = float(os.environ.get("PAIR_GAP", "0.15"))
REJECT_KEEP = 120.0

UUID_RE = re.compile(rb"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
WHO_RE = re.compile(rb"mj1:([A-Za-z0-9_.@-]{1,64})")

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s %(message)s")
log = logging.getLogger("relay-guard")

sessions = {}   # uuid -> {conns, created, paired, peers, who, last, writers, ready}
rejects = {}    # uuid -> (reason, time)
stats = {"paired": 0, "rejected": 0, "invalid": 0, "evicted": 0}


def prune_stale():
    now = time.monotonic()
    stale = [u for u, s in sessions.items() if not s["paired"] and (now - s["created"]) > UNPAIRED_TTL]
    for u in stale:
        log.info("Pruning stale unpaired relay uuid=%s (age=%.1fs)", u, now - sessions[u]["created"])
        drop_session(u)
    for u in [u for u, (_, t) in rejects.items() if now - t > REJECT_KEEP]:
        rejects.pop(u, None)


def drop_session(uid, close=False):
    ent = sessions.pop(uid, None)
    if ent is not None and close:
        for w in list(ent["writers"]):
            try:
                w.close()
            except Exception:
                pass


def reject(uid, reason, peer_str, writer):
    stats["rejected"] += 1
    rejects[uid] = (reason, time.monotonic())
    log.warning("REJECT uuid=%s from %s: %s (active=%d/%d)", uid, peer_str, reason, len(sessions), MAX_SESSIONS)
    writer.close()


def evict_idle():
    """线路满时清掉已经没数据的残留（对端掉线但 TCP 还没断）。"""
    now = time.monotonic()
    for u, s in list(sessions.items()):
        if s["paired"] and now - s["last"] > IDLE_DEAD:
            log.info("EVICT idle uuid=%s who=%s (idle %.1fs)", u, s["who"], now - s["last"])
            stats["evicted"] += 1
            drop_session(u, close=True)


def person_busy(uid, who):
    """同一人（who）已有别的活着的中转 → True；只是残留（长时间没数据）就清掉它、返回 False。"""
    now = time.monotonic()
    for u, s in list(sessions.items()):
        if u == uid or s["who"] != who:
            continue
        if s["paired"] and now - s["last"] > IDLE_DEAD:
            log.info("EVICT idle uuid=%s who=%s (idle %.1fs)", u, who, now - s["last"])
            stats["evicted"] += 1
            drop_session(u, close=True)
            continue
        if s["paired"]:
            return True
    return False


def set_nodelay(writer):
    sock = writer.get_extra_info("socket")
    if sock is not None:
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except OSError:
            pass


async def pipe(reader, writer, ent):
    try:
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                break
            ent["last"] = time.monotonic()
            writer.write(chunk)
            await writer.drain()
    except (ConnectionError, OSError, asyncio.CancelledError):
        pass
    finally:
        try:
            if not writer.is_closing():
                writer.close()
        except Exception:
            pass


def http_reply(writer, body, ctype=b"text/plain"):
    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: " + ctype + b"\r\nContent-Length: " + str(len(body)).encode()
                 + b"\r\nConnection: close\r\n\r\n" + body)


async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    peer = writer.get_extra_info("peername")
    peer_str = f"{peer[0]}:{peer[1]}" if peer else "unknown"
    set_nodelay(writer)

    try:
        first = await asyncio.wait_for(reader.read(4096), timeout=5.0)
    except Exception:
        writer.close()
        return

    if not first:
        writer.close()
        return

    if first.startswith(b"GET /myip"):
        http_reply(writer, (peer[0] if peer else "").removeprefix("::ffff:").encode("ascii", "ignore"))
        await writer.drain()
        writer.close()
        return

    if first.startswith(b"GET /relaycheck"):
        # 核心握手失败后问：这条 uuid 是不是被我拒绝了、为什么
        prune_stale()
        m = UUID_RE.search(first)
        st = "unknown"
        if m:
            u = m.group(0).decode("ascii").lower()
            if u in rejects:
                st = rejects[u][0]
            elif u in sessions:
                st = "active"
        http_reply(writer, json.dumps({"state": st}).encode(), b"application/json")
        await writer.drain()
        writer.close()
        return

    m = UUID_RE.search(first)
    if not m:
        stats["invalid"] += 1
        writer.close()
        return

    uid = m.group(0).decode("ascii").lower()
    wm = WHO_RE.search(first)
    who = wm.group(1).decode("ascii") if wm else None
    prune_stale()

    ent = sessions.get(uid)
    if ent is not None:
        if ent["conns"] >= 2:
            reject(uid, "extra_leg", peer_str, writer)
            return
        pwho = who or ent["who"] or "anon"
        if person_busy(uid, pwho):
            reject(uid, "busy_person", peer_str, writer)
            drop_session(uid, close=True)   # 先到的那条腿也断掉，别占着名额
            return
        ent["who"] = pwho
        ent["conns"] += 1
        ent["paired"] = True
        ent["last"] = time.monotonic()
        ent["peers"].append(peer_str)
        stats["paired"] += 1
        log.info("PAIR uuid=%s who=%s leg2=%s (active=%d/%d)", uid, pwho, peer_str, len(sessions), MAX_SESSIONS)
        # 等第一条腿的上游先送到 hbbr，避开 hbbr 的同时到达竞态
        try:
            await asyncio.wait_for(ent["ready"].wait(), timeout=6.0)
        except asyncio.TimeoutError:
            pass
        await asyncio.sleep(PAIR_GAP)
    else:
        if who and person_busy(uid, who):
            reject(uid, "busy_person", peer_str, writer)
            return
        if len(sessions) >= MAX_SESSIONS:
            evict_idle()
        if len(sessions) >= MAX_SESSIONS:
            reject(uid, "full", peer_str, writer)
            return
        ent = {"conns": 1, "created": time.monotonic(), "paired": False, "peers": [peer_str], "who": who,
               "last": time.monotonic(), "writers": [], "ready": asyncio.Event()}
        sessions[uid] = ent
        log.info("NEW uuid=%s who=%s leg1=%s (active=%d/%d)", uid, who or "-", peer_str, len(sessions), MAX_SESSIONS)

    ent["writers"].append(writer)
    up_writer = None
    try:
        try:
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(UPSTREAM_HOST, UPSTREAM_PORT), timeout=5.0
            )
            set_nodelay(up_writer)
            ent["writers"].append(up_writer)
            up_writer.write(first)
            await up_writer.drain()
        finally:
            ent["ready"].set()

        t1 = asyncio.create_task(pipe(reader, up_writer, ent))
        t2 = asyncio.create_task(pipe(up_reader, writer, ent))
        done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
        for p in pending:
            p.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    except Exception as e:
        log.warning("Upstream error for uuid=%s (%s): %s", uid, peer_str, e)
    finally:
        for w in (writer, up_writer):
            if w is not None:
                try:
                    w.close()
                    await w.wait_closed()
                except Exception:
                    pass
        cur = sessions.get(uid)
        if cur is ent:
            ent["conns"] -= 1
            if ent["conns"] <= 0:
                sessions.pop(uid, None)
                log.info("CLOSED uuid=%s (active=%d/%d)", uid, len(sessions), MAX_SESSIONS)


async def handle_stats(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    try:
        await asyncio.wait_for(reader.read(1024), timeout=2.0)
    except Exception:
        pass
    prune_stale()
    now = time.monotonic()
    body = json.dumps({
        "max_sessions": MAX_SESSIONS,
        "active_sessions": len(sessions),
        "sessions": {u: {"conns": s["conns"], "paired": s["paired"], "peers": s["peers"], "who": s["who"],
                         "idle": round(now - s["last"], 1)} for u, s in sessions.items()},
        "stats": stats,
    }).encode("utf-8")
    http_reply(writer, body, b"application/json")
    await writer.drain()
    writer.close()


async def main():
    srv = await asyncio.start_server(handle_client, LISTEN_HOST, LISTEN_PORT, reuse_address=True)
    stat_srv = await asyncio.start_server(handle_stats, "127.0.0.1", STATS_PORT, reuse_address=True)
    log.info("relay-guard listening on %s:%d -> %s:%d (MAX_RELAY_SESSIONS=%d, per-person=1)",
             LISTEN_HOST, LISTEN_PORT, UPSTREAM_HOST, UPSTREAM_PORT, MAX_SESSIONS)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    # 不等已有连接自然结束（中转会话可能挂很久），直接退出让 systemd 重启
    srv.close()
    stat_srv.close()


if __name__ == "__main__":
    asyncio.run(main())
