# -*- coding: utf-8 -*-
"""被控端：启动、停止隔离的 RustDesk，看管它的连接窗口和托盘。"""
import ctypes
import logging
import os
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time

from . import rdesk_base, rdesk_bridge, rdesk_client, rdesk_guard, rdesk_mac, rdesk_net, rdesk_setup, revpeer


log = logging.getLogger("majing.rdesk")
_HOST_PROC = None
_HOST_PW = ""
_LAST_CALLER = {"name": "", "avatar": "", "avatar_rgb": None, "avatar_size": 0}
_CM_WATCHER_ON = False
_CM_FAST_UNTIL = 0.0


def _port_open_local(port):
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=0.25)
        s.close()
        return True
    except OSError:
        return False


def _host_alive():
    global _HOST_PROC
    return _HOST_PROC is not None and _HOST_PROC.poll() is None


def _pid_cmdline_win(pid):
    """通过 ntdll!NtQueryInformationProcess(ProcessCommandLineInformation=60) 读取 Windows 进程命令行（小写）。"""
    if not pid or sys.platform != "win32":
        return ""
    try:
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        nt = ctypes.windll.ntdll
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        nt.NtQueryInformationProcess.restype = ctypes.c_long
        nt.NtQueryInformationProcess.argtypes = [
            wintypes.HANDLE, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG),
        ]
        hp = k32.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
        if not hp:
            return ""
        try:
            buf = ctypes.create_string_buffer(4096)
            ret_len = wintypes.ULONG(0)
            st = nt.NtQueryInformationProcess(hp, 60, buf, 4096, ctypes.byref(ret_len))
            ptr_sz = ctypes.sizeof(ctypes.c_void_p)
            hdr_sz = 16 if ptr_sz == 8 else 8
            if st != 0 or ret_len.value < hdr_sz:
                return ""
            if ptr_sz == 8:
                length, _max_len, _pad, ptr = struct.unpack_from("<HHIQ", buf.raw, 0)
            else:
                length, _max_len, ptr = struct.unpack_from("<HHI", buf.raw, 0)
            if not ptr or not length:
                return ""
            return ctypes.wstring_at(ptr, length // 2).lower()
        finally:
            k32.CloseHandle(hp)
    except Exception:                                        # noqa: BLE001
        return ""


def _pid_start_ts_win(pid):
    """读取 Windows 进程创建时间戳（Unix 秒），失败返回 0.0。"""
    if not pid or sys.platform != "win32":
        return 0.0
    try:
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_uint64),
            ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_uint64),
        ]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        hp = k32.OpenProcess(0x1000, False, int(pid))
        if not hp:
            return 0.0
        try:
            c_ft = ctypes.c_uint64(0)
            e_ft = ctypes.c_uint64(0)
            k_ft = ctypes.c_uint64(0)
            u_ft = ctypes.c_uint64(0)
            if k32.GetProcessTimes(hp, ctypes.byref(c_ft), ctypes.byref(e_ft), ctypes.byref(k_ft), ctypes.byref(u_ft)):
                if c_ft.value > 116444736000000000:
                    return (c_ft.value - 116444736000000000) / 1e7
        finally:
            k32.CloseHandle(hp)
    except Exception:                                        # noqa: BLE001
        pass
    return 0.0


def _pid_is_our_rustdesk(pid, home_low):
    """判断指定 Windows PID 是否是本工具箱隔离目录内的 rustdesk --cm 会话进程（排除 --tray / --server）。"""
    if not pid or sys.platform != "win32":
        return False
    try:
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        hp = k32.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
        if not hp:
            return False
        try:
            buf = ctypes.create_unicode_buffer(512)
            sz = wintypes.DWORD(512)
            if not k32.QueryFullProcessImageNameW(hp, 0, buf, ctypes.byref(sz)):
                return False
            p = buf.value.lower().replace("/", "\\")
            if not (home_low in p and "rustdesk" in os.path.basename(p)):
                return False
        finally:
            k32.CloseHandle(hp)
        cl = _pid_cmdline_win(pid)
        if cl:
            return ("--cm" in cl) and ("--tray" not in cl) and ("--server" not in cl)
        return True
    except Exception:                                        # noqa: BLE001
        pass
    return False


def _cm_log_session_state(cm_log_path, cm_start_ts, last_killed_sig):
    """解析隔离 RustDesk --cm 当前日志，判断远控会话是否已全部断开。
    返回 (state, sig)：state 为 'ended' | 'active' | 'starting'；sig 为 (mtime_ns, size)。
    RustDesk --cm 在主控断开后会记录 `ipc task end` 但隐藏窗常驻进程不退出，需主动识别并清理。"""
    try:
        st = os.stat(cm_log_path)
    except OSError:
        return "starting", None
    sig = (int(st.st_mtime_ns), int(st.st_size))
    if last_killed_sig is not None and sig == last_killed_sig:
        return "starting", sig
    mtime_s = st.st_mtime
    if cm_start_ts > 0 and mtime_s < (cm_start_ts - 0.5):
        return "starting", sig
    try:
        with open(cm_log_path, "rb") as f:
            if st.st_size > 65536:
                f.seek(st.st_size - 65536)
            txt = f.read().decode("utf-8", "ignore")
    except OSError:
        return "starting", sig
    begins = txt.count("ipc task begin")
    ends = txt.count("ipc task end")
    if begins > 0 and ends >= begins:
        return "ended", sig
    if begins > ends:
        return "active", sig
    if "Started ipc_cm server" in txt and cm_start_ts > 0 and (time.time() - cm_start_ts) >= 8.0:
        return "ended", sig
    return "starting", sig


def _pid_alive_win(pid):
    if not pid or sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        hp = k32.OpenProcess(0x1000, False, int(pid))
        if not hp:
            return False
        try:
            code = wintypes.DWORD(0)
            return bool(k32.GetExitCodeProcess(hp, ctypes.byref(code)) and code.value == 259)  # STILL_ACTIVE
        finally:
            k32.CloseHandle(hp)
    except Exception:                                        # noqa: BLE001
        return False


_TRAY_LOCK = None


def _hold_tray_lock():
    """有人连进来时，原版被控服务会自己再起一个托盘（--tray），和工具箱的托盘重复。它靠一把锁保证只有一个，
    先占住，它起来就直接退出，图标不会冒出来。用户自己装的 RustDesk 已经有托盘时锁本来就在，用不着占。"""
    global _TRAY_LOCK
    if sys.platform != "win32" or _TRAY_LOCK:
        return
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = wintypes.HANDLE
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    ctypes.set_last_error(0)
    h = k32.CreateMutexW(None, False, "Local\\RustDesk_tray")
    if h and ctypes.get_last_error() == 183:                 # ERROR_ALREADY_EXISTS：别攥着，不然人家退出后再开会以为还有一个
        k32.CloseHandle(h)
    elif h:
        _TRAY_LOCK = h


def _drop_tray_lock():
    global _TRAY_LOCK
    h, _TRAY_LOCK = _TRAY_LOCK, None
    if h:
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32")
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle(h)


def _kill_our_trays():
    """旧版本留下的托盘进程（只认隔离目录里的那份 rustdesk.exe）。"""
    if sys.platform != "win32":
        return
    try:
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        want, ids, got = os.path.normcase(os.path.abspath(rdesk_base._unpacked_exe())), (wintypes.DWORD * 8192)(), wintypes.DWORD()
        k32.K32EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(got))
        for pid in ids[:got.value // 4]:
            h = k32.OpenProcess(0x1001, False, pid) if pid else None      # QUERY_LIMITED_INFORMATION | TERMINATE
            if not h:
                continue
            try:
                buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) and os.path.normcase(buf.value) == want \
                        and "--tray" in (_pid_cmdline_win(pid) or ""):
                    k32.TerminateProcess(h, 0)
            finally:
                k32.CloseHandle(h)
    except Exception:                                        # noqa: BLE001
        log.debug("清理旧托盘失败", exc_info=True)


def _app_icon(name):
    for d in (os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), getattr(sys, "_MEIPASS", "")):
        p = os.path.join(d, "res", name)
        if d and os.path.isfile(p):
            return p
    return ""


def _kill_stray_hosts():
    """Mac：工具箱崩溃或被强行结束后，被控端会自己留着。它还认旧密码；而且 RustDesk 只许有一个，新起的会马上退出。"""
    if sys.platform != "darwin" or _host_alive():
        return
    try:
        from majing.core import rdesk_hud_mac as mac
        find = lambda: mac.our_pids(mac.ps_text(), "--server")          # noqa: E731
        pids = find()
        for sig in (15, 9):
            for pid in pids:
                try:
                    os.kill(pid, sig)
                except OSError:
                    pass
            end = time.time() + 2
            while pids and time.time() < end:
                time.sleep(0.1)
                pids = find()
            if not pids:
                break
    except Exception as e:                                   # noqa: BLE001
        log.info("清理留下的被控端失败：%s", e)


def _kill_our_cm_pids():
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        for pid in list(rdesk_guard._CM_PIDS):
            hp = k32.OpenProcess(0x0001, False, int(pid))      # PROCESS_TERMINATE
            if hp:
                try:
                    k32.TerminateProcess(hp, 0)
                finally:
                    k32.CloseHandle(hp)
        rdesk_guard._CM_PIDS.clear()
    except Exception:                                        # noqa: BLE001
        pass


def _start_cm_watcher():
    """Windows 被控端守护：隐藏隔离 RustDesk 自动弹出的原生 --cm 窗口，并在检测到有主控连入时
    在屏幕右下角弹出码境工具箱控制悬浮栏（头像 + 用户名 + 计时 + 收回 + 断开），主控断开后自动收起。"""
    global _CM_WATCHER_ON
    if sys.platform != "win32":
        return
    with rdesk_base._LOCK:
        if _CM_WATCHER_ON:
            return
        _CM_WATCHER_ON = True

    def _loop():
        global _CM_WATCHER_ON
        import ctypes
        from ctypes import wintypes
        from majing.core import rdesk_hud
        u = ctypes.windll.user32
        WNDENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u.EnumWindows.argtypes = [WNDENUM, wintypes.LPARAM]
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]

        home_low = os.path.abspath(rdesk_base.home_dir()).lower().replace("/", "\\")
        cm_log_path = os.path.join(rdesk_base.home_dir(), "AppData", "Roaming", "RustDesk", "log", "cm", "rustdesk_rCURRENT.log")
        pid_cache = {}
        cm_start_map = {}
        hud_shown = False
        cm_ended_since = 0.0
        last_killed_sig = None
        cls_buf = ctypes.create_unicode_buffer(128)

        try:
            while _host_alive():
                host_pid = _HOST_PROC.pid if _HOST_PROC is not None else 0
                found_cm = set()

                def _cb(hwnd, _lp):
                    dp = wintypes.DWORD(0)
                    u.GetWindowThreadProcessId(hwnd, ctypes.byref(dp))
                    pid = int(dp.value)
                    if not pid or pid == host_pid:
                        return True
                    is_rd = pid_cache.get(pid)
                    if is_rd is None:
                        is_rd = _pid_is_our_rustdesk(pid, home_low)
                        pid_cache[pid] = is_rd
                    if not is_rd:
                        return True
                    vis = bool(u.IsWindowVisible(hwnd))
                    n = u.GetClassNameW(hwnd, cls_buf, 128)
                    cls = cls_buf.value[:n] if n > 0 else ""
                    # 仅跟踪隔离目录内 --cm 窗口（已在 _pid_is_our_rustdesk 中排除 --tray / --server）
                    if vis or cls == "FLUTTER_RUNNER_WIN32_WINDOW" or pid in rdesk_guard._CM_PIDS:
                        found_cm.add(pid)
                        if vis:
                            ex = u.GetWindowLongPtrW(hwnd, -20)       # GWL_EXSTYLE
                            new_ex = (ex & ~0x00040000) | 0x00000080  # ~WS_EX_APPWINDOW | WS_EX_TOOLWINDOW
                            if new_ex != ex:
                                u.SetWindowLongPtrW(hwnd, -20, new_ex)
                            u.ShowWindow(hwnd, 0)                     # SW_HIDE
                    return True

                try:
                    u.EnumWindows(WNDENUM(_cb), 0)
                except Exception:                            # noqa: BLE001
                    pass

                now_ts = time.time()
                for pid in found_cm:
                    if pid not in rdesk_guard._CM_PIDS:
                        rdesk_guard._CM_PIDS.add(pid)
                        cm_start_map[pid] = _pid_start_ts_win(pid) or now_ts
                for pid in list(rdesk_guard._CM_PIDS):
                    if not _pid_alive_win(pid):
                        rdesk_guard._CM_PIDS.discard(pid)
                        cm_start_map.pop(pid, None)
                        pid_cache.pop(pid, None)
                if len(pid_cache) > 512:                     # 太小的话，进程一多每圈都清空重查，很费 CPU
                    pid_cache.clear()

                # 检测 RustDesk --cm 所有远控会话是否均已断开（主控断开后 --cm 隐藏窗会常驻，需主动终结并收起悬浮窗）
                if rdesk_guard._CM_PIDS:
                    cm_t0 = min((cm_start_map.get(p, 0.0) for p in rdesk_guard._CM_PIDS), default=0.0)
                    cm_st, cm_sig = _cm_log_session_state(cm_log_path, cm_t0, last_killed_sig)
                    if cm_st == "ended":
                        if not cm_ended_since:
                            cm_ended_since = now_ts
                        elif (now_ts - cm_ended_since) >= 0.35:
                            log.info("检测到主控已断开全部远程会话，清理残留 --cm 进程并收起悬浮窗")
                            last_killed_sig = cm_sig
                            cm_ended_since = 0.0
                            for pid in list(rdesk_guard._CM_PIDS):
                                cm_start_map.pop(pid, None)
                                pid_cache.pop(pid, None)
                            _kill_our_cm_pids()
                    else:
                        cm_ended_since = 0.0
                else:
                    cm_ended_since = 0.0

                if rdesk_guard._CM_PIDS:
                    if not hud_shown:
                        hud_shown = True
                        try:
                            rdesk_client.close_all_embedded()
                        except Exception:                    # noqa: BLE001
                            pass
                        try:
                            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001 | 0x00000002)
                        except Exception:                    # noqa: BLE001
                            pass
                        rdesk_hud.show_hud(
                            _LAST_CALLER.get("name") or "码境用户",
                            _LAST_CALLER.get("avatar") or "",
                            on_disconnect=stop_host,
                            avatar_rgb=_LAST_CALLER.get("avatar_rgb"),
                            avatar_size=_LAST_CALLER.get("avatar_size") or 0,
                        )
                elif hud_shown:
                    hud_shown = False
                    rdesk_guard._clear_incoming_state()
                    rdesk_hud.hide_hud()
                    try:
                        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
                    except Exception:                        # noqa: BLE001
                        pass

                time.sleep(0.04 if time.time() < _CM_FAST_UNTIL else 0.14)
        finally:
            rdesk_guard._clear_incoming_state()
            rdesk_hud.hide_hud()
            try:
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            except Exception:                                # noqa: BLE001
                pass
            with rdesk_base._LOCK:
                _CM_WATCHER_ON = False

    threading.Thread(target=_loop, daemon=True, name="rdesk-cm-watch").start()


def prepare_host(caller_public_ip="", rotate_pw=False, caller_lan_ips=None, rev_port=0, rev_token="", caller_name="", caller_avatar="", caller_avatar_rgb=None, caller_avatar_size=0, caller_machine_id="", caller_chain=None, caller_rd_id="", caller_hostname=""):
    """被控端收到已授权主控的桌面连接请求时调用：确保便携宿主运行、写入本次随机密码并返回连接参数。"""
    global _HOST_PROC, _HOST_PW, _CM_FAST_UNTIL
    if sys.platform not in ("win32", "darwin"):
        return {"ok": False, "error": "被控端内置远程桌面目前仅支持 Windows 与 macOS"}
    lb_err = rdesk_guard.check_inbound_loopback(
        caller_machine_id=caller_machine_id,
        caller_chain=caller_chain,
        caller_lan_ips=caller_lan_ips,
        caller_rd_id=caller_rd_id,
    )
    if lb_err is not None:
        log.warning("拦截回环远程桌面请求：caller_mid=%s caller_lans=%s", caller_machine_id, caller_lan_ips)
        return lb_err
    rdesk_guard._record_incoming_state(
        caller_machine_id=caller_machine_id,
        caller_chain=caller_chain,
        caller_lan_ips=caller_lan_ips,
        caller_rd_id=caller_rd_id,
        caller_hostname=caller_hostname,
    )
    if caller_name:
        _LAST_CALLER["name"] = str(caller_name).strip()
    if caller_avatar_rgb and int(caller_avatar_size or 0) > 0:
        _LAST_CALLER["avatar_rgb"] = caller_avatar_rgb
        _LAST_CALLER["avatar_size"] = int(caller_avatar_size)
    elif caller_avatar is not None and str(caller_avatar).strip():
        _LAST_CALLER["avatar"] = str(caller_avatar).strip()
        _LAST_CALLER["avatar_rgb"] = None
        _LAST_CALLER["avatar_size"] = 0
    elif caller_name:
        _LAST_CALLER["avatar"] = ""
        _LAST_CALLER["avatar_rgb"] = None
        _LAST_CALLER["avatar_size"] = 0
    _CM_FAST_UNTIL = time.time() + 18.0
    if sys.platform == "win32" and rdesk_guard._CM_PIDS:
        try:
            from majing.core import rdesk_hud
            rdesk_hud.show_hud(
                _LAST_CALLER.get("name") or "码境用户",
                _LAST_CALLER.get("avatar") or "",
                on_disconnect=stop_host,
                avatar_rgb=_LAST_CALLER.get("avatar_rgb"),
                avatar_size=_LAST_CALLER.get("avatar_size") or 0,
            )
        except Exception:                                    # noqa: BLE001
            pass
    with rdesk_base._LOCK:
        exe = rdesk_setup.ensure_binary()
        srv = rdesk_net.resolve_server_ip()
        probe = rdesk_net.network_probe()
        # 如果已提权且 TUN 开启，静默帮被控端也加上中控 + 主控公网 IP 的绕过路由（进一步提高公网 P2P 成功率）
        if probe["tun_active"] and rdesk_net.is_admin():
            rdesk_net.apply_tun_bypass([caller_public_ip] if caller_public_ip else [], prompt_uac=False)
            probe = rdesk_net.network_probe()

        if rotate_pw or not _HOST_PW:
            _HOST_PW = secrets.token_urlsafe(14).replace("-", "a").replace("_", "b")

        rd_id = rdesk_setup.get_rd_id()
        if not rd_id:
            return {"ok": False, "error": "无法获取本机远程桌面 ID"}

        # 始终使用纯便携零管理员宿主（已取消系统服务模式，不碰用户原有 RustDesk）
        need_restart = rotate_pw and _host_alive()
        if need_restart:
            stop_host(keep_pw=True)
        rdesk_setup.write_config(server_ip=srv, permanent_password=_HOST_PW)
        if not _host_alive():
            log.info("启动便携零管理员远程桌面宿主（ID=%s, server=%s）", rd_id, srv)
            pop_kw = dict(
                env=rdesk_base.rd_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if sys.platform == "win32":
                pop_kw["creationflags"] = rdesk_base.NOWIN | rdesk_base.NEW_PGROUP
            else:
                pop_kw["start_new_session"] = True
            _hold_tray_lock()
            _kill_our_trays()
            _kill_stray_hosts()
            _HOST_PROC = subprocess.Popen([exe, "--server"], **pop_kw)
            # 等待直连监听端口就绪并完成 hbbs 注册
            deadline = time.time() + (9.5 if sys.platform == "darwin" else 6.0)
            while time.time() < deadline:
                if not _host_alive():
                    break
                if _port_open_local(rdesk_base.DIRECT_PORT):
                    time.sleep(0.5 if sys.platform == "darwin" else 0.15)
                    break
                time.sleep(0.05)
        if not _host_alive():
            return {"ok": False, "error": "便携远程桌面进程未能正常启动"}
        if sys.platform == "win32":
            _start_cm_watcher()
        elif sys.platform == "darwin":
            try:
                from majing.core import rdesk_hud
                rdesk_hud.show_hud(
                    _LAST_CALLER.get("name") or "码境用户",
                    _LAST_CALLER.get("avatar") or "",
                    avatar_rgb=_LAST_CALLER.get("avatar_rgb"),
                    avatar_size=_LAST_CALLER.get("avatar_size") or 0,
                    on_disconnect=stop_host,
                )
            except Exception as e:                           # noqa: BLE001
                log.warning("Mac 被控悬浮窗没开起来：%s", e)

        rev_started = False
        if caller_lan_ips and rev_port and rev_token:
            rev_started = rdesk_bridge.start_rev_connector(caller_lan_ips, rev_port, rev_token, rdesk_base.DIRECT_PORT)

        from majing.core import sshserver
        lan_ips = sshserver.local_ips() if len(str(rev_token or "")) == revpeer.SEC else []      # 旧版主控拿到内网地址会明文直连 21118，不给它
        pub_ip = rdesk_net.detect_public_ip()
        res = {
            "ok": True,
            "hud": True,
            "agent_ver": rdesk_base.AGENT_VERSION,
            "machine_id": rdesk_guard.local_machine_id(),
            "hostname": (socket.gethostname() or "").strip().lower(),
            "rd_id": rd_id,
            "rd_pw": _HOST_PW,
            "lan_ips": lan_ips,
            "direct_port": rdesk_base.DIRECT_PORT,
            "public_ip": pub_ip,
            "server_ip": srv,
            "rev_started": rev_started,
            "enc_port": rdesk_bridge.open_enc_port(rev_token),
            "tun_active": probe["tun_active"],
            "tun_bypassed": probe["server_bypassed"],
        }
        if sys.platform == "darwin":
            res["mac_perms"] = rdesk_mac.mac_permissions()
            res["mac_hud"] = True
        return res


def stop_host(keep_pw=False):
    """停止便携远程桌面宿主并清空临时密码（关闭共享 / 撤销授权 / 退出工具箱时调用）。"""
    global _HOST_PROC, _HOST_PW
    rdesk_guard._clear_incoming_state()
    if not keep_pw:
        rdesk_bridge.close_enc_port()
    if sys.platform in ("win32", "darwin"):
        try:
            from majing.core import rdesk_hud
            rdesk_hud.hide_hud()
        except Exception:                                    # noqa: BLE001
            pass
    with rdesk_base._LOCK:
        p = _HOST_PROC
        _HOST_PROC = None
        if not keep_pw:
            _HOST_PW = ""
        if p is not None and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=2.5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        _kill_our_cm_pids()
        _drop_tray_lock()
        # 清空隔离 RustDesk.toml 里的密码，防止关闭后还能直连
        if not keep_pw and os.path.isdir(rdesk_base._cfg_dir()):
            try:
                rdesk_setup.write_config(permanent_password="")
            except Exception:
                pass


def host_status():
    """给界面展示的远程桌面状态摘要（不触发 UAC、不启动进程）。"""
    probe = rdesk_net.network_probe()
    res = {
        "available": rdesk_base.available(),
        "host_running": _host_alive(),
        "tun_active": probe.get("tun_active", False),
        "tun_bypassed": probe.get("server_bypassed", True),
        "phys_alias": probe.get("phys_alias", ""),
        "server": rdesk_base.SERVER_DOMAIN,
        "version": rdesk_base.RUSTDESK_VER,
    }
    if sys.platform == "darwin":
        res["mac_perms"] = rdesk_mac.mac_permissions()
    return res
