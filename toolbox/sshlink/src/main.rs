//! 系统的 ssh（VS Code、终端）连共享设备时的 ProxyCommand：`majing-share-link <私钥> <设备 ID> <中转> <端口>`。
//! 先在局域网里找对方（和 py/majing/core/sharelan.py 同一套问答，改要一起改），找到就直连；找不到照旧经中转。
//! 这里只搬字节：对方是不是那台电脑，由外面的 ssh 按 HostKeyAlias tb-<ID> 核对主机公钥。

use std::io::{self, Read, Write};
use std::net::{Ipv4Addr, Shutdown, SocketAddr, TcpStream, UdpSocket};
use std::process::{exit, Command};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const CONNECT: Duration = Duration::from_millis(1000);
const REQ: &str = "MJLAN1Q ";
const RSP: &[u8] = b"MJLAN1R ";
const FIND: Duration = Duration::from_millis(450);
/// 中转也不行时再等这么久：对方 DNS 坏了的话，旧版本回话要好几秒
const LATE: Duration = Duration::from_secs(4);
/// 没回话就隔这么久再问一遍：WiFi 丢一个包很平常
const AGAIN: Duration = Duration::from_millis(150);
/// 已经接通了：别的路停手，不再多连一条（没登录的连接会占对方的名额）
static DONE: AtomicBool = AtomicBool::new(false);

fn disc_port() -> u16 {
    std::env::var("MAJING_LAN_DISCOVER_PORT").ok().and_then(|x| x.parse().ok()).unwrap_or(41765)
}

#[cfg(windows)]
fn my_ips() -> Vec<Ipv4Addr> {
    #[link(name = "iphlpapi")]
    extern "system" {
        fn GetIpAddrTable(table: *mut u8, size: *mut u32, order: i32) -> u32;
    }
    let mut size = 64 * 1024u32;
    let mut b = vec![0u8; size as usize];
    if unsafe { GetIpAddrTable(b.as_mut_ptr(), &mut size, 0) } != 0 {
        return vec![];
    }
    let n = u32::from_le_bytes([b[0], b[1], b[2], b[3]]) as usize;
    (0..n).filter_map(|i| b.get(4 + 24 * i..8 + 24 * i)).map(|x| Ipv4Addr::new(x[0], x[1], x[2], x[3])).collect()
}

#[cfg(not(windows))]
fn my_ips() -> Vec<Ipv4Addr> {
    vec![]
}

fn usable(ip: &Ipv4Addr) -> bool {
    let o = ip.octets();
    !(ip.is_loopback() || ip.is_link_local() || o[0] == 0 || (o[0] == 198 && (o[1] == 18 || o[1] == 19)))
}

/// 回话里取出 (端口, 自报的地址)；不是答这一次的不要
fn parse(d: &[u8], code: &str, nonce: &str) -> Option<(u16, Vec<Ipv4Addr>)> {
    let t = std::str::from_utf8(d.strip_prefix(RSP)?).ok()?;
    let t: String = t.chars().filter(|c| !c.is_whitespace()).collect();
    if !t.contains(&format!("\"c\":\"{code}\"")) || !t.contains(&format!("\"n\":\"{nonce}\"")) {
        return None;
    }
    let p: String = t.split("\"p\":").nth(1)?.chars().take_while(|c| c.is_ascii_digit()).collect();
    let port = p.parse().ok().filter(|p| *p > 0)?;
    let ips = t.split("\"ips\":[").nth(1).and_then(|x| x.split(']').next()).unwrap_or("");
    Some((port, ips.split(',').filter_map(|x| x.trim_matches('"').parse().ok()).collect()))
}

/// 连上并等到对方先说话，才算找对了地方
fn open(a: SocketAddr, wait: Duration) -> Option<(TcpStream, Vec<u8>)> {
    let mut s = TcpStream::connect_timeout(&a, wait).ok()?;
    let _ = s.set_nodelay(true);
    s.set_read_timeout(Some(Duration::from_secs(3))).ok()?;
    let mut b = vec![0u8; 1024];
    let n = s.read(&mut b).ok()?;
    b.truncate(n);
    if !b.starts_with(b"SSH-") {
        return None;
    }
    s.set_read_timeout(None).ok()?;
    Some((s, b))
}

struct Finder {
    code: String,
    nonce: String,
    socks: Vec<(UdpSocket, Vec<Ipv4Addr>)>,
}

impl Finder {
    fn new(code: &str, last: Option<Ipv4Addr>) -> Self {
        let t = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos() as u64).unwrap_or(0);
        let nonce = format!("{:012x}", (t ^ ((std::process::id() as u64) << 32)) & 0xffff_ffff_ffff);
        let mut f = Finder { code: code.to_owned(), nonce, socks: vec![] };
        for ip in my_ips().into_iter().filter(usable) {
            let o = ip.octets();
            f.add(ip, &[Ipv4Addr::new(o[0], o[1], o[2], 255), Ipv4Addr::BROADCAST, Ipv4Addr::new(239, 255, 41, 76)]);
        }
        if let Some(ip) = last {
            f.add(Ipv4Addr::UNSPECIFIED, &[ip]);
        }
        f
    }

    fn add(&mut self, me: Ipv4Addr, to: &[Ipv4Addr]) {
        let Ok(s) = UdpSocket::bind((me, 0)) else { return };
        let _ = s.set_broadcast(true);
        let _ = s.set_nonblocking(true);
        self.socks.push((s, to.to_vec()));
    }

    fn ask(&self) {
        let q = format!("{REQ}{{\"c\":\"{}\",\"n\":\"{}\"}}", self.code, self.nonce);
        for (s, to) in &self.socks {
            for d in to {
                let _ = s.send_to(q.as_bytes(), (*d, disc_port()));
            }
        }
    }

    fn wait(&self, how_long: Duration) -> Option<(TcpStream, Vec<u8>)> {
        let end = Instant::now() + how_long;
        let mut tried: Vec<SocketAddr> = vec![];
        let mut b = [0u8; 1024];
        let mut next = Instant::now();
        while Instant::now() < end && !DONE.load(Ordering::SeqCst) {
            if Instant::now() >= next {
                self.ask();
                next = Instant::now() + AGAIN;
            }
            for (s, _) in &self.socks {
                let Ok((n, from)) = s.recv_from(&mut b) else { continue };
                let Some((port, ips)) = parse(&b[..n], &self.code, &self.nonce) else { continue };
                let src = match from {
                    SocketAddr::V4(a) => Some(*a.ip()),
                    _ => None,
                };
                for ip in src.into_iter().chain(ips) {
                    let a = SocketAddr::from((ip, port));
                    if tried.contains(&a) {
                        continue;
                    }
                    tried.push(a);
                    if let Some(x) = open(a, CONNECT) {
                        return Some(x);
                    }
                }
            }
            thread::sleep(Duration::from_millis(5));
        }
        None
    }
}

/// 工具箱上次连通的地址（sharelan.remember 写的，一行一台：ID 地址 端口）
fn last_addr(code: &str) -> Option<(Ipv4Addr, u16)> {
    let p = std::path::Path::new(&std::env::var_os("APPDATA")?).join("MajingToolbox").join("share_lan_addr.txt");
    let t = std::fs::read_to_string(p).ok()?;
    let mut f = t.lines().map(|l| l.split_whitespace().collect::<Vec<_>>()).find(|f| f.len() == 3 && f[0] == code)?.into_iter();
    f.next();
    Some((f.next()?.parse().ok()?, f.next()?.parse().ok()?))
}

fn carry(s: TcpStream, first: Vec<u8>) -> ! {
    let mut up = s.try_clone().unwrap_or_else(|_| exit(255));
    thread::spawn(move || {
        let (mut i, mut b) = (io::stdin(), vec![0u8; 65536]);
        while let Ok(n) = i.read(&mut b) {
            if n == 0 || up.write_all(&b[..n]).is_err() {
                break;
            }
        }
        let _ = up.shutdown(Shutdown::Write);
        thread::sleep(Duration::from_secs(3));                       // 外面的 ssh 已经走了，别一直挂着
        exit(0);
    });
    let (mut s, mut o, mut b) = (s, io::stdout().lock(), vec![0u8; 65536]);
    let mut put = |d: &[u8]| o.write_all(d).and_then(|_| o.flush()).is_ok();
    if put(&first) {
        while let Ok(n) = s.read(&mut b) {
            if n == 0 || !put(&b[..n]) {
                break;
            }
        }
    }
    exit(0)
}

/// 上次的地址和广播同时试，哪个先通用哪个；两个都通时，多出来的那条马上关掉
fn both(f: &Arc<Finder>, last: Option<(Ipv4Addr, u16)>, connect: Duration, find: Duration) -> Option<(TcpStream, Vec<u8>)> {
    let (tx, rx) = mpsc::channel();
    let (t2, g) = (tx.clone(), f.clone());
    thread::spawn(move || {
        let _ = t2.send(last.and_then(|x| open(SocketAddr::from(x), connect)));
    });
    thread::spawn(move || {
        let _ = tx.send(g.wait(find));
    });
    let got = rx.iter().flatten().next();
    if got.is_some() {
        DONE.store(true, Ordering::SeqCst);
        thread::spawn(move || rx.iter().for_each(drop)); // 晚到的那条收下就关；只扔掉 rx 的话，刚好已经送进来的会一直开着
    }
    got
}

fn main() {
    let a: Vec<String> = std::env::args().skip(1).collect();
    let ok = a.len() == 4 && a[1].len() == 9 && a[1].bytes().all(|c| c.is_ascii_digit()) && a[3].parse::<u16>().is_ok() && !a[2].starts_with('-');
    if !ok {
        eprintln!("majing-share-link <key> <id> <host> <port>");
        exit(2);
    }
    let (key, code, host, port) = (&a[0], a[1].clone(), &a[2], &a[3]);
    let last = last_addr(&code);
    let f = Arc::new(Finder::new(&code, last.map(|x| x.0)));
    if let Some((s, b)) = both(&f, last, CONNECT, FIND) {
        carry(s, b); // f 一直留着：查找用的端口关早了，旧版本的对方会停止应答
    }
    let t = Instant::now();
    let r = Command::new("ssh")
        .args(["-q", "-i", key, "-p", port, "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"])
        .args(["-o", "ConnectTimeout=12", "-W", &format!("{code}:1"), &format!("_dial@{host}")])
        .status();
    let rc = r.ok().and_then(|s| s.code()).unwrap_or(255);
    if rc != 0 && t.elapsed() < Duration::from_secs(20) {            // 没接通（ssh -W 接通前不会碰标准输入），再等等局域网里迟到的回话
        if let Some((s, b)) = both(&f, last, LATE, LATE) {
            carry(s, b);
        }
    }
    exit(rc)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn answers() {
        let d = br#"MJLAN1R {"c":"123456789","n":"ab","p":31218,"ips":["192.168.1.6","10.0.0.2"]}"#;
        assert_eq!(parse(d, "123456789", "ab"), Some((31218, vec![Ipv4Addr::new(192, 168, 1, 6), Ipv4Addr::new(10, 0, 0, 2)])));
        assert_eq!(parse(d, "123456788", "ab"), None);
        assert_eq!(parse(d, "123456789", "zz"), None);
        assert_eq!(parse(b"MJLAN1R {\"c\":\"123456789\",\"n\":\"ab\",\"p\":0}", "123456789", "ab"), None);
        assert_eq!(parse(b"junk", "123456789", "ab"), None);
    }
}
