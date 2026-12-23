// 画曲线用的纯计算：刻度、数字写法、平滑、分组。取点和平滑的规则照 wandb。不依赖界面，单独测
export type Series = {
  key: string; axis: string; x: number[]; y: number[]; lo?: number[]; hi?: number[]      // lo/hi = 每段的最低最高；没有就是每个点都在
  n: number; min: number | null; max: number | null; bad: number; bad_step: number | null
}
export type Zoom = { x?: [number, number]; y?: [number, number] }

/** 大约 want 个整齐的刻度（1、2、5 的倍数），只落在范围里；只剩一个就换细一档，不然看不出比例 */
export function ticks(lo: number, hi: number, want: number): number[] {
  if (!(hi > lo)) return [lo]
  const raw = (hi - lo) / want, mag = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw * 0.999)!
  const out: number[] = []
  for (let i = Math.ceil(lo / step - 1e-9); i * step <= hi + step * 1e-9; i++) out.push(+(i * step).toPrecision(12))
  return out.length < 2 && want < 12 ? ticks(lo, hi, want + 1) : out
}
/** 对数刻度：10 的整数次方；跨度不到两档就用普通刻度 */
export function logTicks(lo: number, hi: number, want: number) {
  const a = Math.ceil(Math.log10(lo) - 1e-9), b = Math.floor(Math.log10(hi) + 1e-9)
  if (b - a < 1) return ticks(lo, hi, want).filter((v) => v > 0)
  const every = Math.ceil((b - a + 1) / Math.max(2, want)), out: number[] = []
  for (let e = a; e <= b; e += every) out.push(+(10 ** e).toPrecision(12))
  return out
}
const MIN = 60, HOUR = 3600, DAY = 86400
const CLOCK = [MIN, 5 * MIN, 10 * MIN, 30 * MIN, HOUR, 2 * HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR, DAY, 2 * DAY, 7 * DAY, 30 * DAY]
/** 真实时间的刻度，落在本地的整点、整天上 */
export function clockTicks(lo: number, hi: number, want: number): { v: number; label: string }[] {
  const step = CLOCK.find((s) => s >= (hi - lo) / want) || Math.ceil((hi - lo) / want / DAY) * DAY, off = new Date(lo * 1000).getTimezoneOffset() * 60, out: { v: number; label: string }[] = []
  for (let v = Math.ceil((lo - off) / step) * step + off; v <= hi; v += step) out.push({ v, label: clock(v, step >= DAY ? 'day' : 'hm') })
  return out.length < 2 && want < 12 && hi > lo ? clockTicks(lo, hi, want + 1) : out
}
export function clock(sec: number, how: 'day' | 'hm' | 'full' = 'full') {
  const d = new Date(sec * 1000), p = (n: number) => String(n).padStart(2, '0'), day = `${p(d.getMonth() + 1)}-${p(d.getDate())}`, hm = `${p(d.getHours())}:${p(d.getMinutes())}`
  return how === 'day' ? day : how === 'hm' ? hm : `${day} ${hm}`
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
const UNITS: [number, string][] = [[DAY, '天'], [HOUR, '小时'], [MIN, '分'], [1, '秒']]
export const timeUnit = (span: number) => UNITS.find(([s]) => span >= s * 2) || UNITS[3]
export function dur(sec: number | null) {
  if (sec === null) return ''
  const d = Math.floor(sec / DAY), h = Math.floor(sec / HOUR) % 24, m = Math.floor(sec / MIN) % 60
  return d ? `${d} 天 ${h} 小时` : h ? `${h} 小时 ${m} 分` : m ? `${m} 分` : `${Math.floor(sec)} 秒`
}
export const axisName = (a: string) => (a === 'step' ? '步数' : a === 'time' ? '训练时长' : a === 'wall' ? '时间' : a)
export const axisValue = (a: string, v: number) => (a === 'time' ? dur(v) : a === 'wall' ? clock(v) : num(v))
/** wandb 默认的平滑：按横轴距离衰减的滑动平均，点密点疏的线平滑程度一样；开头做偏差修正。w 从 0 到 1 */
export function twema(xs: number[], ys: number[], w: number) {
  const keep = Math.min(Math.sqrt(w), 0.999), range = xs[xs.length - 1] - xs[0] || 1
  let sum = 0, weight = 0
  return ys.map((y, i) => { const k = keep ** (((xs[i] - xs[Math.max(0, i - 1)]) / range) * 1000); sum = sum * k + y; weight = weight * k + 1; return sum / weight })
}
/** 不算离群值的范围：最低和最高各 5% 先不看，剩下的跨度再往两头放宽一倍，落在里面的都算正常（一路升降的线，开头和最新一段不会被切掉） */
export function inner(ys: number[]): [number, number] {
  const s = [...ys].sort((a, b) => a - b), at = (q: number) => s[Math.round((s.length - 1) * q)]
  const lo = at(0.05), hi = at(0.95), w = hi - lo, ok = s.filter((v) => v >= lo - w && v <= hi + w)
  return [ok[0], ok[ok.length - 1]]
}
/** 离 x 最近的点；xs 从小到大 */
export function nearest(xs: number[], x: number) {
  let lo = 0, hi = xs.length - 1
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (xs[m] < x) lo = m; else hi = m }
  return Math.abs(xs[lo] - x) <= Math.abs(xs[hi] - x) ? lo : hi
}
/** 搜索：当正则用，写到一半不合法时当普通文字 */
export function matcher(q: string) {
  if (!q.trim()) return () => true
  try { const r = new RegExp(q.trim(), 'i'); return (k: string) => r.test(k) } catch { const t = q.trim().toLowerCase(); return (k: string) => k.toLowerCase().includes(t) }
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
