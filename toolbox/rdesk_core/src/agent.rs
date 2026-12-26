//! Lightweight Windows remote desktop agent (`majing_rdesk_core.exe --agent`).
//!
//! Runs inside the remote Windows user's interactive desktop session (Session 1) without needing
//! the full MajingToolbox GUI app installed:
//!   - Local loopback HTTP control RPC (`127.0.0.1:<ephemeral>`, token-authenticated via `agent.json`)
//!   - Isolated portable RustDesk 1.5.5 server lifecycle (zero touch to user's own RustDesk config)
//!   - Native Win32 `--cm` popup suppressor + 码境右下角控制悬浮栏 (`hud.rs`, offline avatar support)
//!   - Built-in async Reverse LAN Bridge (`rev_connector`) for 60–100+ Mbps cross-router campus LAN
//!   - Automatic screen keep-awake during active sessions + 60s idle auto-stop & password wipe

pub const AGENT_VERSION: &str = "1.1.4";

/// 给 --hud-demo 用：和代理一样设成每显示器 DPI 感知（否则悬浮窗按 1 倍画）
pub fn init_process_for_demo() {
    #[cfg(windows)]
    win_agent::init_windows_process();
}

#[cfg(windows)]
pub use win_agent::rev_demo;

#[cfg(windows)]
mod win_agent {
    use super::AGENT_VERSION;
    use crate::hud;
    use anyhow::{anyhow, Result};
    use base64::Engine as _;
    use rand::Rng;
    use serde::Deserialize;
    use serde_json::json;
    use sha2::{Digest, Sha256};
    use std::{
        collections::{HashMap, HashSet},
        env,
        ffi::c_void,
        fs,
        net::{Ipv4Addr, SocketAddr, TcpStream as StdTcpStream},
        os::windows::process::CommandExt,
        path::{Path, PathBuf},
        process::{Child, Command, Stdio},
        sync::{
            atomic::{AtomicBool, Ordering},
            Arc, Mutex,
        },
        time::{Duration, Instant, SystemTime, UNIX_EPOCH},
    };
    use tokio::{
        io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt},
        net::{TcpListener, TcpStream},
        time::timeout,
    };
    use tokio_rustls::rustls::{
        self,
        client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier},
        pki_types::{CertificateDer, ServerName, UnixTime},
    };

    const DIRECT_PORT: u16 = 21118;
    const REV_IDLE: Duration = Duration::from_secs(12);
    const RELAY_PORT: u16 = 21117;
    const REND_PORT: u16 = 21116;
    const RUSTDESK_VER: &str = "1.5.5";
    const RUSTDESK_INSTALLER_NAME: &str = "rustdesk-1.5.5-x86_64.exe";
    const DEFAULT_SERVER_IP: &str = "82.157.113.47";
    const DEFAULT_SERVER_KEY: &str = "";      // 公钥不进仓库：主控每次准备桌面时会带过来（server_key）

    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
    const ES_CONTINUOUS: u32 = 0x8000_0000;
    const ES_SYSTEM_REQUIRED: u32 = 0x0000_0001;
    const ES_DISPLAY_REQUIRED: u32 = 0x0000_0002;
    const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;
    const PROCESS_TERMINATE: u32 = 0x0001;
    const STILL_ACTIVE: u32 = 259;
    const TH32CS_SNAPPROCESS: u32 = 0x0000_0002;

    type HWND = *mut c_void;
    type HANDLE = *mut c_void;
    type HINSTANCE = *mut c_void;
    type EnumWindowsProc = unsafe extern "system" fn(HWND, isize) -> i32;

    #[repr(C)]
    struct PROCESSENTRY32W {
        dw_size: u32,
        cnt_usage: u32,
        th32_process_id: u32,
        th32_default_heap_id: usize,
        th32_module_id: u32,
        cnt_threads: u32,
        th32_parent_process_id: u32,
        pc_pri_class_base: i32,
        dw_flags: u32,
        sz_exe_file: [u16; 260],
    }

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct MibIpAddrRow {
        dw_addr: u32,
        dw_index: u32,
        dw_mask: u32,
        dw_bcast_addr: u32,
        dw_reasm_size: u32,
        unused1: u16,
        w_type: u16,
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn GetConsoleWindow() -> HWND;
        fn FreeConsole() -> i32;
        fn GetModuleHandleW(name: *const u16) -> HINSTANCE;
        fn GetProcAddress(module: HINSTANCE, name: *const u8) -> *const c_void;
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> HANDLE;
        fn CloseHandle(h: HANDLE) -> i32;
        fn TerminateProcess(h: HANDLE, code: u32) -> i32;
        fn GetExitCodeProcess(h: HANDLE, code: *mut u32) -> i32;
        fn GetProcessTimes(
            h: HANDLE,
            creation: *mut u64,
            exit: *mut u64,
            kernel: *mut u64,
            user: *mut u64,
        ) -> i32;
        fn QueryFullProcessImageNameW(
            h: HANDLE,
            flags: u32,
            buf: *mut u16,
            size: *mut u32,
        ) -> i32;
        fn CreateToolhelp32Snapshot(flags: u32, pid: u32) -> HANDLE;
        fn Process32FirstW(snap: HANDLE, entry: *mut PROCESSENTRY32W) -> i32;
        fn Process32NextW(snap: HANDLE, entry: *mut PROCESSENTRY32W) -> i32;
        fn SetThreadExecutionState(flags: u32) -> u32;
    }

    #[link(name = "user32")]
    extern "system" {
        fn ShowWindow(hwnd: HWND, cmd: i32) -> i32;
        fn IsWindowVisible(hwnd: HWND) -> i32;
        fn EnumWindows(cb: EnumWindowsProc, lparam: isize) -> i32;
        fn GetWindowThreadProcessId(hwnd: HWND, pid: *mut u32) -> u32;
        fn GetClassNameW(hwnd: HWND, buf: *mut u16, max: i32) -> i32;
        fn GetWindowLongPtrW(hwnd: HWND, idx: i32) -> isize;
        fn SetWindowLongPtrW(hwnd: HWND, idx: i32, val: isize) -> isize;
    }

    #[link(name = "ntdll")]
    extern "system" {
        fn NtQueryInformationProcess(
            proc_handle: HANDLE,
            info_class: u32,
            info: *mut c_void,
            info_len: u32,
            ret_len: *mut u32,
        ) -> i32;
    }

    #[repr(C)]
    struct UnicodeString {
        length: u16,
        max_length: u16,
        buffer: *const u16,
    }

    /// Read process command line via ntdll!NtQueryInformationProcess(ProcessCommandLineInformation = 60).
    fn process_cmdline_lower(pid: u32) -> Option<String> {
        if pid == 0 {
            return None;
        }
        unsafe {
            let hp = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
            if hp.is_null() {
                return None;
            }
            let mut buf = vec![0u8; 4096];
            let mut ret_len: u32 = 0;
            let status = NtQueryInformationProcess(
                hp,
                60, // ProcessCommandLineInformation
                buf.as_mut_ptr() as *mut c_void,
                buf.len() as u32,
                &mut ret_len,
            );
            CloseHandle(hp);
            if status != 0 || (ret_len as usize) < std::mem::size_of::<UnicodeString>() {
                return None;
            }
            let us = &*(buf.as_ptr() as *const UnicodeString);
            if us.buffer.is_null() || us.length == 0 {
                return None;
            }
            let slice = std::slice::from_raw_parts(us.buffer, (us.length / 2) as usize);
            Some(String::from_utf16_lossy(slice).to_lowercase())
        }
    }

    #[link(name = "iphlpapi")]
    extern "system" {
        fn GetIpAddrTable(table: *mut u8, size: *mut u32, order: i32) -> u32;
    }

    fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

    pub(super) fn init_windows_process() {
        unsafe {
            let cw = GetConsoleWindow();
            if !cw.is_null() {
                ShowWindow(cw, 0);
            }
            let _ = FreeConsole();
            // Enable Per-Monitor-V2 DPI awareness for razor-sharp HiDPI HUD rendering
            let u32_mod = GetModuleHandleW(wide("user32.dll").as_ptr());
            if !u32_mod.is_null() {
                let fp = GetProcAddress(u32_mod, b"SetProcessDpiAwarenessContext\0".as_ptr());
                if !fp.is_null() {
                    let func: unsafe extern "system" fn(isize) -> i32 = std::mem::transmute(fp);
                    let _ = func(-4); // DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
                }
            }
        }
    }

    fn set_keep_awake(on: bool) {
        unsafe {
            let flags = if on {
                ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED
            } else {
                ES_CONTINUOUS
            };
            SetThreadExecutionState(flags);
        }
    }

    fn local_appdata() -> PathBuf {
        env::var_os("LOCALAPPDATA")
            .map(PathBuf::from)
            .unwrap_or_else(|| {
                env::var_os("USERPROFILE")
                    .map(|p| PathBuf::from(p).join("AppData").join("Local"))
                    .unwrap_or_else(|| PathBuf::from("."))
            })
    }

    fn agent_dir() -> PathBuf {
        let d = local_appdata().join("MajingRdeskAgent");
        let _ = fs::create_dir_all(&d);
        d
    }

    fn agent_json_path() -> PathBuf {
        agent_dir().join("agent.json")
    }

    fn rd_home_dir() -> PathBuf {
        let d = agent_dir().join("rd_home");
        let _ = fs::create_dir_all(&d);
        d
    }

    fn rd_cfg_dir() -> PathBuf {
        let d = rd_home_dir().join("AppData").join("Roaming").join("RustDesk").join("config");
        let _ = fs::create_dir_all(&d);
        d
    }

    fn rd_unpacked_exe() -> PathBuf {
        rd_home_dir()
            .join("AppData")
            .join("Local")
            .join("rustdesk")
            .join("rustdesk.exe")
    }

    fn rd_ver_marker() -> PathBuf {
        rd_home_dir().join(".rdesk_ver")
    }

    fn rd_installer_exe() -> PathBuf {
        agent_dir().join(RUSTDESK_INSTALLER_NAME)
    }

    fn rd_env() -> HashMap<String, String> {
        let h = rd_home_dir();
        let appdata = h.join("AppData").join("Roaming");
        let local = h.join("AppData").join("Local");
        let _ = fs::create_dir_all(&appdata);
        let _ = fs::create_dir_all(&local);
        let mut m: HashMap<String, String> = env::vars()
            .filter(|(k, _)| !k.starts_with("_PYI") && k != "_MEIPASS2")
            .collect();
        m.insert("USERPROFILE".into(), h.to_string_lossy().into_owned());
        m.insert("APPDATA".into(), appdata.to_string_lossy().into_owned());
        m.insert("LOCALAPPDATA".into(), local.to_string_lossy().into_owned());
        m
    }

    fn copy_dir_recursive(src: &Path, dst: &Path) -> Result<()> {
        fs::create_dir_all(dst)?;
        for entry in fs::read_dir(src)? {
            let entry = entry?;
            let ty = entry.file_type()?;
            let to = dst.join(entry.file_name());
            if ty.is_dir() {
                copy_dir_recursive(&entry.path(), &to)?;
            } else if ty.is_file() {
                fs::copy(entry.path(), to)?;
            }
        }
        Ok(())
    }

    fn process_image_lower(pid: u32) -> Option<String> {
        if pid == 0 {
            return None;
        }
        unsafe {
            let hp = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
            if hp.is_null() {
                return None;
            }
            let mut buf = [0u16; 512];
            let mut sz = buf.len() as u32;
            let ok = QueryFullProcessImageNameW(hp, 0, buf.as_mut_ptr(), &mut sz);
            CloseHandle(hp);
            if ok != 0 && sz > 0 {
                Some(
                    String::from_utf16_lossy(&buf[..sz as usize])
                        .to_lowercase()
                        .replace('/', "\\"),
                )
            } else {
                None
            }
        }
    }

    fn pid_alive(pid: u32) -> bool {
        if pid == 0 {
            return false;
        }
        unsafe {
            let hp = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
            if hp.is_null() {
                return false;
            }
            let mut code: u32 = 0;
            let ok = GetExitCodeProcess(hp, &mut code);
            CloseHandle(hp);
            ok != 0 && code == STILL_ACTIVE
        }
    }

    fn terminate_pid(pid: u32) {
        if pid == 0 {
            return;
        }
        unsafe {
            let hp = OpenProcess(PROCESS_TERMINATE, 0, pid);
            if !hp.is_null() {
                TerminateProcess(hp, 0);
                CloseHandle(hp);
            }
        }
    }

    /// Terminate any stale isolated rustdesk processes under MajingToolbox\rustdesk_home or our rd_home
    /// so they never block port 21118 (never touches user's own C:\Program Files\RustDesk).
    fn kill_stale_isolated_rustdesk(keep_pid: Option<u32>) {
        unsafe {
            let snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
            if snap.is_null() || snap == (-1isize) as HANDLE {
                return;
            }
            let mut pe: PROCESSENTRY32W = std::mem::zeroed();
            pe.dw_size = std::mem::size_of::<PROCESSENTRY32W>() as u32;
            if Process32FirstW(snap, &mut pe) != 0 {
                loop {
                    let pid = pe.th32_process_id;
                    if Some(pid) != keep_pid {
                        if let Some(path) = process_image_lower(pid) {
                            let is_rd = path.ends_with("\\rustdesk.exe");
                            let is_isolated = path.contains("\\majingrdeskagent\\rd_home\\")
                                || path.contains("\\majingtoolbox\\rustdesk_home\\");
                            if is_rd && is_isolated {
                                terminate_pid(pid);
                            }
                        }
                    }
                    if Process32NextW(snap, &mut pe) == 0 {
                        break;
                    }
                }
            }
            CloseHandle(snap);
        }
    }

    fn port_open_local(port: u16) -> bool {
        StdTcpStream::connect_timeout(
            &SocketAddr::from(([127, 0, 0, 1], port)),
            Duration::from_millis(200),
        )
        .is_ok()
    }

    fn is_fake_ip(ip: Ipv4Addr) -> bool {
        let o = ip.octets();
        o[0] == 198 && (o[1] == 18 || o[1] == 19)
    }

    fn is_valid_public_ip(s: &str) -> bool {
        let Ok(ip) = s.trim().parse::<Ipv4Addr>() else {
            return false;
        };
        !(ip.is_private()
            || ip.is_loopback()
            || ip.is_link_local()
            || ip.is_multicast()
            || ip.is_unspecified()
            || ip.is_broadcast()
            || is_fake_ip(ip))
    }

    fn local_lan_ips() -> Vec<String> {
        let mut out = Vec::new();
        unsafe {
            let mut sz: u32 = 0;
            GetIpAddrTable(std::ptr::null_mut(), &mut sz, 0);
            if sz < 4 || sz > 256 * 1024 {
                return out;
            }
            let mut buf = vec![0u8; sz as usize];
            if GetIpAddrTable(buf.as_mut_ptr(), &mut sz, 0) != 0 {
                return out;
            }
            let count = u32::from_ne_bytes([buf[0], buf[1], buf[2], buf[3]]) as usize;
            let row_sz = std::mem::size_of::<MibIpAddrRow>();
            for i in 0..count {
                let off = 4 + i * row_sz;
                if off + row_sz > buf.len() {
                    break;
                }
                let row: MibIpAddrRow =
                    std::ptr::read_unaligned(buf.as_ptr().add(off) as *const MibIpAddrRow);
                let ip = Ipv4Addr::from(row.dw_addr.to_ne_bytes());
                let o = ip.octets();
                if ip.is_loopback()
                    || ip.is_link_local()
                    || ip.is_unspecified()
                    || is_fake_ip(ip)
                    || (o[0] == 172 && o[1] == 17)
                {
                    continue;
                }
                if ip.is_private() {
                    let s = ip.to_string();
                    if !out.contains(&s) {
                        out.push(s);
                    }
                }
            }
        }
        // Prefer campus/LAN 10.x and 192.168.x before 172.x (which are often WSL/Hyper-V virtual NICs)
        out.sort_by_key(|s| {
            if s.starts_with("10.") {
                0
            } else if s.starts_with("192.168.") {
                1
            } else {
                2
            }
        });
        out
    }

    async fn detect_public_ip(server_ip: &str) -> String {
        let addr = format!("{server_ip}:{RELAY_PORT}");
        let res = timeout(Duration::from_millis(1500), async {
            let mut s = TcpStream::connect(&addr).await?;
            let req = format!(
                "GET /myip HTTP/1.1\r\nHost: {server_ip}\r\nUser-Agent: MajingRdeskAgent\r\nConnection: close\r\n\r\n"
            );
            s.write_all(req.as_bytes()).await?;
            let mut buf = Vec::with_capacity(512);
            let _ = s.read_to_end(&mut buf).await;
            let text = String::from_utf8_lossy(&buf);
            if let Some((_, body)) = text.split_once("\r\n\r\n") {
                let ip = body.trim().to_string();
                if is_valid_public_ip(&ip) {
                    return Ok::<String, anyhow::Error>(ip);
                }
            }
            Ok(String::new())
        })
        .await;
        match res {
            Ok(Ok(ip)) => ip,
            _ => String::new(),
        }
    }

    fn const_eq(a: &str, b: &str) -> bool {
        let ab = a.as_bytes();
        let bb = b.as_bytes();
        if ab.len() != bb.len() {
            return false;
        }
        let mut diff = 0u8;
        for (x, y) in ab.iter().zip(bb.iter()) {
            diff |= x ^ y;
        }
        diff == 0
    }

    struct AgentState {
        host_proc: Option<Child>,
        host_pw: String,
        host_id: String,
        server_ip: String,
        server_key: String,
        pub_ip: String,
        pub_ts: Option<Instant>,
        caller_name: String,
        caller_avatar_bgra: Option<Vec<u8>>,
        caller_avatar_size: i32,
        cm_pids: HashSet<u32>,
        fast_until: Instant,
        last_prep_at: Instant,
        watcher_on: bool,
    }

    impl AgentState {
        fn new() -> Self {
            Self {
                host_proc: None,
                host_pw: String::new(),
                host_id: String::new(),
                server_ip: DEFAULT_SERVER_IP.to_string(),
                server_key: DEFAULT_SERVER_KEY.to_string(),
                pub_ip: String::new(),
                pub_ts: None,
                caller_name: "码境用户".to_string(),
                caller_avatar_bgra: None,
                caller_avatar_size: 0,
                cm_pids: HashSet::new(),
                fast_until: Instant::now(),
                last_prep_at: Instant::now(),
                watcher_on: false,
            }
        }

        fn host_alive(&mut self) -> bool {
            if let Some(ref mut ch) = self.host_proc {
                match ch.try_wait() {
                    Ok(None) => return true,
                    _ => {
                        self.host_proc = None;
                    }
                }
            }
            false
        }

        fn host_pid(&mut self) -> u32 {
            if self.host_alive() {
                self.host_proc.as_ref().map(|c| c.id()).unwrap_or(0)
            } else {
                0
            }
        }
    }

    fn ensure_rd_binary() -> Result<PathBuf> {
        let exe = rd_unpacked_exe();
        let marker = rd_ver_marker();
        let have_ver = fs::read_to_string(&marker).unwrap_or_default();
        if exe.is_file() && have_ver.trim() == RUSTDESK_VER {
            return Ok(exe);
        }

        // 1) Reuse already-unpacked MajingToolbox isolated RustDesk v1.5.5 locally (0 bytes transfer!)
        let tb_rd_dir = local_appdata()
            .join("MajingToolbox")
            .join("rustdesk_home")
            .join("AppData")
            .join("Local")
            .join("rustdesk");
        let tb_rd_exe = tb_rd_dir.join("rustdesk.exe");
        let tb_ver = fs::read_to_string(
            local_appdata()
                .join("MajingToolbox")
                .join("rustdesk_home")
                .join(".rdesk_ver"),
        )
        .unwrap_or_default();
        if tb_rd_exe.is_file() && (tb_ver.trim() == RUSTDESK_VER || !rd_installer_exe().is_file()) {
            let dst_dir = exe.parent().unwrap();
            let _ = copy_dir_recursive(&tb_rd_dir, dst_dir);
            if exe.is_file() {
                let _ = fs::write(&marker, RUSTDESK_VER);
                return Ok(exe);
            }
        }

        // 2) Self-unpack bundled portable installer into our isolated rd_home
        let inst = rd_installer_exe();
        if !inst.is_file() {
            if exe.is_file() {
                return Ok(exe);
            }
            return Err(anyhow!(
                "未找到远程桌面内核文件（{}）",
                RUSTDESK_INSTALLER_NAME
            ));
        }

        let _ = Command::new(&inst)
            .arg("--get-id")
            .envs(rd_env())
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .output();

        if !exe.is_file() {
            if let Some(p) = exe.parent() {
                let _ = fs::create_dir_all(p);
            }
            fs::copy(&inst, &exe)?;
        }
        let _ = fs::write(&marker, RUSTDESK_VER);
        Ok(exe)
    }

    fn read_rd_id(exe: &Path) -> String {
        // Fast path: read id = '...' directly from RustDesk.toml (~0.1ms, avoids spawning rustdesk.exe --get-id)
        let cfg1 = rd_cfg_dir().join("RustDesk.toml");
        if let Ok(txt) = fs::read_to_string(&cfg1) {
            for line in txt.lines() {
                let t = line.trim();
                if let Some(rest) = t.strip_prefix("id") {
                    let rest = rest.trim();
                    if let Some(val) = rest.strip_prefix('=') {
                        let clean = val.trim().trim_matches('\'').trim_matches('"');
                        if clean.len() >= 6 && clean.chars().all(|c| c.is_ascii_digit()) {
                            return clean.to_string();
                        }
                    }
                }
            }
        }
        if let Ok(out) = Command::new(exe)
            .arg("--get-id")
            .envs(rd_env())
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .output()
        {
            let txt = String::from_utf8_lossy(&out.stdout);
            for line in txt.lines() {
                let s = line.trim();
                if s.len() >= 6 && s.chars().all(|c| c.is_ascii_digit()) {
                    return s.to_string();
                }
            }
        }
        String::new()
    }

    fn write_rd_config(server_ip: &str, server_key: &str, password: Option<&str>, lan_ip: &str) {
        let cdir = rd_cfg_dir();
        let cfg2_path = cdir.join("RustDesk2.toml");
        let mut nat_type = "1".to_string();
        if let Ok(old) = fs::read_to_string(&cfg2_path) {
            for line in old.lines() {
                let t = line.trim();
                if let Some(rest) = t.strip_prefix("nat_type") {
                    if let Some(val) = rest.trim().strip_prefix('=') {
                        let digits: String =
                            val.trim().chars().take_while(|c| c.is_ascii_digit()).collect();
                        if !digits.is_empty() {
                            nat_type = digits;
                        }
                    }
                }
            }
        }

        let mut opts = vec![
            format!("custom-rendezvous-server = '{server_ip}'"),
            format!("relay-server = '{server_ip}:{RELAY_PORT}'"),
            format!("key = '{server_key}'"),
            "direct-server = 'Y'".to_string(),
            "enable-lan-discovery = 'N'".to_string(),
            "verification-method = 'use-permanent-password'".to_string(),
        ];
        if !lan_ip.is_empty() {
            opts.push(format!("local-ip-addr = '{lan_ip}'"));
        }
        let cfg2 = format!(
            "rendezvous_server = '{server_ip}:{REND_PORT}'\nnat_type = {nat_type}\nserial = 0\n\n[options]\n{}\n",
            opts.join("\n")
        );
        let _ = fs::write(&cfg2_path, cfg2);

        if let Some(pw) = password {
            let escaped = pw.replace('\'', "");
            let cfg1_path = cdir.join("RustDesk.toml");
            let new_line = format!("password = '{escaped}'");
            if let Ok(old) = fs::read_to_string(&cfg1_path) {
                let mut found = false;
                let mut lines: Vec<String> = old
                    .lines()
                    .map(|l| {
                        let t = l.trim_start();
                        if !found && t.starts_with("password") && t[8..].trim_start().starts_with('=') {
                            found = true;
                            new_line.clone()
                        } else {
                            l.to_string()
                        }
                    })
                    .collect();
                if !found {
                    lines.insert(0, new_line);
                }
                let _ = fs::write(&cfg1_path, lines.join("\n") + "\n");
            } else {
                let _ = fs::write(&cfg1_path, format!("{new_line}\nsalt = ''\n"));
            }
        }
    }

    fn stop_host(state: &Arc<Mutex<AgentState>>, keep_pw: bool) {
        hud::hide_hud();
        set_keep_awake(false);
        let (proc_opt, cm_pids, srv_ip, srv_key) = {
            let mut st = state.lock().unwrap();
            let p = st.host_proc.take();
            if !keep_pw {
                st.host_pw.clear();
            }
            let cms: Vec<u32> = st.cm_pids.drain().collect();
            (p, cms, st.server_ip.clone(), st.server_key.clone())
        };
        if let Some(mut ch) = proc_opt {
            let _ = ch.kill();
            let _ = ch.wait();
        }
        for pid in cm_pids {
            terminate_pid(pid);
        }
        kill_stale_isolated_rustdesk(None);
        if !keep_pw {
            write_rd_config(&srv_ip, &srv_key, Some(""), "");
        }
    }

    struct EnumCtx {
        host_pid: u32,
        home_low: String,
        pid_cache: HashMap<u32, bool>,
        known_cm: HashSet<u32>,
        found_cm: HashSet<u32>,
    }

    unsafe extern "system" fn enum_cm_cb(hwnd: HWND, lparam: isize) -> i32 {
        let ctx = &mut *(lparam as *mut EnumCtx);
        let mut pid: u32 = 0;
        GetWindowThreadProcessId(hwnd, &mut pid);
        if pid == 0 || pid == ctx.host_pid {
            return 1;
        }
        let is_cm = *ctx.pid_cache.entry(pid).or_insert_with(|| {
            let is_rd = process_image_lower(pid)
                .map(|p| p.contains(&ctx.home_low) && p.ends_with("\\rustdesk.exe"))
                .unwrap_or(false);
            if !is_rd {
                return false;
            }
            // Prefer exact command-line check: only `--cm` is a live remote session window; exclude `--tray` / `--server`
            if let Some(cl) = process_cmdline_lower(pid) {
                return cl.contains("--cm") && !cl.contains("--tray");
            }
            true
        });
        if !is_cm {
            return 1;
        }
        let vis = IsWindowVisible(hwnd) != 0;
        let mut cls_buf = [0u16; 128];
        let n = GetClassNameW(hwnd, cls_buf.as_mut_ptr(), 128);
        let cls = if n > 0 {
            String::from_utf16_lossy(&cls_buf[..n as usize])
        } else {
            String::new()
        };
        if vis || cls == "FLUTTER_RUNNER_WIN32_WINDOW" || ctx.known_cm.contains(&pid) {
            ctx.found_cm.insert(pid);
            if vis {
                let ex = GetWindowLongPtrW(hwnd, -20); // GWL_EXSTYLE
                let new_ex = (ex & !0x0004_0000) | 0x0000_0080; // ~WS_EX_APPWINDOW | WS_EX_TOOLWINDOW
                if new_ex != ex {
                    SetWindowLongPtrW(hwnd, -20, new_ex);
                }
                ShowWindow(hwnd, 0); // SW_HIDE
            }
        }
        1
    }

    fn pid_start_unix(pid: u32) -> f64 {
        if pid == 0 {
            return 0.0;
        }
        unsafe {
            let hp = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
            if hp.is_null() {
                return 0.0;
            }
            let (mut c_ft, mut e_ft, mut k_ft, mut u_ft) = (0u64, 0u64, 0u64, 0u64);
            let ok = GetProcessTimes(hp, &mut c_ft, &mut e_ft, &mut k_ft, &mut u_ft) != 0;
            CloseHandle(hp);
            if ok && c_ft > 116_444_736_000_000_000 {
                return ((c_ft - 116_444_736_000_000_000) as f64) / 1e7;
            }
        }
        0.0
    }

    #[derive(Clone, Copy, PartialEq, Eq)]
    enum CmLogState {
        Starting,
        Active,
        Ended,
    }

    fn cm_log_session_state(
        cm_log: &Path,
        cm_start_ts: f64,
        last_killed_sig: Option<(u128, u64)>,
    ) -> (CmLogState, Option<(u128, u64)>) {
        let meta = match fs::metadata(cm_log) {
            Ok(m) => m,
            Err(_) => return (CmLogState::Starting, None),
        };
        let mtime_dur = meta
            .modified()
            .ok()
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
            .unwrap_or(Duration::ZERO);
        let sig = (mtime_dur.as_nanos(), meta.len());
        if last_killed_sig == Some(sig) {
            return (CmLogState::Starting, Some(sig));
        }
        let mtime_s = mtime_dur.as_secs_f64();
        if cm_start_ts > 0.0 && mtime_s < (cm_start_ts - 0.5) {
            return (CmLogState::Starting, Some(sig));
        }
        let raw = match fs::read(cm_log) {
            Ok(b) => b,
            Err(_) => return (CmLogState::Starting, Some(sig)),
        };
        let slice = if raw.len() > 65536 {
            &raw[raw.len() - 65536..]
        } else {
            &raw[..]
        };
        let txt = String::from_utf8_lossy(slice);
        let begins = txt.matches("ipc task begin").count();
        let ends = txt.matches("ipc task end").count();
        if begins > 0 && ends >= begins {
            return (CmLogState::Ended, Some(sig));
        }
        if begins > ends {
            return (CmLogState::Active, Some(sig));
        }
        let now_s = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs_f64())
            .unwrap_or(0.0);
        if txt.contains("Started ipc_cm server") && cm_start_ts > 0.0 && (now_s - cm_start_ts) >= 8.0
        {
            return (CmLogState::Ended, Some(sig));
        }
        (CmLogState::Starting, Some(sig))
    }

    fn ensure_cm_watcher(state: Arc<Mutex<AgentState>>) {
        {
            let mut st = state.lock().unwrap();
            if st.watcher_on {
                return;
            }
            st.watcher_on = true;
        }
        std::thread::Builder::new()
            .name("majing-cm-watcher".into())
            .spawn(move || {
                let home_low = rd_home_dir().to_string_lossy().to_lowercase().replace('/', "\\");
                let cm_log_path = rd_home_dir()
                    .join("AppData")
                    .join("Roaming")
                    .join("RustDesk")
                    .join("log")
                    .join("cm")
                    .join("rustdesk_rCURRENT.log");
                let mut pid_cache: HashMap<u32, bool> = HashMap::new();
                let mut cm_start_map: HashMap<u32, f64> = HashMap::new();
                let mut hud_shown = false;
                let mut ever_connected = false;
                let mut empty_since: Option<Instant> = None;
                let mut cm_ended_since: Option<Instant> = None;
                let mut last_killed_sig: Option<(u128, u64)> = None;

                loop {
                    let (host_pid, known_cm, fast_until, last_prep, caller_name, avatar_bgra, avatar_sz) = {
                        let mut st = state.lock().unwrap();
                        let hpid = st.host_pid();
                        if hpid == 0 {
                            st.watcher_on = false;
                            break;
                        }
                        (
                            hpid,
                            st.cm_pids.clone(),
                            st.fast_until,
                            st.last_prep_at,
                            st.caller_name.clone(),
                            st.caller_avatar_bgra.clone(),
                            st.caller_avatar_size,
                        )
                    };

                    let mut ctx = EnumCtx {
                        host_pid,
                        home_low: home_low.clone(),
                        pid_cache: std::mem::take(&mut pid_cache),
                        known_cm,
                        found_cm: HashSet::new(),
                    };
                    unsafe {
                        EnumWindows(enum_cm_cb, &mut ctx as *mut EnumCtx as isize);
                    }
                    pid_cache = ctx.pid_cache;
                    if pid_cache.len() > 128 {
                        pid_cache.clear();
                    }

                    let now_unix = SystemTime::now()
                        .duration_since(UNIX_EPOCH)
                        .map(|d| d.as_secs_f64())
                        .unwrap_or(0.0);
                    let mut live_cm_pids: Vec<u32> = {
                        let mut st = state.lock().unwrap();
                        for pid in ctx.found_cm {
                            if st.cm_pids.insert(pid) {
                                let t0 = pid_start_unix(pid);
                                cm_start_map.insert(pid, if t0 > 0.0 { t0 } else { now_unix });
                            }
                        }
                        let dead: Vec<u32> = st
                            .cm_pids
                            .iter()
                            .copied()
                            .filter(|p| !pid_alive(*p))
                            .collect();
                        for pid in dead {
                            st.cm_pids.remove(&pid);
                            cm_start_map.remove(&pid);
                            pid_cache.remove(&pid);
                        }
                        st.cm_pids.iter().copied().collect()
                    };

                    // RustDesk --cm keeps running (hidden) after controller disconnects; detect `ipc task end` and tear down cleanly
                    if !live_cm_pids.is_empty() {
                        let cm_t0 = live_cm_pids
                            .iter()
                            .filter_map(|p| cm_start_map.get(p).copied())
                            .fold(f64::INFINITY, f64::min);
                        let cm_t0 = if cm_t0.is_finite() { cm_t0 } else { 0.0 };
                        let (cm_st, cm_sig) = cm_log_session_state(&cm_log_path, cm_t0, last_killed_sig);
                        if cm_st == CmLogState::Ended {
                            let since = *cm_ended_since.get_or_insert_with(Instant::now);
                            if since.elapsed() >= Duration::from_millis(350) {
                                last_killed_sig = cm_sig;
                                cm_ended_since = None;
                                let to_kill: Vec<u32> = {
                                    let mut st = state.lock().unwrap();
                                    st.cm_pids.drain().collect()
                                };
                                for pid in to_kill {
                                    cm_start_map.remove(&pid);
                                    pid_cache.remove(&pid);
                                    terminate_pid(pid);
                                }
                                live_cm_pids.clear();
                            }
                        } else {
                            cm_ended_since = None;
                        }
                    } else {
                        cm_ended_since = None;
                    }

                    let active_cm = !live_cm_pids.is_empty();

                    if active_cm {
                        ever_connected = true;
                        empty_since = None;
                        if !hud_shown {
                            hud_shown = true;
                            set_keep_awake(true);
                            let st_cb = state.clone();
                            hud::show_hud(
                                caller_name,
                                avatar_bgra,
                                avatar_sz,
                                Arc::new(move || stop_host(&st_cb, false)),
                            );
                        }
                    } else {
                        if hud_shown {
                            hud_shown = false;
                            hud::hide_hud();
                            set_keep_awake(false);
                            empty_since = Some(Instant::now());
                        } else if empty_since.is_none() {
                            empty_since = Some(last_prep);
                        }
                        // Idle auto-stop: 300s (5m) after disconnect (keep warm for rapid reconnects) -> stop --server & wipe password
                        if let Some(t0) = empty_since {
                            let limit = if ever_connected { 300 } else { 180 };
                            if t0.elapsed() >= Duration::from_secs(limit)
                                && last_prep.elapsed() >= Duration::from_secs(limit)
                            {
                                stop_host(&state, false);
                                let mut st = state.lock().unwrap();
                                st.watcher_on = false;
                                break;
                            }
                        }
                    }

                    let sleep_ms = if Instant::now() < fast_until { 35 } else { 120 };
                    std::thread::sleep(Duration::from_millis(sleep_ms));
                }

                hud::hide_hud();
                set_keep_awake(false);
            })
            .ok();
    }

    /// 只认主控经 SSH 送来的证书指纹；签名照样要验，光拿着证书没有私钥的过不了。
    #[derive(Debug)]
    struct PinVerifier {
        pin: String,
        algs: rustls::crypto::WebPkiSupportedAlgorithms,
    }

    impl ServerCertVerifier for PinVerifier {
        fn verify_server_cert(
            &self,
            cert: &CertificateDer<'_>,
            _: &[CertificateDer<'_>],
            _: &ServerName<'_>,
            _: &[u8],
            _: UnixTime,
        ) -> Result<ServerCertVerified, rustls::Error> {
            let got: String = Sha256::digest(cert.as_ref()).iter().map(|b| format!("{b:02x}")).collect();
            if got == self.pin {
                Ok(ServerCertVerified::assertion())
            } else {
                Err(rustls::Error::General("certificate pin mismatch".into()))
            }
        }
        fn verify_tls12_signature(
            &self,
            msg: &[u8],
            cert: &CertificateDer<'_>,
            sig: &rustls::DigitallySignedStruct,
        ) -> Result<HandshakeSignatureValid, rustls::Error> {
            rustls::crypto::verify_tls12_signature(msg, cert, sig, &self.algs)
        }
        fn verify_tls13_signature(
            &self,
            msg: &[u8],
            cert: &CertificateDer<'_>,
            sig: &rustls::DigitallySignedStruct,
        ) -> Result<HandshakeSignatureValid, rustls::Error> {
            rustls::crypto::verify_tls13_signature(msg, cert, sig, &self.algs)
        }
        fn supported_verify_schemes(&self) -> Vec<rustls::SignatureScheme> {
            self.algs.supported_schemes()
        }
    }

    trait Pipe: AsyncRead + AsyncWrite + Unpin + Send {}
    impl<T: AsyncRead + AsyncWrite + Unpin + Send> Pipe for T {}

    /// 连回主控。sec = 口令（32 位）+ 主控证书指纹（64 位），和 revpeer.py 一套；只有口令的是旧版主控，不会加密，不连。
    async fn rev_dial(ip: &str, port: u16, sec: &str, wait: Duration) -> Option<Box<dyn Pipe>> {
        let s = timeout(wait, TcpStream::connect((ip, port))).await.ok()?.ok()?;
        let _ = s.set_nodelay(true);
        let mut s: Box<dyn Pipe> = {
            let ring = Arc::new(rustls::crypto::ring::default_provider());
            let pin = PinVerifier {
                pin: sec[32..].to_string(),
                algs: ring.signature_verification_algorithms,
            };
            let cfg = rustls::ClientConfig::builder_with_provider(ring)
                .with_safe_default_protocol_versions()
                .ok()?
                .dangerous()
                .with_custom_certificate_verifier(Arc::new(pin))
                .with_no_client_auth();
            let name = ServerName::try_from("majing").ok()?;
            let tls = tokio_rustls::TlsConnector::from(Arc::new(cfg));
            Box::new(timeout(Duration::from_secs(4), tls.connect(name, s)).await.ok()?.ok()?)
        };
        s.write_all(sec[..32].as_bytes()).await.ok()?;
        s.flush().await.ok()?;
        Some(s)
    }

    fn spawn_rev_connector(caller_lan_ips: Vec<String>, rev_port: u16, sec: String, desk: u16) -> bool {
        let ips: Vec<String> = caller_lan_ips
            .into_iter()
            .map(|ip| ip.trim().to_string())
            .filter(|ip| {
                ip.parse::<Ipv4Addr>()
                    .map(|a| !is_fake_ip(a) && (desk != DIRECT_PORT || !a.is_loopback()))
                    .unwrap_or(false)
            })
            .collect();
        if ips.is_empty() || rev_port == 0 || sec.len() != 96 || !sec.is_ascii() {
            return false;
        }
        tokio::spawn(async move {
            // 几个地址一起拨，谁先通过核对用谁
            let (tx, mut rx) = tokio::sync::mpsc::channel(ips.len());
            for ip in ips {
                let (sec, tx) = (sec.clone(), tx.clone());
                tokio::spawn(async move {
                    if let Some(s) = rev_dial(&ip, rev_port, &sec, Duration::from_millis(1000)).await {
                        let _ = tx.send((ip, s)).await;
                    }
                });
            }
            drop(tx);
            let Some((hit, mut cur)) = rx.recv().await else {
                return;
            };
            drop(rx);
            loop {
                let mut sig = [0u8; 1];
                match timeout(Duration::from_secs(95), cur.read_exact(&mut sig)).await {
                    Ok(Ok(_)) if sig[0] == 1 => {}
                    _ => return,
                }
                tokio::spawn(splice_desk(cur, desk));
                // 马上补一条备用的
                let Some(s) = rev_dial(&hit, rev_port, &sec, Duration::from_millis(1500)).await else {
                    return;
                };
                cur = s;
            }
        });
        true
    }

    /// 给测试用：只跑接管道这一段，桌面端口换成假的
    pub async fn rev_demo(ip: &str, port: u16, desk: u16) {
        let sec = env::var("MJ_SEC").unwrap_or_default();
        if desk != DIRECT_PORT && spawn_rev_connector(vec![ip.to_string()], port, sec, desk) {
            tokio::time::sleep(Duration::from_secs(60)).await;
        }
    }

    /// 接到本机的桌面端口。主控一直有心跳，12 秒没动静就是没了，两头断开，别占着 RustDesk 拖慢后来的。
    async fn splice_desk(remote: Box<dyn Pipe>, port: u16) {
        let Ok(Ok(desk)) = timeout(Duration::from_secs(3), TcpStream::connect(("127.0.0.1", port))).await else {
            return;
        };
        let _ = desk.set_nodelay(true);
        let (mut rr, mut rw) = tokio::io::split(remote);
        let (mut dr, mut dw) = desk.into_split();
        let up = async {
            let mut buf = vec![0u8; 65536];
            while let Ok(Ok(n)) = timeout(REV_IDLE, rr.read(&mut buf)).await {
                if n == 0 || dw.write_all(&buf[..n]).await.is_err() {
                    break;
                }
            }
        };
        let down = async {
            let mut buf = vec![0u8; 65536];
            while let Ok(n) = dr.read(&mut buf).await {
                if n == 0 {
                    break;
                }
                match timeout(REV_IDLE, async {
                    rw.write_all(&buf[..n]).await?;
                    rw.flush().await
                })
                .await
                {
                    Ok(Ok(())) => {}
                    _ => break,
                }
            }
        };
        tokio::select! { _ = up => {}, _ = down => {} }
        let _ = timeout(Duration::from_secs(1), rw.shutdown()).await;
    }

    #[derive(Deserialize, Default)]
    struct PrepReq {
        #[serde(default)]
        caller_lan_ips: Vec<String>,
        #[serde(default)]
        rev_port: u16,
        #[serde(default)]
        rev_token: String,
        #[serde(default)]
        caller_name: String,
        #[serde(default)]
        caller_avatar_rgb: String,
        #[serde(default)]
        caller_avatar_size: u32,
        #[serde(default)]
        server_ip: String,
        #[serde(default)]
        server_key: String,
        #[serde(default)]
        rotate_pw: bool,
    }

    fn random_pw() -> String {
        let mut raw = [0u8; 14];
        rand::thread_rng().fill(&mut raw);
        base64::engine::general_purpose::URL_SAFE_NO_PAD
            .encode(raw)
            .replace('-', "a")
            .replace('_', "b")
    }

    async fn handle_prep(state: Arc<Mutex<AgentState>>, req: PrepReq) -> serde_json::Value {
        // Update caller identity + optional pre-rendered offline circular avatar
        let avatar_bgra = if !req.caller_avatar_rgb.is_empty() && req.caller_avatar_size > 0 {
            base64::engine::general_purpose::STANDARD
                .decode(req.caller_avatar_rgb.trim())
                .ok()
                .and_then(|rgb| hud::rgb_to_bgra(&rgb, req.caller_avatar_size))
        } else {
            None
        };
        let avatar_sz = if avatar_bgra.is_some() {
            req.caller_avatar_size as i32
        } else {
            0
        };

        let (srv_ip, srv_key, need_hud_refresh, caller_name_now) = {
            let mut st = state.lock().unwrap();
            if !req.caller_name.trim().is_empty() {
                st.caller_name = req.caller_name.trim().to_string();
            }
            if avatar_bgra.is_some() {
                st.caller_avatar_bgra = avatar_bgra.clone();
                st.caller_avatar_size = avatar_sz;
            } else if !req.caller_name.trim().is_empty() && req.caller_avatar_rgb.is_empty() {
                st.caller_avatar_bgra = None;
                st.caller_avatar_size = 0;
            }
            if is_valid_public_ip(&req.server_ip) {
                st.server_ip = req.server_ip.trim().to_string();
            }
            if !req.server_key.trim().is_empty() {
                st.server_key = req.server_key.trim().to_string();
            }
            st.fast_until = Instant::now() + Duration::from_secs(20);
            st.last_prep_at = Instant::now();
            (
                st.server_ip.clone(),
                st.server_key.clone(),
                !st.cm_pids.is_empty(),
                st.caller_name.clone(),
            )
        };

        if need_hud_refresh {
            let st_cb = state.clone();
            let (av_b, av_s) = {
                let st = state.lock().unwrap();
                (st.caller_avatar_bgra.clone(), st.caller_avatar_size)
            };
            hud::show_hud(
                caller_name_now,
                av_b,
                av_s,
                Arc::new(move || stop_host(&st_cb, false)),
            );
        }

        // Kick off public IP detection concurrently if cache expired so it never blocks LAN/RevBridge /prep
        let cached_pub = {
            let st = state.lock().unwrap();
            match st.pub_ts {
                Some(ts) if ts.elapsed() < Duration::from_secs(300) && !st.pub_ip.is_empty() => {
                    Some(st.pub_ip.clone())
                }
                _ => None,
            }
        };
        let pub_task = if cached_pub.is_none() {
            let srv_for_pub = srv_ip.clone();
            let st_for_pub = state.clone();
            Some(tokio::spawn(async move {
                let ip = detect_public_ip(&srv_for_pub).await;
                if !ip.is_empty() {
                    let mut st = st_for_pub.lock().unwrap();
                    st.pub_ip = ip.clone();
                    st.pub_ts = Some(Instant::now());
                }
                ip
            }))
        } else {
            None
        };

        // Blocking unpack/spawn inside spawn_blocking so Tokio runtime stays responsive
        let st_block = state.clone();
        let rotate = req.rotate_pw;
        let has_caller_lan = !req.caller_lan_ips.is_empty() && req.rev_port > 0;
        let srv_ip_b = srv_ip.clone();
        let srv_key_b = srv_key.clone();
        let prep_res = tokio::task::spawn_blocking(move || -> Result<(String, String, Vec<String>)> {
            let exe = ensure_rd_binary()?;
            let lan_ips = local_lan_ips();
            let primary_lan = lan_ips.first().cloned().unwrap_or_default();

            let (rd_id, rd_pw, need_spawn) = {
                let mut st = st_block.lock().unwrap();
                if st.host_id.is_empty() {
                    st.host_id = read_rd_id(&exe);
                }
                if st.host_id.is_empty() {
                    return Err(anyhow!("无法获取远程桌面 ID"));
                }
                if rotate || st.host_pw.is_empty() {
                    st.host_pw = random_pw();
                }
                let alive = st.host_alive();
                (st.host_id.clone(), st.host_pw.clone(), !alive || rotate)
            };

            if rotate {
                stop_host(&st_block, true);
            }
            write_rd_config(&srv_ip_b, &srv_key_b, Some(&rd_pw), &primary_lan);

            if need_spawn {
                // Free port 21118 if a stale isolated MajingToolbox rustdesk process is occupying it
                if port_open_local(DIRECT_PORT) {
                    kill_stale_isolated_rustdesk(None);
                    let wait_free = Instant::now() + Duration::from_millis(1500);
                    while Instant::now() < wait_free && port_open_local(DIRECT_PORT) {
                        std::thread::sleep(Duration::from_millis(60));
                    }
                }
                let child = Command::new(&exe)
                    .arg("--server")
                    .envs(rd_env())
                    .stdin(Stdio::null())
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .creation_flags(CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP)
                    .spawn()
                    .map_err(|e| anyhow!("启动远程桌面内核失败：{e}"))?;
                {
                    let mut st = st_block.lock().unwrap();
                    st.host_proc = Some(child);
                }
                let deadline = Instant::now() + Duration::from_secs(6);
                while Instant::now() < deadline {
                    if !st_block.lock().unwrap().host_alive() {
                        break;
                    }
                    if port_open_local(DIRECT_PORT) {
                        std::thread::sleep(Duration::from_millis(if has_caller_lan { 150 } else { 350 }));
                        break;
                    }
                    std::thread::sleep(Duration::from_millis(40));
                }
                if !st_block.lock().unwrap().host_alive() {
                    return Err(anyhow!("便携远程桌面内核未能正常启动"));
                }
            }
            ensure_cm_watcher(st_block.clone());
            Ok((rd_id, rd_pw, lan_ips))
        })
        .await;

        let (rd_id, rd_pw, lan_ips) = match prep_res {
            Ok(Ok(v)) => v,
            Ok(Err(e)) => return json!({"ok": false, "error": e.to_string()}),
            Err(e) => return json!({"ok": false, "error": format!("内部错误：{e}")}),
        };

        // 旧版主控拿到内网地址会明文直连 21118，不给它
        let lan_ips = if req.rev_token.len() == 96 { lan_ips } else { Vec::new() };
        let rev_started = if !req.caller_lan_ips.is_empty() && req.rev_port > 0 && !req.rev_token.is_empty() {
            spawn_rev_connector(req.caller_lan_ips, req.rev_port, req.rev_token, DIRECT_PORT)
        } else {
            false
        };

        let pub_ip = match cached_pub {
            Some(ip) => ip,
            None => match pub_task {
                Some(t) => {
                    let wait_ms = if rev_started { 120 } else { 1200 };
                    match timeout(Duration::from_millis(wait_ms), t).await {
                        Ok(Ok(ip)) => ip,
                        _ => state.lock().unwrap().pub_ip.clone(),
                    }
                }
                None => String::new(),
            },
        };

        json!({
            "ok": true,
            "agent": true,
            "agent_ver": AGENT_VERSION,
            "hud": true,
            "rd_id": rd_id,
            "rd_pw": rd_pw,
            "lan_ips": lan_ips,
            "direct_port": DIRECT_PORT,
            "public_ip": pub_ip,
            "server_ip": srv_ip,
            "rev_started": rev_started,
        })
    }

    async fn http_send(sock: &mut TcpStream, status: &str, body: &[u8]) {
        let hdr = format!(
            "HTTP/1.1 {status}\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
            body.len()
        );
        let _ = sock.write_all(hdr.as_bytes()).await;
        if !body.is_empty() {
            let _ = sock.write_all(body).await;
        }
    }

    async fn handle_http_conn(
        mut sock: TcpStream,
        token: String,
        state: Arc<Mutex<AgentState>>,
        shutdown_flag: Arc<AtomicBool>,
    ) {
        let mut buf = Vec::with_capacity(4096);
        let mut tmp = [0u8; 4096];
        let hdr_end = loop {
            match timeout(Duration::from_secs(5), sock.read(&mut tmp)).await {
                Ok(Ok(0)) | Err(_) => return,
                Ok(Ok(n)) => {
                    buf.extend_from_slice(&tmp[..n]);
                    if let Some(pos) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
                        break pos;
                    }
                    if buf.len() > 16384 {
                        http_send(&mut sock, "400 Bad Request", b"").await;
                        return;
                    }
                }
                Ok(Err(_)) => return,
            }
        };

        let head_str = String::from_utf8_lossy(&buf[..hdr_end]).to_string();
        let mut lines = head_str.split("\r\n");
        let first = lines.next().unwrap_or("");
        let mut parts = first.split_whitespace();
        let method = parts.next().unwrap_or("").to_ascii_uppercase();
        let path = parts.next().unwrap_or("").split('?').next().unwrap_or("");

        let mut got_tok = String::new();
        let mut clen: usize = 0;
        for ln in lines {
            if let Some((k, v)) = ln.split_once(':') {
                let kl = k.trim().to_ascii_lowercase();
                if kl == "x-majing-token" {
                    got_tok = v.trim().to_string();
                } else if kl == "content-length" {
                    clen = v.trim().parse::<usize>().unwrap_or(0).min(262_144);
                }
            }
        }
        if got_tok.is_empty() || !const_eq(&got_tok, &token) {
            http_send(&mut sock, "403 Forbidden", b"").await;
            return;
        }

        let mut body = buf[hdr_end + 4..].to_vec();
        while body.len() < clen {
            match timeout(Duration::from_secs(5), sock.read(&mut tmp)).await {
                Ok(Ok(0)) | Ok(Err(_)) | Err(_) => break,
                Ok(Ok(n)) => body.extend_from_slice(&tmp[..n]),
            }
        }
        body.truncate(clen);

        match (method.as_str(), path) {
            ("GET", "/health") => {
                let (running, active_cm, rd_id) = {
                    let mut st = state.lock().unwrap();
                    (st.host_alive(), st.cm_pids.len(), st.host_id.clone())
                };
                let resp = json!({
                    "ok": true,
                    "agent": true,
                    "version": AGENT_VERSION,
                    "hud": true,
                    "host_running": running,
                    "active_cm": active_cm,
                    "rd_id": rd_id,
                })
                .to_string();
                http_send(&mut sock, "200 OK", resp.as_bytes()).await;
            }
            ("POST", "/prep") => {
                let req: PrepReq = serde_json::from_slice(&body).unwrap_or_default();
                let resp = handle_prep(state, req).await.to_string();
                http_send(&mut sock, "200 OK", resp.as_bytes()).await;
            }
            ("POST", "/stop") => {
                let st_c = state.clone();
                let _ = tokio::task::spawn_blocking(move || stop_host(&st_c, false)).await;
                http_send(&mut sock, "200 OK", br#"{"ok":true}"#).await;
            }
            ("POST", "/shutdown") => {
                http_send(&mut sock, "200 OK", br#"{"ok":true}"#).await;
                shutdown_flag.store(true, Ordering::SeqCst);
                let st_c = state.clone();
                let _ = tokio::task::spawn_blocking(move || stop_host(&st_c, false)).await;
                let _ = fs::remove_file(agent_json_path());
                std::process::exit(0);
            }
            _ => {
                http_send(&mut sock, "404 Not Found", b"").await;
            }
        }
    }

    async fn shutdown_previous_instance() {
        let p = agent_json_path();
        let Ok(txt) = fs::read_to_string(&p) else {
            return;
        };
        let Ok(v) = serde_json::from_str::<serde_json::Value>(&txt) else {
            return;
        };
        let port = v.get("port").and_then(|x| x.as_u64()).unwrap_or(0) as u16;
        let tok = v.get("token").and_then(|x| x.as_str()).unwrap_or("");
        let old_pid = v.get("pid").and_then(|x| x.as_u64()).unwrap_or(0) as u32;
        if port > 0 && !tok.is_empty() && old_pid != std::process::id() {
            let req = format!(
                "POST /shutdown HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Majing-Token: {tok}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
            );
            let _ = timeout(Duration::from_millis(800), async {
                if let Ok(mut s) = TcpStream::connect(("127.0.0.1", port)).await {
                    let _ = s.write_all(req.as_bytes()).await;
                    let mut sink = [0u8; 64];
                    let _ = s.read(&mut sink).await;
                }
            })
            .await;
            let deadline = Instant::now() + Duration::from_millis(1200);
            while old_pid != 0 && pid_alive(old_pid) && Instant::now() < deadline {
                tokio::time::sleep(Duration::from_millis(80)).await;
            }
        }
    }

    pub async fn run_agent() -> Result<()> {
        init_windows_process();
        shutdown_previous_instance().await;

        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let port = listener.local_addr()?.port();
        let mut tok_raw = [0u8; 24];
        rand::thread_rng().fill(&mut tok_raw);
        let token = base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(tok_raw);

        let info = json!({
            "port": port,
            "token": token,
            "pid": std::process::id(),
            "version": AGENT_VERSION,
            "hud": true,
            "rd_ver": RUSTDESK_VER,
        })
        .to_string();
        let p = agent_json_path();
        let tmp = p.with_extension("json.tmp");
        fs::write(&tmp, &info)?;
        let _ = fs::rename(&tmp, &p);

        let state = Arc::new(Mutex::new(AgentState::new()));
        let shutdown_flag = Arc::new(AtomicBool::new(false));

        while !shutdown_flag.load(Ordering::SeqCst) {
            match listener.accept().await {
                Ok((sock, _)) => {
                    let tok = token.clone();
                    let st = state.clone();
                    let sf = shutdown_flag.clone();
                    tokio::spawn(async move {
                        handle_http_conn(sock, tok, st, sf).await;
                    });
                }
                Err(_) => tokio::time::sleep(Duration::from_millis(50)).await,
            }
        }

        stop_host(&state, false);
        let _ = fs::remove_file(agent_json_path());
        Ok(())
    }
}

#[cfg(windows)]
pub use win_agent::run_agent;

#[cfg(not(windows))]
pub async fn run_agent() -> anyhow::Result<()> {
    anyhow::bail!("--agent is only supported on Windows")
}
