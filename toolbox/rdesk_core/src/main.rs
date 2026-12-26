//! MajingToolbox headless RustDesk 1.5.5 protocol client.
//!
//! Connects to any RustDesk 1.5.5 peer via:
//!   1. Direct IP / RevBridge (`host` or `host:port`, default port 21118)
//!   2. hbbs Rendezvous (`server:21116`) -> TCP P2P hole punch -> automatic hbbr relay fallback
//!   3. Forced hbbr Relay (`--force-relay` or `<id>/r`)
//!
//! Exposes a single-session, token-authenticated local WebSocket on `127.0.0.1:<ephemeral>`
//! streaming raw encoded VP9/VP8/H.264/AV1 video frames directly to WebView2's hardware
//! WebCodecs `VideoDecoder`, and translating browser mouse/keyboard/clipboard events into
//! genuine RustDesk protobuf `Message` frames.

mod agent;
mod brand_vec;
mod h264sps;
mod hud;
mod link;

use anyhow::{anyhow, bail, Context, Result};
use base::protos::message::{
    message, misc, option_message, supported_decoding, video_frame, Chroma, Clipboard,
    ClipboardFormat, ControlKey, EncodedVideoFrames, Hash, ImageQuality, KeyEvent,
    KeyboardMode, LoginRequest, Message, Misc, MouseEvent, MultiClipboards, OptionMessage,
    PublicKey, SupportedDecoding, SwitchDisplay, TestDelay,
};
use base64::Engine as _;
use bytes::Bytes;
use futures::StreamExt;
use link::{KeyGate, PageOut, RateCtl, RdOut, RdReader};
use hbb_common::{
    compress::{compress, decompress},
    protobuf::{Enum, EnumOrUnknown, Message as ProtoMessage, MessageField},
    protos::rendezvous::{
        punch_hole_response, rendezvous_message, ConnType, IdPk, NatType, PunchHoleRequest,
        RendezvousMessage, RequestRelay,
    },
    socket_client::{connect_tcp, connect_tcp_local},
    sodiumoxide::crypto::{box_, secretbox, sign},
    tcp::{kx_version_for, KxTranscript},
    AddrMangle, Stream as RdStream,
};
use tokio_tungstenite::{
    accept_hdr_async,
    tungstenite::{
        handshake::server::{ErrorResponse, Request, Response},
        http::StatusCode,
        Message as WsMsg,
    },
};
use rand::Rng;
use serde::Deserialize;
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{
    env,
    io::{self, Write},
    net::SocketAddr,
    sync::Arc,
    time::Duration,
};
use tokio::{net::TcpSocket, sync::Notify, time::timeout};

const CONNECT_TIMEOUT_MS: u64 = 12_000;
const READ_TIMEOUT_SECS: u64 = 15;
const DIRECT_PORT: u16 = 21118;
const REND_PORT: u16 = 21116;
const RELAY_PORT: u16 = 21117;

#[derive(Clone, Debug)]
struct Config {
    target: String,
    peer_id: String,
    server: String,
    server_key: String,
    password: String,
    force_relay: bool,
    /// 视频码率上限（kbps），0 = 按连接方式取默认
    max_kbps: u32,
    /// 帧率上限，0 = 按连接方式取默认
    fps: u32,
    /// 本机标识（设备 ID），放进中转请求里，中控据此“每人一条”
    who: String,
    /// 不同步剪贴板：上次连接死在接收对方的大图片上，再同步一连上又会死
    no_clip: bool,
    /// 从多少码率开始（上次连这台稳定下来的值），0 = 直接用上限
    start_kbps: u32,
}

fn parse_args() -> Result<Config> {
    let mut target = String::new();
    let mut peer_id = String::new();
    let mut server = String::from("todesk.zuicat.cn:21116");
    let mut server_key = String::new();
    let mut password = env::var("MAJING_RD_PW").unwrap_or_default();
    let mut force_relay = false;
    let mut max_kbps: u32 = 0;
    let mut fps: u32 = 0;
    let mut who = String::new();
    let mut no_clip = false;
    let mut start_kbps: u32 = 0;

    let args: Vec<String> = env::args().collect();
    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "--target" => {
                i += 1;
                if i < args.len() {
                    target = args[i].clone();
                }
            }
            "--peer-id" => {
                i += 1;
                if i < args.len() {
                    peer_id = args[i].clone();
                }
            }
            "--server" => {
                i += 1;
                if i < args.len() {
                    server = args[i].clone();
                }
            }
            "--key" => {
                i += 1;
                if i < args.len() {
                    server_key = args[i].clone();
                }
            }
            "--password" => {
                i += 1;
                if i < args.len() {
                    password = args[i].clone();
                }
            }
            "--start-kbps" => {
                i += 1;
                if i < args.len() {
                    start_kbps = args[i].trim().parse().unwrap_or(0);
                }
            }
            "--no-clip" => {
                no_clip = true;
            }
            "--force-relay" => {
                force_relay = true;
            }
            "--max-kbps" => {
                i += 1;
                if i < args.len() {
                    max_kbps = args[i].trim().parse().unwrap_or(0);
                }
            }
            "--who" => {
                i += 1;
                if i < args.len() {
                    who = args[i].chars().filter(|c| c.is_ascii_alphanumeric() || "_.@-".contains(*c)).take(64).collect();
                }
            }
            "--fps" => {
                i += 1;
                if i < args.len() {
                    fps = args[i].trim().parse().unwrap_or(0);
                }
            }
            _ => {}
        }
        i += 1;
    }

    target = target.trim().to_string();
    if let Some(stripped) = target.strip_suffix("/r") {
        target = stripped.to_string();
        force_relay = true;
    }
    if target.is_empty() {
        bail!("missing --target");
    }
    if peer_id.is_empty() {
        peer_id = target.clone();
    }
    Ok(Config {
        target,
        peer_id,
        server: ensure_port(&server, REND_PORT),
        server_key: server_key.trim().to_string(),
        password,
        force_relay,
        max_kbps,
        fps,
        who,
        no_clip,
        start_kbps,
    })
}

/// 码率/帧率上限：延迟优先，码率封顶在链路带宽以下，避免排队。
/// 默认：局域网 30 Mbps / 60 帧，公网 1.2 Mbps / 30 帧（由 Python 按网络档位传入覆盖）。
fn link_limits(cfg: &Config, is_lan: bool) -> (u32, u32) {
    // 启动参数里的上限是按“走公网”给的，连上才发现是内网
    if is_lan && !is_direct_target(&cfg.target) {
        return (30000, 60);
    }
    let kbps = if cfg.max_kbps > 0 {
        cfg.max_kbps
    } else if is_lan {
        30000
    } else {
        1200
    };
    let fps = if cfg.fps > 0 {
        cfg.fps.clamp(1, 120)
    } else if is_lan {
        60
    } else {
        30
    };
    (kbps, fps)
}

/// 与 RustDesk 1.5.5 `scrap::codec::base_bitrate` 相同：被控端码率 = base_bitrate(宽,高) × 画质倍数
fn base_bitrate(width: u32, height: u32) -> u32 {
    const PRESETS: &[(u32, u32, u32)] = &[
        (640, 480, 400),
        (800, 600, 500),
        (1024, 768, 800),
        (1280, 720, 1000),
        (1366, 768, 1100),
        (1440, 900, 1300),
        (1600, 900, 1500),
        (1920, 1080, 2073),
        (2048, 1080, 2200),
        (2560, 1440, 3000),
        (3440, 1440, 4000),
        (3840, 2160, 5000),
        (7680, 4320, 12000),
    ];
    let pixels = width * height;
    let (pp, pb) = PRESETS
        .iter()
        .map(|(w, h, b)| (w * h, *b))
        .min_by_key(|(pp, _)| if *pp >= pixels { pp - pixels } else { pixels - pp })
        .unwrap_or((1920 * 1080, 2073));
    ((pb as f32) * (pixels as f32 / pp as f32)).round().max(1.0) as u32
}

/// 把码率上限换成 RustDesk 的自定义画质值：倍数 b = ((q>>8)&0xFFF)*2/100，范围 0.2~40。
/// 这是上限，被控端检测到延迟升高时会自己往下降。
///
/// RustDesk 1.5.5 的显卡硬编（vram.rs / hwcodec.rs）把码率控制的帧率写死成 30、固定码率：
/// 每帧大小 = 码率 / 30，和实际帧率无关（622 实测 30M 时每帧恒为 126 KB，哪怕只有拖动图标那点变化）。
/// 所以按“目标帧率下总码率不超过上限”换算：60 帧、上限 30M → 给编码器 15M（每帧约 62 KB）。
/// 帧小了单帧在 Wi-Fi 上传得快、不排队，被控端测到的延迟低，帧率才升得上去。
fn custom_quality(kbps: u32, fps: u32, width: i32, height: i32) -> i32 {
    let kbps = ((kbps as u64 * 30) / fps.max(30) as u64) as u32;
    let (w, h) = if width > 0 && height > 0 {
        (width as u32, height as u32)
    } else {
        (1920, 1080)
    };
    let b = (kbps as f32 / base_bitrate(w, h) as f32).clamp(0.2, 40.0);
    let v = ((b * 50.0).round() as i32).clamp(10, 2000);
    v << 8
}

/// 解码能力：优先显卡硬编（H.265/H.264），4:2:0；不声明 AV1，避免没有显卡时落到很慢的 AV1 软编。
/// 被控端没有可用的硬编时自动退回 VP9（内存 ≤4G 时 VP8）。
/// vp9=true：主控这台显卡解不了 H.264（老电脑软解 H.264 低延迟模式基本单线程，2K 每帧 150ms+），改要 VP9（libvpx 软解多线程，快得多）。
fn decoding(h265: bool, vp9: bool) -> SupportedDecoding {
    SupportedDecoding {
        ability_vp9: 1,
        ability_vp8: 1,
        ability_h264: 1,
        ability_av1: 0,
        ability_h265: if h265 { 1 } else { 0 },
        prefer: if vp9 {
            supported_decoding::PreferCodec::VP9.into()
        } else if h265 {
            supported_decoding::PreferCodec::H265.into()
        } else {
            supported_decoding::PreferCodec::H264.into()
        },
        prefer_chroma: Chroma::I420.into(),
        ..Default::default()
    }
}

/// 拿到真实分辨率后按它重算画质倍数
fn quality_message(kbps: u32, fps: u32, width: i32, height: i32) -> Message {
    let mut m = Misc::new();
    m.set_option(OptionMessage {
        image_quality: ImageQuality::NotSet.into(),
        custom_image_quality: custom_quality(kbps, fps, width, height),
        custom_fps: fps as i32,
        ..Default::default()
    });
    let mut msg = Message::new();
    msg.set_misc(m);
    msg
}

fn ensure_port(host: &str, default_port: u16) -> String {
    let h = host.trim();
    if h.is_empty() {
        return format!("127.0.0.1:{default_port}");
    }
    if h.starts_with('[') {
        if h.contains("]:") {
            h.to_string()
        } else {
            format!("{h}:{default_port}")
        }
    } else if h.contains(':') {
        h.to_string()
    } else {
        format!("{h}:{default_port}")
    }
}

fn is_direct_target(t: &str) -> bool {
    hbb_common::is_ip_str(t) || hbb_common::is_domain_port_str(t)
}

fn get_pk(bytes: &[u8]) -> Option<[u8; 32]> {
    if bytes.len() == 32 {
        let mut a = [0u8; 32];
        a.copy_from_slice(bytes);
        Some(a)
    } else {
        None
    }
}

fn get_rs_pk(b64: &str) -> Option<sign::PublicKey> {
    let raw = base64::engine::general_purpose::STANDARD.decode(b64.trim()).ok()?;
    get_pk(&raw).map(sign::PublicKey)
}

fn decode_id_pk_dtls(signed: &[u8], key: &sign::PublicKey) -> Result<(String, [u8; 32], u32)> {
    let verified = sign::verify(signed, key).map_err(|_| anyhow!("signature mismatch"))?;
    let res = IdPk::parse_from_bytes(&verified)?;
    let pk = get_pk(&res.pk).ok_or_else(|| anyhow!("wrong peer public key length"))?;
    Ok((res.id, pk, res.kx_version))
}

fn create_symmetric_key_msg(their_pk_b: [u8; 32]) -> (Bytes, Bytes, secretbox::Key) {
    let their_pk_b = box_::PublicKey(their_pk_b);
    let (our_pk_b, our_sk_b) = box_::gen_keypair();
    let key = secretbox::gen_key();
    let nonce = box_::Nonce([0u8; box_::NONCEBYTES]);
    let sealed_key = box_::seal(&key.0, &nonce, &their_pk_b, &our_sk_b);
    (Vec::from(our_pk_b.0).into(), sealed_key.into(), key)
}

/// 中转握手失败后问中控（relay-guard 的 GET /relaycheck）：这条 uuid 是不是被它拒绝了、为什么。
/// 只有确认是“同一人已有一条 / 线路已满”才改写错误，其它原因（对端没响应等）原样报。
async fn relay_err(e: anyhow::Error, relay_server: &str, uuid: &str) -> anyhow::Error {
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    let addr = ensure_port(relay_server, RELAY_PORT);
    let ask = async {
        let mut s = tokio::net::TcpStream::connect(addr.as_str()).await.ok()?;
        s.write_all(format!("GET /relaycheck?uuid={uuid} HTTP/1.0\r\n\r\n").as_bytes()).await.ok()?;
        let mut buf = Vec::new();
        s.read_to_end(&mut buf).await.ok()?;
        Some(String::from_utf8_lossy(&buf).to_string())
    };
    let txt = timeout(Duration::from_secs(3), ask).await.ok().flatten().unwrap_or_default();
    if txt.contains("\"busy_person\"") {
        anyhow!("relay_busy：你已有一条公网中转在用（{e}）")
    } else if txt.contains("\"full\"") {
        anyhow!("relay_full：公网中转线路已满（{e}）")
    } else {
        e
    }
}

async fn secure_peer_connection(
    peer_id: &str,
    signed_id_pk: &[u8],
    server_key: &str,
    conn: &mut RdStream,
) -> Result<()> {
    let mut sign_pk = None;
    if !signed_id_pk.is_empty() {
        if let Some(rs_pk) = get_rs_pk(server_key) {
            if let Ok((id, pk, _)) = decode_id_pk_dtls(signed_id_pk, &rs_pk) {
                if id == peer_id {
                    sign_pk = Some(sign::PublicKey(pk));
                }
            }
        }
    }
    let Some(sign_pk) = sign_pk else {
        conn.send(&Message::new()).await?;
        return Ok(());
    };
    let next = timeout(Duration::from_secs(READ_TIMEOUT_SECS), conn.next())
        .await
        .context("handshake timeout waiting for SignedId")?;
    let bytes = match next {
        Some(res) => res?,
        None => bail!("connection reset during handshake"),
    };
    let msg_in = Message::parse_from_bytes(&bytes)?;
    if let Some(message::Union::SignedId(si)) = msg_in.union {
        if let Ok((id, their_pk_b, kx_version)) = decode_id_pk_dtls(&si.id, &sign_pk) {
            if id == peer_id {
                let (asymmetric_value, symmetric_value, key) = create_symmetric_key_msg(their_pk_b);
                let picked = kx_version_for(kx_version);
                let mut msg_out = Message::new();
                msg_out.set_public_key(PublicKey {
                    asymmetric_value: asymmetric_value.clone(),
                    symmetric_value,
                    kx_version: picked,
                    ..Default::default()
                });
                timeout(Duration::from_millis(CONNECT_TIMEOUT_MS), conn.send(&msg_out)).await??;
                conn.set_negotiated_key(
                    key,
                    true,
                    &KxTranscript {
                        initiator_pk: &asymmetric_value,
                        responder_pk: &their_pk_b,
                        advertised: kx_version,
                        picked,
                    },
                )?;
                return Ok(());
            }
        }
        let mut msg_out = Message::new();
        msg_out.set_public_key(PublicKey::new());
        conn.send(&msg_out).await?;
    } else {
        conn.send(&Message::new()).await?;
    }
    Ok(())
}

async fn next_rendezvous_msg(socket: &mut RdStream) -> Result<Option<RendezvousMessage>> {
    loop {
        let item = timeout(Duration::from_millis(CONNECT_TIMEOUT_MS), socket.next()).await?;
        match item {
            Some(Ok(bytes)) => {
                let msg = RendezvousMessage::parse_from_bytes(&bytes)?;
                if matches!(msg.union, Some(rendezvous_message::Union::KeyExchange(_))) {
                    continue;
                }
                return Ok(Some(msg));
            }
            Some(Err(e)) => return Err(e.into()),
            None => return Ok(None),
        }
    }
}

async fn create_relay(
    peer: &str,
    uuid: String,
    relay_server: String,
    key: &str,
    who: &str,
) -> Result<RdStream> {
    let relay_addr = ensure_port(&relay_server, RELAY_PORT);
    let mut conn = connect_tcp(relay_addr.as_str(), CONNECT_TIMEOUT_MS)
        .await
        .with_context(|| format!("failed to connect relay server {relay_addr}"))?;
    let mut msg_out = RendezvousMessage::new();
    msg_out.set_request_relay(RequestRelay {
        licence_key: key.to_owned(),
        id: peer.to_owned(),
        uuid,
        conn_type: ConnType::DEFAULT_CONN.into(),
        // hbbr 不看 token；relay-guard 按它做“每人一条”
        token: if who.is_empty() { String::new() } else { format!("mj1:{who}") },
        ..Default::default()
    });
    conn.send(&msg_out).await?;
    Ok(conn)
}

async fn request_relay_via_hbbs(
    peer: &str,
    relay_server: String,
    rendezvous_server: &str,
    _key: &str,
) -> Result<(String, String)> {
    let mut last_err = anyhow!("relay request timeout");
    for _ in 0..3 {
        let mut socket = match connect_tcp(rendezvous_server, CONNECT_TIMEOUT_MS).await {
            Ok(s) => s,
            Err(e) => {
                last_err = e;
                continue;
            }
        };
        let uuid = uuid::Uuid::new_v4().to_string();
        let mut msg_out = RendezvousMessage::new();
        msg_out.set_request_relay(RequestRelay {
            id: peer.to_owned(),
            uuid: uuid.clone(),
            relay_server: relay_server.clone(),
            secure: true,
            ..Default::default()
        });
        socket.send(&msg_out).await?;
        if let Some(msg_in) = next_rendezvous_msg(&mut socket).await? {
            if let Some(rendezvous_message::Union::RelayResponse(rs)) = msg_in.union {
                if !rs.refuse_reason.is_empty() {
                    bail!("relay refused: {}", rs.refuse_reason);
                }
                let rs_srv = if rs.relay_server.is_empty() {
                    relay_server
                } else {
                    rs.relay_server
                };
                return Ok((uuid, rs_srv));
            }
        }
    }
    Err(last_err)
}

async fn connect_rustdesk(cfg: &Config) -> Result<(RdStream, &'static str, String)> {
    // 1) Direct LAN / RevBridge IP connection
    if is_direct_target(&cfg.target) {
        let addr = ensure_port(&cfg.target, DIRECT_PORT);
        let conn = connect_tcp_local(addr.as_str(), None, CONNECT_TIMEOUT_MS)
            .await
            .with_context(|| format!("failed to direct-connect {addr}"))?;
        return Ok((conn, "lan", cfg.target.clone()));
    }

    // 2) Rendezvous server (hbbs) punch hole / relay
    let mut socket = connect_tcp(cfg.server.as_str(), CONNECT_TIMEOUT_MS)
        .await
        .with_context(|| format!("failed to connect rendezvous server {}", cfg.server))?;
    let my_addr = socket.local_addr();
    let nat_type = if cfg.force_relay {
        NatType::SYMMETRIC
    } else {
        NatType::ASYMMETRIC
    };
    let mut msg_out = RendezvousMessage::new();
    msg_out.set_punch_hole_request(PunchHoleRequest {
        id: cfg.target.clone(),
        nat_type: nat_type.into(),
        licence_key: cfg.server_key.clone(),
        conn_type: ConnType::DEFAULT_CONN.into(),
        version: "1.5.5".to_string(),
        ..Default::default()
    });
    socket.send(&msg_out).await?;

    let msg_in = next_rendezvous_msg(&mut socket)
        .await?
        .ok_or_else(|| anyhow!("rendezvous server closed connection"))?;

    match msg_in.union {
        Some(rendezvous_message::Union::RelayResponse(rr)) => {
            if !rr.refuse_reason.is_empty() {
                bail!("{}", rr.refuse_reason);
            }
            let signed_pk = rr.pk().to_vec();
            let relay_srv = if rr.relay_server.is_empty() {
                cfg.server.split(':').next().unwrap_or("127.0.0.1").to_string()
            } else {
                rr.relay_server
            };
            let uuid = rr.uuid.clone();
            let r = async {
                let mut conn = create_relay(&cfg.target, rr.uuid, relay_srv.clone(), &cfg.server_key, &cfg.who).await?;
                secure_peer_connection(&cfg.target, &signed_pk, &cfg.server_key, &mut conn).await?;
                Ok::<_, anyhow::Error>(conn)
            }
            .await;
            match r {
                Ok(conn) => Ok((conn, "relay", relay_srv)),
                Err(e) => Err(relay_err(e, &relay_srv, &uuid).await),
            }
        }
        Some(rendezvous_message::Union::PunchHoleResponse(ph)) => {
            if ph.socket_addr.is_empty() {
                if !ph.other_failure.is_empty() {
                    bail!("{}", ph.other_failure);
                }
                match ph.failure.enum_value() {
                    Ok(punch_hole_response::Failure::ID_NOT_EXIST) => bail!("目标设备 ID 不存在"),
                    Ok(punch_hole_response::Failure::OFFLINE) => bail!("目标远程桌面未在线"),
                    Ok(punch_hole_response::Failure::LICENSE_MISMATCH) => bail!("中控服务器 Key 不匹配"),
                    Ok(punch_hole_response::Failure::LICENSE_OVERUSE) => bail!("中控服务器授权超限"),
                    _ => bail!("无法通过中控服务器定位目标设备"),
                }
            }
            let signed_pk: Vec<u8> = ph.pk.to_vec();
            let peer_addr: SocketAddr = AddrMangle::decode(&ph.socket_addr);
            let relay_srv = if ph.relay_server.is_empty() {
                cfg.server.split(':').next().unwrap_or("127.0.0.1").to_string()
            } else {
                ph.relay_server
            };
            drop(socket);

            // Try TCP P2P direct punch first (unless force_relay)
            if !cfg.force_relay && peer_addr.port() > 0 {
                if let Ok(mut conn) = connect_tcp_local(peer_addr, Some(my_addr), 2800).await {
                    if secure_peer_connection(&cfg.target, &signed_pk, &cfg.server_key, &mut conn)
                        .await
                        .is_ok()
                    {
                        // 用设备 ID 连、打通的却是内网地址：就在同一个内网里，按内网的规矩走
                        let near = matches!(peer_addr.ip(), std::net::IpAddr::V4(ip) if ip.is_private());
                        return Ok((conn, if near { "lan" } else { "p2p" }, peer_addr.ip().to_string()));
                    }
                }
            }

            // Fallback cleanly to hbbr relay
            let (uuid, rs_srv) = request_relay_via_hbbs(&cfg.target, relay_srv.clone(), &cfg.server, &cfg.server_key).await?;
            let r = async {
                let mut conn = create_relay(&cfg.target, uuid.clone(), rs_srv.clone(), &cfg.server_key, &cfg.who).await?;
                secure_peer_connection(&cfg.target, &signed_pk, &cfg.server_key, &mut conn).await?;
                Ok::<_, anyhow::Error>(conn)
            }
            .await;
            match r {
                Ok(conn) => Ok((conn, "relay", relay_srv)),
                Err(e) => Err(relay_err(e, &rs_srv, &uuid).await),
            }
        }
        _ => bail!("unexpected response from rendezvous server"),
    }
}

fn build_login_request(cfg: &Config, hash: &Hash, is_lan: bool) -> Message {
    let pw_bytes = if cfg.password.is_empty() {
        Vec::new()
    } else {
        let mut h1 = Sha256::new();
        h1.update(cfg.password.as_bytes());
        h1.update(hash.salt.as_bytes());
        let first = h1.finalize();
        let mut h2 = Sha256::new();
        h2.update(&first[..]);
        h2.update(hash.challenge.as_bytes());
        h2.finalize().to_vec()
    };

    let dec = decoding(false, false);
    let (max, fps) = link_limits(cfg, is_lan);
    let kbps = link::start_kbps(max, cfg.start_kbps, is_lan);
    let opt = OptionMessage {
        // 延迟优先：码率封顶在链路带宽以下（先按 1080p 算，拿到真实分辨率后再校准）
        image_quality: ImageQuality::NotSet.into(),
        custom_image_quality: custom_quality(kbps, fps, 1920, 1080),
        custom_fps: fps as i32,
        show_remote_cursor: option_message::BoolOption::Yes.into(),
        disable_audio: option_message::BoolOption::Yes.into(),
        disable_clipboard: if cfg.no_clip { option_message::BoolOption::Yes } else { option_message::BoolOption::No }.into(),
        supported_decoding: MessageField::some(dec),
        ..Default::default()
    };

    let mut lr = LoginRequest {
        username: cfg.peer_id.clone(),
        password: pw_bytes.into(),
        my_id: "majing-toolbox".to_string(),
        my_name: "MajingToolbox".to_string(),
        my_platform: if cfg!(target_os = "macos") {
            "macOS"
        } else if cfg!(target_os = "linux") {
            "Linux"
        } else {
            "Windows"
        }
        .to_string(),
        version: "1.5.5".to_string(),
        video_ack_required: false,
        session_id: rand::thread_rng().gen::<u64>(),
        option: MessageField::some(opt),
        ..Default::default()
    };
    if is_direct_target(&cfg.target) {
        lr.username = cfg.target.clone();
    }
    let mut msg = Message::new();
    msg.set_login_request(lr);
    msg
}

#[derive(Deserialize)]
#[serde(tag = "type")]
enum ClientCmd {
    #[serde(rename = "mouse")]
    Mouse {
        mask: i32,
        x: i32,
        y: i32,
        #[serde(default)]
        alt: bool,
        #[serde(default)]
        ctrl: bool,
        #[serde(default)]
        shift: bool,
        #[serde(default)]
        meta: bool,
    },
    #[serde(rename = "key")]
    Key {
        down: bool,
        #[serde(default)]
        press: bool,
        #[serde(default)]
        control_key: i32,
        #[serde(default)]
        unicode: u32,
        #[serde(default)]
        chr: u32,
        #[serde(default)]
        seq: String,
        #[serde(default)]
        modifiers: Vec<i32>,
    },
    #[serde(rename = "clipboard")]
    Clipboard {
        #[serde(default)]
        kind: String,
        #[serde(default)]
        text: String,
        #[serde(default)]
        data_b64: String,
        #[serde(default)]
        width: i32,
        #[serde(default)]
        height: i32,
    },
    #[serde(rename = "switch_display")]
    SwitchDisplay { display: i32 },
    #[serde(rename = "refresh_video")]
    RefreshVideo,
    #[serde(rename = "ctrl_alt_del")]
    CtrlAltDel,
    #[serde(rename = "quality")]
    Quality { level: String },
    #[serde(rename = "chroma")]
    Chroma { chroma: String },
    #[serde(rename = "codec")]
    Codec { prefer: String },
    /// 界面解码跟不上时临时降帧率（0 = 恢复默认）；核心按当前分辨率重发画质消息
    #[serde(rename = "fps")]
    Fps { fps: u32 },
}

fn peer_supports_multi_clip(version: &str, platform: &str) -> bool {
    let v = version.trim();
    if v.is_empty() {
        return true;
    }
    let parts: Vec<u32> = v
        .split('.')
        .take(3)
        .map(|s| s.chars().take_while(|c| c.is_ascii_digit()).collect::<String>().parse().unwrap_or(0))
        .collect();
    let maj = parts.first().copied().unwrap_or(0);
    let min = parts.get(1).copied().unwrap_or(0);
    let pat = parts.get(2).copied().unwrap_or(0);
    if (maj, min, pat) < (1, 3, 0) {
        return false;
    }
    if platform.eq_ignore_ascii_case("iOS") {
        return false;
    }
    if platform.eq_ignore_ascii_case("Android") && (maj, min, pat) < (1, 3, 3) {
        return false;
    }
    true
}

fn decode_png_to_rgba(png_bytes: &[u8]) -> Option<(Vec<u8>, i32, i32)> {
    let mut decoder = png::Decoder::new(std::io::Cursor::new(png_bytes));
    decoder.set_transformations(png::Transformations::EXPAND | png::Transformations::STRIP_16);
    let mut reader = decoder.read_info().ok()?;
    let info = reader.info();
    let w = info.width as usize;
    let h = info.height as usize;
    if w == 0 || h == 0 || w.checked_mul(h)? > 16_000_000 {
        return None;
    }
    let buf_size = reader.output_buffer_size();
    if buf_size == 0 || buf_size > 64 * 1024 * 1024 {
        return None;
    }
    let mut buf = vec![0u8; buf_size];
    let frame = reader.next_frame(&mut buf).ok()?;
    let src = &buf[..frame.buffer_size()];
    let rgba = match frame.color_type {
        png::ColorType::Rgba => src.to_vec(),
        png::ColorType::Rgb => {
            let mut out = Vec::with_capacity(w * h * 4);
            for px in src.chunks_exact(3) {
                out.extend_from_slice(&[px[0], px[1], px[2], 255]);
            }
            out
        }
        png::ColorType::Grayscale => {
            let mut out = Vec::with_capacity(w * h * 4);
            for &g in src {
                out.extend_from_slice(&[g, g, g, 255]);
            }
            out
        }
        png::ColorType::GrayscaleAlpha => {
            let mut out = Vec::with_capacity(w * h * 4);
            for px in src.chunks_exact(2) {
                out.extend_from_slice(&[px[0], px[0], px[0], px[1]]);
            }
            out
        }
        _ => return None,
    };
    if rgba.len() != w * h * 4 {
        return None;
    }
    Some((rgba, w as i32, h as i32))
}

fn encode_rgba_to_png(rgba: &[u8], width: i32, height: i32) -> Option<Vec<u8>> {
    if width <= 0 || height <= 0 {
        return None;
    }
    let w = width as usize;
    let h = height as usize;
    let expected = w.checked_mul(h)?.checked_mul(4)?;
    if rgba.len() < expected || expected > 64 * 1024 * 1024 {
        return None;
    }
    let mut out = Vec::new();
    {
        let mut enc = png::Encoder::new(&mut out, width as u32, height as u32);
        enc.set_color(png::ColorType::Rgba);
        enc.set_depth(png::BitDepth::Eight);
        enc.set_compression(png::Compression::Fast);
        let mut writer = enc.write_header().ok()?;
        writer.write_image_data(&rgba[..expected]).ok()?;
    }
    if out.is_empty() || out.len() > 16 * 1024 * 1024 {
        return None;
    }
    Some(out)
}

fn png_dims_from_ihdr(png_bytes: &[u8]) -> (i32, i32) {
    if png_bytes.len() >= 24 && &png_bytes[0..8] == b"\x89PNG\r\n\x1a\n" && &png_bytes[12..16] == b"IHDR" {
        let w = u32::from_be_bytes([png_bytes[16], png_bytes[17], png_bytes[18], png_bytes[19]]) as i32;
        let h = u32::from_be_bytes([png_bytes[20], png_bytes[21], png_bytes[22], png_bytes[23]]) as i32;
        if w > 0 && h > 0 {
            return (w, h);
        }
    }
    (0, 0)
}

fn cmd_to_rd_message(cmd: ClientCmd, clip_max: usize, peer_multi_clip: bool) -> Message {
    let mut msg = Message::new();
    match cmd {
        ClientCmd::Mouse {
            mask,
            x,
            y,
            alt,
            ctrl,
            shift,
            meta,
        } => {
            let mut me = MouseEvent {
                mask,
                x,
                y,
                ..Default::default()
            };
            if alt {
                me.modifiers.push(ControlKey::Alt.into());
            }
            if shift {
                me.modifiers.push(ControlKey::Shift.into());
            }
            if ctrl {
                me.modifiers.push(ControlKey::Control.into());
            }
            if meta {
                me.modifiers.push(ControlKey::Meta.into());
            }
            msg.set_mouse_event(me);
        }
        ClientCmd::Key {
            down,
            press,
            control_key,
            unicode,
            chr,
            seq,
            modifiers,
        } => {
            let mut ke = KeyEvent {
                down,
                press,
                mode: KeyboardMode::Legacy.into(),
                ..Default::default()
            };
            for m in modifiers {
                ke.modifiers.push(EnumOrUnknown::from_i32(m));
            }
            if control_key > 0 {
                ke.set_control_key(ControlKey::from_i32(control_key).unwrap_or(ControlKey::Unknown));
            } else if !seq.is_empty() {
                ke.set_seq(seq);
            } else if unicode > 0 {
                ke.set_unicode(unicode);
            } else if chr > 0 {
                ke.set_chr(chr);
            }
            msg.set_key_event(ke);
        }
        ClientCmd::Clipboard {
            kind,
            text,
            data_b64,
            width,
            height,
        } => {
            if kind == "image_png" && !data_b64.is_empty() {
                if let Ok(raw) = base64::engine::general_purpose::STANDARD.decode(data_b64.trim()) {
                    if !raw.is_empty() && raw.len() <= 16 * 1024 * 1024 {
                        let mut mc = MultiClipboards::new();
                        // 将 PNG 解码为 RGBA（zstd 压缩）发送 ImageRgba：
                        // Windows arboard 从 ImageRgba 写 CF_DIBV5（兼容画图/Word/WPS/微信/QQ 等所有应用），
                        // macOS 写 public.tiff，Linux 写单份 image/png（避免双粘贴问题）。
                        // 只发这一份：以前对 Windows 还附带原始 PNG，数据翻倍，公网上要多卡好几秒。
                        // 压完仍超过线路能接受的大小时，PNG 够小就改发 PNG。
                        let mut clip = Clipboard {
                            compress: false,
                            format: ClipboardFormat::ImagePng.into(),
                            ..Default::default()
                        };
                        (clip.width, clip.height) = if width > 0 && height > 0 { (width, height) } else { png_dims_from_ihdr(&raw) };
                        if let Some((rgba, dw, dh)) = decode_png_to_rgba(&raw) {
                            (clip.width, clip.height) = (dw, dh);
                            let c = compress(&rgba);
                            let is_comp = !c.is_empty() && c.len() < rgba.len();
                            let c = if is_comp { c } else { rgba };
                            if c.len() <= clip_max || raw.len() > clip_max {
                                clip.compress = is_comp;
                                clip.content = c.into();
                                clip.format = ClipboardFormat::ImageRgba.into();
                            }
                        }
                        if clip.content.is_empty() {
                            clip.content = raw.into();
                        }
                        mc.clipboards.push(clip);
                        msg.set_multi_clipboards(mc);
                    }
                }
            } else {
                let raw = text.into_bytes();
                let (content, is_comp) = if raw.len() > 1024 {
                    let c = compress(&raw);
                    if !c.is_empty() && c.len() < raw.len() {
                        (c, true)
                    } else {
                        (raw, false)
                    }
                } else {
                    (raw, false)
                };
                let cb = Clipboard {
                    compress: is_comp,
                    content: content.into(),
                    format: ClipboardFormat::Text.into(),
                    ..Default::default()
                };
                if peer_multi_clip {
                    let mut mc = MultiClipboards::new();
                    mc.clipboards.push(cb);
                    msg.set_multi_clipboards(mc);
                } else {
                    msg.set_clipboard(cb);
                }
            }
        }
        ClientCmd::SwitchDisplay { display } => {
            let mut m = Misc::new();
            m.set_switch_display(SwitchDisplay {
                display,
                ..Default::default()
            });
            msg.set_misc(m);
        }
        ClientCmd::RefreshVideo => {
            let mut m = Misc::new();
            m.set_refresh_video(true);
            msg.set_misc(m);
        }
        ClientCmd::CtrlAltDel => {
            let mut ke = KeyEvent {
                press: true,
                ..Default::default()
            };
            ke.set_control_key(ControlKey::CtrlAltDel);
            msg.set_key_event(ke);
        }
        ClientCmd::Quality { level } => {
            let q = match level.as_str() {
                "best" => ImageQuality::Best,
                "low" => ImageQuality::Low,
                _ => ImageQuality::Balanced,
            };
            let mut m = Misc::new();
            m.set_option(OptionMessage {
                image_quality: q.into(),
                ..Default::default()
            });
            msg.set_misc(m);
        }
        ClientCmd::Fps { .. } => {}
        ClientCmd::Chroma { .. } | ClientCmd::Codec { .. } => {
            // chroma：旧前端的 4:4:4 回退请求，现在一律 4:2:0；codec：公网下本机能硬解 H.265 时切过去
            let h265 = matches!(&cmd, ClientCmd::Codec { prefer } if prefer.eq_ignore_ascii_case("h265"));
            let vp9 = matches!(&cmd, ClientCmd::Codec { prefer } if prefer.eq_ignore_ascii_case("vp9"));
            let dec = decoding(h265, vp9);
            let mut m = Misc::new();
            m.set_option(OptionMessage {
                supported_decoding: MessageField::some(dec),
                ..Default::default()
            });
            msg.set_misc(m);
        }
    }
    msg
}

fn clipboard_to_ws_json(cbs: &[Clipboard]) -> Option<serde_json::Value> {
    let mut best_text: Option<String> = None;
    let mut best_png: Option<(Vec<u8>, i32, i32)> = None;
    let mut best_rgba: Option<(Vec<u8>, i32, i32)> = None;
    for cb in cbs {
        let Ok(fmt) = cb.format.enum_value() else { continue; };
        let raw = if cb.compress {
            decompress(&cb.content)
        } else {
            cb.content.to_vec()
        };
        if raw.is_empty() {
            continue;
        }
        match fmt {
            ClipboardFormat::Text => {
                if let Ok(t) = String::from_utf8(raw) {
                    if !t.is_empty() && best_text.is_none() {
                        best_text = Some(t);
                    }
                }
            }
            ClipboardFormat::ImagePng => {
                if raw.len() <= 16 * 1024 * 1024 && best_png.is_none() {
                    best_png = Some((raw, cb.width, cb.height));
                }
            }
            ClipboardFormat::ImageRgba => {
                if cb.width > 0 && cb.height > 0 && raw.len() <= 64 * 1024 * 1024 && best_rgba.is_none() {
                    best_rgba = Some((raw, cb.width, cb.height));
                }
            }
            _ => {}
        }
    }
    if let Some(text) = best_text {
        return Some(json!({"type": "clipboard", "kind": "text", "text": text}));
    }
    if let Some((png, width, height)) = best_png {
        let (w, h) = if width > 0 && height > 0 { (width, height) } else { png_dims_from_ihdr(&png) };
        let b64 = base64::engine::general_purpose::STANDARD.encode(&png);
        return Some(json!({
            "type": "clipboard",
            "kind": "image_png",
            "width": w,
            "height": h,
            "data_b64": b64,
        }));
    }
    if let Some((rgba, width, height)) = best_rgba {
        // 远端仅发 ImageRgba（如 Windows 截图）时先在 Rust 侧高速压成 PNG，避免十几 MB 原始 RGBA 经过 WebView2 IPC
        if let Some(png) = encode_rgba_to_png(&rgba, width, height) {
            let b64 = base64::engine::general_purpose::STANDARD.encode(&png);
            return Some(json!({
                "type": "clipboard",
                "kind": "image_png",
                "width": width,
                "height": height,
                "data_b64": b64,
            }));
        }
        let b64 = base64::engine::general_purpose::STANDARD.encode(&rgba);
        return Some(json!({
            "type": "clipboard",
            "kind": "image_rgba",
            "width": width,
            "height": height,
            "data_b64": b64,
        }));
    }
    None
}

fn pack_video_frames(codec_id: u8, display: i32, frames: &EncodedVideoFrames) -> Vec<Vec<u8>> {
    let mut out = Vec::with_capacity(frames.frames.len());
    for f in &frames.frames {
        let mut buf = Vec::with_capacity(12 + f.data.len());
        buf.push(0x01u8); // packet type = encoded video frame
        buf.push(codec_id);
        buf.push(if f.key { 1u8 } else { 0u8 });
        buf.push((display.max(0) & 0xFF) as u8);
        buf.extend_from_slice(&f.pts.to_be_bytes());
        // H.264 关键帧：给 SPS 补上“不重排序”，否则浏览器硬解会先攒 4 帧再出画面（约 +130 ms）
        let patched = if codec_id == 3 && f.key { h264sps::patch_annexb(&f.data) } else { None };
        buf.extend_from_slice(patched.as_deref().unwrap_or(&f.data));
        out.push(buf);
    }
    out
}

async fn preconnect_rustdesk(cfg: Config) -> Result<(RdStream, &'static str, String, Vec<Bytes>)> {
    let mut tries = 0;
    let (mut rd, mode, peer_ip) = loop {
        let t = std::time::Instant::now();
        match connect_rustdesk(&cfg).await {
            Ok(x) => break x,
            // 刚给代理加完绕过路由时，第一下常常立刻失败（网络不可达），隔一会儿就好
            Err(e) if tries < 3 && t.elapsed() < Duration::from_secs(1) && e.chain().any(|c| c.is::<io::Error>()) => {
                eprintln!("connect retry: {e:#}");
                tries += 1;
                tokio::time::sleep(Duration::from_millis(400)).await;
            }
            Err(e) => return Err(e),
        }
    };
    let mut pending = Vec::new();
    // Eagerly read the first frame (usually Hash) and send LoginRequest immediately while WebView2 mounts & opens WS
    if let Ok(Some(Ok(bytes))) = timeout(Duration::from_secs(6), rd.next()).await {
        if let Ok(msg) = Message::parse_from_bytes(&bytes) {
            if let Some(message::Union::Hash(h)) = msg.union {
                let lr = build_login_request(&cfg, &h, mode == "lan");
                rd.send(&lr).await?;
                return Ok((rd, mode, peer_ip, pending));
            }
        }
        pending.push(Bytes::from(bytes));
    }
    Ok((rd, mode, peer_ip, pending))
}

/// 收到一半的消息超过这么大，就算“对方在传大内容”（公网关键帧一般 100～300 KB）
const BULK_IN: usize = 700 * 1024;

/// 有一条不小的消息正收到一半，多半就是要的那个关键帧
fn receiving_big(rd: &RdReader) -> bool {
    rd.partial().is_some_and(|(_, n, _)| n > 24 * 1024)
}

/// 断在对方的大图片上：告诉 Python，下次重连不同步剪贴板，否则对方一连上又重发一遍、再断一次
fn note_bulk_dead(rd: &RdReader) {
    if rd.partial().is_some_and(|(_, n, _)| n > BULK_IN) {
        eprintln!("BULK_IN_DEAD");
    }
}

async fn finish_page(page: &PageOut, task: tokio::task::JoinHandle<()>) {
    page.end();
    let _ = timeout(Duration::from_millis(1500), task).await;
}

async fn handle_ws_session(
    tcp: tokio::net::TcpStream,
    expected_token: String,
    cfg: Config,
    pre_task: tokio::task::JoinHandle<Result<(RdStream, &'static str, String, Vec<Bytes>)>>,
) -> Result<()> {
    let _ = tcp.set_nodelay(true);
    let ws = accept_hdr_async(tcp, |req: &Request, resp: Response| {
        let uri = req.uri().to_string();
        let ok = uri
            .split("token=")
            .nth(1)
            .map(|rest| rest.split('&').next().unwrap_or("") == expected_token)
            .unwrap_or(false);
        if ok {
            Ok(resp)
        } else {
            let mut err = ErrorResponse::new(Some("Forbidden".to_string()));
            *err.status_mut() = StatusCode::FORBIDDEN;
            Err(err)
        }
    })
    .await?;

    let (ws_tx, mut ws_rx) = ws.split();
    let gone = Arc::new(Notify::new());
    let (mut page, page_task) = PageOut::start(ws_tx, Duration::from_millis(500), gone.clone());
    page.text(json!({"type": "status", "state": "connecting", "text": "正在建立 RustDesk 加密连接…"}));

    let pre_res = match pre_task.await {
        Ok(r) => r,
        Err(e) => Err(anyhow!("预连接任务中断：{e}")),
    };
    let (rd, mode, peer_ip, mut pending) = match pre_res {
        Ok(x) => x,
        Err(e) => {
            page.text(json!({"type": "error", "message": format!("连接远端失败：{e}")}));
            eprintln!("connect failed: {e:#}");
            finish_page(&page, page_task).await;
            return Err(e);
        }
    };

    page.text(json!({"type": "status", "state": "authenticating", "mode": mode, "peer_ip": peer_ip, "text": "连接已建立，正在认证…"}));

    // 主循环只收消息、往队列里放，从不等网络（为什么见 link.rs）
    // MAJING_RD_MODE：测试用，直连本机假被控端时按公网的规矩走
    let mode = match env::var("MAJING_RD_MODE").as_deref() {
        Ok("p2p") => "p2p",
        Ok("relay") => "relay",
        _ => mode,
    };
    let lan = mode == "lan";
    eprintln!("session start: mode={mode} peer={peer_ip} no_clip={}", cfg.no_clip);
    if !lan {
        page.set_max_age(Duration::from_millis(1500));
    }
    // 剪贴板大内容上限：再大就不同步并说明，否则发送期间键鼠要排在后面等
    let clip_max: usize = match mode {
        "lan" => 24 << 20,
        "p2p" => 6 << 20,
        _ => 3 << 19,
    };
    let dead = Arc::new(Notify::new());
    let (mut rd, wr, enc) = link::split(rd)?;
    let out = RdOut::start(wr, enc, Duration::from_millis(if lan { 150 } else { 1200 }), if lan { clip_max } else { 1 << 20 }, dead.clone());
    let mut gate = KeyGate::new(Duration::from_millis(if lan { 1000 } else { 5000 }));
    let mut login_at: Option<std::time::Instant> = None;
    let mut net_state = String::new();
    // 内网探得勤一点：堵了大半秒内就能降下来
    let mut hb_tick = tokio::time::interval(Duration::from_millis(if lan { 350 } else { 700 }));
    hb_tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    // 每 0.3 秒给界面发一次本机时间：它和视频帧走同一条 WebSocket、按顺序到，界面据此算出自己积压了多久
    let mut lag_tick = tokio::time::interval(Duration::from_millis(300));
    lag_tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    let mut hb_seq: i64 = 1;
    let mut logged_in = false;
    let mut ping_inflight: Option<(i64, std::time::Instant)> = None;
    let mut peer_platform = String::new();
    let (link_kbps, link_fps) = link_limits(&cfg, lan);
    let mut rate = RateCtl::new(link_kbps, cfg.start_kbps, lan);
    // 最近一秒多实际收到的速度：(时刻, 累计字节) 每 0.3 秒记一次
    // 正在传（或刚传完）大图、大段文字：这时延迟高是它占的，不是画面堵了，不能拿来降码率
    let mut bulk_at: Option<std::time::Instant> = None;
    let mut rx_log: std::collections::VecDeque<(std::time::Instant, u64)> = Default::default();
    // 当前生效的帧率（界面解码跟不上时会临时调低）和远端屏幕尺寸，切屏/重发画质时沿用
    let mut cur_fps = link_fps;
    let (mut cur_w, mut cur_h) = (0i32, 0i32);
    let mut peer_multi_clip = true;
    loop {
        let bytes = if !pending.is_empty() {
            pending.remove(0)
        } else {
            tokio::select! {
                rd_item = rd.next() => {
                    let Some(res) = rd_item else {
                        eprintln!("peer closed");
                        note_bulk_dead(&rd);
                        page.text(json!({"type":"closed","reason":"远端已断开连接"}));
                        break;
                    };
                    match res {
                        Ok(b) => {
                            Bytes::from(b)
                        }
                        Err(e) => {
                            eprintln!("recv failed: {e}");
                            note_bulk_dead(&rd);
                            page.text(json!({"type":"error","message":format!("网络中断：{e}")}));
                            break;
                        }
                    }
                }
                ws_item = ws_rx.next() => {
                    match ws_item {
                        Some(Ok(WsMsg::Text(txt))) => {
                            if let Ok(cmd) = serde_json::from_str::<ClientCmd>(&txt) {
                                if let ClientCmd::Fps { fps } = cmd {
                                    cur_fps = if fps == 0 { link_fps } else { fps.clamp(5, link_fps.max(5)) };
                                    if cur_w > 0 && cur_h > 0 {
                                        out.send(&quality_message(rate.kbps, cur_fps, cur_w, cur_h));
                                    }
                                    continue;
                                }
                                match &cmd {
                                    ClientCmd::RefreshVideo => {
                                        gate.want();
                                        if gate.fire(receiving_big(&rd)) {
                                            out.send(&cmd_to_rd_message(cmd, clip_max, peer_multi_clip));
                                        }
                                    }
                                    ClientCmd::Mouse { mask, .. } => {
                                        let (mv, menu) = (*mask == 0, *mask == (2 << 3 | 2));
                                        out.input(&cmd_to_rd_message(cmd, clip_max, peer_multi_clip), mv, false, menu);
                                    }
                                    ClientCmd::Key { down, chr, control_key, modifiers, .. } => {
                                        let has = |k: ControlKey| modifiers.contains(&k.value());
                                        let paste = *down
                                            && ((matches!(*chr, 86 | 118) && (has(ControlKey::Control) || has(ControlKey::Meta)))
                                                || (*control_key == ControlKey::Insert.value() && has(ControlKey::Shift)));
                                        out.input(&cmd_to_rd_message(cmd, clip_max, peer_multi_clip), false, paste, false);
                                    }
                                    ClientCmd::Clipboard { kind, text, .. } => {
                                        if cfg.no_clip {
                                            continue;
                                        }
                                        if kind != "image_png" && text.len() <= 64 * 1024 {
                                            out.clip(None, true);
                                            out.send(&cmd_to_rd_message(cmd, clip_max, peer_multi_clip));
                                            continue;
                                        }
                                        // 图片和大段文字：后台压缩，等手停下来或真要粘贴时再发
                                        let (p, multi) = (page.clone(), peer_multi_clip);
                                        let job = tokio::task::spawn_blocking(move || {
                                            let b = cmd_to_rd_message(cmd, clip_max, multi).write_to_bytes().ok()?;
                                            if b.len() > clip_max + 4096 {
                                                p.text(json!({"type":"notice","text":format!("复制的内容太大（{:.1} MB），公网下没有同步给对方", b.len() as f64 / 1048576.0)}));
                                                return None;
                                            }
                                            Some(b)
                                        });
                                        // 公网刚连上时发来的是早先的剪贴板，多半用不上：等真的粘贴再传
                                        let fresh = login_at.is_some_and(|t| t.elapsed() > Duration::from_secs(2));
                                        out.clip(Some(job), lan || fresh);
                                    }
                                    _ => out.send(&cmd_to_rd_message(cmd, clip_max, peer_multi_clip)),
                                }
                            }
                            continue;
                        }
                        Some(Ok(WsMsg::Close(_))) | None => break,
                        Some(Err(_)) => break,
                        _ => continue,
                    }
                }
                _ = gone.notified() => break,
                _ = dead.notified() => {
                    page.text(json!({"type":"closed","reason":"远端连接已中断"}));
                    break;
                }
                _ = page.want_key.notified() => {
                    gate.want();
                    if gate.fire(receiving_big(&rd)) {
                        out.send(&cmd_to_rd_message(ClientCmd::RefreshVideo, clip_max, peer_multi_clip));
                    }
                    continue;
                }
                _ = lag_tick.tick() => {
                    rx_log.push_back((std::time::Instant::now(), rd.rx_bytes));
                    if out.progress().is_some() || rd.partial().is_some_and(|(_, n, _)| n > BULK_IN) {
                        bulk_at = Some(std::time::Instant::now());
                    }
                    if rx_log.len() > 5 {
                        rx_log.pop_front();
                    }
                    if logged_in {
                        let t = std::time::SystemTime::now()
                            .duration_since(std::time::UNIX_EPOCH)
                            .map(|d| d.as_millis() as u64)
                            .unwrap_or(0);
                        page.latest("tick", json!({"type":"tick","t":t}));
                        if gate.fire(receiving_big(&rd)) {
                            out.send(&cmd_to_rd_message(ClientCmd::RefreshVideo, clip_max, peer_multi_clip));
                        }
                        // 线路状态：长时间没动静、正在传大内容，都让界面说一声，别让人以为死机了
                        let now = if rd.last_rx.elapsed() >= Duration::from_millis(3200) {
                            json!({"type":"net","state":"weak"})
                        } else if let Some((have, need, _)) = rd.partial().filter(|(_, n, d)| *n > BULK_IN && d.as_millis() > 600) {
                            json!({"type":"net","state":"recv","pct":have * 100 / need.max(1)})
                        } else if let Some((sent, total)) = out.progress() {
                            json!({"type":"net","state":"send","pct":sent * 100 / total.max(1)})
                        } else {
                            json!({"type":"net","state":"ok"})
                        };
                        let key = now.to_string();
                        if key != net_state {
                            if key.contains("weak") || net_state.contains("weak") {
                                eprintln!("net: {key}");
                            }
                            net_state = key;
                            page.latest("net", now);
                        }
                    }
                    continue;
                }
                _ = hb_tick.tick() => {
                    let idle = rd.last_rx.elapsed();
                    if idle >= Duration::from_secs(9) {
                        eprintln!("no data for {} ms, closing", idle.as_millis());
                        note_bulk_dead(&rd);
                        page.text(json!({"type":"closed","reason":"远端无响应，连接已中断"}));
                        break;
                    }
                    // 上一次探测还没回来：不再叠加，把已经等的时间当延迟报给界面
                    if let Some((_, sent)) = ping_inflight {
                        let ms = sent.elapsed().as_millis() as u64;
                        if ms < 6000 {
                            if logged_in && ms > 1000 {
                                page.latest("rtt", json!({"type":"rtt","ms":ms}));
                            }
                            continue;
                        }
                    }
                    if logged_in || idle >= Duration::from_secs(4) {
                        hb_seq = hb_seq.wrapping_add(1);
                        let mut ping = Message::new();
                        ping.set_test_delay(TestDelay {
                            time: hb_seq,
                            from_client: true,
                            ..Default::default()
                        });
                        ping_inflight = Some((hb_seq, std::time::Instant::now()));
                        out.send(&ping);
                    }
                    continue;
                }
            }
        };
        let Ok(msg) = Message::parse_from_bytes(&bytes) else { continue; };
        match msg.union {
            Some(message::Union::Hash(h)) => {
                let lr = build_login_request(&cfg, &h, mode == "lan");
                out.send(&lr);
            }
            Some(message::Union::LoginResponse(lr)) => {
                match lr.union {
                    Some(base::protos::message::login_response::Union::Error(err)) => {
                        page.text(json!({"type":"error","message":err}));
                        break;
                    }
                    Some(base::protos::message::login_response::Union::PeerInfo(pi)) => {
                        peer_platform = pi.platform.clone();
                        peer_multi_clip = peer_supports_multi_clip(&pi.version, &pi.platform);
                        let displays: Vec<_> = pi.displays.iter().enumerate().map(|(idx, d)| {
                            json!({
                                "idx": idx,
                                "x": d.x,
                                "y": d.y,
                                "width": d.width,
                                "height": d.height,
                                "name": d.name,
                                "online": d.online,
                                "cursor_embedded": d.cursor_embedded,
                                "scale": d.scale,
                            })
                        }).collect();
                        let payload = json!({
                            "type": "peer_info",
                            "hostname": pi.hostname,
                            "username": pi.username,
                            "platform": pi.platform,
                            "version": pi.version,
                            "current_display": pi.current_display,
                            "displays": displays,
                            "mode": mode,
                            "no_clip": cfg.no_clip,
                            "peer_ip": peer_ip,
                        });
                        page.text(payload);
                        logged_in = true;
                        login_at = Some(std::time::Instant::now());
                        eprintln!("logged in: {} {} {}x{}", pi.platform, pi.version, pi.displays.first().map_or(0, |d| d.width), pi.displays.first().map_or(0, |d| d.height));
                        // 按当前屏幕的真实分辨率重算码率上限
                        let cur = pi.displays.get(pi.current_display.max(0) as usize);
                        let (dw, dh) = cur.map(|d| (d.width, d.height)).unwrap_or((0, 0));
                        if dw > 0 && dh > 0 {
                            (cur_w, cur_h) = (dw, dh);
                        }
                        out.send(&quality_message(rate.kbps, cur_fps, dw, dh));
                        // 建连后立即发一次延迟探测，避免等待首个心跳周期
                        hb_seq = hb_seq.wrapping_add(1);
                        let mut ping = Message::new();
                        ping.set_test_delay(TestDelay {
                            time: hb_seq,
                            from_client: true,
                            ..Default::default()
                        });
                        ping_inflight = Some((hb_seq, std::time::Instant::now()));
                        out.send(&ping);
                    }
                    _ => {}
                }
            }
            Some(message::Union::PeerInfo(pi)) => {
                // 远端分辨率/显示器布局动态变更时 RustDesk 会发独立的 Message::PeerInfo，同步转发给前端更新鼠标映射坐标系
                if !pi.platform.is_empty() {
                    peer_platform = pi.platform.clone();
                }
                if !pi.version.is_empty() {
                    peer_multi_clip = peer_supports_multi_clip(&pi.version, &peer_platform);
                }
                let displays: Vec<_> = pi.displays.iter().enumerate().map(|(idx, d)| {
                    json!({
                        "idx": idx,
                        "x": d.x,
                        "y": d.y,
                        "width": d.width,
                        "height": d.height,
                        "name": d.name,
                        "online": d.online,
                        "cursor_embedded": d.cursor_embedded,
                        "scale": d.scale,
                    })
                }).collect();
                let payload = json!({
                    "type": "peer_info",
                    "hostname": pi.hostname,
                    "username": pi.username,
                    "platform": pi.platform,
                    "version": pi.version,
                    "current_display": pi.current_display,
                    "displays": displays,
                    "mode": mode,
                    "peer_ip": peer_ip,
                });
                page.text(payload);
                let cur = pi.displays.get(pi.current_display.max(0) as usize);
                let (dw, dh) = cur.map(|d| (d.width, d.height)).unwrap_or((0, 0));
                if dw > 0 && dh > 0 {
                    (cur_w, cur_h) = (dw, dh);
                    out.send(&quality_message(rate.kbps, cur_fps, dw, dh));
                }
            }
            Some(message::Union::VideoFrame(vf)) => {
                let disp = vf.display;
                let packets = match vf.union {
                    Some(video_frame::Union::Vp9s(fs)) => pack_video_frames(1, disp, &fs),
                    Some(video_frame::Union::Vp8s(fs)) => pack_video_frames(2, disp, &fs),
                    Some(video_frame::Union::H264s(fs)) => pack_video_frames(3, disp, &fs),
                    Some(video_frame::Union::Av1s(fs)) => pack_video_frames(4, disp, &fs),
                    Some(video_frame::Union::H265s(fs)) => pack_video_frames(5, disp, &fs),
                    _ => Vec::new(),
                };
                for pkt in packets {
                    let key = pkt.get(2) == Some(&1);
                    if key {
                        gate.got();
                    }
                    page.video(pkt, key);
                }
            }
            Some(message::Union::TestDelay(td)) => {
                if !td.from_client {
                    let mut echo = Message::new();
                    echo.set_test_delay(TestDelay {
                        time: td.time,
                        from_client: false,
                        last_delay: td.last_delay,
                        target_bitrate: td.target_bitrate,
                        ..Default::default()
                    });
                    out.send(&echo);
                    if td.last_delay > 0 && ping_inflight.is_none() {
                        page.text(json!({"type":"rtt","ms":td.last_delay}));
                    }
                } else if let Some((seq, sent)) = ping_inflight {
                    if seq == td.time {
                        ping_inflight = None;
                        let rtt_ms = sent.elapsed().as_millis().min(9999) as u64;
                        let rx = rx_log.front().map_or(0, |(t, b)| ((rd.rx_bytes - b) as f64 * 8.0 / t.elapsed().as_millis().max(200) as f64) as u32);
                        let bulk = out.progress().is_some() || bulk_at.is_some_and(|t| t.elapsed().as_secs() < 4);
                        if let Some(k) = (!bulk && cur_w > 0).then(|| rate.sample(rtt_ms, rx)).flatten() {
                            eprintln!("rate -> {k} kbps (rtt {rtt_ms} ms, rx {rx} kbps)");
                            out.send(&quality_message(k, cur_fps, cur_w, cur_h));
                        }
                        page.text(json!({"type":"rtt","ms":rtt_ms}));
                    }
                }
            }
            Some(message::Union::Clipboard(cb)) => {
                // 解压和转 PNG 要几十到几百毫秒，放后台，别挡住画面
                let p = page.clone();
                tokio::task::spawn_blocking(move || {
                    if let Some(v) = clipboard_to_ws_json(&[cb]) {
                        p.text(v);
                    }
                });
            }
            Some(message::Union::MultiClipboards(mc)) => {
                // 解压和转 PNG 要几十到几百毫秒，放后台，别挡住画面
                let p = page.clone();
                tokio::task::spawn_blocking(move || {
                    if let Some(v) = clipboard_to_ws_json(&mc.clipboards) {
                        p.text(v);
                    }
                });
            }
            Some(message::Union::CursorData(cd)) => {
                let rgba = decompress(&cd.colors);
                let raw = if rgba.is_empty() { cd.colors.to_vec() } else { rgba };
                let b64 = base64::engine::general_purpose::STANDARD.encode(&raw);
                page.text(json!({
                    "type": "cursor_data",
                    "id": cd.id.to_string(),
                    "hotx": cd.hotx,
                    "hoty": cd.hoty,
                    "width": cd.width,
                    "height": cd.height,
                    "rgba_b64": b64,
                }));
            }
            Some(message::Union::CursorId(cid)) => {
                page.text(json!({"type":"cursor_id","id":cid.to_string()}));
            }
            Some(message::Union::CursorPosition(cp)) => {
                page.latest("cursor", json!({"type":"cursor_pos","x":cp.x,"y":cp.y}));
            }
            Some(message::Union::Misc(m)) => {
                match m.union {
                    Some(misc::Union::SwitchDisplay(sd)) => {
                        page.text(json!({
                            "type": "switch_display",
                            "display": sd.display,
                            "x": sd.x,
                            "y": sd.y,
                            "width": sd.width,
                            "height": sd.height,
                            "cursor_embedded": sd.cursor_embedded,
                        }));
                        (cur_w, cur_h) = (sd.width, sd.height);
                        out.send(&quality_message(rate.kbps, cur_fps, sd.width, sd.height));
                    }
                    Some(misc::Union::CloseReason(reason)) => {
                        page.text(json!({"type":"closed","reason":reason}));
                        break;
                    }
                    _ => {}
                }
            }
            Some(message::Union::MessageBox(mb)) => {
                if mb.msgtype == "error" || !mb.text.is_empty() {
                    page.text(json!({"type":"msgbox","msgtype":mb.msgtype,"title":mb.title,"text":mb.text}));
                }
            }
            _ => {}
        }
    }
    finish_page(&page, page_task).await;
    Ok(())
}

#[tokio::main]
async fn main() -> Result<()> {
    let args: Vec<String> = env::args().collect();
    if args.iter().any(|a| a == "--agent-version") {
        println!("{}", agent::AGENT_VERSION);
        return Ok(());
    }
    if args.iter().any(|a| a == "--agent") {
        return agent::run_agent().await;
    }
    // 工具箱进程显示被控端悬浮窗：标准输入收指令、标准输出报「断开」（见 hud::serve_stdin）
    if args.iter().any(|a| a == "--hud-serve") {
        agent::init_process_for_demo();
        hud::serve_stdin();
        return Ok(());
    }
    // 测试用：只跑“连回主控”这一段（--rev-demo 地址 端口 假桌面端口，口令在 MJ_SEC 里）
    #[cfg(windows)]
    if let Some(i) = args.iter().position(|a| a == "--rev-demo") {
        let num = |k: usize| args.get(i + k).and_then(|v| v.parse::<u16>().ok()).unwrap_or(0);
        agent::rev_demo(args.get(i + 1).map(String::as_str).unwrap_or(""), num(2), num(3)).await;
        return Ok(());
    }
    // 测试用：弹出被控端悬浮窗几秒看样子（--hud-demo [秒数] [用户名]），不连任何东西
    if let Some(i) = args.iter().position(|a| a == "--hud-demo") {
        let secs: u64 = args.get(i + 1).and_then(|v| v.parse().ok()).unwrap_or(5);
        let name = args.get(i + 2).cloned().unwrap_or_else(|| "码境用户".to_string());
        agent::init_process_for_demo();
        hud::show_hud(name, None, 0, std::sync::Arc::new(|| {}));
        tokio::time::sleep(Duration::from_secs(secs)).await;
        hud::hide_hud();
        return Ok(());
    }

    let _ = hbb_common::sodiumoxide::init();
    let cfg = parse_args()?;
    // 发给界面的系统缓冲别太大：界面卡住时旧画面会先攒在里面，恢复后还得一张张看完
    let sock = TcpSocket::new_v4()?;
    let _ = sock.set_send_buffer_size(256 * 1024);
    sock.bind(SocketAddr::from(([127, 0, 0, 1], 0)))?;
    let listener = sock.listen(8)?;
    let port = listener.local_addr()?.port();
    let mut tok_bytes = [0u8; 18];
    rand::thread_rng().fill(&mut tok_bytes);
    let token = base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(tok_bytes);
    let ws_url = format!("ws://127.0.0.1:{port}/rd?token={token}");

    // Emit single startup JSON line for Python parent to read immediately
    println!("{}", json!({"ok": true, "ws_url": ws_url, "port": port}));
    let _ = io::stdout().flush();

    // Start connecting + authenticating to the remote RustDesk peer immediately in parallel with WebView2 WS attach
    let pre_task = tokio::spawn(preconnect_rustdesk(cfg.clone()));

    // Wait up to 30 seconds for WebView2 to open the WebSocket, then serve this session
    let accept_res = timeout(Duration::from_secs(30), listener.accept()).await;
    if let Ok(Ok((tcp, _))) = accept_res {
        let _ = handle_ws_session(tcp, token, cfg, pre_task).await;
    } else {
        pre_task.abort();
    }
    Ok(())
}
