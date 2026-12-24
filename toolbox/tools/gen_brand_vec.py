# -*- coding: utf-8 -*-
"""把 brand/SVG-02.svg（码境 M 标 + 「码境」字标）的路径展平成多边形，生成
  rdesk_core/src/brand_vec.rs      （被控端悬浮窗用，工具箱和远控代理共用）
运行时按实际像素用扫描线抗锯齿直接画，任何缩放下都清晰（不再缩放位图）。

用法：python tools/gen_brand_vec.py   （在 toolbox 目录下跑；改了 LOGO 再跑一次）"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "brand", "SVG-02.svg")
TOL = 0.35          # 贝塞尔展平的容差（SVG 单位；LOGO 高约 200 单位，画到 14px 时 1 单位≈0.07px）

NUM = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")
TOK = re.compile(r"[MmLlHhVvCcSsQqTtZz]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")


def _bez(pts, p0, p1, p2, p3, depth=0):
    """自适应细分三次贝塞尔，把终点之外的点依次追加到 pts。"""
    d = abs((p1[0] - p3[0]) * (p0[1] - p3[1]) - (p1[1] - p3[1]) * (p0[0] - p3[0])) + \
        abs((p2[0] - p3[0]) * (p0[1] - p3[1]) - (p2[1] - p3[1]) * (p0[0] - p3[0]))
    span = max(1e-9, ((p3[0] - p0[0]) ** 2 + (p3[1] - p0[1]) ** 2) ** 0.5)
    if depth > 12 or d / span <= TOL:
        pts.append(p3)
        return
    m01 = ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2)
    m12 = ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)
    m23 = ((p2[0] + p3[0]) / 2, (p2[1] + p3[1]) / 2)
    a = ((m01[0] + m12[0]) / 2, (m01[1] + m12[1]) / 2)
    b = ((m12[0] + m23[0]) / 2, (m12[1] + m23[1]) / 2)
    m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    _bez(pts, p0, m01, a, m, depth + 1)
    _bez(pts, m, b, m23, p3, depth + 1)


def parse_path(d):
    toks = TOK.findall(d)
    i = 0
    cmd = None
    cur = (0.0, 0.0)
    start = (0.0, 0.0)
    last_c = None     # 上一个三次控制点（S 用）
    last_q = None     # 上一个二次控制点（T 用）
    contours, pts = [], []

    def num():
        nonlocal i
        v = float(toks[i])
        i += 1
        return v

    while i < len(toks):
        t = toks[i]
        if re.fullmatch(r"[A-Za-z]", t):
            cmd = t
            i += 1
            if cmd in "Zz":
                if pts:
                    contours.append(pts)
                pts = []
                cur = start
                last_c = last_q = None
                continue
        rel = cmd.islower()
        c = cmd.upper()
        ox, oy = cur if rel else (0.0, 0.0)
        if c == "M":
            if pts:
                contours.append(pts)
            cur = (ox + num(), oy + num())
            start = cur
            pts = [cur]
            cmd = "l" if rel else "L"      # M 后面的坐标对按 L 处理
            last_c = last_q = None
        elif c == "L":
            cur = (ox + num(), oy + num())
            pts.append(cur)
            last_c = last_q = None
        elif c == "H":
            cur = ((cur[0] if rel else 0.0) + num(), cur[1])
            pts.append(cur)
            last_c = last_q = None
        elif c == "V":
            cur = (cur[0], (cur[1] if rel else 0.0) + num())
            pts.append(cur)
            last_c = last_q = None
        elif c == "C":
            p1 = (ox + num(), oy + num())
            p2 = (ox + num(), oy + num())
            p3 = (ox + num(), oy + num())
            _bez(pts, cur, p1, p2, p3)
            cur, last_c, last_q = p3, p2, None
        elif c == "S":
            p1 = (2 * cur[0] - last_c[0], 2 * cur[1] - last_c[1]) if last_c else cur
            p2 = (ox + num(), oy + num())
            p3 = (ox + num(), oy + num())
            _bez(pts, cur, p1, p2, p3)
            cur, last_c, last_q = p3, p2, None
        elif c in "QT":
            if c == "Q":
                q = (ox + num(), oy + num())
            else:
                q = (2 * cur[0] - last_q[0], 2 * cur[1] - last_q[1]) if last_q else cur
            p3 = (ox + num(), oy + num())
            p1 = (cur[0] + 2 / 3 * (q[0] - cur[0]), cur[1] + 2 / 3 * (q[1] - cur[1]))
            p2 = (p3[0] + 2 / 3 * (q[0] - p3[0]), p3[1] + 2 / 3 * (q[1] - p3[1]))
            _bez(pts, cur, p1, p2, p3)
            cur, last_q, last_c = p3, q, None
        else:
            raise ValueError("不支持的路径命令: " + cmd)
    if pts:
        contours.append(pts)
    return [c for c in contours if len(c) >= 3]


def main():
    svg = open(SRC, encoding="utf-8").read()
    colors = dict(re.findall(r"\.(cls-\d+)\s*\{\s*fill:\s*(#[0-9a-fA-F]{6})", svg))
    shapes = []
    for cls, d in re.findall(r'<path class="(cls-\d+)" d="([^"]+)"', svg):
        shapes.append((colors[cls], parse_path(d)))
    xs = [p[0] for _, cs in shapes for c in cs for p in c]
    ys = [p[1] for _, cs in shapes for c in cs for p in c]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    W, H = x1 - x0, y1 - y0
    pal = sorted(set(c for c, _ in shapes))
    # 每个形状：颜色序号 + 若干闭合轮廓（坐标已平移到左上角为原点，保留 1 位小数）
    out = []
    for col, cs in shapes:
        out.append((pal.index(col), [[(round(p[0] - x0, 1), round(p[1] - y0, 1)) for p in c] for c in cs]))
    npts = sum(len(c) for _, cs in out for c in cs)

    hdr = "由 tools/gen_brand_vec.py 从 brand/SVG-02.svg 生成，别手改。码境 LOGO（M 标 + 「码境」字标）的多边形，%d 个点。" % npts
    rs = ['//! %s' % hdr, '#![allow(dead_code)]',
          'pub const W: f32 = %.1f;' % W, 'pub const H: f32 = %.1f;' % H,
          '/// (r, g, b)', 'pub const COLORS: [(u8, u8, u8); %d] = [%s];' % (
              len(pal), ", ".join("(%d, %d, %d)" % tuple(int(c[k:k + 2], 16) for k in (1, 3, 5)) for c in pal)),
          '/// (颜色序号, 轮廓列表；每个轮廓是 x,y 交替的坐标)',
          'pub const SHAPES: &[(usize, &[&[f32]])] = &[']
    for ci, cs in out:
        rs.append('    (%d, &[' % ci)
        for c in cs:
            rs.append('        &[' + ", ".join("%s, %s" % (repr(float(p[0])), repr(float(p[1]))) for p in c) + '],')
        rs.append('    ]),')
    rs.append('];')
    open(os.path.join(ROOT, "rdesk_core", "src", "brand_vec.rs"), "w", encoding="utf-8", newline="\n").write("\n".join(rs) + "\n")
    py = ['# -*- coding: utf-8 -*-', '"""%s"""' % hdr, 'W, H = %.1f, %.1f' % (W, H),
          'COLORS = (%s)' % ", ".join("(%d, %d, %d)" % tuple(int(c[k:k + 2], 16) for k in (1, 3, 5)) for c in pal),
          '# (颜色序号, 轮廓列表；每个轮廓是 x,y 交替的坐标)', 'SHAPES = (']
    for ci, cs in out:
        py.append('    (%d, (' % ci)
        py += ['        (' + ", ".join("%s, %s" % (repr(float(p[0])), repr(float(p[1]))) for p in c) + '),' for c in cs]
        py.append('    )),')
    py.append(')')
    open(os.path.join(ROOT, "py", "majing", "core", "brand_vec.py"), "w", encoding="utf-8", newline="\n").write("\n".join(py) + "\n")
    print("W=%.1f H=%.1f 形状 %d 个，点 %d 个，颜色 %s" % (W, H, len(out), npts, pal))


if __name__ == "__main__":
    main()
