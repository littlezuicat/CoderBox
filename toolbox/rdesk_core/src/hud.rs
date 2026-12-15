//! Native Win32 controlled-side floating HUD (ToDesk / 向日葵 style) for MajingRdeskAgent.
//!
//! Zero external GUI crates: uses pure Win32 GDI + double buffering + exact `CreateRoundRectRgn`
//! clipping + HiDPI scaling + pre-rendered circular avatar DIB (`StretchDIBits` HALFTONE).

#[cfg(windows)]
mod win {
    use std::ffi::c_void;
    use std::ptr::{null, null_mut};
    use std::sync::{Arc, Mutex, OnceLock};
    use std::time::Instant;

    type HWND = *mut c_void;
    type HDC = *mut c_void;
    type HANDLE = *mut c_void;
    type HGDIOBJ = *mut c_void;
    type HINSTANCE = *mut c_void;
    type HMENU = *mut c_void;
    type HCURSOR = *mut c_void;
    type HBRUSH = *mut c_void;
    type HPEN = *mut c_void;
    type HFONT = *mut c_void;
    type HBITMAP = *mut c_void;
    type HRGN = *mut c_void;
    type WndProc = unsafe extern "system" fn(HWND, u32, usize, isize) -> isize;

    const WM_DESTROY: u32 = 0x0002;
    const WM_PAINT: u32 = 0x000F;
    const WM_ERASEBKGND: u32 = 0x0014;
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
    const SRCCOPY: u32 = 0x00CC_0020;
    const TRANSPARENT: i32 = 1;
    const HALFTONE: i32 = 4;
    const PS_SOLID: i32 = 0;
    const PS_NULL: i32 = 5;
    const NULL_BRUSH: i32 = 5;
    const DT_CENTER: u32 = 0x0001;
    const DT_RIGHT: u32 = 0x0002;
    const DT_VCENTER: u32 = 0x0004;
    const DT_SINGLELINE: u32 = 0x0020;
    const DT_NOPREFIX: u32 = 0x0800;
    const DT_END_ELLIPSIS: u32 = 0x8000;

    // COLORREF = 0x00BBGGRR
    const BG_CARD: u32 = 0x0030_221E; // #1E2230
    const BG_HDR: u32 = 0x003D_2B25; // #252B3D
    const BG_BORDER: u32 = 0x004F_3A34; // #343A4F
    const BG_BTN_RED: u32 = 0x0044_44EF; // #EF4444
    const BG_BTN_RED_H: u32 = 0x0026_26DC; // #DC2626
    const BG_BTN_SUB: u32 = 0x0055_4133; // #334155
    const BG_BTN_SUB_H: u32 = 0x0069_5547; // #475569
    const ACCENT_BLUE: u32 = 0x00FF_7A00; // #007AFF
    const DOT_GREEN: u32 = 0x005E_C522; // #22C55E
    const TXT_WHITE: u32 = 0x00FF_FFFF;
    const TXT_BRAND: u32 = 0x00E1_D5CB; // #CBD5E1
    const TXT_SUB: u32 = 0x00B8_A394; // #94A3B8
    const TXT_DOMAIN: u32 = 0x008B_7464; // #64748B

    const BRAND_LOGO_PNG: &[u8] = include_bytes!("../../py/majing/assets/brand_logo_dark.png");

    fn brand_logo_bgra() -> Option<&'static (i32, i32, Vec<u8>)> {
        static CACHE: OnceLock<Option<(i32, i32, Vec<u8>)>> = OnceLock::new();
        CACHE
            .get_or_init(|| {
                let mut dec = png::Decoder::new(std::io::Cursor::new(BRAND_LOGO_PNG));
                dec.set_transformations(png::Transformations::EXPAND | png::Transformations::STRIP_16);
                let mut reader = dec.read_info().ok()?;
                let mut buf = vec![0u8; reader.output_buffer_size()];
                let info = reader.next_frame(&mut buf).ok()?;
                let w = info.width as usize;
                let h = info.height as usize;
                let bytes = &buf[..info.buffer_size()];
                let (bg_r, bg_g, bg_b) = (0x25u32, 0x2Bu32, 0x3Du32);
                let mut out = vec![0u8; w * h * 4];
                match info.color_type {
                    png::ColorType::Rgba => {
                        for i in 0..(w * h) {
                            let r = bytes[i * 4] as u32;
                            let g = bytes[i * 4 + 1] as u32;
                            let b = bytes[i * 4 + 2] as u32;
                            let a = bytes[i * 4 + 3] as u32;
                            let ia = 255 - a;
                            out[i * 4] = ((b * a + bg_b * ia + 127) / 255) as u8;
                            out[i * 4 + 1] = ((g * a + bg_g * ia + 127) / 255) as u8;
                            out[i * 4 + 2] = ((r * a + bg_r * ia + 127) / 255) as u8;
                            out[i * 4 + 3] = 255;
                        }
                    }
                    png::ColorType::Rgb => {
                        for i in 0..(w * h) {
                            out[i * 4] = bytes[i * 3 + 2];
                            out[i * 4 + 1] = bytes[i * 3 + 1];
                            out[i * 4 + 2] = bytes[i * 3];
                            out[i * 4 + 3] = 255;
                        }
                    }
                    _ => return None,
                }
                Some((w as i32, h as i32, out))
            })
            .as_ref()
    }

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
    struct PAINTSTRUCT {
        hdc: HDC,
        f_erase: i32,
        rc_paint: RECT,
        f_restore: i32,
        f_inc_update: i32,
        rgb_reserved: [u8; 32],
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
        fn BeginPaint(hwnd: HWND, ps: *mut PAINTSTRUCT) -> HDC;
        fn EndPaint(hwnd: HWND, ps: *const PAINTSTRUCT) -> i32;
        fn FillRect(hdc: HDC, rc: *const RECT, brush: HBRUSH) -> i32;
        fn DrawTextW(hdc: HDC, text: *const u16, count: i32, rc: *mut RECT, fmt: u32) -> i32;
        fn GetClientRect(hwnd: HWND, rc: *mut RECT) -> i32;
        fn GetWindowRect(hwnd: HWND, rc: *mut RECT) -> i32;
        fn SetWindowPos(
            hwnd: HWND,
            after: HWND,
            x: i32,
            y: i32,
            cx: i32,
            cy: i32,
            flags: u32,
        ) -> i32;
        fn SetWindowRgn(hwnd: HWND, rgn: HRGN, redraw: i32) -> i32;
        fn InvalidateRect(hwnd: HWND, rc: *const RECT, erase: i32) -> i32;
        fn SetTimer(hwnd: HWND, id: usize, elapse: u32, func: *const c_void) -> usize;
        fn KillTimer(hwnd: HWND, id: usize) -> i32;
        fn SetCapture(hwnd: HWND) -> HWND;
        fn ReleaseCapture() -> i32;
        fn GetCursorPos(pt: *mut POINT) -> i32;
        fn TrackMouseEvent(tme: *mut TRACKMOUSEEVENT) -> i32;
        fn LoadCursorW(inst: HINSTANCE, name: *const u16) -> HCURSOR;
        fn SetCursor(cursor: HCURSOR) -> HCURSOR;
        fn SystemParametersInfoW(
            action: u32,
            param: u32,
            pv: *mut c_void,
            win_ini: u32,
        ) -> i32;
        fn GetSystemMetrics(idx: i32) -> i32;
        fn SetWindowLongPtrW(hwnd: HWND, idx: i32, new_long: isize) -> isize;
        fn GetWindowLongPtrW(hwnd: HWND, idx: i32) -> isize;
    }

    #[link(name = "gdi32")]
    extern "system" {
        fn CreateCompatibleDC(hdc: HDC) -> HDC;
        fn CreateCompatibleBitmap(hdc: HDC, cx: i32, cy: i32) -> HBITMAP;
        fn SelectObject(hdc: HDC, obj: HGDIOBJ) -> HGDIOBJ;
        fn DeleteObject(obj: HGDIOBJ) -> i32;
        fn DeleteDC(hdc: HDC) -> i32;
        fn BitBlt(
            dst: HDC,
            x: i32,
            y: i32,
            cx: i32,
            cy: i32,
            src: HDC,
            x1: i32,
            y1: i32,
            rop: u32,
        ) -> i32;
        fn CreateSolidBrush(color: u32) -> HBRUSH;
        fn CreatePen(style: i32, width: i32, color: u32) -> HPEN;
        fn GetStockObject(i: i32) -> HGDIOBJ;
        fn RoundRect(
            hdc: HDC,
            left: i32,
            top: i32,
            right: i32,
            bottom: i32,
            w: i32,
            h: i32,
        ) -> i32;
        fn Ellipse(hdc: HDC, left: i32, top: i32, right: i32, bottom: i32) -> i32;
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
        fn CreateRoundRectRgn(x1: i32, y1: i32, x2: i32, y2: i32, w: i32, h: i32) -> HRGN;
        fn SetStretchBltMode(hdc: HDC, mode: i32) -> i32;
        fn SetBrushOrgEx(hdc: HDC, x: i32, y: i32, pt: *mut POINT) -> i32;
        fn StretchDIBits(
            hdc: HDC,
            x_dest: i32,
            y_dest: i32,
            dest_w: i32,
            dest_h: i32,
            x_src: i32,
            y_src: i32,
            src_w: i32,
            src_h: i32,
            bits: *const c_void,
            bmi: *const BITMAPINFOHEADER,
            usage: u32,
            rop: u32,
        ) -> i32;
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
            if SystemParametersInfoW(SPI_GETWORKAREA, 0, &mut rc as *mut RECT as *mut c_void, 0)
                != 0
            {
                return rc;
            }
            RECT {
                left: 0,
                top: 0,
                right: GetSystemMetrics(0),
                bottom: GetSystemMetrics(1),
            }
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
        on_disconnect: Option<Arc<dyn Fn() + Send + Sync>>,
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
    }

    impl HudLocal {
        fn sc(&self, v: f32) -> i32 {
            (v * self.scale).round() as i32
        }

        fn dims(&self) -> (i32, i32) {
            if self.collapsed {
                (self.sc(64.0), self.sc(62.0))
            } else {
                (self.sc(396.0), self.sc(106.0))
            }
        }

        fn rects(&self, w: i32, h: i32) -> (RECT, RECT) {
            let hdr_h = self.sc(34.0);
            let body_y = hdr_h + self.sc(1.0).max(1);
            let body_h = h - body_y;
            let pad = self.sc(14.0);
            let fold_w = self.sc(34.0);
            let fold_h = self.sc(38.0);
            let disc_w = self.sc(68.0);
            let disc_h = self.sc(38.0);
            let gap = self.sc(8.0);
            let cy = body_y + (body_h - fold_h) / 2;
            let fold = RECT {
                left: w - pad - fold_w,
                top: cy,
                right: w - pad,
                bottom: cy + fold_h,
            };
            let disc = RECT {
                left: fold.left - gap - disc_w,
                top: cy,
                right: fold.left - gap,
                bottom: cy + disc_h,
            };
            (disc, fold)
        }

        fn hit(&self, x: i32, y: i32, w: i32, h: i32) -> Hover {
            if self.collapsed {
                if x >= 0 && x < w && y >= 0 && y < h {
                    return Hover::Ear;
                }
                return Hover::None;
            }
            let (disc, fold) = self.rects(w, h);
            if x >= disc.left && x < disc.right && y >= disc.top && y < disc.bottom {
                return Hover::Disc;
            }
            if x >= fold.left && x < fold.right && y >= fold.top && y < fold.bottom {
                return Hover::Fold;
            }
            Hover::None
        }

        unsafe fn apply_region_and_pos(&mut self, hwnd: HWND) {
            let wa = work_area();
            let (w, h) = self.dims();
            let margin = self.sc(20.0);
            let y0 = self.y_pos.unwrap_or(wa.bottom - h - margin);
            let y = y0
                .max(wa.top + self.sc(8.0))
                .min(wa.bottom - h - self.sc(8.0));
            self.y_pos = Some(y);
            let x = if self.collapsed {
                wa.right - w
            } else {
                wa.right - w - margin
            };
            SetWindowPos(
                hwnd,
                (-1isize) as HWND,
                x,
                y,
                w,
                h,
                SWP_NOACTIVATE | SWP_SHOWWINDOW,
            );
            let rad = self.sc(if self.collapsed { 31.0 } else { 18.0 });
            let rgn = if self.collapsed {
                CreateRoundRectRgn(0, 0, w + rad, h + 1, rad * 2, rad * 2)
            } else {
                CreateRoundRectRgn(0, 0, w + 1, h + 1, rad * 2, rad * 2)
            };
            if !rgn.is_null() {
                SetWindowRgn(hwnd, rgn, 1);
            }
            InvalidateRect(hwnd, null(), 0);
        }

        unsafe fn draw_round_box(mdc: HDC, r: RECT, fill: u32, rad: i32) {
            let br = CreateSolidBrush(fill);
            let pn = CreatePen(PS_NULL, 0, 0);
            let op = SelectObject(mdc, pn);
            let ob = SelectObject(mdc, br);
            RoundRect(mdc, r.left, r.top, r.right, r.bottom, rad * 2, rad * 2);
            SelectObject(mdc, op);
            SelectObject(mdc, ob);
            DeleteObject(br);
            DeleteObject(pn);
        }

        unsafe fn make_font(px: i32, weight: i32) -> HFONT {
            let face = wide("Microsoft YaHei UI");
            CreateFontW(-px.max(8), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, face.as_ptr())
        }

        unsafe fn draw_avatar(
            &self,
            mdc: HDC,
            ax: i32,
            ay: i32,
            sz: i32,
            username: &str,
            bgra: Option<&[u8]>,
            src_sz: i32,
        ) {
            if let Some(bytes) = bgra {
                if src_sz > 0 && bytes.len() == (src_sz * src_sz * 4) as usize {
                    let bih = BITMAPINFOHEADER {
                        bi_size: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                        bi_width: src_sz,
                        bi_height: -src_sz, // top-down DIB
                        bi_planes: 1,
                        bi_bit_count: 32,
                        bi_compression: 0, // BI_RGB
                        bi_size_image: 0,
                        bi_x_pels_per_meter: 0,
                        bi_y_pels_per_meter: 0,
                        bi_clr_used: 0,
                        bi_clr_important: 0,
                    };
                    SetStretchBltMode(mdc, HALFTONE);
                    SetBrushOrgEx(mdc, 0, 0, null_mut());
                    StretchDIBits(
                        mdc,
                        ax,
                        ay,
                        sz,
                        sz,
                        0,
                        0,
                        src_sz,
                        src_sz,
                        bytes.as_ptr() as *const c_void,
                        &bih,
                        0,
                        SRCCOPY,
                    );
                }
            } else {
                let br = CreateSolidBrush(ACCENT_BLUE);
                let pn = CreatePen(PS_NULL, 0, 0);
                let op = SelectObject(mdc, pn);
                let ob = SelectObject(mdc, br);
                Ellipse(mdc, ax, ay, ax + sz, ay + sz);
                SelectObject(mdc, op);
                SelectObject(mdc, ob);
                DeleteObject(br);
                DeleteObject(pn);

                let ch = username
                    .chars()
                    .next()
                    .unwrap_or('M')
                    .to_uppercase()
                    .to_string();
                let wch = wide(&ch);
                let ft = Self::make_font((sz as f32 * 0.48).round() as i32, 700);
                let of = SelectObject(mdc, ft);
                SetTextColor(mdc, TXT_WHITE);
                let mut tr = RECT {
                    left: ax,
                    top: ay,
                    right: ax + sz,
                    bottom: ay + sz,
                };
                DrawTextW(
                    mdc,
                    wch.as_ptr(),
                    -1,
                    &mut tr,
                    DT_CENTER | DT_VCENTER | DT_SINGLELINE,
                );
                SelectObject(mdc, of);
                DeleteObject(ft);
            }

            // Green online status dot at bottom-right of avatar
            let ds = self.sc(12.0).max(10);
            let dx = ax + sz - ds + self.sc(1.0);
            let dy = ay + sz - ds + self.sc(1.0);
            let pn_d = CreatePen(PS_SOLID, self.sc(2.0).max(1), BG_CARD);
            let br_d = CreateSolidBrush(DOT_GREEN);
            let op = SelectObject(mdc, pn_d);
            let ob = SelectObject(mdc, br_d);
            Ellipse(mdc, dx, dy, dx + ds, dy + ds);
            SelectObject(mdc, op);
            SelectObject(mdc, ob);
            DeleteObject(pn_d);
            DeleteObject(br_d);
        }

        unsafe fn paint(&self, hwnd: HWND) {
            let mut ps: PAINTSTRUCT = std::mem::zeroed();
            let hdc = BeginPaint(hwnd, &mut ps);
            if hdc.is_null() {
                return;
            }
            let mut cr = RECT::default();
            GetClientRect(hwnd, &mut cr);
            let w = cr.right.max(1);
            let h = cr.bottom.max(1);

            let mdc = CreateCompatibleDC(hdc);
            let bmp = CreateCompatibleBitmap(hdc, w, h);
            let old_bmp = SelectObject(mdc, bmp);

            let bg_br = CreateSolidBrush(BG_CARD);
            FillRect(mdc, &cr, bg_br);
            DeleteObject(bg_br);

            let hdr_h = self.sc(34.0);
            let div_h = self.sc(1.0).max(1);
            if !self.collapsed {
                let hdr_rc = RECT {
                    left: 0,
                    top: 0,
                    right: w,
                    bottom: hdr_h,
                };
                let hdr_br = CreateSolidBrush(BG_HDR);
                FillRect(mdc, &hdr_rc, hdr_br);
                DeleteObject(hdr_br);
                let div_rc = RECT {
                    left: 0,
                    top: hdr_h,
                    right: w,
                    bottom: hdr_h + div_h,
                };
                let div_br = CreateSolidBrush(BG_BORDER);
                FillRect(mdc, &div_rc, div_br);
                DeleteObject(div_br);
            }

            let pen_bd = CreatePen(PS_SOLID, self.sc(1.0).max(1), BG_BORDER);
            let null_br = GetStockObject(NULL_BRUSH);
            let old_p = SelectObject(mdc, pen_bd);
            let old_b = SelectObject(mdc, null_br);
            let rad = self.sc(if self.collapsed { 31.0 } else { 18.0 });
            if self.collapsed {
                RoundRect(mdc, 0, 0, w + rad, h, rad * 2, rad * 2);
            } else {
                RoundRect(mdc, 0, 0, w, h, rad * 2, rad * 2);
            }
            SelectObject(mdc, old_p);
            SelectObject(mdc, old_b);
            DeleteObject(pen_bd);
            SetBkMode(mdc, TRANSPARENT);

            let (username, avatar_bgra, avatar_sz) = {
                let g = self.shared.lock().unwrap();
                (g.username.clone(), g.avatar_bgra.clone(), g.avatar_size)
            };

            if self.collapsed {
                if self.hover == Hover::Ear {
                    Self::draw_round_box(
                        mdc,
                        RECT {
                            left: 2,
                            top: 2,
                            right: w + rad,
                            bottom: h - 2,
                        },
                        BG_BTN_SUB,
                        (rad - 2).max(10),
                    );
                }
                let ft_ch = Self::make_font(self.sc(20.0), 700);
                let of = SelectObject(mdc, ft_ch);
                SetTextColor(
                    mdc,
                    if self.hover == Hover::Ear {
                        TXT_WHITE
                    } else {
                        TXT_SUB
                    },
                );
                let mut r_ch = RECT {
                    left: self.sc(6.0),
                    top: 0,
                    right: self.sc(24.0),
                    bottom: h,
                };
                let arrow = wide("‹");
                DrawTextW(
                    mdc,
                    arrow.as_ptr(),
                    -1,
                    &mut r_ch,
                    DT_CENTER | DT_VCENTER | DT_SINGLELINE,
                );
                SelectObject(mdc, of);
                DeleteObject(ft_ch);

                let ss = self.sc(32.0).max(24);
                self.draw_avatar(
                    mdc,
                    self.sc(24.0),
                    (h - ss) / 2,
                    ss,
                    &username,
                    avatar_bgra.as_deref(),
                    avatar_sz,
                );
            } else {
                // Brand header bar: official zuicat.cn logo + 工具箱 + zuicat.cn
                let lw = self.sc(90.0).max(72);
                let lh = self.sc(20.0).max(16);
                let lx = self.sc(14.0);
                let ly = (hdr_h - lh) / 2;
                let (bx, brand_txt) = if let Some((bw, bh, bbytes)) = brand_logo_bgra() {
                    let bih = BITMAPINFOHEADER {
                        bi_size: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                        bi_width: *bw,
                        bi_height: -(*bh),
                        bi_planes: 1,
                        bi_bit_count: 32,
                        bi_compression: 0,
                        bi_size_image: 0,
                        bi_x_pels_per_meter: 0,
                        bi_y_pels_per_meter: 0,
                        bi_clr_used: 0,
                        bi_clr_important: 0,
                    };
                    SetStretchBltMode(mdc, HALFTONE);
                    SetBrushOrgEx(mdc, 0, 0, null_mut());
                    StretchDIBits(
                        mdc,
                        lx,
                        ly,
                        lw,
                        lh,
                        0,
                        0,
                        *bw,
                        *bh,
                        bbytes.as_ptr() as *const c_void,
                        &bih,
                        0,
                        SRCCOPY,
                    );
                    (lx + lw + self.sc(6.0), "工具箱")
                } else {
                    (lx, "码境工具箱")
                };

                let ft_br = Self::make_font(self.sc(13.0), 600);
                let of = SelectObject(mdc, ft_br);
                SetTextColor(mdc, TXT_BRAND);
                let mut r_br = RECT {
                    left: bx,
                    top: 0,
                    right: w - self.sc(92.0),
                    bottom: hdr_h,
                };
                let wbr = wide(brand_txt);
                DrawTextW(
                    mdc,
                    wbr.as_ptr(),
                    -1,
                    &mut r_br,
                    DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX,
                );
                SelectObject(mdc, of);
                DeleteObject(ft_br);

                let ft_dom = Self::make_font(self.sc(11.5), 400);
                let of = SelectObject(mdc, ft_dom);
                SetTextColor(mdc, TXT_DOMAIN);
                let mut r_dom = RECT {
                    left: w - self.sc(108.0),
                    top: 0,
                    right: w - self.sc(14.0),
                    bottom: hdr_h,
                };
                let wdom = wide("zuicat.cn");
                DrawTextW(
                    mdc,
                    wdom.as_ptr(),
                    -1,
                    &mut r_dom,
                    DT_RIGHT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX,
                );
                SelectObject(mdc, of);
                DeleteObject(ft_dom);

                let body_y = hdr_h + div_h;
                let body_h = h - body_y;
                let sb = self.sc(44.0).max(32);
                let ax = self.sc(14.0);
                let ay = body_y + (body_h - sb) / 2;
                self.draw_avatar(
                    mdc,
                    ax,
                    ay,
                    sb,
                    &username,
                    avatar_bgra.as_deref(),
                    avatar_sz,
                );

                let (disc_r, fold_r) = self.rects(w, h);
                let tx = ax + sb + self.sc(13.0);
                let tr_right = disc_r.left - self.sc(10.0);

                let ft_name = Self::make_font(self.sc(17.0), 700);
                let of = SelectObject(mdc, ft_name);
                SetTextColor(mdc, TXT_WHITE);
                let mut r_name = RECT {
                    left: tx,
                    top: body_y + self.sc(12.0),
                    right: tr_right,
                    bottom: body_y + self.sc(36.0),
                };
                let wname = wide(&username);
                DrawTextW(
                    mdc,
                    wname.as_ptr(),
                    -1,
                    &mut r_name,
                    DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX,
                );
                SelectObject(mdc, of);
                DeleteObject(ft_name);

                let el = self.start.elapsed().as_secs();
                let (mm, ss_t) = (el / 60, el % 60);
                let (hh, mm) = (mm / 60, mm % 60);
                let ts = if hh > 0 {
                    format!("{hh}:{mm:02}:{ss_t:02}")
                } else {
                    format!("{mm:02}:{ss_t:02}")
                };
                let sub = wide(&format!("正在远控 · {ts}"));
                let ft_sub = Self::make_font(self.sc(13.5), 400);
                let of = SelectObject(mdc, ft_sub);
                SetTextColor(mdc, TXT_SUB);
                let mut r_sub = RECT {
                    left: tx,
                    top: body_y + self.sc(38.0),
                    right: tr_right,
                    bottom: body_y + self.sc(58.0),
                };
                DrawTextW(
                    mdc,
                    sub.as_ptr(),
                    -1,
                    &mut r_sub,
                    DT_SINGLELINE | DT_END_ELLIPSIS,
                );
                SelectObject(mdc, of);
                DeleteObject(ft_sub);

                // Disconnect button
                Self::draw_round_box(
                    mdc,
                    disc_r,
                    if self.hover == Hover::Disc {
                        BG_BTN_RED_H
                    } else {
                        BG_BTN_RED
                    },
                    self.sc(10.0),
                );
                let ft_btn = Self::make_font(self.sc(15.0), 600);
                let of = SelectObject(mdc, ft_btn);
                SetTextColor(mdc, TXT_WHITE);
                let mut r_d = disc_r;
                let wdisc = wide("断开");
                DrawTextW(
                    mdc,
                    wdisc.as_ptr(),
                    -1,
                    &mut r_d,
                    DT_CENTER | DT_VCENTER | DT_SINGLELINE,
                );
                SelectObject(mdc, of);
                DeleteObject(ft_btn);

                // Collapse button
                Self::draw_round_box(
                    mdc,
                    fold_r,
                    if self.hover == Hover::Fold {
                        BG_BTN_SUB_H
                    } else {
                        BG_BTN_SUB
                    },
                    self.sc(10.0),
                );
                let ft_f = Self::make_font(self.sc(21.0), 700);
                let of = SelectObject(mdc, ft_f);
                SetTextColor(mdc, TXT_WHITE);
                let mut r_f = RECT {
                    left: fold_r.left,
                    top: fold_r.top - self.sc(1.0),
                    right: fold_r.right,
                    bottom: fold_r.bottom,
                };
                let wfold = wide("›");
                DrawTextW(
                    mdc,
                    wfold.as_ptr(),
                    -1,
                    &mut r_f,
                    DT_CENTER | DT_VCENTER | DT_SINGLELINE,
                );
                SelectObject(mdc, of);
                DeleteObject(ft_f);
            }

            BitBlt(hdc, 0, 0, w, h, mdc, 0, 0, SRCCOPY);
            SelectObject(mdc, old_bmp);
            DeleteObject(bmp);
            DeleteDC(mdc);
            EndPaint(hwnd, &ps);
        }
    }

    unsafe extern "system" fn wnd_proc(hwnd: HWND, msg: u32, wp: usize, lp: isize) -> isize {
        let ptr = GetWindowLongPtrW(hwnd, -21) as *mut HudLocal; // GWLP_USERDATA
        if ptr.is_null() {
            return DefWindowProcW(hwnd, msg, wp, lp);
        }
        let st = &mut *ptr;
        match msg {
            WM_PAINT => {
                st.paint(hwnd);
                0
            }
            WM_ERASEBKGND => 1,
            WM_TIMER if wp == TIMER_TICK => {
                if !st.collapsed {
                    InvalidateRect(hwnd, null(), 0);
                }
                0
            }
            WM_APP_UPDATE => {
                InvalidateRect(hwnd, null(), 0);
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
                        let ny = (st.win_origin.y + dy)
                            .max(wa.top + 6)
                            .min(wa.bottom - wh - 6);
                        st.y_pos = Some(ny);
                        SetWindowPos(
                            hwnd,
                            (-1isize) as HWND,
                            st.win_origin.x,
                            ny,
                            ww,
                            wh,
                            SWP_NOACTIVATE | SWP_NOSIZE,
                        );
                    }
                    return 0;
                }
                let mut cr = RECT::default();
                GetClientRect(hwnd, &mut cr);
                let hit = st.hit(x, y, cr.right, cr.bottom);
                if hit != st.hover {
                    st.hover = hit;
                    InvalidateRect(hwnd, null(), 0);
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
                SetCursor(if st.hover != Hover::None {
                    st.h_hand
                } else {
                    st.h_arrow
                });
                1
            }
            WM_MOUSELEAVE => {
                if st.hover != Hover::None {
                    st.hover = Hover::None;
                    InvalidateRect(hwnd, null(), 0);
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
                st.win_origin = POINT {
                    x: wr.left,
                    y: wr.top,
                };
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
                        let mut cr = RECT::default();
                        GetClientRect(hwnd, &mut cr);
                        match st.hit(x, y, cr.right, cr.bottom) {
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
            on_disconnect: Some(on_disconnect),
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
                });
                let (w, h) = local.dims();
                let hwnd = CreateWindowExW(
                    WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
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
pub use win::{hide_hud, rgb_to_bgra, show_hud};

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
