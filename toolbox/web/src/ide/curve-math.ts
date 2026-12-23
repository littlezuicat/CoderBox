// 画曲线用的纯计算：刻度、数字写法、平滑、分组。不依赖界面，单独测
export type Series = { key: string; x: (number | null)[]; t: (number | null)[]; y: number[]; n: number; min: number | null; max: number | null; bad: number; bad_step: number | null }

/** 大约 want 个整齐的刻度（1、2、5 的倍数），只落在范围里；只剩一个就换细一档，不然看不出比例 */
export function ticks(lo: number, hi: number, want: number): number[] {
  if (!(hi > lo)) return [lo]
  const raw = (hi - lo) / want, mag = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw * 0.999)!
  const out: number[] = []
  for (let i = Math.ceil(lo / step - 1e-9); i * step <= hi + step * 1e-9; i++) out.push(+(i * step).toPrecision(12))
  return out.length < 2 && want < 12 ? ticks(lo, hi, want + 1) : out
}
/** 4 位有效数字；太大太小用科学计数 */
export function num(v: number | null | undefined, digits = 4) {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  if (v === 0) return '0'
  const a = Math.abs(v)
  if (a >= 1e6 || a < 1e-3) return v.toExponential(Math.max(0, digits - 2)).replace(/\.?0+e/, 'e').replace('e+', 'e')
  return Number.isInteger(v) ? v.toLocaleString('en-US') : String(+v.toPrecision(Math.max(digits, a >= 1 ? Math.floor(Math.log10(a)) + 2 : digits)))
}
/** 刻度上的写法：上万的缩成 K、M，左边那一小条才放得下 */
export function tick(v: number) {
  const a = Math.abs(v)
  return a >= 1e9 ? num(v, 3) : a >= 1e6 ? `${+(v / 1e6).toPrecision(4)}M` : a >= 1e4 ? `${+(v / 1e3).toPrecision(4)}K` : num(v, 3)
}
const UNITS: [number, string][] = [[86400, '天'], [3600, '小时'], [60, '分'], [1, '秒']]
export const timeUnit = (span: number) => UNITS.find(([s]) => span >= s * 2) || UNITS[3]
export function dur(sec: number | null) {
  if (sec === null) return ''
  const d = Math.floor(sec / 86400), h = Math.floor(sec / 3600) % 24, m = Math.floor(sec / 60) % 60
  return d ? `${d} 天 ${h} 小时` : h ? `${h} 小时 ${m} 分` : m ? `${m} 分` : `${Math.floor(sec)} 秒`
}
/** 指数滑动平均，开头做偏差修正（和 wandb、TensorBoard 一样） */
export function ema(y: number[], w = 0.9) {
  let s = 0, k = 0
  return y.map((v) => { s = s * w + v * (1 - w); k = k * w + 1 - w; return s / k })
}
/** 离 x 最近的点；xs 从小到大 */
export function nearest(xs: number[], x: number) {
  let lo = 0, hi = xs.length - 1
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (xs[m] < x) lo = m; else hi = m }
  return Math.abs(xs[lo] - x) <= Math.abs(xs[hi] - x) ? lo : hi
}

const RANK = [/^train/i, /^(loss|losses)$/i, /^(val|valid|validation|eval|test|metrics?)$/i, /^(val|valid|eval|test)/i]
/** 按斜杠前面那一段分组：训练的在前，验证的其次；没有前缀的放最后。一直没变过的单独列出来，不占一张图。 */
export function groupSeries(all: Series[]) {
  const natural = (a: string, b: string) => a.localeCompare(b, 'en', { numeric: true })
  const still = all.filter((s) => s.n > 1 && !s.bad && s.min === s.max).sort((a, b) => natural(a.key, b.key))
  const m = new Map<string, Series[]>()
  for (const s of all) {
    if (still.includes(s)) continue
    const at = s.key.indexOf('/'), g = at > 0 ? s.key.slice(0, at) : ''
    const l = m.get(g); if (l) l.push(s); else m.set(g, [s])
  }
  const rank = (g: string) => { if (!g) return 99; const i = RANK.findIndex((r) => r.test(g)); return i < 0 ? 50 : i }
  const loss = (k: string) => (/loss/i.test(k) ? 0 : 1)
  const groups = [...m].sort(([a], [b]) => rank(a) - rank(b) || natural(a, b)).map(([name, list]) => ({ name, list: list.sort((a, b) => loss(a.key) - loss(b.key) || natural(a.key, b.key)) }))
  return { groups, still }
}
export const shortName = (key: string) => key.slice(key.indexOf('/') > 0 ? key.indexOf('/') + 1 : 0)
