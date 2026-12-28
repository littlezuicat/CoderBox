# -*- coding: utf-8 -*-
"""内置远程桌面（基于开源 RustDesk 1.5.5，AGPL-3.0）：完全隔离运行，不触碰本机原有 RustDesk 配置。

设计要点：
  · 零按需下载：rustdesk-1.5.5-x86_64.exe 内置在 MajingToolbox.exe 运行时层（sys._MEIPASS/rustdesk/），
    日常负载包更新不受体积影响；首次使用时自解压到 %LOCALAPPDATA%\MajingToolbox\rustdesk_home\。
  · 纯便携零管理员：按需隐藏启动 `rustdesk.exe --server`，每次共享会话生成随机临时密码并只经已授权的
    码境加密 SSH 通道（或同机 Session-1 本地回环桥）下发；撤销授权或退出工具箱时立刻停止进程并清空临时密码。
  · 自建中控：固定指向 todesk.zuicat.cn（AliDNS 直解析避开 Clash Fake-IP），只对 jing 中转做单路并发保护，
    P2P 与同局域网直连完全不限并发且 0 消耗 jing 带宽。
  · Windows 静默自动绕过 TUN：启动及公网直连检测到 Clash/Mihomo 等 TUN 虚拟网卡时，通过 UAC 临时写入 /32
    物理网卡路由（ActiveStore，重启自动失效），不改动任何代理配置即可让 P2P 打洞正常穿透。


这个文件只是出口，别处统一从这里引用；代码在 rdesk_client（主控）、rdesk_host（被控）、rdesk_bridge（内网直连）、
rdesk_net（网络探测）、rdesk_setup（解压和配置）、rdesk_guard（防回环）、rdesk_rpc（本机回环桥）、rdesk_mac（权限）、rdesk_base（公用）。
跨文件用“模块.名字”访问，测试要替换某个函数或常量时，替换它所在的那个文件里的。
"""
from .rdesk_base import _CM_PIDS, _host_alive  # noqa: F401
from .rdesk_client import (  # noqa: F401
    _CORE_OFFLINE, _LAST_RATE, _watch_core, close_all_embedded, close_embedded_client, connect_peer, viewer_session,
)
from .rdesk_base import (  # noqa: F401
    AGENT_VERSION, DIRECT_PORT, RELAY_PORT, RUSTDESK_BIN_NAME, SERVER_KEY, _unpacked_exe, available, bundled_installer, embedded_core_exe,
)
from .rdesk_guard import (  # noqa: F401
    check_outbound_loopback, check_remote_outbound_doc, forwarded_loopback, is_being_controlled, local_identity,
    outgoing_control_chain,
)
from .rdesk_mac import mac_permissions, open_mac_privacy  # noqa: F401
from .rdesk_net import _PUB_CACHE, auto_bypass_tun_silent, detect_public_ip, network_probe, resolve_server_ip  # noqa: F401
from .rdesk_setup import ensure_binary, get_rd_id, is_unpacked  # noqa: F401
from .rdesk_bridge import (  # noqa: F401
    RD_BYE, RD_KICK, RevBridge, close_enc_port, lan_dialable, near, open_enc_port, start_rev_bridge, start_rev_connector, stop_all_bridges,
)
from .rdesk_host import _drop_tray_lock, _hold_tray_lock, _kill_stray_hosts, host_status, prepare_host, stop_host  # noqa: F401
from .rdesk_rpc import start_local_rpc, stop_local_rpc  # noqa: F401
