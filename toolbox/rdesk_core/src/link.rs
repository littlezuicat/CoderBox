//! 会话的三条独立通路：收对方数据、发给对方、发给界面。
//!
//! 以前三件事在同一个循环里互相等：发一张大截图时停止收画面，对方（同样是单循环）发画面堵住也不再收，
//! 两边互等，画面和鼠标一起卡死十几秒；界面忙时又反过来堵住收数据。现在各走各的，主循环只往队列里放，从不等网络。

use bytes::{Buf, BytesMut};
use hbb_common::{
    anyhow::{bail, Result},
    protobuf::Message as _,
    tcp::{DynTcpStream, Encrypt, FramedStream},
    Stream as RdStream,
};
use std::{
    collections::VecDeque,
    io,
    sync::{
        atomic::{AtomicUsize, Ordering},
        Arc, Mutex,
    },
    time::{Duration, Instant},
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt, ReadHalf, WriteHalf},
    sync::Notify,
    task::JoinHandle,
    time::timeout,
};

/// 单条消息上限（被控端发来的），防止坏数据撑爆内存
const MAX_FRAME: usize = 128 * 1024 * 1024;
/// 每写 16 KB 至少要在这么久内完成，否则认为线路已死
const WRITE_STALL: Duration = Duration::from_secs(12);
const CHUNK: usize = 16 * 1024;

/// 把握手完的连接拆成收、发两半（两个方向的加密计数本来就是分开的）
pub fn split(mut rd: RdStream) -> Result<(RdReader, WriteHalf<DynTcpStream>, Option<Encrypt>)> {
    let RdStream::Tcp(slot) = &mut rd else {
        bail!("不支持的连接类型");
    };
    // Stream 自己实现了 Drop，不能直接把里面的连接拿走，换一个空壳进去
    let addr = slot.1;
    let fs = std::mem::replace(slot, FramedStream::from(tokio::io::duplex(1).0, addr));
    let parts = fs.0.into_parts();
    let (r, w) = tokio::io::split(parts.io);
    Ok((
        RdReader { io: r, buf: parts.read_buf, enc: fs.2.clone(), last_rx: Instant::now(), rx_bytes: 0, partial_since: None },
        w,
        fs.2,
    ))
}

pub struct RdReader {
    io: ReadHalf<DynTcpStream>,
    buf: BytesMut,
    enc: Option<Encrypt>,
    /// 最近一次收到任何字节（大消息收到一半也算），判断线路死活用
    pub last_rx: Instant,
    pub rx_bytes: u64,
    partial_since: Option<Instant>,
}

/// RustDesk 的帧头：低 2 位是头长减一，其余是长度。返回（头长，内容长）
fn frame_head(b: &[u8]) -> Option<(usize, usize)> {
    let first = *b.first()?;
    let hl = (first & 3) as usize + 1;
    if b.len() < hl {
        return None;
    }
    let n = b[..hl].iter().enumerate().fold(0usize, |a, (i, x)| a | (*x as usize) << (8 * i));
    Some((hl, n >> 2))
}

fn put_head(n: usize) -> Vec<u8> {
    let (v, hl) = match n {
        0..=0x3f => (n << 2, 1),
        0x40..=0x3fff => (n << 2 | 1, 2),
        0x4000..=0x3f_ffff => (n << 2 | 2, 3),
        _ => (n << 2 | 3, 4),
    };
    (0..hl).map(|i| (v >> (8 * i)) as u8).collect()
}

impl RdReader {
    /// 收下一条完整消息。可以安全地放在 select! 里被取消。
    pub async fn next(&mut self) -> Option<io::Result<BytesMut>> {
        loop {
            if let Some((hl, n)) = frame_head(&self.buf) {
                if n > MAX_FRAME {
                    return Some(Err(io::Error::new(io::ErrorKind::InvalidData, "消息过大")));
                }
                if self.buf.len() >= hl + n {
                    self.buf.advance(hl);
                    let mut one = self.buf.split_to(n);
                    self.partial_since = None;
                    if let Some(k) = self.enc.as_mut() {
                        if let Err(e) = k.dec(&mut one) {
                            return Some(Err(e));
                        }
                    }
                    return Some(Ok(one));
                }
                self.partial_since.get_or_insert_with(Instant::now);
            }
            self.buf.reserve(64 * 1024);
            match self.io.read_buf(&mut self.buf).await {
                Ok(0) => return None,
                Ok(n) => {
                    self.last_rx = Instant::now();
                    self.rx_bytes += n as u64;
                }
                Err(e) => return Some(Err(e)),
            }
        }
    }

    /// 正收到一半的消息：（已收，总长，收了多久）
    pub fn partial(&self) -> Option<(usize, usize, Duration)> {
        let since = self.partial_since?;
        let (_, n) = frame_head(&self.buf)?;
        Some((self.buf.len().min(n), n, since.elapsed()))
    }
}

// ------------------------------------------------------------------ 发给对方

type ClipJob = JoinHandle<Option<Vec<u8>>>;

enum Item {
    /// 普通消息；true = 单纯的鼠标移动，排队时只留最新一个
    Msg(Vec<u8>, bool),
    /// 剪贴板大内容；true = 紧跟着就是粘贴键，发完要给对方一点写剪贴板的时间
    Clip(ClipJob, bool),
}

struct OutState {
    q: VecDeque<Item>,
    clip: Option<ClipJob>,
    /// false = 等用户真的要粘贴才发（公网刚连上时的旧剪贴板）
    clip_auto: bool,
    clip_at: Instant,
    last_input: Instant,
}

/// 发给对方的队列：键鼠和控制消息优先，剪贴板图片等手停下来再发
#[derive(Clone)]
pub struct RdOut {
    st: Arc<Mutex<OutState>>,
    wake: Arc<Notify>,
    sent: Arc<AtomicUsize>,
    total: Arc<AtomicUsize>,
}

impl RdOut {
    /// clip_auto_max：超过这么大就不自动发，等真的粘贴（慢线路上发送期间键鼠要排在后面等）；
    /// clip_idle：键鼠停多久才自动发剪贴板大内容（一直不停就最多等它的 10 倍）；dead：写不动时通知主循环
    pub fn start(io: WriteHalf<DynTcpStream>, enc: Option<Encrypt>, clip_idle: Duration, clip_auto_max: usize, dead: Arc<Notify>) -> Self {
        let me = Self {
            st: Arc::new(Mutex::new(OutState {
                q: VecDeque::new(),
                clip: None,
                clip_auto: true,
                clip_at: Instant::now(),
                last_input: Instant::now(),
            })),
            wake: Arc::new(Notify::new()),
            sent: Arc::default(),
            total: Arc::default(),
        };
        let run = me.clone();
        tokio::spawn(async move {
            if let Err(e) = run.pump(io, enc, clip_idle, clip_auto_max).await {
                eprintln!("send failed: {e}");
            }
            dead.notify_one();
        });
        me
    }

    fn push(&self, it: Item) {
        self.st.lock().unwrap().q.push_back(it);
        self.wake.notify_one();
    }

    pub fn send(&self, m: &base::protos::message::Message) {
        if let Ok(b) = m.write_to_bytes() {
            self.push(Item::Msg(b, false));
        }
    }

    /// 键鼠：移动会合并；paste = 这一下是粘贴键，把等着的剪贴板插到它前面；menu = 右键，跟在后面发
    pub fn input(&self, m: &base::protos::message::Message, is_move: bool, paste: bool, menu: bool) {
        let Ok(b) = m.write_to_bytes() else { return };
        {
            let mut s = self.st.lock().unwrap();
            s.last_input = Instant::now();
            if is_move {
                if let Some(Item::Msg(old, true)) = s.q.back_mut() {
                    *old = b;
                    return;
                }
            }
            if paste {
                if let Some(c) = s.clip.take() {
                    s.q.push_back(Item::Clip(c, true));
                }
            }
            s.q.push_back(Item::Msg(b, is_move));
            if menu {
                if let Some(c) = s.clip.take() {
                    s.q.push_back(Item::Clip(c, false));
                }
            }
        }
        self.wake.notify_one();
    }

    /// 新的剪贴板大内容（在后台压缩）；None = 剪贴板已换成别的，之前没发的作废
    pub fn clip(&self, job: Option<ClipJob>, auto: bool) {
        {
            let mut s = self.st.lock().unwrap();
            s.clip = job;
            s.clip_auto = auto;
            s.clip_at = Instant::now();
        }
        self.wake.notify_one();
    }

    /// 正在发的大内容：（已发，总长）
    pub fn progress(&self) -> Option<(usize, usize)> {
        let t = self.total.load(Ordering::Relaxed);
        (t > 0).then(|| (self.sent.load(Ordering::Relaxed), t))
    }

    async fn pump(&self, mut io: WriteHalf<DynTcpStream>, mut enc: Option<Encrypt>, clip_idle: Duration, clip_auto_max: usize) -> Result<()> {
        // 自动发的（没有粘贴键跟着的）那一份，发之前要看大小
        let mut from_auto;
        loop {
            from_auto = false;
            let (it, waiting) = {
                let mut s = self.st.lock().unwrap();
                let auto = s.clip_auto && s.clip.is_some();
                let ready = auto && (s.last_input.elapsed() >= clip_idle || s.clip_at.elapsed() >= clip_idle * 10) && s.clip.as_ref().is_some_and(|c| c.is_finished());
                match s.q.pop_front() {
                    Some(i) => (Some(i), false),
                    None if ready => {
                        from_auto = true;
                        (s.clip.take().map(|c| Item::Clip(c, false)), false)
                    }
                    None => (None, auto),
                }
            };
            match it {
                None if waiting => {
                    let _ = timeout(Duration::from_millis(100), self.wake.notified()).await;
                }
                None => self.wake.notified().await,
                Some(Item::Msg(b, _)) => self.write(&mut io, &mut enc, b, false).await?,
                Some(Item::Clip(job, paste)) => {
                    let Ok(Ok(Some(b))) = timeout(Duration::from_secs(4), job).await else { continue };
                    if from_auto && b.len() > clip_auto_max {
                        let mut s = self.st.lock().unwrap();
                        if s.clip.is_none() {
                            s.clip = Some(tokio::spawn(async move { Some(b) }));
                            s.clip_auto = false;
                        }
                        continue;
                    }
                    let (n, t) = (b.len(), Instant::now());
                    self.write(&mut io, &mut enc, b, true).await?;
                    eprintln!("clipboard sent: {} KB in {} ms", n / 1024, t.elapsed().as_millis());
                    if paste {
                        tokio::time::sleep(Duration::from_millis(160)).await;
                    }
                }
            }
        }
    }

    async fn write(&self, io: &mut WriteHalf<DynTcpStream>, enc: &mut Option<Encrypt>, mut b: Vec<u8>, show: bool) -> Result<()> {
        if let Some(k) = enc.as_mut() {
            b = k.enc(&b);
        }
        let mut out = put_head(b.len());
        out.extend_from_slice(&b);
        if show {
            self.sent.store(0, Ordering::Relaxed);
            self.total.store(out.len(), Ordering::Relaxed);
        }
        let mut r = Ok(());
        for c in out.chunks(CHUNK) {
            r = match timeout(WRITE_STALL, io.write_all(c)).await {
                Ok(x) => x.map_err(Into::into),
                Err(_) => Err(io::Error::new(io::ErrorKind::TimedOut, "发送超时").into()),
            };
            if r.is_err() {
                break;
            }
            if show {
                self.sent.fetch_add(c.len(), Ordering::Relaxed);
            }
        }
        self.total.store(0, Ordering::Relaxed);
        r
    }
}

// ------------------------------------------------------------------ 发给界面

enum Page {
    Text(String),
    /// 同类只留最新一条（时间戳、鼠标位置）
    Latest(&'static str, String),
    Video { data: Vec<u8>, at: Instant },
}

#[derive(Default)]
struct PageState {
    q: VecDeque<Page>,
    /// 界面跟不上、旧画面已扔，等下一个关键帧
    dropping: bool,
    asked: bool,
    end: bool,
}

/// 发给界面的队列：界面忙时画面不排长队，过期就整段扔掉，等它缓过来要一个新的完整画面
#[derive(Clone)]
pub struct PageOut {
    st: Arc<Mutex<PageState>>,
    wake: Arc<Notify>,
    /// 界面缓过来了，需要一个关键帧
    pub want_key: Arc<Notify>,
    max_age: Duration,
}

type WsSink = futures::stream::SplitSink<
    tokio_tungstenite::WebSocketStream<tokio::net::TcpStream>,
    tokio_tungstenite::tungstenite::Message,
>;

impl PageOut {
    pub fn start(mut ws: WsSink, max_age: Duration, gone: Arc<Notify>) -> (Self, JoinHandle<()>) {
        use futures::SinkExt;
        use tokio_tungstenite::tungstenite::Message as WsMsg;
        let me = Self {
            st: Arc::default(),
            wake: Arc::default(),
            want_key: Arc::default(),
            max_age,
        };
        let run = me.clone();
        let task = tokio::spawn(async move {
            loop {
                let (it, end) = {
                    let mut s = run.st.lock().unwrap();
                    let it = s.q.pop_front();
                    if s.dropping && !s.asked && it.is_none() {
                        s.asked = true;
                        run.want_key.notify_one();
                    }
                    (it, s.end)
                };
                let m = match it {
                    Some(Page::Text(t)) | Some(Page::Latest(_, t)) => WsMsg::Text(t.into()),
                    Some(Page::Video { data, .. }) => WsMsg::Binary(data.into()),
                    None if end => break,
                    None => {
                        run.wake.notified().await;
                        continue;
                    }
                };
                if ws.send(m).await.is_err() {
                    break;
                }
            }
            let _ = ws.close().await;
            gone.notify_one();
        });
        (me, task)
    }

    pub fn set_max_age(&mut self, d: Duration) {
        self.max_age = d;
    }

    pub fn text(&self, v: serde_json::Value) {
        self.st.lock().unwrap().q.push_back(Page::Text(v.to_string()));
        self.wake.notify_one();
    }

    pub fn latest(&self, kind: &'static str, v: serde_json::Value) {
        {
            let mut s = self.st.lock().unwrap();
            s.q.retain(|p| !matches!(p, Page::Latest(k, _) if *k == kind));
            s.q.push_back(Page::Latest(kind, v.to_string()));
        }
        self.wake.notify_one();
    }

    pub fn video(&self, data: Vec<u8>, key: bool) {
        {
            let mut s = self.st.lock().unwrap();
            let oldest = s.q.iter().find_map(|p| if let Page::Video { at, .. } = p { Some(at.elapsed()) } else { None });
            if key {
                // 关键帧之前的画面都不用看了
                s.q.retain(|p| !matches!(p, Page::Video { .. }));
                s.dropping = false;
                s.asked = false;
            } else if s.dropping {
                return;
            } else if oldest.is_some_and(|a| a > self.max_age) {
                let n = s.q.len();
                s.q.retain(|p| !matches!(p, Page::Video { .. }));
                eprintln!("page busy: dropped {} stale frames", n - s.q.len());
                s.dropping = true;
                s.asked = false;
                return;
            }
            s.q.push_back(Page::Video { data, at: Instant::now() });
        }
        self.wake.notify_one();
    }

    /// 把剩下的发完再收尾
    pub fn end(&self) {
        self.st.lock().unwrap().end = true;
        self.wake.notify_one();
    }
}

// ------------------------------------------------------------------ 关键帧请求

/// 让对方重发完整画面很贵（重建采集和编码器约 0.35 秒，公网上那一帧还要传一两秒）。
/// 画面没到就反复催，对方会反复重来、永远到不了；这里保证同一时间只有一个请求在路上。
pub struct KeyGate {
    base: Duration,
    wait: Duration,
    last: Option<Instant>,
    in_flight: bool,
    pending: bool,
}

impl KeyGate {
    pub fn new(base: Duration) -> Self {
        Self { base, wait: base, last: None, in_flight: false, pending: false }
    }

    pub fn want(&mut self) {
        self.pending = true;
    }

    pub fn got(&mut self) {
        self.in_flight = false;
        self.pending = false;
        self.wait = self.base;
    }

    /// 现在该不该真的发请求；receiving = 有一条大消息正收到一半（多半就是那个关键帧）
    pub fn fire(&mut self, receiving: bool) -> bool {
        if !self.pending {
            return false;
        }
        if let Some(t) = self.last {
            if t.elapsed() < self.wait || (self.in_flight && receiving) {
                return false;
            }
            if self.in_flight {
                self.wait = (self.wait * 2).min(Duration::from_secs(12));
            }
        }
        self.pending = false;
        self.in_flight = true;
        self.last = Some(Instant::now());
        true
    }
}

// ------------------------------------------------------------------ 自动调码率

/// 从多少开始要：上次稳定的码率；没连过的内网从 8 Mbps 起，几秒内翻上去。一上来就要 30 Mbps，Wi-Fi 会先堵两三秒（延迟 380 ms）
pub fn start_kbps(max: u32, last: u32, lan: bool) -> u32 {
    let floor = if lan { 3000 } else { 500 }.min(max);
    match last {
        0 if lan => max.min(8000),
        0 => max,
        k => k.clamp(floor, max),
    }
}

/// 按线路实际能跑多少来定码率。被控端的显卡编码是固定码率，线路带不动时画面全堵在路上：
/// 622 的 Wi-Fi 上行只有约 11 Mbps，按内网 30 Mbps 要，延迟从 5 ms 涨到 600 ms，画面一顿一顿。
/// 延迟探测和画面走同一条连接，所以“往返比平时多出来的部分”就是排队的时间。
pub struct RateCtl {
    max: u32,
    floor: u32,
    pub kbps: u32,
    hi: u64,
    lo: u64,
    base: u64,
    base_at: Instant,
    strikes: u32,
    good_since: Option<Instant>,
    changed: Instant,
    /// 上次堵住时的码率：接近它时慢慢加，别一头撞回去
    wall: Option<(u32, Instant)>,
}

impl RateCtl {
    pub fn new(max: u32, start: u32, lan: bool) -> Self {
        let floor = if lan { 3000 } else { 500 }.min(max);
        let now = Instant::now();
        Self {
            max,
            floor,
            kbps: start_kbps(max, start, lan),
            hi: if lan { 70 } else { 280 },
            lo: if lan { 30 } else { 120 },
            base: u64::MAX,
            base_at: now,
            strikes: 0,
            good_since: None,
            changed: now,
            wall: None,
        }
    }

    /// 来了一次延迟样本（rtt 毫秒，rx 是最近一秒实际收到的 kbps），需要改码率时返回新值
    pub fn sample(&mut self, rtt: u64, rx: u32) -> Option<u32> {
        if rtt <= self.base || self.base_at.elapsed() > Duration::from_secs(120) {
            self.base = rtt;
            self.base_at = Instant::now();
        }
        let over = rtt - self.base;
        if over > self.hi {
            self.good_since = None;
            self.strikes += if over > self.hi * 4 { 2 } else { 1 };
            // 没什么画面在传还慢，是网络自己抖，降码率没用
            if self.strikes < 2 || self.changed.elapsed() < Duration::from_secs(2) || rx * 4 < self.kbps {
                return None;
            }
            let to = ((rx.min(self.kbps) as f32 * 0.75) as u32).clamp(self.floor, self.max);
            self.wall = Some((rx.min(self.kbps), Instant::now()));
            return self.set(to);
        }
        self.strikes = self.strikes.saturating_sub(1);
        if over > self.lo || rx * 3 < self.kbps {
            // 没在用这么多带宽，就不知道再高行不行
            self.good_since = None;
            return None;
        }
        let near = self.wall.is_some_and(|(w, t)| self.kbps * 10 >= w * 8 && t.elapsed() < Duration::from_secs(60));
        let (need, up) = match self.wall {
            None => (1, 1.6),                 // 还没堵过：快点加上去
            Some(_) if near => (10, 1.08),
            Some(_) => (4, 1.35),
        };
        if self.good_since.get_or_insert_with(Instant::now).elapsed() < Duration::from_secs(need) {
            return None;
        }
        self.good_since = None;
        // 编码器常常只用掉给它的一半，照倍数往上翻，内容一忙就一头撞上线路上限：最多加到实收的两倍
        let to = ((self.kbps as f32 * up) as u32).min(rx * 2).min(self.max);
        if to * 20 < self.kbps * 21 && to < self.max {
            return None;
        }
        self.set(to)
    }

    fn set(&mut self, to: u32) -> Option<u32> {
        self.strikes = 0;
        if to == self.kbps {
            return None;
        }
        self.changed = Instant::now();
        self.kbps = to;
        Some(to)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rate_drops_to_what_the_link_carries() {
        let mut r = RateCtl::new(30000, 30000, true);
        r.changed -= Duration::from_secs(5);
        assert_eq!(r.sample(5, 9000), None);
        assert_eq!(r.sample(180, 11000), None, "抖一下不算");
        assert_eq!(r.sample(200, 11000), Some(8250));
        assert_eq!(r.sample(400, 11000), None, "刚降过，等它生效");
        let mut q = RateCtl::new(30000, 30000, true);
        q.changed -= Duration::from_secs(5);
        q.sample(5, 100);
        q.sample(300, 100);
        assert_eq!(q.sample(300, 100), None, "画面没在传，降码率没用");
        assert_eq!(RateCtl::new(1200, 9000, false).kbps, 1200);
        let mut u = RateCtl::new(30000, 0, true);
        u.sample(3, 7800);
        u.good_since = Some(Instant::now() - Duration::from_secs(2));
        assert_eq!(u.sample(3, 7800), Some(12800), "线路空着，快点加");
        u.good_since = Some(Instant::now() - Duration::from_secs(2));
        assert_eq!(u.sample(3, 6500), None, "给的都没用完，不加");
        assert_eq!(RateCtl::new(1200, 0, false).kbps, 1200);
        assert_eq!(RateCtl::new(30000, 0, true).kbps, 8000, "没连过的内网不一上来就要满");
        assert_eq!(RateCtl::new(30000, 21000, true).kbps, 21000);
    }

    #[test]
    fn head_roundtrip() {
        for n in [0usize, 1, 0x3f, 0x40, 0x3fff, 0x4000, 0x3f_ffff, 0x40_0000, 9_000_000] {
            let h = put_head(n);
            assert_eq!(frame_head(&h), Some((h.len(), n)));
            if h.len() > 1 {
                assert_eq!(frame_head(&h[..h.len() - 1]), None);
            }
        }
    }

    #[test]
    fn key_gate_one_at_a_time() {
        let mut g = KeyGate::new(Duration::from_millis(30));
        assert!(!g.fire(false));
        g.want();
        assert!(g.fire(false));
        g.want();
        assert!(!g.fire(false), "刚要过，不能马上再要");
        std::thread::sleep(Duration::from_millis(40));
        assert!(!g.fire(true), "正在收大帧，不能再催");
        assert!(g.fire(false), "等够了还没到，再要一次");
        g.want();
        std::thread::sleep(Duration::from_millis(40));
        assert!(!g.fire(false), "第二次之后等待加倍");
        g.got();
        std::thread::sleep(Duration::from_millis(1));
        assert!(!g.fire(false), "到了就不再要");
    }
}
