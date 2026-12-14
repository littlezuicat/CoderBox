//! 给 H.264 的 SPS 补上“不重排序”声明，降低浏览器硬解的出帧延迟。
//!
//! 被控端（NVENC 等）编出的低延迟码流没有 B 帧，但 SPS 的 VUI 里常常没写 `bitstream_restriction`。
//! 浏览器（Chromium）的 H.264 解码器看不到 `max_num_reorder_frames` 时会按 DPB 最大值先攒几帧再输出：
//! 1080p Level 4.1 = 4 帧，30 帧/秒下就是约 130 毫秒（2026-12-15 在 622 上实测解码中位 125 ms）。
//! 这里在 SPS 末尾补上 `bitstream_restriction_flag=1, max_num_reorder_frames=0`（Sunshine 等串流软件同样这么做）。
//! 已经写了 bitstream_restriction 的 SPS 原样不动（那可能真有 B 帧）；解析不了的也原样不动。

struct BitReader<'a> {
    data: &'a [u8],
    pos: usize, // 比特位置
}

impl<'a> BitReader<'a> {
    fn new(data: &'a [u8]) -> Self {
        Self { data, pos: 0 }
    }
    fn bit(&mut self) -> Option<u32> {
        let byte = *self.data.get(self.pos / 8)?;
        let b = (byte >> (7 - (self.pos % 8))) & 1;
        self.pos += 1;
        Some(b as u32)
    }
    fn u(&mut self, n: usize) -> Option<u32> {
        let mut v = 0u32;
        for _ in 0..n {
            v = (v << 1) | self.bit()?;
        }
        Some(v)
    }
    fn ue(&mut self) -> Option<u32> {
        let mut zeros = 0;
        while self.bit()? == 0 {
            zeros += 1;
            if zeros > 31 {
                return None;
            }
        }
        let rest = self.u(zeros)?;
        Some(((1u64 << zeros) - 1 + rest as u64) as u32)
    }
    fn se(&mut self) -> Option<i32> {
        let k = self.ue()? as i64;
        Some(if k & 1 == 1 { ((k + 1) / 2) as i32 } else { -(k / 2) as i32 })
    }
}

struct BitWriter {
    out: Vec<u8>,
    nbits: usize,
}

impl BitWriter {
    fn new() -> Self {
        Self { out: Vec::new(), nbits: 0 }
    }
    fn bit(&mut self, b: u32) {
        if self.nbits % 8 == 0 {
            self.out.push(0);
        }
        if b & 1 == 1 {
            let last = self.out.len() - 1;
            self.out[last] |= 1 << (7 - (self.nbits % 8));
        }
        self.nbits += 1;
    }
    fn ue(&mut self, v: u32) {
        let x = v as u64 + 1;
        let len = 64 - x.leading_zeros() as usize;
        for _ in 0..len - 1 {
            self.bit(0);
        }
        for i in (0..len).rev() {
            self.bit(((x >> i) & 1) as u32);
        }
    }
    /// rbsp_trailing_bits：一个 1，再补 0 到字节对齐
    fn trailing(&mut self) {
        self.bit(1);
        while self.nbits % 8 != 0 {
            self.bit(0);
        }
    }
}

/// 去掉防竞争字节（00 00 03 → 00 00）
fn unescape(src: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(src.len());
    let mut zeros = 0;
    for &b in src {
        if zeros >= 2 && b == 3 {
            zeros = 0;
            continue;
        }
        out.push(b);
        zeros = if b == 0 { zeros + 1 } else { 0 };
    }
    out
}

/// 加回防竞争字节
fn escape(src: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(src.len() + 8);
    let mut zeros = 0;
    for &b in src {
        if zeros >= 2 && b <= 3 {
            out.push(3);
            zeros = 0;
        }
        out.push(b);
        zeros = if b == 0 { zeros + 1 } else { 0 };
    }
    out
}

fn skip_scaling_list(r: &mut BitReader, size: usize) -> Option<()> {
    let (mut last, mut next) = (8i32, 8i32);
    for _ in 0..size {
        if next != 0 {
            let delta = r.se()?;
            next = (last + delta + 256) % 256;
        }
        if next != 0 {
            last = next;
        }
    }
    Some(())
}

fn skip_hrd(r: &mut BitReader) -> Option<()> {
    let cnt = r.ue()? + 1;
    if cnt > 32 {
        return None;
    }
    r.u(4)?;
    r.u(4)?;
    for _ in 0..cnt {
        r.ue()?;
        r.ue()?;
        r.u(1)?;
    }
    r.u(20)?; // 四个 5 比特的长度字段
    Some(())
}

/// SPS 里需要的位置信息
struct SpsInfo {
    max_num_ref_frames: u32,
    /// vui_parameters_present_flag 所在比特位
    vui_flag_pos: usize,
    vui_present: bool,
    /// bitstream_restriction_flag 所在比特位（只在有 VUI 时有）
    br_flag_pos: usize,
    br_present: bool,
}

/// rbsp = 去掉 NAL 头字节和防竞争字节后的 SPS 内容
fn parse_sps(rbsp: &[u8]) -> Option<SpsInfo> {
    let mut r = BitReader::new(rbsp);
    let profile = r.u(8)?;
    r.u(8)?;
    r.u(8)?;
    r.ue()?; // seq_parameter_set_id
    if matches!(profile, 100 | 110 | 122 | 244 | 44 | 83 | 86 | 118 | 128 | 138 | 139 | 134 | 135) {
        let chroma = r.ue()?;
        if chroma == 3 {
            r.u(1)?;
        }
        r.ue()?;
        r.ue()?;
        r.u(1)?;
        if r.u(1)? == 1 {
            let lists = if chroma == 3 { 12 } else { 8 };
            for i in 0..lists {
                if r.u(1)? == 1 {
                    skip_scaling_list(&mut r, if i < 6 { 16 } else { 64 })?;
                }
            }
        }
    }
    r.ue()?; // log2_max_frame_num_minus4
    let poc_type = r.ue()?;
    if poc_type == 0 {
        r.ue()?;
    } else if poc_type == 1 {
        r.u(1)?;
        r.se()?;
        r.se()?;
        let n = r.ue()?;
        if n > 255 {
            return None;
        }
        for _ in 0..n {
            r.se()?;
        }
    }
    let max_num_ref_frames = r.ue()?;
    r.u(1)?;
    r.ue()?;
    r.ue()?;
    if r.u(1)? == 0 {
        r.u(1)?; // mb_adaptive_frame_field_flag
    }
    r.u(1)?; // direct_8x8_inference_flag
    if r.u(1)? == 1 {
        r.ue()?;
        r.ue()?;
        r.ue()?;
        r.ue()?;
    }
    let vui_flag_pos = r.pos;
    let vui_present = r.u(1)? == 1;
    let mut br_flag_pos = 0;
    let mut br_present = false;
    if vui_present {
        if r.u(1)? == 1 {
            if r.u(8)? == 255 {
                r.u(16)?;
                r.u(16)?;
            }
        }
        if r.u(1)? == 1 {
            r.u(1)?;
        }
        if r.u(1)? == 1 {
            r.u(3)?;
            r.u(1)?;
            if r.u(1)? == 1 {
                r.u(24)?;
            }
        }
        if r.u(1)? == 1 {
            r.ue()?;
            r.ue()?;
        }
        if r.u(1)? == 1 {
            r.u(32)?;
            r.u(32)?;
            r.u(1)?;
        }
        let nal_hrd = r.u(1)? == 1;
        if nal_hrd {
            skip_hrd(&mut r)?;
        }
        let vcl_hrd = r.u(1)? == 1;
        if vcl_hrd {
            skip_hrd(&mut r)?;
        }
        if nal_hrd || vcl_hrd {
            r.u(1)?; // low_delay_hrd_flag
        }
        r.u(1)?; // pic_struct_present_flag
        br_flag_pos = r.pos;
        br_present = r.u(1)? == 1;
    }
    // 后面只能剩 rbsp_trailing_bits（一个 1 + 若干 0），否则说明解析有误，不动它
    if !br_present {
        let tail = if vui_present { br_flag_pos + 1 } else { vui_flag_pos + 1 };
        let mut t = BitReader::new(rbsp);
        t.pos = tail;
        if t.bit()? != 1 {
            return None;
        }
        while let Some(b) = t.bit() {
            if b != 0 {
                return None;
            }
        }
    }
    Some(SpsInfo { max_num_ref_frames, vui_flag_pos, vui_present, br_flag_pos, br_present })
}

/// nal = 不含起始码的完整 SPS NAL（第一个字节是 NAL 头 0x67 一类）。不需要改或改不了时返回 None。
pub fn patch_sps(nal: &[u8]) -> Option<Vec<u8>> {
    if nal.len() < 4 || nal[0] & 0x1f != 7 {
        return None;
    }
    let rbsp = unescape(&nal[1..]);
    let info = parse_sps(&rbsp)?;
    if info.br_present {
        return None;
    }
    let keep = if info.vui_present { info.br_flag_pos } else { info.vui_flag_pos };
    let mut w = BitWriter::new();
    let mut r = BitReader::new(&rbsp);
    for _ in 0..keep {
        w.bit(r.bit()?);
    }
    if !info.vui_present {
        w.bit(1); // vui_parameters_present_flag
        for _ in 0..8 {
            // aspect_ratio / overscan / video_signal / chroma_loc / timing / nal_hrd / vcl_hrd / pic_struct 全部不写
            w.bit(0);
        }
    }
    w.bit(1); // bitstream_restriction_flag
    w.bit(1); // motion_vectors_over_pic_boundaries_flag
    w.ue(2); // max_bytes_per_pic_denom
    w.ue(1); // max_bits_per_mb_denom
    w.ue(16); // log2_max_mv_length_horizontal
    w.ue(16); // log2_max_mv_length_vertical
    w.ue(0); // max_num_reorder_frames：没有 B 帧，解码后立刻输出
    w.ue(info.max_num_ref_frames.max(1)); // max_dec_frame_buffering
    w.trailing();
    let mut out = Vec::with_capacity(nal.len() + 8);
    out.push(nal[0]);
    out.extend_from_slice(&escape(&w.out));
    Some(out)
}

/// 处理一个 Annex B 码流（00 00 01 / 00 00 00 01 起始码分隔的多个 NAL）：只改里面的 SPS。
/// 没有 SPS 或不需要改时返回 None（调用方用原数据）。
pub fn patch_annexb(data: &[u8]) -> Option<Vec<u8>> {
    // 找所有起始码：(起始码开始, NAL 开始)
    let mut starts: Vec<(usize, usize)> = Vec::new();
    let mut i = 0;
    while i + 3 <= data.len() {
        if data[i] == 0 && data[i + 1] == 0 && data[i + 2] == 1 {
            let sc = if i > 0 && data[i - 1] == 0 { i - 1 } else { i };
            starts.push((sc, i + 3));
            i += 3;
        } else {
            i += 1;
        }
    }
    if starts.is_empty() {
        return None;
    }
    let mut changed = false;
    let mut out = Vec::with_capacity(data.len() + 16);
    out.extend_from_slice(&data[..starts[0].0]);
    for (k, &(sc, ns)) in starts.iter().enumerate() {
        let end = starts.get(k + 1).map(|s| s.0).unwrap_or(data.len());
        out.extend_from_slice(&data[sc..ns]);
        let nal = &data[ns..end];
        match (nal.first().map(|h| h & 0x1f) == Some(7)).then(|| patch_sps(nal)).flatten() {
            Some(p) => {
                out.extend_from_slice(&p);
                changed = true;
            }
            None => out.extend_from_slice(nal),
        }
    }
    changed.then_some(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hex(s: &str) -> Vec<u8> {
        s.split_whitespace().map(|b| u8::from_str_radix(b, 16).unwrap()).collect()
    }

    /// 622（RTX 2080 Ti，RustDesk 1.5.5 NVENC）实际输出的 SPS：有 VUI + timing + NAL HRD，没有 bitstream_restriction
    const SPS_622: &str = "67 4d 40 29 95 90 07 80 22 7e 5c 05 a8 30 30 32 00 00 07 d0 00 01 d4 c1 c0 00 00 0e ce 66 00 00 0e ce 67 f7 79 70 50";

    #[test]
    fn patches_nvenc_sps() {
        let nal = hex(SPS_622);
        let p = patch_sps(&nal).expect("应当改写");
        let info = parse_sps(&unescape(&p[1..])).expect("改写后能解析");
        assert!(info.vui_present && info.br_present);
        // 再读出 reorder 值
        let rbsp = unescape(&p[1..]);
        let mut r = BitReader::new(&rbsp);
        r.pos = info.br_flag_pos + 1;
        r.u(1).unwrap();
        for _ in 0..4 {
            r.ue().unwrap();
        }
        assert_eq!(r.ue(), Some(0));
        assert_eq!(r.ue(), Some(3));
        // 改写前的部分逐比特不变
        let a = unescape(&nal[1..]);
        let mut ra = BitReader::new(&a);
        let mut rb = BitReader::new(&rbsp);
        for _ in 0..info.br_flag_pos {
            assert_eq!(ra.bit(), rb.bit());
        }
        // 再改一次不会重复改
        assert!(patch_sps(&p).is_none());
    }

    #[test]
    fn patches_sps_without_vui() {
        // 手工构造：Baseline、无 VUI
        let mut w = BitWriter::new();
        for b in [66u32, 0xC0, 31] {
            for i in (0..8).rev() {
                w.bit((b >> i) & 1);
            }
        }
        w.ue(0); // sps id
        w.ue(0); // log2_max_frame_num
        w.ue(2); // poc type 2
        w.ue(1); // max_num_ref_frames
        w.bit(0);
        w.ue(79); // 1280 宽
        w.ue(44); // 720 高
        w.bit(1); // frame_mbs_only
        w.bit(1);
        w.bit(0); // no cropping
        w.bit(0); // no vui
        w.trailing();
        let mut nal = vec![0x67];
        nal.extend_from_slice(&escape(&w.out));
        let p = patch_sps(&nal).expect("应当改写");
        let info = parse_sps(&unescape(&p[1..])).unwrap();
        assert!(info.vui_present && info.br_present && info.max_num_ref_frames == 1);
    }

    #[test]
    fn annexb_only_touches_sps() {
        let mut data = vec![0, 0, 0, 1];
        data.extend(hex(SPS_622));
        data.extend([0, 0, 0, 1, 0x68, 0xee, 0xb8, 0xf2]);
        data.extend([0, 0, 1, 0x65, 0x88, 0x80, 0x40]);
        let out = patch_annexb(&data).expect("有 SPS 应当改写");
        assert!(out.ends_with(&[0, 0, 0, 1, 0x68, 0xee, 0xb8, 0xf2, 0, 0, 1, 0x65, 0x88, 0x80, 0x40]));
        assert!(out.len() > data.len());
        assert!(patch_annexb(&[0, 0, 0, 1, 0x41, 0x9a, 0x00]).is_none());
    }

    #[test]
    fn escape_roundtrip() {
        let raw = [0u8, 0, 0, 0, 1, 0, 0, 2, 0, 0, 3, 7];
        assert_eq!(unescape(&escape(&raw)), raw);
    }
}
