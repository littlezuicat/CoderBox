// 一张折线图：一个指标一条线。鼠标移上去，所有图一起显示同一步的数值
import { Box, useTheme } from '@mui/material'
import { memo, useMemo, useSyncExternalStore } from 'react'

import { dur, ema, nearest, num, type Series, tick, ticks, timeUnit } from './curve-math'

/** 鼠标停在哪一步：各张图共用。from = 鼠标正在哪张图上 */
export class Hover {
  now: { x: number; from: string } | null = null
  private subs = new Set<() => void>()
  private frame = 0
  set(v: Hover['now']) { this.now = v; if (!this.frame) this.frame = requestAnimationFrame(() => { this.frame = 0; this.subs.forEach((f) => f()) }) }
  sub = (f: () => void) => { this.subs.add(f); return () => { this.subs.delete(f) } }
}
const useHover = (h: Hover) => useSyncExternalStore(h.sub, () => h.now)

const L = 44, R = 10, T = 8, B = 20

function useShape(s: Series, axis: 'x' | 't', smooth: boolean, w: number, h: number) {
  return useMemo(() => {
    const byTime = axis === 't' && s.t.some((v) => v !== null)
    const at = s.y.map((_, i) => i).filter((i) => (byTime ? s.t : s.x)[i] !== null)
    const xs = at.map((i) => (byTime ? s.t : s.x)[i] as number), ys = at.map((i) => s.y[i]), sm = smooth && ys.length > 8 ? ema(ys) : null
    const x0 = xs[0] ?? 0, x1 = Math.max(xs[xs.length - 1] ?? 1, x0 + 1e-9)
    let lo = Math.min(...ys), hi = Math.max(...ys)
    if (!ys.length) { lo = 0; hi = 1 }
    const pad = (hi - lo) * 0.06 || Math.abs(hi) * 0.1 || 1; lo -= pad; hi += pad
    const px = (x: number) => (xs.length < 2 ? L + (w - L - R) / 2 : L + ((x - x0) / (x1 - x0)) * (w - L - R)), py = (y: number) => T + (1 - (y - lo) / (hi - lo)) * (h - T - B)
    const path = (v: number[]) => v.map((y, i) => `${i ? 'L' : 'M'}${px(xs[i]).toFixed(1)} ${py(y).toFixed(1)}`).join('')
    const [unit, name] = byTime ? timeUnit(x1 - x0) : [1, ''], many = w > 500 ? 7 : 3
    return {
      at, xs, ys, sm, px, py, x0, x1, byTime, raw: path(ys), soft: sm && path(sm),
      yt: ticks(lo, hi, h > 260 ? 6 : 3), xt: ticks(x0 / unit, x1 / unit, many).map((v) => ({ v: v * unit, label: byTime ? `${num(v)} ${name}` : tick(v) })),
    }
  }, [s, axis, smooth, w, h])
}

export const Chart = memo(function Chart({ s, axis, smooth, w, h, hover }: { s: Series; axis: 'x' | 't'; smooth: boolean; w: number; h: number; hover: Hover }) {
  const th = useTheme(), g = useShape(s, axis, smooth, w, h), ink = th.palette.primary.main, hair = th.palette.divider
  const move = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!g.xs.length) return
    const p = e.clientX - e.currentTarget.getBoundingClientRect().left
    hover.set({ x: g.xs[nearest(g.xs, g.x0 + ((p - L) / (w - L - R)) * (g.x1 - g.x0))], from: s.key })
  }
  const text = { fill: th.palette.text.secondary, fontSize: 11, fontFamily: 'inherit', style: { fontVariantNumeric: 'tabular-nums' as const } }
  return (
    <Box sx={{ position: 'relative', height: h }}>
      <svg width={w} height={h} style={{ display: 'block' }} aria-hidden onPointerMove={move} onPointerLeave={() => hover.set(null)}>
        {g.yt.map((v) => <g key={v}><line x1={L} x2={w - R} y1={g.py(v)} y2={g.py(v)} stroke={hair} /><text x={L - 6} y={g.py(v) + 3.5} textAnchor="end" {...text}>{tick(v)}</text></g>)}
        {g.xs.length > 1 && g.xt.map(({ v, label }) => <text key={v} x={g.px(v)} y={h - 5} textAnchor={g.px(v) < L + 14 ? 'start' : g.px(v) > w - 26 ? 'end' : 'middle'} {...text}>{label}</text>)}
        {g.xs.length === 1 ? <circle cx={g.px(g.xs[0])} cy={g.py(g.ys[0])} r={4} fill={ink} />
          : <path d={g.raw} fill="none" stroke={ink} strokeWidth={g.soft ? 1 : 2} strokeOpacity={g.soft ? 0.3 : 1} strokeLinejoin="round" strokeLinecap="round" />}
        {g.soft && <path d={g.soft} fill="none" stroke={ink} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />}
      </svg>
      <Cross g={g} s={s} w={w} h={h} hover={hover} />
    </Box>
  )
})

function Cross({ g, s, w, h, hover }: { g: ReturnType<typeof useShape>; s: Series; w: number; h: number; hover: Hover }) {
  const th = useTheme(), at = useHover(hover)
  if (!at || !g.xs.length || at.x < g.x0 || at.x > g.x1) return null
  const i = nearest(g.xs, at.x), x = g.px(g.xs[i]), y = g.py((g.sm || g.ys)[i]), k = g.at[i], left = x > w - 175
  return (
    <>
      <svg width={w} height={h} style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }} aria-hidden>
        <line x1={x} x2={x} y1={T} y2={h - B} stroke={th.palette.text.secondary} strokeOpacity={0.55} />
        <circle cx={x} cy={y} r={4} fill={th.palette.primary.main} stroke={th.palette.mode === 'dark' ? '#282A36' : '#fff'} strokeWidth={2} />
      </svg>
      {at.from === s.key && (
        <Box sx={{ position: 'absolute', top: 2, ...(left ? { right: w - x + 9 } : { left: x + 9 }), px: 1, py: 0.5, borderRadius: 1.5, border: 1, borderColor: 'divider', boxShadow: 2, bgcolor: th.palette.mode === 'dark' ? '#3A3D4B' : '#ffffff', pointerEvents: 'none', whiteSpace: 'nowrap', lineHeight: 1.4, fontVariantNumeric: 'tabular-nums', zIndex: 2 }}>
          <Box sx={{ fontSize: 13, fontWeight: 700 }}>{num(s.y[k], 5)}</Box>
          <Box sx={{ fontSize: 11.5, color: 'text.secondary' }}>步数 {num(s.x[k])}{s.t[k] !== null && ` · ${dur(s.t[k])}`}</Box>
        </Box>
      )}
    </>
  )
}

/** 标题右边的数：平时是最新的，鼠标在任何一张图上时变成那一步的 */
export function Now({ s, axis, hover }: { s: Series; axis: 'x' | 't'; hover: Hover }) {
  const at = useHover(hover)
  let v: number | undefined = s.y[s.y.length - 1]
  if (at && s.y.length) { const xs = (axis === 't' && s.t.some((t) => t !== null) ? s.t : s.x) as number[]; if (at.x >= xs[0] && at.x <= xs[xs.length - 1]) v = s.y[nearest(xs, at.x)] }
  return <>{num(v)}</>
}
