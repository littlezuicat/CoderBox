// 一张折线图：一个指标一条线，交互照 wandb。鼠标移上去所有图对齐到同一位置；拖出一个框放大，双击还原
import { Box, useTheme } from '@mui/material'
import { memo, useId, useMemo, useRef, useState, useSyncExternalStore } from 'react'

import { axisName, axisValue, clockTicks, inner, logTicks, nearest, num, type Series, tick, ticks, timeUnit, twema, type Zoom } from './curve-math'

export type Look = { smooth: number; log: boolean; calm: boolean }      // 平滑 0~1、对数纵轴、忽略离群值

/** 鼠标停在哪：横轴相同的图共用。from = 鼠标正在哪张图上 */
export class Hover {
  now: { x: number; axis: string; from: string } | null = null
  private subs = new Set<() => void>()
  private frame = 0
  set(v: Hover['now']) { this.now = v; if (!this.frame) this.frame = requestAnimationFrame(() => { this.frame = 0; this.subs.forEach((f) => f()) }) }
  sub = (f: () => void) => { this.subs.add(f); return () => { this.subs.delete(f) } }
}
const useHover = (h: Hover, axis: string) => { const v = useSyncExternalStore(h.sub, () => h.now); return v && v.axis === axis ? v : null }

const L = 44, R = 10, T = 8, B = 20

function useShape(s: Series, look: Look, zoom: Zoom | undefined, w: number, h: number) {
  return useMemo(() => {
    const at = s.x.map((_, i) => i).filter((i) => !look.log || s.y[i] > 0)           // 对数轴画不了 0 和负数
    const log = look.log && at.length > 0, pick = log ? at : s.x.map((_, i) => i)
    const xs = pick.map((i) => s.x[i]), ys = pick.map((i) => s.y[i]), soft = look.smooth > 0 && ys.length > 2 ? twema(xs, ys, look.smooth) : null
    const lows = !soft && s.lo ? pick.map((i) => (log && s.lo![i] <= 0 ? s.y[i] : s.lo![i])) : null, highs = !soft && s.hi ? pick.map((i) => s.hi![i]) : null
    const x0 = zoom?.x?.[0] ?? xs[0] ?? 0, x1 = Math.max(zoom?.x?.[1] ?? xs[xs.length - 1] ?? 1, x0 + 1e-9)
    const seen = (v: number[]) => (zoom?.x ? v.filter((_, i) => xs[i] >= x0 && xs[i] <= x1) : v), f = log ? Math.log10 : (v: number) => v, back = log ? (v: number) => 10 ** v : (v: number) => v
    let lo: number, hi: number
    if (zoom?.y) [lo, hi] = zoom.y.map(f)
    else {
      const a = seen(lows || ys), b = seen(highs || ys)
      ;[lo, hi] = !a.length ? [0, 1] : look.calm && a.length > 20 ? inner(seen(ys)).map(f) : [f(a.reduce((p, v) => Math.min(p, v))), f(b.reduce((p, v) => Math.max(p, v)))]
      const pad = (hi - lo) * 0.05 || Math.abs(hi) * 0.1 || 1; lo -= pad; hi += pad
    }
    const px = (x: number) => (xs.length < 2 && !zoom ? L + (w - L - R) / 2 : L + ((x - x0) / (x1 - x0)) * (w - L - R)), py = (y: number) => T + (1 - (f(y) - lo) / (hi - lo)) * (h - T - B)
    const p = (x: number, y: number) => `${px(x).toFixed(1)} ${py(y).toFixed(1)}`, path = (v: number[]) => v.map((y, i) => `${i ? 'L' : 'M'}${p(xs[i], y)}`).join('')
    const band = lows && highs && xs.length > 1 ? `${path(highs)}${lows.map((_, i) => { const j = lows.length - 1 - i; return `L${p(xs[j], lows[j])}` }).join('')}Z` : ''
    const many = w > 500 ? 8 : 3, [unit, name] = s.axis === 'time' ? timeUnit(x1 - x0) : [1, '']
    return {
      xs, ys, soft, px, py, x0, x1, band, raw: path(ys), line: soft && path(soft),
      invX: (v: number) => x0 + ((v - L) / (w - L - R)) * (x1 - x0), invY: (v: number) => back(hi - ((v - T) / (h - T - B)) * (hi - lo)),
      yt: (log ? logTicks(back(lo), back(hi), h > 260 ? 7 : 4) : ticks(lo, hi, h > 260 ? 7 : 3)),
      xt: s.axis === 'wall' ? clockTicks(x0, x1, many) : ticks(x0 / unit, x1 / unit, many).map((v) => ({ v: v * unit, label: tick(v) })), xn: name || (s.axis === 'time' || s.axis === 'wall' ? '' : axisName(s.axis)),
    }
  }, [s, look.smooth, look.log, look.calm, zoom, w, h])
}

export const Chart = memo(function Chart({ s, look, zoom, onZoom, w, h, hover }: { s: Series; look: Look; zoom?: Zoom; onZoom: (z?: Zoom) => void; w: number; h: number; hover: Hover }) {
  const th = useTheme(), g = useShape(s, look, zoom, w, h), ink = th.palette.primary.main, hair = th.palette.divider, clip = useId()
  const from = useRef<{ x: number; y: number } | null>(null), [box, setBox] = useState<{ x: number; y: number; w: number; h: number; kind: 'x' | 'y' | 'xy' } | null>(null)
  const at = (e: React.PointerEvent<SVGSVGElement>) => { const r = e.currentTarget.getBoundingClientRect(); return { x: Math.min(w - R, Math.max(L, (e.clientX - r.left) * (w / r.width))), y: Math.min(h - B, Math.max(T, (e.clientY - r.top) * (h / r.height))) } }
  const move = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!g.xs.length) return
    const p = at(e), a = from.current
    hover.set({ x: g.xs[nearest(g.xs, g.invX(p.x))], axis: s.axis, from: s.key })
    if (!a) return
    // 几乎横着拖只放大横轴，几乎竖着拖只放大纵轴，斜着拖两个一起
    const dx = Math.abs(p.x - a.x), dy = Math.abs(p.y - a.y), kind = dy < 12 ? 'x' : dx < 12 ? 'y' : 'xy'
    setBox(dx < 5 && dy < 5 ? null : { x: kind === 'y' ? L : Math.min(a.x, p.x), w: kind === 'y' ? w - L - R : dx, y: kind === 'x' ? T : Math.min(a.y, p.y), h: kind === 'x' ? h - T - B : dy, kind })
  }
  const up = () => {
    from.current = null
    if (!box) return
    setBox(null)
    onZoom({ x: box.kind === 'y' ? zoom?.x : [g.invX(box.x), g.invX(box.x + box.w)], y: box.kind === 'x' ? undefined : [g.invY(box.y + box.h), g.invY(box.y)] })
  }
  const text = { fill: th.palette.text.secondary, fontSize: 11, fontFamily: 'inherit', style: { fontVariantNumeric: 'tabular-nums' as const, userSelect: 'none' as const } }
  const room = g.xn ? w - R - g.xn.length * (/[^\x00-\x7f]/.test(g.xn) ? 11 : 6) - 14 : w               // 横轴名字写在右下角，挤到它的刻度不写
  return (
    <Box sx={{ position: 'relative', height: h }}>
      <svg width={w} height={h} style={{ display: 'block', cursor: 'crosshair', touchAction: 'none' }} aria-hidden onPointerMove={move} onPointerLeave={() => { if (!from.current) hover.set(null) }}
        onPointerDown={(e) => { if (e.button || g.xs.length < 2) return; from.current = at(e); e.currentTarget.setPointerCapture(e.pointerId) }} onPointerUp={up} onPointerCancel={() => { from.current = null; setBox(null) }} onDoubleClick={() => onZoom(undefined)}>
        <defs><clipPath id={clip}><rect x={L} y={T - 2} width={Math.max(0, w - L - R + 2)} height={Math.max(0, h - T - B + 4)} /></clipPath></defs>
        {g.yt.map((v) => <g key={v}><line x1={L} x2={w - R} y1={g.py(v)} y2={g.py(v)} stroke={hair} /><text x={L - 6} y={g.py(v) + 3.5} textAnchor="end" {...text}>{tick(v)}</text></g>)}
        {g.xs.length > 1 && g.xt.map(({ v, label }) => g.px(v) + label.length * 3 < room && <text key={v} x={g.px(v)} y={h - 5} textAnchor={g.px(v) < L + 14 ? 'start' : 'middle'} {...text}>{label}</text>)}
        {g.xn && <text x={w - R} y={h - 5} textAnchor="end" {...text}>{g.xn}</text>}
        <g clipPath={`url(#${clip})`}>
          {g.band && <path d={g.band} fill={ink} fillOpacity={0.28} />}
          {g.xs.length === 1 ? <circle cx={g.px(g.xs[0])} cy={g.py(g.ys[0])} r={4} fill={ink} />
            : <path d={g.raw} fill="none" stroke={ink} strokeWidth={g.soft ? 1 : 1.6} strokeOpacity={g.soft ? 0.28 : 1} strokeLinejoin="round" strokeLinecap="round" />}
          {g.line && <path d={g.line} fill="none" stroke={ink} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />}
        </g>
        {box && <rect x={box.x} y={box.y} width={box.w} height={box.h} fill={ink} fillOpacity={0.12} stroke={ink} strokeOpacity={0.6} />}
      </svg>
      {!box && <Cross g={g} s={s} w={w} h={h} hover={hover} />}
    </Box>
  )
})

function Cross({ g, s, w, h, hover }: { g: ReturnType<typeof useShape>; s: Series; w: number; h: number; hover: Hover }) {
  const th = useTheme(), at = useHover(hover, s.axis)
  if (!at || !g.xs.length || at.x < g.x0 || at.x > g.x1) return null
  const i = nearest(g.xs, at.x), x = g.px(g.xs[i]), y = g.py((g.soft || g.ys)[i]), left = x > w - 175
  if (x < L - 1 || x > w - R + 1) return null
  const here = at.from === s.key
  return (
    <>
      <svg width={w} height={h} style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }} aria-hidden>
        <line x1={x} x2={x} y1={T} y2={h - B} stroke={th.palette.text.secondary} strokeOpacity={0.55} />
        {y >= T - 2 && y <= h - B + 2 && <circle cx={x} cy={y} r={4} fill={th.palette.primary.main} stroke={th.palette.mode === 'dark' ? '#282A36' : '#fff'} strokeWidth={2} />}
      </svg>
      {/* 每张图都在同一个横轴位置显示自己的数；鼠标所在的那张多写原始值和横轴 */}
      <Box sx={{ position: 'absolute', top: 2, ...(left ? { right: w - x + 9 } : { left: x + 9 }), px: here ? 1 : 0.7, py: here ? 0.5 : 0.2, borderRadius: 1.5, border: 1, borderColor: 'divider', boxShadow: here ? 2 : 0, bgcolor: th.palette.mode === 'dark' ? '#3A3D4B' : '#ffffff', pointerEvents: 'none', whiteSpace: 'nowrap', lineHeight: 1.4, fontVariantNumeric: 'tabular-nums', zIndex: 2 }}>
        <Box sx={{ fontSize: here ? 13 : 12, fontWeight: 700 }}>{num((g.soft || g.ys)[i], 5)}{here && g.soft && <Box component="span" sx={{ fontWeight: 400, fontSize: 11.5, color: 'text.secondary', ml: 0.8 }}>原始 {num(g.ys[i], 5)}</Box>}</Box>
        {here && <Box sx={{ fontSize: 11.5, color: 'text.secondary' }}>{s.axis === 'wall' ? '' : `${axisName(s.axis)} `}{axisValue(s.axis, g.xs[i])}</Box>}
      </Box>
    </>
  )
}

/** 标题右边的数：平时是最新的，鼠标在任何一张横轴相同的图上时变成那个位置的 */
export function Now({ s, last, hover }: { s: Series; last: number; hover: Hover }) {
  const at = useHover(hover, s.axis), n = s.y.length
  return <>{num(at && n && at.x >= s.x[0] && at.x <= s.x[n - 1] ? s.y[nearest(s.x, at.x)] : last)}</>
}
