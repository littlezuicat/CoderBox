//! 被控端右下角悬浮窗（Windows 原生 Win32，不依赖任何 GUI 库）。
//!
//! 工具箱进程（经 `--hud-serve`）和远控代理（MajingRdeskAgent）共用这一份。
//! 3B 白卡样式：分层窗口逐像素透明度（圆角、投影抗锯齿），码境 LOGO 按矢量路径直接画，
//! 头像从主控发来的 128px 图重采样并加抗锯齿圆形蒙版，文字用 GDI ClearType。

#[cfg(windows)]
mod win {
    use std::ffi::c_void;
    use std::ptr::{null, null_mut};
    use std::sync::{Arc, Mutex, OnceLock};
    use crate::brand_vec;
    use std::time::Instant;

    type HWND = *mut c_void;
    type HDC = *mut c_void;
    type HANDLE = *mut c_void;
    type HGDIOBJ = *mut c_void;
    type HINSTANCE = *mut c_void;
    type HMENU = *mut c_void;
    type HCURSOR = *mut c_void;
    type HBRUSH = *mut c_void;
    type HFONT = *mut c_void;
    type HBITMAP = *mut c_void;
    type WndProc = unsafe extern "system" fn(HWND, u32, usize, isize) -> isize;

    const WM_DESTROY: u32 = 0x0002;
    const WM_SETCURSOR: u32 = 0x0020;
    const WM_TIMER: u32 = 0x0113;
    const WM_MOUSEMOVE: u32 = 0x0200;
    const WM_LBUTTONDOWN: u32 = 0x0201;
    const WM_LBUTTONUP: u32 = 0x0202;
    const WM_MOUSELEAVE: u32 = 0x02A3;
    const WM_APP_UPDATE: u32 = 0x8001;
    const WM_APP_CLOSE: u32 = 0x8002;
    const TIMER_TICK: usize = 1;

    const WS_POPUP: u32 = 0x8000_0000;
    const WS_EX_TOPMOST: u32 = 0x0000_0008;
    const WS_EX_TOOLWINDOW: u32 = 0x0000_0080;
    const WS_EX_NOACTIVATE: u32 = 0x0800_0000;
    const SWP_NOSIZE: u32 = 0x0001;
    const SWP_NOACTIVATE: u32 = 0x0010;
    const SWP_SHOWWINDOW: u32 = 0x0040;
    const SPI_GETWORKAREA: u32 = 0x0030;
    const TME_LEAVE: u32 = 0x0000_0002;
    const TRANSPARENT: i32 = 1;
    const DT_CENTER: u32 = 0x0001;
    const DT_VCENTER: u32 = 0x0004;
    const DT_SINGLELINE: u32 = 0x0020;
    const DT_NOPREFIX: u32 = 0x0800;
    const DT_END_ELLIPSIS: u32 = 0x8000;

    const WS_EX_LAYERED: u32 = 0x0008_0000;
    const ULW_ALPHA: u32 = 2;

    // COLORREF = 0x00BBGGRR（3B 白卡）
    const BG_CARD: u32 = 0x00FF_FFFF; // 卡片白底
    const BG_CARD_H: u32 = 0x00F6_F4F3; // #F3F4F6 收回小耳朵悬停
    const BG_BORDER: u32 = 0x00EA_E5E2; // #E2E5EA 细描边
    const BTN_FOLD: u32 = 0x00F5_F3F1; // #F1F3F5 收起按钮底
    const BTN_FOLD_H: u32 = 0x00EB_E7E5; // #E5E7EB 收起按钮悬停
    const BTN_RED: u32 = 0x0044_44EF; // #EF4444
    const BTN_RED_H: u32 = 0x0026_26DC; // #DC2626
    const ACCENT_BLUE: u32 = 0x00FF_7A00; // #007AFF 无头像时的首字母圆底
    const DOT_GREEN: u32 = 0x005E_C522; // #22C55E
    const TXT_WHITE: u32 = 0x00FF_FFFF;
    const TXT_MAIN: u32 = 0x0027_1811; // #111827
    const TXT_BRAND: u32 = 0x0037_291F; // #1F2937
    const TXT_SUB: u32 = 0x0080_726B; // #6B7280
    const CHEV: u32 = 0x0063_554B; // #4B5563

    // 尺寸（DIP）：卡片、收回小耳朵、投影外边距与不透明度
    const CARD_W: f32 = 292.0;
    const CARD_H: f32 = 92.0;
    const CARD_R: f32 = 14.0;
    const EAR_W: f32 = 56.0;
    const EAR_H: f32 = 52.0;
    const EAR_R: f32 = 26.0;
    const SH_M: f32 = 12.0;
    const SH_A: f32 = 0.26;

    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    struct RECT {
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
    }

    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    struct POINT {
        x: i32,
        y: i32,
    }

    #[repr(C)]
    struct SIZE {
        cx: i32,
        cy: i32,
    }

    #[repr(C)]
    struct BLENDFUNCTION {
        op: u8,
        flags: u8,
        alpha: u8,
        format: u8,
    }

    #[repr(C)]
    struct MSG {
        hwnd: HWND,
        message: u32,
        wparam: usize,
        lparam: isize,
        time: u32,
        pt: POINT,
    }

    #[repr(C)]
    struct WNDCLASSW {
        style: u32,
        lpfn_wnd_proc: WndProc,
        cb_cls_extra: i32,
        cb_wnd_extra: i32,
        h_instance: HINSTANCE,
        h_icon: HANDLE,
        h_cursor: HCURSOR,
        hbr_background: HBRUSH,
        lpsz_menu_name: *const u16,
        lpsz_class_name: *const u16,
    }

    #[repr(C)]
    struct TRACKMOUSEEVENT {
        cb_size: u32,
        dw_flags: u32,
        hwnd_track: HWND,
        dw_hover_time: u32,
    }

    #[repr(C)]
    struct BITMAPINFOHEADER {
        bi_size: u32,
        bi_width: i32,
        bi_height: i32,
        bi_planes: u16,
        bi_bit_count: u16,
        bi_compression: u32,
        bi_size_image: u32,
        bi_x_pels_per_meter: i32,
        bi_y_pels_per_meter: i32,
        bi_clr_used: u32,
        bi_clr_important: u32,
    }

    #[link(name = "user32")]
    extern "system" {
        fn RegisterClassW(wc: *const WNDCLASSW) -> u16;
        fn CreateWindowExW(
            ex_style: u32,
            class_name: *const u16,
            window_name: *const u16,
            style: u32,
            x: i32,
            y: i32,
            width: i32,
            height: i32,
            parent: HWND,
            menu: HMENU,
            instance: HINSTANCE,
            param: *mut c_void,
        ) -> HWND;
        fn DefWindowProcW(hwnd: HWND, msg: u32, wp: usize, lp: isize) -> isize;
        fn DestroyWindow(hwnd: HWND) -> i32;
        fn PostQuitMessage(exit_code: i32);
        fn PostMessageW(hwnd: HWND, msg: u32, wp: usize, lp: isize) -> i32;
        fn GetMessageW(msg: *mut MSG, hwnd: HWND, min: u32, max: u32) -> i32;
        fn TranslateMessage(msg: *const MSG) -> i32;
        fn DispatchMessageW(msg: *const MSG) -> isize;
        fn DrawTextW(hdc: HDC, text: *const u16, count: i32, rc: *mut RECT, fmt: u32) -> i32;
        fn GetWindowRect(hwnd: HWND, rc: *mut RECT) -> i32;
        fn SetWindowPos(hwnd: HWND, after: HWND, x: i32, y: i32, cx: i32, cy: i32, flags: u32) -> i32;
        fn SetTimer(hwnd: HWND, id: usize, elapse: u32, func: *const c_void) -> usize;
        fn KillTimer(hwnd: HWND, id: usize) -> i32;
        fn SetCapture(hwnd: HWND) -> HWND;
        fn ReleaseCapture() -> i32;
        fn GetCursorPos(pt: *mut POINT) -> i32;
        fn TrackMouseEvent(tme: *mut TRACKMOUSEEVENT) -> i32;
        fn LoadCursorW(inst: HINSTANCE, name: *const u16) -> HCURSOR;
        fn SetCursor(cursor: HCURSOR) -> HCURSOR;
        fn SystemParametersInfoW(action: u32, param: u32, pv: *mut c_void, win_ini: u32) -> i32;
        fn GetSystemMetrics(idx: i32) -> i32;
        fn SetWindowLongPtrW(hwnd: HWND, idx: i32, new_long: isize) -> isize;
        fn GetWindowLongPtrW(hwnd: HWND, idx: i32) -> isize;
        fn GetDC(hwnd: HWND) -> HDC;
        fn ReleaseDC(hwnd: HWND, hdc: HDC) -> i32;
        fn UpdateLayeredWindow(
            hwnd: HWND,
            hdc_dst: HDC,
            ppt_dst: *const POINT,
            psize: *const SIZE,
            hdc_src: HDC,
            ppt_src: *const POINT,
            key: u32,
            pblend: *const BLENDFUNCTION,
            flags: u32,
        ) -> i32;
    }

    #[link(name = "gdi32")]
    extern "system" {
        fn CreateCompatibleDC(hdc: HDC) -> HDC;
        fn SelectObject(hdc: HDC, obj: HGDIOBJ) -> HGDIOBJ;
        fn DeleteObject(obj: HGDIOBJ) -> i32;
        fn DeleteDC(hdc: HDC) -> i32;
        fn SetBkMode(hdc: HDC, mode: i32) -> i32;
        fn SetTextColor(hdc: HDC, color: u32) -> u32;
        fn CreateFontW(
            height: i32,
            width: i32,
            esc: i32,
            orient: i32,
            weight: i32,
            italic: u32,
            underline: u32,
            strike: u32,
            charset: u32,
            out_prec: u32,
            clip_prec: u32,
            quality: u32,
            pitch: u32,
            face: *const u16,
        ) -> HFONT;
        fn CreateDIBSection(
            hdc: HDC,
            bmi: *const BITMAPINFOHEADER,
            usage: u32,
            bits: *mut *mut c_void,
            section: HANDLE,
            offset: u32,
        ) -> HBITMAP;
        fn GdiFlush() -> i32;
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn GetCurrentThreadId() -> u32;
        fn GetModuleHandleW(name: *const u16) -> HINSTANCE;
        fn GetProcAddress(module: HINSTANCE, name: *const u8) -> *const c_void;
    }

    fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

    fn get_system_scale() -> f32 {
        unsafe {
            let u32_mod = GetModuleHandleW(wide("user32.dll").as_ptr());
            if !u32_mod.is_null() {
                let fp = GetProcAddress(u32_mod, b"GetDpiForSystem\0".as_ptr());
                if !fp.is_null() {
                    let func: unsafe extern "system" fn() -> u32 = std::mem::transmute(fp);
                    let dpi = func();
                    if (72..=384).contains(&dpi) {
                        return dpi as f32 / 96.0;
                    }
                }
            }
        }
        1.0
    }

    fn work_area() -> RECT {
        unsafe {
            let mut rc = RECT::default();
            if SystemParametersInfoW(SPI_GETWORKAREA, 0, &mut rc as *mut RECT as *mut c_void, 0) != 0 {
                return rc;
            }
            RECT { left: 0, top: 0, right: GetSystemMetrics(0), bottom: GetSystemMetrics(1) }
        }
    }

    // ---------------- 抗锯齿绘图 ----------------

    /// 圆角矩形的有符号距离（像素，外正内负）。
    fn sd_rrect(px: f32, py: f32, cx: f32, cy: f32, hw: f32, hh: f32, r: f32) -> f32 {
        let r = r.min(hw).min(hh).max(0.0);
        let qx = (px - cx).abs() - (hw - r);
        let qy = (py - cy).abs() - (hh - r);
        let (ox, oy) = (qx.max(0.0), qy.max(0.0));
        (ox * ox + oy * oy).sqrt() + qx.max(qy).min(0.0) - r
    }

    fn cov_rrect(px: f32, py: f32, cx: f32, cy: f32, hw: f32, hh: f32, r: f32) -> f32 {
        (0.5 - sd_rrect(px, py, cx, cy, hw, hh, r)).clamp(0.0, 1.0)
    }

    fn cov_circle(px: f32, py: f32, cx: f32, cy: f32, r: f32) -> f32 {
        let (dx, dy) = (px - cx, py - cy);
        (r - (dx * dx + dy * dy).sqrt() + 0.5).clamp(0.0, 1.0)
    }

    /// erf 的近似（Abramowitz–Stegun 7.1.26），投影的高斯模糊边缘用。
    fn erf(x: f32) -> f32 {
        let s = x.signum();
        let x = x.abs();
        let t = 1.0 / (1.0 + 0.327_591_1 * x);
        let y = 1.0
            - (((((1.061_405_4 * t - 1.453_152_1) * t) + 1.421_413_7) * t - 0.284_496_74) * t + 0.254_829_6)
                * t
                * (-x * x).exp();
        s * y
    }

    /// 可分离三角滤波重采样（缩小≈面积平均，放大≈双线性），BGRA。
    fn resample_bgra(src: &[u8], sw: usize, sh: usize, dw: usize, dh: usize) -> Vec<u8> {
        if sw == dw && sh == dh {
            return src.to_vec();
        }
        fn weights(sn: usize, dn: usize) -> Vec<(usize, Vec<f32>)> {
            let scale = sn as f32 / dn as f32;
            let sup = scale.max(1.0);
            (0..dn)
                .map(|d| {
                    let c = (d as f32 + 0.5) * scale;
                    let lo = ((c - sup).floor().max(0.0)) as usize;
                    let hi = ((c + sup).ceil() as usize).min(sn);
                    let mut ws: Vec<f32> =
                        (lo..hi).map(|s| (1.0 - ((s as f32 + 0.5 - c) / sup).abs()).max(0.0)).collect();
                    let sum: f32 = ws.iter().sum();
                    if sum > 0.0 {
                        ws.iter_mut().for_each(|w| *w /= sum);
                    }
                    (lo, ws)
                })
                .collect()
        }
        let wx = weights(sw, dw);
        let wy = weights(sh, dh);
        let mut tmp = vec![0f32; sh * dw * 4];
        for y in 0..sh {
            for (dx, (lo, ws)) in wx.iter().enumerate() {
                let o = (y * dw + dx) * 4;
                for (k, w) in ws.iter().enumerate() {
                    let i = (y * sw + lo + k) * 4;
                    for c in 0..4 {
                        tmp[o + c] += src[i + c] as f32 * w;
                    }
                }
            }
        }
        let mut out = vec![0u8; dw * dh * 4];
        for (dy, (lo, ws)) in wy.iter().enumerate() {
            for x in 0..dw {
                let o = (dy * dw + x) * 4;
                for c in 0..4 {
                    let mut acc = 0f32;
                    for (k, w) in ws.iter().enumerate() {
                        acc += tmp[((lo + k) * dw + x) * 4 + c] * w;
                    }
                    out[o + c] = acc.round().clamp(0.0, 255.0) as u8;
                }
            }
        }
        out
    }

    /// 非零环绕规则的扫描线光栅化：每像素 16 条子扫描线，横向按跨度精确算覆盖率。
    /// contours 是 x,y 交替的坐标（已缩放、平移好），返回 w*h 的覆盖率（0~1）。
    fn raster_cov(contours: &[Vec<f32>], w: usize, h: usize) -> Vec<f32> {
        const S: usize = 16;
        let mut edges: Vec<(f32, f32, f32, f32, i32)> = Vec::new();
        for c in contours {
            let n = c.len() / 2;
            for i in 0..n {
                let j = (i + 1) % n;
                let (mut x0, mut y0, mut x1, mut y1) = (c[2 * i], c[2 * i + 1], c[2 * j], c[2 * j + 1]);
                if y0 == y1 {
                    continue;
                }
                let mut d = 1;
                if y0 > y1 {
                    std::mem::swap(&mut x0, &mut x1);
                    std::mem::swap(&mut y0, &mut y1);
                    d = -1;
                }
                edges.push((y0, y1, x0, (x1 - x0) / (y1 - y0), d));
            }
        }
        let mut cov = vec![0f32; w * h];
        let inc = 1.0 / S as f32;
        let mut xs: Vec<(f32, i32)> = Vec::new();
        for sub in 0..h * S {
            let y = (sub as f32 + 0.5) / S as f32;
            xs.clear();
            for &(y0, y1, x0, k, d) in &edges {
                if y0 <= y && y < y1 {
                    xs.push((x0 + (y - y0) * k, d));
                }
            }
            if xs.len() < 2 {
                continue;
            }
            xs.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
            let base = (sub / S) * w;
            let mut wind = 0;
            for idx in 0..xs.len() - 1 {
                wind += xs[idx].1;
                if wind == 0 {
                    continue;
                }
                let xl = xs[idx].0.max(0.0);
                let xr = xs[idx + 1].0.min(w as f32);
                if xr <= xl {
                    continue;
                }
                let (il, ir) = (xl as usize, xr as usize);
                if il == ir {
                    cov[base + il] += (xr - xl) * inc;
                    continue;
                }
                cov[base + il] += (il as f32 + 1.0 - xl) * inc;
                for x in il + 1..ir.min(w) {
                    cov[base + x] += inc;
                }
                if ir < w {
                    cov[base + ir] += (xr - ir as f32) * inc;
                }
            }
        }
        cov
    }

    /// DIB 像素（小端 u32 = 0xAARRGGBB）上的抗锯齿画笔；颜色参数是 COLORREF（0x00BBGGRR）。
    struct Canvas<'a> {
        w: i32,
        h: i32,
        px: &'a mut [u32],
    }

    impl Canvas<'_> {
        fn put(&mut self, x: i32, y: i32, r: u32, g: u32, b: u32, cov: f32) {
            if cov <= 0.0 || x < 0 || y < 0 || x >= self.w || y >= self.h {
                return;
            }
            let i = (y * self.w + x) as usize;
            if cov >= 1.0 {
                self.px[i] = 0xFF00_0000 | (r << 16) | (g << 8) | b;
                return;
            }
            let p = self.px[i];
            let mix = |src: u32, dst: u32| (src as f32 * cov + dst as f32 * (1.0 - cov) + 0.5) as u32;
            let nr = mix(r, (p >> 16) & 0xFF);
            let ng = mix(g, (p >> 8) & 0xFF);
            let nb = mix(b, p & 0xFF);
            self.px[i] = 0xFF00_0000 | (nr << 16) | (ng << 8) | nb;
        }

        fn put_cr(&mut self, x: i32, y: i32, c: u32, cov: f32) {
            self.put(x, y, c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF, cov);
        }

        fn fill(&mut self, c: u32) {
            let v = 0xFF00_0000 | ((c & 0xFF) << 16) | (c & 0xFF00) | ((c >> 16) & 0xFF);
            self.px.iter_mut().for_each(|p| *p = v);
        }

        fn rrect(&mut self, r: RECT, rad: f32, c: u32) {
            let (x0, y0, x1, y1) = (r.left as f32, r.top as f32, r.right as f32, r.bottom as f32);
            let (cx, cy, hw, hh) = ((x0 + x1) * 0.5, (y0 + y1) * 0.5, (x1 - x0) * 0.5, (y1 - y0) * 0.5);
            for y in r.top.max(0)..r.bottom.min(self.h) {
                for x in r.left.max(0)..r.right.min(self.w) {
                    let cov = cov_rrect(x as f32 + 0.5, y as f32 + 0.5, cx, cy, hw, hh, rad);
                    self.put_cr(x, y, c, cov);
                }
            }
        }

        fn circle(&mut self, cx: f32, cy: f32, r: f32, c: u32) {
            for y in ((cy - r - 1.0).floor() as i32).max(0)..((cy + r + 1.0).ceil() as i32).min(self.h) {
                for x in ((cx - r - 1.0).floor() as i32).max(0)..((cx + r + 1.0).ceil() as i32).min(self.w) {
                    let cov = cov_circle(x as f32 + 0.5, y as f32 + 0.5, cx, cy, r);
                    self.put_cr(x, y, c, cov);
                }
            }
        }

        /// 把 sz×sz 的 BGRA 图按抗锯齿圆形蒙版贴上去（inset：蒙版往里收的像素数）。
        fn image_circle(&mut self, ax: i32, ay: i32, sz: i32, img: &[u8], inset: f32) {
            let r = sz as f32 * 0.5;
            let (cx, cy) = (ax as f32 + r, ay as f32 + r);
            for j in 0..sz {
                for i in 0..sz {
                    let cov = cov_circle((ax + i) as f32 + 0.5, (ay + j) as f32 + 0.5, cx, cy, r - inset);
                    let o = ((j * sz + i) * 4) as usize;
                    self.put(ax + i, ay + j, img[o + 2] as u32, img[o + 1] as u32, img[o] as u32, cov);
                }
            }
        }

        /// 码境 LOGO（M 标 + 「码境」）按矢量路径直接画成 lh 像素高，返回画出的宽度。
        fn brand_logo(&mut self, x0: i32, y0: i32, lh: i32) -> i32 {
            let pad = 1.0f32; // 上下各留约 1 像素，抗锯齿边不被切
            let scale = (lh as f32 - 2.0 * pad) / brand_vec::H;
            let w = (brand_vec::W * scale + 2.0 * pad).ceil() as usize;
            for (ci, shape) in brand_vec::SHAPES.iter() {
                let contours: Vec<Vec<f32>> =
                    shape.iter().map(|c| c.iter().map(|v| v * scale + pad).collect()).collect();
                let cov = raster_cov(&contours, w, lh as usize);
                let (r, g, b) = brand_vec::COLORS[*ci];
                for (i, a) in cov.iter().enumerate() {
                    if *a > 0.0 {
                        let (x, y) = ((i % w) as i32, (i / w) as i32);
                        self.put(x0 + x, y0 + y, r as u32, g as u32, b as u32, a.min(1.0));
                    }
                }
            }
            w as i32
        }
    }

    #[derive(Clone, Copy, PartialEq, Eq)]
    enum Hover {
        None,
        Disc,
        Fold,
        Ear,
    }

    struct HudShared {
        username: String,
        avatar_bgra: Option<Vec<u8>>,
        avatar_size: i32,
        av_gen: u64,
        on_disconnect: Option<Arc<dyn Fn() + Send + Sync>>,
        /// 测试用：下一次重绘前强制设成的状态（收回、悬停）
        debug_state: Option<(bool, Hover)>,
    }

    struct HudHandle {
        hwnd: usize,
        closed: bool,
        shared: Arc<Mutex<HudShared>>,
    }

    struct HudLocal {
        shared: Arc<Mutex<HudShared>>,
        start: Instant,
        scale: f32,
        collapsed: bool,
        hover: Hover,
        y_pos: Option<i32>,
        dragging: bool,
        drag_moved: bool,
        drag_origin: POINT,
        win_origin: POINT,
        h_hand: HCURSOR,
        h_arrow: HCURSOR,
        av_cache: Option<(u64, i32, Vec<u8>)>,
    }

    impl HudLocal {
        fn p(&self, v: f32) -> i32 {
            (v * self.scale).round() as i32
        }

        /// 卡片在窗口里的位置：(x, y, 宽, 高, 圆角, 外形宽)。收回时外形宽 = 宽 + 圆角，右侧延出窗口（左圆右直贴边）。
        fn card(&self) -> (i32, i32, i32, i32, i32, i32) {
            let m = self.p(SH_M);
            if self.collapsed {
                let (cw, ch, r) = (self.p(EAR_W), self.p(EAR_H), self.p(EAR_R));
                (m, m, cw, ch, r, cw + r)
            } else {
                let (cw, ch, r) = (self.p(CARD_W), self.p(CARD_H), self.p(CARD_R));
                (m, m, cw, ch, r, cw)
            }
        }

        fn dims(&self) -> (i32, i32) {
            let m = self.p(SH_M);
            let (_, _, cw, ch, _, _) = self.card();
            if self.collapsed {
                (cw + m, ch + 2 * m)
            } else {
                (cw + 2 * m, ch + 2 * m)
            }
        }

        /// 展开态的 (断开, 收起) 按钮矩形。
        fn rects(&self) -> (RECT, RECT) {
            let (ox, oy, cw, _, _, _) = self.card();
            let p = |v| self.p(v);
            let fold = RECT { left: ox + cw - p(12.0) - p(28.0), top: oy + p(9.0), right: ox + cw - p(12.0), bottom: oy + p(33.0) };
            let disc = RECT { left: ox + cw - p(14.0) - p(58.0), top: oy + p(47.0), right: ox + cw - p(14.0), bottom: oy + p(77.0) };
            (disc, fold)
        }

        fn hit(&self, x: i32, y: i32) -> Hover {
            let inside = |r: RECT| x >= r.left && x < r.right && y >= r.top && y < r.bottom;
            if self.collapsed {
                let (ox, oy, cw, ch, _, _) = self.card();
                if inside(RECT { left: ox, top: oy, right: ox + cw, bottom: oy + ch }) {
                    return Hover::Ear;
                }
                return Hover::None;
            }
            let (disc, fold) = self.rects();
            if inside(disc) {
                Hover::Disc
            } else if inside(fold) {
                Hover::Fold
            } else {
                Hover::None
            }
        }

        unsafe fn apply_region_and_pos(&mut self, hwnd: HWND) {
            let wa = work_area();
            let (w, h) = self.dims();
            let m = self.p(SH_M);
            let edge = self.p(16.0) - m; // 卡片离工作区右/下边 16 DIP（窗口外圈是投影边距）
            let y0 = self.y_pos.unwrap_or(wa.bottom - h - edge);
            let y = y0.min(wa.bottom - h).max(wa.top);
            self.y_pos = Some(y);
            let x = if self.collapsed { wa.right - w } else { wa.right - w - edge };
            // 圆角与投影由分层窗口的逐像素透明度实现（抗锯齿），不用 SetWindowRgn（1 位裁切，有锯齿）
            self.render(hwnd, Some((x, y)));
            SetWindowPos(hwnd, (-1isize) as HWND, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW);
        }

        unsafe fn text(&self, mdc: HDC, s: &str, rc: RECT, dip: f32, weight: i32, color: u32, fmt: u32) {
            let face = wide("Microsoft YaHei UI");
            let px = self.p(dip).max(8);
            // quality 5 = CLEARTYPE_QUALITY（底色不透明，ClearType 可用）
            let ft = CreateFontW(-px, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, face.as_ptr());
            let of = SelectObject(mdc, ft);
            SetTextColor(mdc, color);
            let mut r = rc;
            let ws = wide(s);
            DrawTextW(mdc, ws.as_ptr(), -1, &mut r, fmt);
            SelectObject(mdc, of);
            DeleteObject(ft);
        }

        /// 当前显示尺寸的头像（BGRA，sz×sz）与圆形蒙版内收量：从主控发来的高分辨率头像重采样，结果缓存。
        fn avatar_img(&mut self, sz: i32) -> Option<(Vec<u8>, f32)> {
            let g = self.shared.lock().unwrap();
            let src = g.avatar_bgra.as_ref()?;
            let ssz = g.avatar_size;
            if ssz <= 0 || sz <= 0 || src.len() != (ssz * ssz * 4) as usize {
                return None;
            }
            // 源图已在自己的尺寸上把圆边混到深色底：蒙版往里收一点切掉那圈暗边，放大时收得更多
            let up = sz as f32 / ssz as f32;
            let inset = 0.6 + (up - 1.0).max(0.0) * 1.2;
            if let Some((gen, csz, ref img)) = self.av_cache {
                if gen == g.av_gen && csz == sz {
                    return Some((img.clone(), inset));
                }
            }
            let img = resample_bgra(src, ssz as usize, ssz as usize, sz as usize, sz as usize);
            let gen = g.av_gen;
            drop(g);
            self.av_cache = Some((gen, sz, img.clone()));
            Some((img, inset))
        }

        /// 画出整张浮窗，用 UpdateLayeredWindow 以逐像素透明度贴到屏幕。
        /// 图形（卡片、按钮、LOGO、头像、在线点、描边、投影）在内存里抗锯齿地画，文字用 GDI（ClearType）。
        unsafe fn render(&mut self, hwnd: HWND, pos: Option<(i32, i32)>) {
            let dbg = self.shared.lock().unwrap().debug_state.take();
            if let Some((col, hov)) = dbg {
                self.hover = hov;
                if col != self.collapsed {
                    self.collapsed = col;
                    self.apply_region_and_pos(hwnd);
                    return;
                }
            }
            let (w, h) = self.dims();
            if w <= 0 || h <= 0 {
                return;
            }
            let username = self.shared.lock().unwrap().username.clone();
            let col = self.collapsed;
            let hov = self.hover;
            let (ox, oy, cw, ch, r, ow) = self.card();
            let rad = r as f32;
            let card_col = if col && hov == Hover::Ear { BG_CARD_H } else { BG_CARD };

            let scr = GetDC(null_mut());
            let mdc = CreateCompatibleDC(scr);
            let bih = BITMAPINFOHEADER {
                bi_size: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                bi_width: w,
                bi_height: -h,
                bi_planes: 1,
                bi_bit_count: 32,
                bi_compression: 0,
                bi_size_image: 0,
                bi_x_pels_per_meter: 0,
                bi_y_pels_per_meter: 0,
                bi_clr_used: 0,
                bi_clr_important: 0,
            };
            let mut bits: *mut c_void = null_mut();
            let bmp = CreateDIBSection(scr, &bih, 0, &mut bits, null_mut(), 0);
            if bmp.is_null() || bits.is_null() {
                if !bmp.is_null() {
                    DeleteObject(bmp);
                }
                DeleteDC(mdc);
                ReleaseDC(null_mut(), scr);
                return;
            }
            let old_bmp = SelectObject(mdc, bmp);
            let n = (w * h) as usize;

            let mut letter: Option<(i32, i32, i32)> = None;
            let mut logo_w = 0;
            {
                let px = std::slice::from_raw_parts_mut(bits as *mut u32, n);
                let mut cv = Canvas { w, h, px };
                cv.fill(card_col);

                let ds = self.p(10.0).max(8);
                let ring = self.p(2.0).max(1);
                let one = self.p(1.0);
                let mut avatar = |me: &mut Self, cv: &mut Canvas, ax: i32, ay: i32, sz: i32| {
                    if let Some((img, inset)) = me.avatar_img(sz) {
                        cv.image_circle(ax, ay, sz, &img, inset);
                    } else {
                        let rr = sz as f32 * 0.5;
                        cv.circle(ax as f32 + rr, ay as f32 + rr, rr, ACCENT_BLUE);
                        letter = Some((ax, ay, sz));
                    }
                    // 头像右下角的在线绿点（外圈是卡片底色，像从头像上挖出来）
                    let rr = ds as f32 * 0.5;
                    let (cx, cy) = ((ax + sz - ds + one) as f32 + rr, (ay + sz - ds + one) as f32 + rr);
                    cv.circle(cx, cy, rr + ring as f32, card_col);
                    cv.circle(cx, cy, rr, DOT_GREEN);
                };

                if col {
                    let sz = self.p(32.0);
                    avatar(self, &mut cv, ox + self.p(18.0), oy + (ch - sz) / 2, sz);
                } else {
                    let lh = self.p(15.0);
                    logo_w = cv.brand_logo(ox + self.p(13.0), oy + self.p(21.0) - lh / 2, lh);
                    let sz = self.p(40.0);
                    avatar(self, &mut cv, ox + self.p(14.0), oy + self.p(42.0), sz);
                    let (disc, fold) = self.rects();
                    cv.rrect(fold, self.p(7.0) as f32, if hov == Hover::Fold { BTN_FOLD_H } else { BTN_FOLD });
                    cv.rrect(disc, self.p(8.0) as f32, if hov == Hover::Disc { BTN_RED_H } else { BTN_RED });
                }
                // 细描边：内圈以内是内容，内外圈之间涂描边色
                let bw = self.p(1.0).max(1) as f32;
                let (cx, cy) = (ox as f32 + ow as f32 * 0.5, oy as f32 + ch as f32 * 0.5);
                let (hw, hh) = (ow as f32 * 0.5 - bw, ch as f32 * 0.5 - bw);
                for y in oy.max(0)..(oy + ch).min(h) {
                    for x in ox.max(0)..w {
                        let inner = cov_rrect(x as f32 + 0.5, y as f32 + 0.5, cx, cy, hw, hh, (rad - bw).max(1.0));
                        if inner < 1.0 {
                            cv.put_cr(x, y, BG_BORDER, 1.0 - inner);
                        }
                    }
                }
            }

            SetBkMode(mdc, TRANSPARENT);
            if let Some((ax, ay, sz)) = letter {
                let chr = username.chars().next().unwrap_or('M').to_uppercase().to_string();
                self.text(
                    mdc,
                    &chr,
                    RECT { left: ax, top: ay, right: ax + sz, bottom: ay + sz },
                    sz as f32 * 0.46 / self.scale,
                    700,
                    TXT_WHITE,
                    DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX,
                );
            }
            let p = |v| self.p(v);
            if col {
                self.text(
                    mdc,
                    "‹",
                    RECT { left: ox + p(3.0), top: oy, right: ox + p(18.0), bottom: oy + ch },
                    18.0,
                    700,
                    if hov == Hover::Ear { TXT_MAIN } else { TXT_SUB },
                    DT_CENTER | DT_VCENTER | DT_SINGLELINE,
                );
            } else {
                let (bx, brand) = if logo_w > 0 {
                    (ox + p(13.0) + logo_w + p(4.0), "远控")
                } else {
                    (ox + p(14.0), "码境远控")
                };
                self.text(
                    mdc,
                    brand,
                    RECT { left: bx, top: oy + p(12.0), right: ox + cw - p(50.0), bottom: oy + p(30.0) },
                    12.5,
                    600,
                    TXT_BRAND,
                    DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX,
                );
                let (disc, fold) = self.rects();
                let tx = ox + p(14.0) + p(40.0) + p(12.0);
                let tr = disc.left - p(10.0);
                self.text(
                    mdc,
                    &username,
                    RECT { left: tx, top: oy + p(41.0), right: tr, bottom: oy + p(62.0) },
                    15.0,
                    700,
                    TXT_MAIN,
                    DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX,
                );
                let el = self.start.elapsed().as_secs();
                let (mm, ss) = (el / 60, el % 60);
                let (hh, mm) = (mm / 60, mm % 60);
                let ts = if hh > 0 { format!("{hh}:{mm:02}:{ss:02}") } else { format!("{mm:02}:{ss:02}") };
                self.text(
                    mdc,
                    &format!("正在远控 · {ts}"),
                    RECT { left: tx, top: oy + p(62.0), right: tr, bottom: oy + p(80.0) },
                    12.0,
                    400,
                    TXT_SUB,
                    DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX,
                );
                self.text(mdc, "断开", disc, 12.5, 600, TXT_WHITE, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
                self.text(
                    mdc,
                    "›",
                    RECT { left: fold.left, top: fold.top - p(2.0), right: fold.right, bottom: fold.bottom },
                    18.0,
                    700,
                    if hov == Hover::Fold { TXT_MAIN } else { CHEV },
                    DT_CENTER | DT_VCENTER | DT_SINGLELINE,
                );
            }

            // GDI 画字会把那些像素的透明度写成 0：最后统一按卡片外形设透明度、加投影并预乘
            GdiFlush();
            {
                let px = std::slice::from_raw_parts_mut(bits as *mut u32, n);
                let (cx, cy, hw, hh) = (ox as f32 + ow as f32 * 0.5, oy as f32 + ch as f32 * 0.5, ow as f32 * 0.5, ch as f32 * 0.5);
                let dy = self.p(3.0) as f32;
                let sigma = (self.p(SH_M) as f32 * 0.45).max(1.0) * std::f32::consts::SQRT_2;
                for y in 0..h {
                    for x in 0..w {
                        let i = (y * w + x) as usize;
                        let (fx, fy) = (x as f32 + 0.5, y as f32 + 0.5);
                        let outer = cov_rrect(fx, fy, cx, cy, hw, hh, rad);
                        let p0 = px[i];
                        px[i] = if outer >= 1.0 {
                            p0 | 0xFF00_0000
                        } else {
                            let d = sd_rrect(fx, fy - dy, cx, cy, hw, hh, rad);
                            let sh = SH_A * 0.5 * (1.0 - erf(d / sigma));
                            let a = outer + sh * (1.0 - outer);
                            let ab = (a * 255.0 + 0.5) as u32;
                            let r = (((p0 >> 16) & 0xFF) as f32 * outer + 0.5) as u32;
                            let g = (((p0 >> 8) & 0xFF) as f32 * outer + 0.5) as u32;
                            let b = ((p0 & 0xFF) as f32 * outer + 0.5) as u32;
                            (ab << 24) | (r << 16) | (g << 8) | b
                        };
                    }
                }
            }

            let blend = BLENDFUNCTION { op: 0, flags: 0, alpha: 255, format: 1 }; // AC_SRC_OVER, AC_SRC_ALPHA
            let size = SIZE { cx: w, cy: h };
            let src = POINT { x: 0, y: 0 };
            let dst = pos.map(|(x, y)| POINT { x, y });
            UpdateLayeredWindow(
                hwnd,
                scr,
                dst.as_ref().map_or(null(), |p| p as *const POINT),
                &size,
                mdc,
                &src,
                0,
                &blend,
                ULW_ALPHA,
            );
            SelectObject(mdc, old_bmp);
            DeleteObject(bmp);
            DeleteDC(mdc);
            ReleaseDC(null_mut(), scr);
        }
    }

    unsafe extern "system" fn wnd_proc(hwnd: HWND, msg: u32, wp: usize, lp: isize) -> isize {
        let ptr = GetWindowLongPtrW(hwnd, -21) as *mut HudLocal; // GWLP_USERDATA
        if ptr.is_null() {
            return DefWindowProcW(hwnd, msg, wp, lp);
        }
        let st = &mut *ptr;
        match msg {
            WM_TIMER if wp == TIMER_TICK => {
                if !st.collapsed {
                    st.render(hwnd, None);
                }
                0
            }
            WM_APP_UPDATE => {
                st.render(hwnd, None);
                0
            }
            WM_APP_CLOSE => {
                KillTimer(hwnd, TIMER_TICK);
                DestroyWindow(hwnd);
                0
            }
            WM_MOUSEMOVE => {
                let x = (lp & 0xFFFF) as i16 as i32;
                let y = ((lp >> 16) & 0xFFFF) as i16 as i32;
                if st.dragging {
                    let mut pt = POINT::default();
                    GetCursorPos(&mut pt);
                    let dy = pt.y - st.drag_origin.y;
                    if dy.abs() > 4 || (pt.x - st.drag_origin.x).abs() > 4 {
                        st.drag_moved = true;
                    }
                    if st.drag_moved {
                        let wa = work_area();
                        let (ww, wh) = st.dims();
                        let ny = (st.win_origin.y + dy).min(wa.bottom - wh).max(wa.top);
                        st.y_pos = Some(ny);
                        SetWindowPos(hwnd, (-1isize) as HWND, st.win_origin.x, ny, ww, wh, SWP_NOACTIVATE | SWP_NOSIZE);
                    }
                    return 0;
                }
                let hit = st.hit(x, y);
                if hit != st.hover {
                    st.hover = hit;
                    st.render(hwnd, None);
                }
                let mut tme = TRACKMOUSEEVENT {
                    cb_size: std::mem::size_of::<TRACKMOUSEEVENT>() as u32,
                    dw_flags: TME_LEAVE,
                    hwnd_track: hwnd,
                    dw_hover_time: 0,
                };
                TrackMouseEvent(&mut tme);
                0
            }
            WM_SETCURSOR => {
                SetCursor(if st.hover != Hover::None { st.h_hand } else { st.h_arrow });
                1
            }
            WM_MOUSELEAVE => {
                if st.hover != Hover::None {
                    st.hover = Hover::None;
                    st.render(hwnd, None);
                }
                0
            }
            WM_LBUTTONDOWN => {
                let mut pt = POINT::default();
                let mut wr = RECT::default();
                GetCursorPos(&mut pt);
                GetWindowRect(hwnd, &mut wr);
                st.dragging = true;
                st.drag_moved = false;
                st.drag_origin = pt;
                st.win_origin = POINT { x: wr.left, y: wr.top };
                SetCapture(hwnd);
                0
            }
            WM_LBUTTONUP => {
                if st.dragging {
                    st.dragging = false;
                    ReleaseCapture();
                    if !st.drag_moved {
                        let x = (lp & 0xFFFF) as i16 as i32;
                        let y = ((lp >> 16) & 0xFFFF) as i16 as i32;
                        match st.hit(x, y) {
                            Hover::Ear => {
                                st.collapsed = false;
                                st.hover = Hover::None;
                                st.apply_region_and_pos(hwnd);
                            }
                            Hover::Fold => {
                                st.collapsed = true;
                                st.hover = Hover::None;
                                st.apply_region_and_pos(hwnd);
                            }
                            Hover::Disc => {
                                let cb = st.shared.lock().unwrap().on_disconnect.clone();
                                KillTimer(hwnd, TIMER_TICK);
                                DestroyWindow(hwnd);
                                if let Some(f) = cb {
                                    std::thread::spawn(move || f());
                                }
                            }
                            Hover::None => {}
                        }
                    }
                }
                0
            }
            WM_DESTROY => {
                SetWindowLongPtrW(hwnd, -21, 0);
                let _ = Box::from_raw(ptr);
                PostQuitMessage(0);
                0
            }
            _ => DefWindowProcW(hwnd, msg, wp, lp),
        }
    }

    static GLOBAL_HUD: OnceLock<Mutex<Option<HudHandle>>> = OnceLock::new();

    fn slot() -> &'static Mutex<Option<HudHandle>> {
        GLOBAL_HUD.get_or_init(|| Mutex::new(None))
    }

    /// Convert packed RGB24 (top-down, pre-blended onto `#1E2230`) into Win32 32-bit BGRA DIB bytes.
    pub fn rgb_to_bgra(rgb: &[u8], size: u32) -> Option<Vec<u8>> {
        let pixels = (size as usize).checked_mul(size as usize)?;
        if size == 0 || size > 256 || rgb.len() != pixels * 3 {
            return None;
        }
        let mut out = vec![0u8; pixels * 4];
        for i in 0..pixels {
            out[i * 4] = rgb[i * 3 + 2]; // B
            out[i * 4 + 1] = rgb[i * 3 + 1]; // G
            out[i * 4 + 2] = rgb[i * 3]; // R
            out[i * 4 + 3] = 255;
        }
        Some(out)
    }

    pub fn show_hud(
        username: String,
        avatar_bgra: Option<Vec<u8>>,
        avatar_size: i32,
        on_disconnect: Arc<dyn Fn() + Send + Sync>,
    ) {
        let clean_name = if username.trim().is_empty() {
            "码境用户".to_string()
        } else {
            username.trim().to_string()
        };

        let mut guard = slot().lock().unwrap();
        if let Some(ref h) = *guard {
            if !h.closed && h.hwnd != 0 {
                {
                    let mut sh = h.shared.lock().unwrap();
                    sh.username = clean_name;
                    if avatar_bgra.is_some() {
                        sh.avatar_bgra = avatar_bgra;
                        sh.avatar_size = avatar_size;
                        sh.av_gen += 1;
                    }
                    sh.on_disconnect = Some(on_disconnect);
                }
                unsafe {
                    PostMessageW(h.hwnd as HWND, WM_APP_UPDATE, 0, 0);
                }
                return;
            }
        }

        let shared = Arc::new(Mutex::new(HudShared {
            username: clean_name,
            avatar_bgra,
            avatar_size,
            av_gen: 1,
            on_disconnect: Some(on_disconnect),
            debug_state: None,
        }));
        let shared_t = shared.clone();
        let (tx, rx) = std::sync::mpsc::channel::<usize>();

        std::thread::Builder::new()
            .name("majing-rdesk-hud".into())
            .spawn(move || unsafe {
                let tid = GetCurrentThreadId();
                let cls_w = wide(&format!("MajingRdeskAgentHud_{tid}"));
                let title_w = wide("码境远程控制");
                let h_inst = GetModuleHandleW(null());
                let wc = WNDCLASSW {
                    style: 0x0001 | 0x0002,
                    lpfn_wnd_proc: wnd_proc,
                    cb_cls_extra: 0,
                    cb_wnd_extra: 0,
                    h_instance: h_inst,
                    h_icon: null_mut(),
                    h_cursor: null_mut(),
                    hbr_background: null_mut(),
                    lpsz_menu_name: null(),
                    lpsz_class_name: cls_w.as_ptr(),
                };
                RegisterClassW(&wc);

                let local = Box::new(HudLocal {
                    shared: shared_t,
                    start: Instant::now(),
                    scale: get_system_scale(),
                    collapsed: false,
                    hover: Hover::None,
                    y_pos: None,
                    dragging: false,
                    drag_moved: false,
                    drag_origin: POINT::default(),
                    win_origin: POINT::default(),
                    h_hand: LoadCursorW(null_mut(), 32649usize as *const u16),
                    h_arrow: LoadCursorW(null_mut(), 32512usize as *const u16),
                    av_cache: None,
                });
                let (w, h) = local.dims();
                let hwnd = CreateWindowExW(
                    WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED,
                    cls_w.as_ptr(),
                    title_w.as_ptr(),
                    WS_POPUP,
                    0,
                    0,
                    w,
                    h,
                    null_mut(),
                    null_mut(),
                    h_inst,
                    null_mut(),
                );
                if hwnd.is_null() {
                    let _ = tx.send(0);
                    return;
                }
                let raw = Box::into_raw(local);
                SetWindowLongPtrW(hwnd, -21, raw as isize);
                (*raw).apply_region_and_pos(hwnd);
                SetTimer(hwnd, TIMER_TICK, 1000, null());
                let _ = tx.send(hwnd as usize);

                let mut msg: MSG = std::mem::zeroed();
                while GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
                    TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }

                // Clear handle when window closes
                let mut g = slot().lock().unwrap();
                if let Some(ref mut cur) = *g {
                    if cur.hwnd == hwnd as usize {
                        cur.hwnd = 0;
                        cur.closed = true;
                    }
                }
            })
            .ok();

        let hwnd_val = rx.recv_timeout(std::time::Duration::from_secs(2)).unwrap_or(0);
        *guard = Some(HudHandle {
            hwnd: hwnd_val,
            closed: hwnd_val == 0,
            shared,
        });
    }

    /// 测试用：把当前浮窗强制设成 收回/展开 + 某个悬停状态并重绘（截图验证各状态）。
    pub fn debug_state(collapsed: bool, hover: &str) {
        let g = slot().lock().unwrap();
        if let Some(ref h) = *g {
            if !h.closed && h.hwnd != 0 {
                let hv = match hover {
                    "disc" => Hover::Disc,
                    "fold" => Hover::Fold,
                    "ear" => Hover::Ear,
                    _ => Hover::None,
                };
                h.shared.lock().unwrap().debug_state = Some((collapsed, hv));
                unsafe {
                    PostMessageW(h.hwnd as HWND, WM_APP_UPDATE, 0, 0);
                }
            }
        }
    }

    pub fn hide_hud() {
        let hwnd = {
            let mut g = slot().lock().unwrap();
            if let Some(mut cur) = g.take() {
                cur.closed = true;
                cur.hwnd
            } else {
                0
            }
        };
        if hwnd != 0 {
            unsafe {
                PostMessageW(hwnd as HWND, WM_APP_CLOSE, 0, 0);
            }
        }
    }
}

#[cfg(windows)]
pub use win::{debug_state, hide_hud, rgb_to_bgra, show_hud};

#[cfg(not(windows))]
pub fn rgb_to_bgra(_rgb: &[u8], _size: u32) -> Option<Vec<u8>> {
    None
}

#[cfg(not(windows))]
pub fn show_hud(
    _username: String,
    _avatar_bgra: Option<Vec<u8>>,
    _avatar_size: i32,
    _on_disconnect: std::sync::Arc<dyn Fn() + Send + Sync>,
) {
}

#[cfg(not(windows))]
pub fn hide_hud() {}

#[cfg(not(windows))]
pub fn debug_state(_collapsed: bool, _hover: &str) {}

/// `--hud-serve`：工具箱进程用它显示悬浮窗（Windows 只保留这一份画法）。
/// 标准输入每行一条 JSON：
///   {"op":"show","name":"用户名","rgb":"<base64 RGB24>","size":128}   显示/更新（rgb、size 可省）
///   {"op":"hide"}                                                       关闭
///   {"op":"state","collapsed":false,"hover":"fold"}                     测试用：强制某个状态
/// 用户点「断开」时往标准输出写一行 {"ev":"disconnect"}。标准输入关闭（父进程退出）就收起并退出。
pub fn serve_stdin() {
    use base64::Engine as _;
    use std::io::{BufRead, Write};
    let stdin = std::io::stdin();
    for line in stdin.lock().lines() {
        let Ok(line) = line else { break };
        let Ok(v) = serde_json::from_str::<serde_json::Value>(line.trim()) else { continue };
        match v.get("op").and_then(|x| x.as_str()).unwrap_or("") {
            "show" => {
                let name = v.get("name").and_then(|x| x.as_str()).unwrap_or("").to_string();
                let size = v.get("size").and_then(|x| x.as_u64()).unwrap_or(0) as u32;
                let bgra = v
                    .get("rgb")
                    .and_then(|x| x.as_str())
                    .filter(|s| !s.is_empty() && size > 0)
                    .and_then(|s| base64::engine::general_purpose::STANDARD.decode(s.trim()).ok())
                    .and_then(|rgb| rgb_to_bgra(&rgb, size));
                let sz = if bgra.is_some() { size as i32 } else { 0 };
                show_hud(
                    name,
                    bgra,
                    sz,
                    std::sync::Arc::new(|| {
                        let mut out = std::io::stdout();
                        let _ = writeln!(out, "{{\"ev\":\"disconnect\"}}");
                        let _ = out.flush();
                    }),
                );
            }
            "hide" => hide_hud(),
            "state" => debug_state(
                v.get("collapsed").and_then(|x| x.as_bool()).unwrap_or(false),
                v.get("hover").and_then(|x| x.as_str()).unwrap_or(""),
            ),
            _ => {}
        }
    }
    hide_hud();
    std::thread::sleep(std::time::Duration::from_millis(150));
}
