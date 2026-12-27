// 监控页：挂在实验室的机器上当大屏看。每台一张卡片：五个圆环（CPU、GPU、显存、内存、硬盘）和一条往左走的网速曲线。
// 一页几台按窗口大小自动算，放不下就翻页；出问题的排到最前，只红灯、字和对应的圆环。只显示，没有操作。
import LogoutRounded from '@mui/icons-material/LogoutRounded'
import FullscreenRounded from '@mui/icons-material/FullscreenRounded'
import TuneRounded from '@mui/icons-material/TuneRounded'
import { alpha, Box, ButtonBase, Checkbox, IconButton, ThemeProvider, Tooltip, useTheme, type Theme } from '@mui/material'
import { memo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

import { api } from '../bridge'
import { Bubble } from '../components/bubble'
import { fmtDur, gb } from '../components/gpu-board'
import { still } from '../components/motion'
import { useEvent, useSetting } from '../hooks'
import { amount, cards, DISK_BAD, fullest, GAP, HOT, pct, plan, rate, top, trouble, type WallSample } from './monitor/plan'
import { OsIcon, type Host } from './ssh/shared'

const STEP = 3000                      // 多久要一次数
const TURN = 15_000, HOLD = 30_000     // 多久翻一页；动过鼠标后停多久
const N = 40                           // 曲线上看得到的格数（3 秒一格，正好 2 分钟）
type Hist = { t: number; y: [number, number][] }

// 亮色单独配一套：全局那套是纯黑字配很艳的蓝，铺满一整屏又硬又刺眼。底色和顶栏一样（右上角窗口按钮是程序画的，只认那个颜色）。深色不动
const soft = (t: Theme): Theme => (t.palette.mode === 'dark' ? t : { ...t, palette: { ...t.palette,
  primary: { ...t.palette.primary, main: '#3B7DF0' }, success: { ...t.palette.success, main: '#0E9F6E' }, warning: { ...t.palette.warning, main: '#F0900A' }, error: { ...t.palette.error, main: '#E5484D' },
  text: { ...t.palette.text, primary: '#1F2533', secondary: '#6B7280' }, divider: 'rgba(31, 37, 51, 0.08)',
  background: { ...t.palette.background, default: t.palette.background.default === '#ECECEC' ? t.palette.background.paper : t.palette.background.default } } })

const ringLen = 2 * Math.PI * 26
const Ring = ({ v, name, sub, tone = 'primary.main', tip }: { v: number | null | undefined; name: string; sub: string; tone?: string; tip?: string[] }) => (
  <Tooltip title={tip?.length ? <Box sx={{ fontSize: 12, lineHeight: 1.7, whiteSpace: 'pre' }}>{tip.map((t) => <div key={t}>{t}</div>)}</Box> : ''} slotProps={{ tooltip: { sx: { maxWidth: 'none' } } }}>
    <Box sx={{ flex: 1, minWidth: 0, textAlign: 'center' }}>
      <Box component="svg" viewBox="0 0 60 60" aria-hidden sx={{ display: 'block', width: '100%', maxWidth: '5.3em', mx: 'auto', mb: '.25em', color: 'text.primary' }}>
        <Box component="circle" cx="30" cy="30" r="26" sx={(th) => ({ fill: 'none', strokeWidth: 5, stroke: th.palette.mode === 'dark' ? alpha(th.palette.text.primary, 0.12) : '#E8EDF6' })} />
        <Box component="circle" cx="30" cy="30" r="26" transform="rotate(-90 30 30)" style={{ strokeDasharray: `${((v || 0) / 100) * ringLen} ${ringLen * 2}`, opacity: v && v >= 0.5 ? 1 : 0 }}
          sx={{ fill: 'none', strokeWidth: 5, strokeLinecap: 'round', color: tone, stroke: 'currentColor', transition: 'stroke-dasharray .8s, opacity .3s' }} />
        <text x="30" y="35.4" textAnchor="middle" fontSize="15" fontWeight="600" fill="currentColor">{v == null ? '—' : `${Math.round(v)}%`}</text>
      </Box>
      <Box sx={{ whiteSpace: 'nowrap' }}>{name}</Box>
      <Box sx={{ fontSize: '.92em', color: 'text.secondary', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{sub || '\u00a0'}</Box>
    </Box>
  </Tooltip>
)

const line = (y: number[], max: number) => {
  const x0 = N + 1 - (y.length - 1), h = (v: number) => (39 - (v / max) * 36).toFixed(2)
  let d = `M${x0} ${h(y[0])}`
  for (let i = 1; i < y.length; i++) { const x = x0 + i; d += `C${x - 0.5} ${h(y[i - 1])} ${x - 0.5} ${h(y[i])} ${x} ${h(y[i])}` }
  return { d, x0 }
}
/** 网速曲线。整张图用平移往左走（交给合成器，不逐帧重画）：新的点先画在右边界外，花 3 秒移进来。 */
const NetChart = memo(function NetChart({ hist, n }: { hist: Hist; n: number }) {
  const box = useRef<SVGSVGElement>(null), id = useId()
  useLayoutEffect(() => {
    const how = `translateX(${-100 / (N + 1)}%)`
    if (still() || !box.current) { if (box.current) box.current.style.transform = how; return }
    const a = box.current.animate([{ transform: 'translateX(0)' }, { transform: how }], { duration: STEP, easing: 'linear', fill: 'forwards' })
    return () => a.cancel()
  }, [n])
  const dark = useTheme().palette.mode === 'dark'
  const y = hist.y, max = top(Math.max(0, ...y.map((p) => Math.max(p[0], p[1]))))
  const dn = y.length > 1 ? line(y.map((p) => p[0]), max) : null, up = y.length > 1 ? line(y.map((p) => p[1]), max) : null
  const stroke = { fill: 'none', stroke: 'currentColor', strokeWidth: 1.8, vectorEffect: 'non-scaling-stroke', strokeLinejoin: 'round' } as const
  return (
    <Box sx={{ position: 'relative', flex: 1, minHeight: '3.4em', overflow: 'hidden' }}>
      {[8, 50, 97.5].map((p) => <Box key={p} sx={{ position: 'absolute', left: 0, right: 0, top: `${p}%`, height: '1px', bgcolor: 'divider' }} />)}
      <svg ref={box} viewBox={`0 0 ${N + 1} 40`} preserveAspectRatio="none" aria-hidden style={{ position: 'absolute', left: 0, top: 0, height: '100%', width: `${((N + 1) / N) * 100}%`, willChange: 'transform' }}>
        {dn && <Box component="g" sx={{ color: 'primary.main' }}><linearGradient id={id} x1="0" y1="0" x2="0" y2="40" gradientUnits="userSpaceOnUse"><stop offset="0" stopColor="currentColor" stopOpacity={dark ? 0.14 : 0.24} /><stop offset="1" stopColor="currentColor" stopOpacity={dark ? 0.14 : 0.02} /></linearGradient>
          <path d={`${dn.d}L${N + 1} 40L${dn.x0} 40Z`} fill={`url(#${id})`} /><path d={dn.d} {...stroke} /></Box>}
        {up && <Box component="g" sx={{ color: 'success.main' }}><path d={up.d} {...stroke} /></Box>}
      </svg>
      <Box sx={{ position: 'absolute', left: 0, top: '10%', fontSize: '.85em', lineHeight: 1.2, color: 'text.secondary' }}>{rate(max)}</Box>
    </Box>
  )
})

const levels = (v: number, bad = 101) => (v > bad ? 'error.main' : v >= 85 ? 'warning.main' : 'primary.main')

function Body({ s, hist }: { s: WallSample; hist?: Hist }) {
  const g = s.gpus || [], mem = s.mem, d = fullest(s.disks)
  const vu = g.reduce((a, x) => a + x.mem_used, 0), vt = g.reduce((a, x) => a + x.mem_total, 0)
  const each = g.map((x) => `${x.index}  ${x.name.replace(/^NVIDIA\s+/, '')}   ${x.util}%   ${gb(x.mem_used)}/${gb(x.mem_total)}G   ${x.temp}°C`)
  const memV = mem ? pct({ used: mem[0], total: mem[1] }) : null, dv = d ? pct(d) : null
  const last = hist?.y[hist.y.length - 1]
  return (
    <>
      <Box sx={{ display: 'flex', gap: '.5em' }}>
        <Ring name="CPU" v={s.cpu} sub={s.cores ? `${s.cores % 1 ? s.cores.toFixed(1) : s.cores} 核` : ''} />
        <Ring name="GPU" v={g.length ? g.reduce((a, x) => a + x.util, 0) / g.length : null} sub={g.length ? cards(g.map((x) => x.name)) : '无显卡'} tone={g.some((x) => x.temp > HOT) ? 'error.main' : 'primary.main'} tip={each} />
        <Ring name="显存" v={vt ? (vu / vt) * 100 : null} sub={vt ? amount(vu * 1048576, vt * 1048576) : ''} tip={each} />
        <Ring name="内存" v={memV} sub={mem ? amount(mem[0], mem[1]) : ''} tone={levels(memV || 0)} />
        <Ring name="硬盘" v={dv} sub={d ? amount(d.used, d.total) : ''} tone={d?.nominal ? 'primary.main' : levels(dv || 0, DISK_BAD)}
          tip={(s.disks || []).map((x) => `${x.mount}   ${Math.round(pct(x))}%   ${amount(x.used, x.total)}`)} />
      </Box>
      <Box sx={{ display: 'flex', gap: '1em', mb: '-.5em' }}>
        <Box sx={{ flex: 1, color: 'text.secondary' }}>网络</Box>
        {last && <><Box sx={{ color: 'primary.main' }}>↓ {rate(last[0])}</Box><Box sx={{ color: 'success.main' }}>↑ {rate(last[1])}</Box></>}
      </Box>
      {hist ? <NetChart hist={hist} n={s.n} /> : <Box sx={{ flex: 1, minHeight: '3.4em' }} />}
    </>
  )
}

const Card = memo(function Card({ name, os, s, hist, now }: { name: string; os?: Host['os']; s?: WallSample; hist?: Hist; now: number }) {
  const bad = trouble(s), off = s?.state === 'error'
  return (
    <Box sx={{ minWidth: 0, minHeight: 0, overflow: 'hidden', display: 'flex', flexDirection: 'column', gap: '.75em', p: '.9em 1.1em .8em', borderRadius: '12px', border: 1, lineHeight: 1.4,
      borderColor: 'divider', bgcolor: (th) => (th.palette.mode === 'dark' ? '#282a36' : '#ffffff') }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: '.6em' }}>
        {/* 和主机列表一样：系统图标，状态点压在右下角；还认不出系统时只有点 */}
        <Box role="img" aria-label={os?.name} sx={{ position: 'relative', flexShrink: 0, color: 'text.secondary', mr: os ? '.15em' : 0 }}>
          {os && <OsIcon os={os} size="1.6em" />}
          <Box sx={{ width: '.65em', height: '.65em', borderRadius: '50%', bgcolor: bad ? 'error.main' : s ? 'success.main' : 'text.disabled',
            ...(os && { position: 'absolute', right: '-.2em', bottom: '-.15em', width: '.55em', height: '.55em', boxSizing: 'content-box', border: '1.5px solid', borderColor: (th: Theme) => (th.palette.mode === 'dark' ? '#282a36' : '#ffffff') }) }} />
        </Box>
        <Box sx={{ flex: 1, minWidth: 0, fontSize: '1.25em', fontWeight: 600, lineHeight: 1.3, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name}</Box>
        {bad && !off && <Box sx={{ flexShrink: 0, fontWeight: 600, color: 'error.main' }}>{bad}</Box>}
      </Box>
      {!s ? <Box sx={{ m: 'auto', color: 'text.secondary' }}>正在连接…</Box> : off ? (
        <Box sx={{ m: 'auto', textAlign: 'center', maxWidth: '100%' }}>
          <Box sx={{ fontSize: '1.8em', fontWeight: 600 }}>{trouble(s)}</Box>
          <Box sx={{ mt: '.2em', color: 'error.main', fontWeight: 600 }}>已断开 {fmtDur(Math.max(0, now - (s.since || now)))}</Box>
        </Box>
      ) : <Body s={s} hist={hist} />}
    </Box>
  )
}, (a, b) => a.name === b.name && a.os?.name === b.os?.name && a.s?.n === b.s?.n && (a.s?.state !== 'error' || a.now === b.now))

const order = (a: Host, b: Host) => ((b.local ? 1 : 0) - (a.local ? 1 : 0)) || ((b.pinned ? 1 : 0) - (a.pinned ? 1 : 0)) || ((b.pinned_at || 0) - (a.pinned_at || 0)) || a.alias.localeCompare(b.alias, undefined, { sensitivity: 'base' })

function Clock() {
  const [t, setT] = useState(() => new Date())
  useEffect(() => { const i = setInterval(() => setT(new Date()), 1000); return () => clearInterval(i) }, [])
  return <Box sx={{ mr: 1, fontSize: 13, fontWeight: 600, color: 'text.secondary', fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>{t.getFullYear()}年{t.getMonth() + 1}月{t.getDate()}日&ensp;{t.toLocaleTimeString('zh-CN', { hour12: false })}</Box>
}

type WallProps = { fs: boolean; onFs: () => void; onExit: () => void }
export default function MonitorWall(props: WallProps) { return <ThemeProvider theme={soft}><Wall {...props} /></ThemeProvider> }

function Wall({ fs, onFs, onExit }: WallProps) {
  const [hosts, setHosts] = useState<Host[] | null>(null)
  const [samples, setSamples] = useState<Record<string, WallSample>>({})
  const [hidden, setHidden] = useSetting<string[]>('wall.hidden', [])
  const hist = useRef<Record<string, Hist>>({})
  const [page, setPage] = useState(0)
  const [box, setBox] = useState({ w: 0, h: 0 })
  const [pick, setPick] = useState<HTMLElement | null>(null)
  const [slots, setSlots] = useState<{ name: HTMLElement; tools: HTMLElement } | null>(null)
  const area = useRef<HTMLDivElement>(null)

  useEffect(() => { const name = document.getElementById('mj-bar-host'), tools = document.getElementById('mj-bar-tools'); if (name && tools) setSlots({ name, tools }) }, [])
  const load = () => { api.ssh_hosts().then((r: any) => { if (r?.ok) setHosts((r.hosts as Host[]).filter((h) => !h.self_host).sort(order)) }).catch(() => { /* 下一分钟再读 */ }) }
  useEffect(() => { load(); const t = setInterval(load, 60_000); return () => clearInterval(t) }, [])
  useEvent('hosts:synced', load)
  useLayoutEffect(() => {
    const el = area.current; if (!el) return
    const f = () => setBox({ w: el.clientWidth, h: el.clientHeight })
    f(); const ro = new ResizeObserver(f); ro.observe(el); return () => ro.disconnect()
  }, [])

  const shown = useMemo(() => (hosts || []).filter((h) => !hidden.includes(h.alias)), [hosts, hidden])
  const names = shown.map((h) => h.alias).join('\n')
  // 刚打开时每秒问一次，数齐了（或过了 15 秒）就按正常节奏
  useEffect(() => {
    if (!names) { void api.wall_tick([]); return }
    const list = names.split('\n'), t0 = Date.now()
    let timer = 0, gone = false
    const go = async () => {
      const r: any = await api.wall_tick(list).catch(() => null)
      if (gone) return
      const got: Record<string, WallSample> = r?.samples || {}
      if (r && !r.skipped) {
        for (const [a, s] of Object.entries(got)) {
          const h = hist.current[a]
          if (s.state !== 'ok' || !s.net || h?.t === s.t) continue
          if (!h || s.t - h.t > 20) hist.current[a] = { t: s.t, y: [s.net] }            // 断过一阵：重新画，别把两头连成一条线
          else hist.current[a] = { t: s.t, y: [...h.y, s.net].slice(-(N + 2)) }
        }
        setSamples(got)
      }
      timer = window.setTimeout(go, Object.keys(got).length < list.length && Date.now() - t0 < 15_000 ? 1000 : STEP)
    }
    void go()
    return () => { gone = true; clearTimeout(timer) }
  }, [names])
  useEffect(() => () => { void api.wall_stop() }, [])

  const bad = (h: Host) => (trouble(samples[h.alias]) ? 1 : 0)
  const sorted = [...shown].sort((a, b) => bad(b) - bad(a))
  const p = plan(sorted.length, box.w, box.h), at = Math.min(page, p.pages - 1)
  // 自动翻页；动过鼠标就先停一会儿，让人看清楚
  const held = useRef(0)
  useEffect(() => {
    if (p.pages < 2) return
    const move = () => { held.current = Date.now() + HOLD }
    const t = setInterval(() => { if (Date.now() > held.current) setPage((x) => (Math.min(x, p.pages - 1) + 1) % p.pages) }, TURN)
    window.addEventListener('pointermove', move)
    return () => { clearInterval(t); window.removeEventListener('pointermove', move) }
  }, [p.pages])

  const now = Math.floor(Date.now() / 1000), nBad = shown.filter(bad).length, up = shown.filter((h) => samples[h.alias]?.state === 'ok').length
  const btn = (title: string, icon: ReactNode, onClick: (e: React.MouseEvent<HTMLElement>) => void) => <Tooltip title={title}><IconButton size="small" aria-label={title} onClick={onClick}>{icon}</IconButton></Tooltip>
  const toggle = (a: string) => setHidden(hidden.includes(a) ? hidden.filter((x) => x !== a) : [...hidden, a])
  return (
    <Box sx={{ position: 'absolute', inset: 0, zIndex: 1, display: 'flex', flexDirection: 'column', p: '10px', bgcolor: 'background.default', color: 'text.primary', fontVariantNumeric: 'tabular-nums', userSelect: 'none' }}>
      {slots && createPortal(
        <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1.4, whiteSpace: 'nowrap', fontSize: 13, color: 'text.secondary' }}>
          <Box sx={{ fontSize: 15, fontWeight: 700, color: 'text.primary' }}>监控模式</Box>
          {!!shown.length && <span>{up}/{shown.length} 在线</span>}
          {nBad > 0 && <Box component="span" sx={{ color: 'error.main', fontWeight: 600 }}>{nBad} 台异常</Box>}
        </Box>, slots.name)}
      {slots && createPortal(
        <Box role="toolbar" sx={{ display: 'flex', alignItems: 'center' }}>
          <Clock />
          {btn('选择主机', <TuneRounded sx={{ fontSize: 19 }} />, (e) => setPick(e.currentTarget))}
          {!fs && btn('全屏（F11）', <FullscreenRounded sx={{ fontSize: 21 }} />, onFs)}
          {btn('退出监控', <LogoutRounded sx={{ fontSize: 18 }} />, onExit)}
        </Box>, slots.tools)}
      <Bubble anchor={pick} onClose={() => setPick(null)} width={240} label="选择主机">
        <Box sx={{ p: 0.8, maxHeight: 'min(420px, 70vh)', overflowY: 'auto' }}>
          {(hosts || []).map((h) => (
            <ButtonBase key={h.alias} role="checkbox" aria-checked={!hidden.includes(h.alias)} onClick={() => toggle(h.alias)}
              sx={{ width: '100%', justifyContent: 'flex-start', gap: 0.8, height: 32, px: 0.8, borderRadius: 2, fontFamily: 'inherit', fontSize: 13, fontWeight: 600, '&:hover, &:focus-visible': { bgcolor: 'action.hover' } }}>
              <Checkbox size="small" checked={!hidden.includes(h.alias)} tabIndex={-1} disableRipple sx={{ p: 0, pointerEvents: 'none' }} />
              <Box component="span" sx={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{h.remark || h.alias}</Box>
            </ButtonBase>
          ))}
        </Box>
      </Bubble>
      <Box ref={area} sx={{ flex: 1, minHeight: 0, display: 'grid', gap: `${GAP}px`, gridTemplateColumns: `repeat(${p.cols}, minmax(0, 1fr))`, gridTemplateRows: `repeat(${p.rows}, minmax(0, 1fr))` }} style={{ fontSize: 12 * p.scale }}>
        {box.w > 0 && sorted.slice(at * p.per, (at + 1) * p.per).map((h) => <Card key={h.alias} name={h.remark || h.alias} os={h.os} s={samples[h.alias]} hist={hist.current[h.alias]} now={now} />)}
        {hosts && !shown.length && <Box sx={{ m: 'auto', fontSize: 14, color: 'text.secondary' }}>没有要显示的主机</Box>}
      </Box>
      {p.pages > 1 && (
        <Box sx={{ position: 'absolute', left: 0, right: 0, bottom: 0, height: 10, display: 'flex', justifyContent: 'center', alignItems: 'center', gap: '6px' }}>
          {Array.from({ length: p.pages }, (_, i) => (
            <ButtonBase key={i} aria-label={`第 ${i + 1} 页`} aria-current={i === at || undefined} onClick={() => { held.current = Date.now() + HOLD; setPage(i) }}
              sx={{ width: 22, height: 10, '&::after': { content: '""', width: '100%', height: 4, borderRadius: 2, bgcolor: (th) => (i === at ? th.palette.primary.main : alpha(th.palette.text.primary, 0.25)) } }} />
          ))}
        </Box>
      )}
    </Box>
  )
}
