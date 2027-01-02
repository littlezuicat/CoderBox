// 监控页的纯计算：一页排几台、放多大，网速的单位和刻度，哪些算异常。测试在 tests/web.test.mjs
import type { Gpu } from '../../components/gpu-board'
import type { SysInfo } from '../../components/sysinfo-bar'

export type Disk = NonNullable<SysInfo['disks']>[number]
export type WallSample = {
  n: number; t: number; state: 'ok' | 'error'
  error?: string; since?: number                                    // 连不上：原因、从什么时候开始
  cpu?: number | null; cores?: number; mem?: [number, number] | null // [已用, 总量] 字节
  net?: [number, number] | null                                     // [下行, 上行] 字节每秒
  gpus?: Gpu[]; disks?: Disk[]
}

export const GAP = 10, CARD_W = 330, CARD_H = 214                    // 卡片最小这么大，再小圆环里的字看不清
const MAX_COLS = 4, MAX_ROWS = 3                                     // 一页最多 12 台：挂在墙上看，再多字就太小了，宁可翻页
const MAX_SCALE = 2.4

/** 放得下就全放在一页，挑卡片最大的排法；放不下就按最小的卡片排满，多的翻页。scale 是卡片里字和圆环的放大倍数。 */
export function plan(n: number, w: number, h: number) {
  const fit = (c: number, r: number) => Math.min((w - GAP * (c - 1)) / c / CARD_W, (h - GAP * (r - 1)) / r / CARD_H)
  const mc = Math.max(1, Math.min(MAX_COLS, Math.floor((w + GAP) / (CARD_W + GAP)))), mr = Math.max(1, Math.min(MAX_ROWS, Math.floor((h + GAP) / (CARD_H + GAP))))
  let best = { cols: mc, rows: mr, s: fit(mc, mr) }
  if (n <= mc * mr) {
    best = { cols: 1, rows: 1, s: -1 }
    for (let c = 1; c <= Math.min(mc, Math.max(1, n)); c++) {
      const r = Math.max(1, Math.ceil(n / c)), s = r <= mr ? fit(c, r) : -1
      if (s > best.s) best = { cols: c, rows: r, s }
    }
  }
  const per = best.cols * best.rows
  return { cols: best.cols, rows: best.rows, per, pages: Math.max(1, Math.ceil(n / per)), scale: Math.max(0.8, Math.min(MAX_SCALE, best.s)) }
}

const K = 1024, M = K * K, G = M * K
/** 网速：小于 1 MB 用 KB，10 以下留一位小数 */
export function rate(v: number) {
  const [d, u] = v >= G ? [G, 'GB/s'] : v >= M ? [M, 'MB/s'] : [K, 'KB/s'], x = v / d
  return `${x > 0 && x < 9.95 ? x.toFixed(1) : Math.round(x)} ${u}`
}
/** 曲线的最大刻度：比峰值大一点的整数，最小 100 KB/s，免得空闲时一点点流量画成大起大落 */
export function top(peak: number) {
  for (const u of [K, M, G]) for (const k of [1, 2, 5, 10, 20, 50, 100, 200, 500]) if (u * k >= Math.max(peak * 1.05, 100 * K)) return u * k
  return peak * 1.05
}

export const pct = (d: { used: number; total: number }) => (d.total > 0 ? Math.min(100, (d.used / d.total) * 100) : 0)
/** 最满的那块盘。容器的系统盘总量是估的（nominal），有别的盘就不拿它当数 */
export function fullest(disks?: Disk[]) {
  const l = disks || [], real = l.filter((d) => !d.nominal)
  return (real.length ? real : l).reduce<Disk | null>((a, d) => (!a || pct(d) > pct(a) ? d : a), null)
}
export const DISK_BAD = 90, HOT = 85
export const RELEASE_HIDE_SEC = 12 * 3600                            // 插件同步的主机释放满 12 小时后不再在大屏显示（主机记录保留）
export const releasedHidden = (releasedAt: number | undefined, now: number) => !!releasedAt && now - releasedAt >= RELEASE_HIDE_SEC
export const GONE_AFTER = 60                                         // 连不上满这么久才算掉线，免得网络抖一下就从大屏上消失又回来
/** 登录被拒：机器是通的，不算掉线 */
const refused = (s: WallSample) => /^(认证失败|这个主机还没有密码)/.test(s.error || '')
/** 按最新的采样更新“哪几台掉线了”（掉线的不在大屏上显示）；没变化返回 null。还没采到的保持原样。 */
export function offline(down: string[], aliases: string[], samples: Record<string, WallSample>, now: number) {
  const set = new Set(down)
  let changed = false
  for (const a of aliases) {
    const s = samples[a]
    if (!s) continue
    if (s.state === 'ok' || refused(s)) changed = set.delete(a) || changed
    else if (!set.has(a) && now - (s.since || now) >= GONE_AFTER) { set.add(a); changed = true }
  }
  return changed ? [...set] : null
}
/** 这台有什么要留意的；没有就是空串。 */
export function trouble(s?: WallSample) {
  if (!s) return ''
  if (s.state === 'error') return refused(s) ? '登录不上' : '连不上'          // 具体报错里有地址，大屏上谁都看得到，不写
  const hot = Math.max(0, ...(s.gpus || []).map((g) => g.temp)), d = fullest(s.disks)
  return [d && !d.nominal && pct(d) > DISK_BAD && '硬盘快满', hot > HOT && `显卡 ${hot}°C`].filter(Boolean).join(' · ')
}
/** 圆环下面地方小，型号只留最要紧的：GeForce RTX 4090 → 4090，A100-SXM4-80GB → A100 */
const model = (n: string) => n.replace(/^NVIDIA\s+/i, '').replace(/^(GeForce|Quadro|Tesla)\s+/i, '').replace(/^[RG]TX\s+/i, '')
  .replace(/[-\s]+(SXM|PCIE|\d+\s?GB).*$/i, '').replace(/\s+(Laptop|Generation|Blackwell|with|GPU)\b.*$/i, '').trim()
/** 两张 4090 是 2×4090，一张就写 4090，混着的用加号连：2×4090+3090 */
export function cards(names: string[]) {
  const m = new Map<string, number>()
  for (const n of names) m.set(model(n), (m.get(model(n)) || 0) + 1)
  return [...m].map(([n, c]) => (c > 1 ? `${c}×${n}` : n)).join('+')
}
const size = (b: number, tb: boolean) => { const v = b / G / (tb ? 1024 : 1); return tb || v < 10 ? v.toFixed(1) : String(Math.round(v)) }
/** 172/320G、2.7/4.0T */
export const amount = (used: number, total: number) => { const tb = total / G >= 1000; return `${size(used, tb)}/${tb ? size(total, true) : Math.round(total / G)}${tb ? 'T' : 'G'}` }
