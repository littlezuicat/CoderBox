// 监控页：挂在实验室的机器上当大屏看。每台一张卡片：五个圆环（CPU、GPU、显存、内存、硬盘）和一条往左走的网速曲线。
// 一页几台按窗口大小自动算，放不下就翻页；出问题的排到最前，只红灯、字和对应的圆环。顶栏可添加主机，悬停或右键卡片、在「选择主机」里可修改主机配置。
import AddRounded from '@mui/icons-material/AddRounded'
import DeleteOutline from '@mui/icons-material/DeleteOutline'
import DriveFileRenameOutline from '@mui/icons-material/DriveFileRenameOutline'
import EditOutlined from '@mui/icons-material/EditOutlined'
import FullscreenRounded from '@mui/icons-material/FullscreenRounded'
import LogoutRounded from '@mui/icons-material/LogoutRounded'
import PersonRounded from '@mui/icons-material/PersonRounded'
import TuneRounded from '@mui/icons-material/TuneRounded'
import VisibilityOffOutlined from '@mui/icons-material/VisibilityOffOutlined'
import { Alert, alpha, Box, ButtonBase, Checkbox, Divider, IconButton, ListItemIcon, ListItemText, Menu, MenuItem, TextField, ThemeProvider, Tooltip, useTheme, type Theme } from '@mui/material'
import { memo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

import { api, emitLocal } from '../bridge'
import { Bubble } from '../components/bubble'
import { AskDialog } from '../components/common'
import { fmtDur, gb } from '../components/gpu-board'
import { PopOut, still } from '../components/motion'
import { useMyName } from '../components/my-name'
import { notify } from '../components/notice'
import { Reveal } from '../components/reveal'
import { useEvent, useSetting, useStable } from '../hooks'
import { amount, cards, DISK_BAD, fullest, GAP, HOT, pct, plan, rate, releasedHidden, top, trouble, type WallSample, offline } from './monitor/plan'
import { HostDialog } from './ssh/host-dialog'
import { ReceiveHosts } from './ssh/host-transfer'
import { DELETE_EFFECT, OsIcon, type Host } from './ssh/shared'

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

const Card = memo(function Card({ alias, name, os, editable, releasedAt, s, hist, now, onEdit, onMenu }: {
  alias: string; name: string; os?: Host['os']; editable?: boolean; releasedAt?: number; s?: WallSample; hist?: Hist; now: number
  onEdit: (alias: string) => void; onMenu: (alias: string, left: number, top: number) => void
}) {
  const bad = trouble(s), off = s?.state === 'error'
  return (
    <Box
      onContextMenu={editable ? (e) => { e.preventDefault(); onMenu(alias, e.clientX, e.clientY) } : undefined}
      sx={{ minWidth: 0, minHeight: 0, overflow: 'hidden', display: 'flex', flexDirection: 'column', gap: '.75em', p: '.9em 1.1em .8em', borderRadius: '12px', border: 1, lineHeight: 1.4,
        borderColor: 'divider', bgcolor: (th) => (th.palette.mode === 'dark' ? '#282a36' : '#ffffff'),
        '&:hover .mj-wall-edit, &:focus-within .mj-wall-edit': { display: 'inline-flex' } }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: '.6em', height: '1.65em', flexShrink: 0 }}>
        {/* 状态点在左，系统图标在它右边（用户定的，不要压在图标上）；还认不出系统时只有点 */}
        <Box sx={{ width: '.65em', height: '.65em', borderRadius: '50%', flexShrink: 0, bgcolor: bad ? 'error.main' : s ? 'success.main' : 'text.disabled' }} />
        {os && <Box role="img" aria-label={os.name} sx={{ flexShrink: 0, color: 'text.secondary' }}><OsIcon os={os} size="1.5em" /></Box>}
        <Box sx={{ flex: 1, minWidth: 0, fontSize: '1.25em', fontWeight: 600, lineHeight: 1.3, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name}</Box>
        {bad && !off && <Box sx={{ flexShrink: 0, fontWeight: 600, color: 'error.main' }}>{bad}</Box>}
        {editable && (
          <Tooltip title="编辑主机">
            <IconButton className="mj-wall-edit" size="small" aria-label={`编辑 ${name}`} onClick={() => onEdit(alias)}
              sx={{ display: 'none', flexShrink: 0, fontSize: 'inherit', width: '1.9em', height: '1.9em', p: 0, my: '-.25em', mr: '-.2em', color: 'text.secondary', '&:hover': { color: 'text.primary' } }}>
              <EditOutlined sx={{ fontSize: '1.15em' }} />
            </IconButton>
          </Tooltip>
        )}
      </Box>
      {!s ? <Box sx={{ m: 'auto', color: 'text.secondary' }}>正在连接…</Box> : off ? (
        <Box sx={{ m: 'auto', textAlign: 'center', maxWidth: '100%' }}>
          <Box sx={{ fontSize: '1.8em', fontWeight: 600 }}>{trouble(s)}</Box>
          <Box sx={{ mt: '.2em', color: 'error.main', fontWeight: 600 }}>已断开 {fmtDur(Math.max(0, now - (s.since || releasedAt || now)))}</Box>
        </Box>
      ) : <Body s={s} hist={hist} />}
    </Box>
  )
}, (a, b) => a.alias === b.alias && a.name === b.name && a.editable === b.editable && a.releasedAt === b.releasedAt && a.os?.name === b.os?.name && a.s?.n === b.s?.n && (a.s?.state !== 'error' || a.now === b.now))

const order = (a: Host, b: Host) => ((b.local ? 1 : 0) - (a.local ? 1 : 0)) || ((b.pinned ? 1 : 0) - (a.pinned ? 1 : 0)) || ((b.pinned_at || 0) - (a.pinned_at || 0)) || a.alias.localeCompare(b.alias, undefined, { sensitivity: 'base' })

function Clock() {
  const [t, setT] = useState(() => new Date())
  useEffect(() => { const i = setInterval(() => setT(new Date()), 1000); return () => clearInterval(i) }, [])
  return <Box sx={{ mr: 1, fontSize: 13, fontWeight: 600, color: 'text.secondary', fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>{t.getFullYear()}年{t.getMonth() + 1}月{t.getDate()}日&ensp;{t.toLocaleTimeString('zh-CN', { hour12: false })}</Box>
}

/** 这台电脑的名字和设备 ID：看大屏的人要连这台，照着报就行。 */
function Me() {
  const [name] = useMyName()
  const [id, setId] = useState('')
  useEffect(() => { api.share_device_id().then((r: any) => setId(r?.id || '')).catch(() => { /* 没拿到就只显示名字 */ }) }, [])
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.2, mr: 2, minWidth: 0, fontSize: 13, fontWeight: 600, color: 'text.secondary', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>
      <PersonRounded aria-hidden sx={{ fontSize: 18, mr: -0.7, flexShrink: 0 }} />
      <Box component="span" sx={{ maxWidth: '8em', overflow: 'hidden', textOverflow: 'ellipsis', color: 'text.primary' }}>{name}</Box>
      {id && <span>ID&ensp;{id.replace(/(\d{3})(?=\d)/g, '$1 ')}</span>}
    </Box>
  )
}

type WallProps = { fs: boolean; onFs: () => void; onExit: () => void }
export default function MonitorWall(props: WallProps) { return <ThemeProvider theme={soft}><Wall {...props} /></ThemeProvider> }

function Wall({ fs, onFs, onExit }: WallProps) {
  const dark = useTheme().palette.mode === 'dark'
  const [hosts, setHosts] = useState<Host[] | null>(null)
  const [samples, setSamples] = useState<Record<string, WallSample>>({})
  const [hidden, setHidden] = useSetting<string[]>('wall.hidden', [])
  const [down, setDown] = useSetting<string[]>('wall.down', [])               // 掉线了、暂时不在大屏上显示的
  const hist = useRef<Record<string, Hist>>({})
  const [page, setPage] = useState(0)
  const [box, setBox] = useState({ w: 0, h: 0 })
  const [pick, setPick] = useState<HTMLElement | null>(null)
  const [dlg, setDlg] = useState<null | { host: Host | null }>(null)
  const [importCode, setImportCode] = useState<string | null>(null)
  const [ctxMenu, setCtxMenu] = useState<{ host: Host; left: number; top: number } | null>(null)
  const [remarkDlg, setRemarkDlg] = useState<{ host: Host; value: string; busy: boolean; err: string } | null>(null)
  const [delDlg, setDelDlg] = useState<{ host: Host; busy: boolean } | null>(null)
  const [tickSeq, setTickSeq] = useState(0)
  const [slots, setSlots] = useState<{ name: HTMLElement; tools: HTMLElement } | null>(null)
  const area = useRef<HTMLDivElement>(null)

  useEffect(() => { const name = document.getElementById('mj-bar-host'), tools = document.getElementById('mj-bar-tools'); if (name && tools) setSlots({ name, tools }) }, [])
  const load = () => { api.ssh_hosts().then((r: any) => { if (r?.ok) setHosts((r.hosts as Host[]).filter((h) => !h.self_host).sort(order)) }).catch(() => { /* 下一分钟再读 */ }) }
  useEffect(() => { load(); const t = setInterval(load, 60_000); return () => clearInterval(t) }, [])
  useEvent('hosts:synced', load)
  useEvent('hosts:os', (d: any) => setHosts((l) => (l ? l.map((h) => (h.alias === d.alias ? { ...h, os: d.os } : h)) : l)))
  useLayoutEffect(() => {
    const el = area.current; if (!el) return
    const f = () => setBox({ w: el.clientWidth, h: el.clientHeight })
    f(); const ro = new ResizeObserver(f); ro.observe(el); return () => ro.disconnect()
  }, [])

  const now = Math.floor(Date.now() / 1000)
  const others = useMemo(() => (hosts || []).filter((h) => !h.local), [hosts])
  const shown = (hosts || []).filter((h) => !hidden.includes(h.alias) && !releasedHidden(h.released_at, now))
  const names = shown.map((h) => h.alias).join('\n')
  // 刚打开或新增/改过配置时每秒问一次，数齐了（或过了 15 秒）就按正常节奏
  useEffect(() => {
    if (!names) { void api.wall_tick([]); return }
    const list = names.split('\n'), t0 = Date.now()
    let timer = 0, gone = false
    const go = async () => {
      const r: any = await api.wall_tick(list).catch(() => null)
      if (gone) return
      const got: Record<string, WallSample> = r?.samples || {}
      if (r && !r.skipped) {
        for (const a of Object.keys(hist.current)) if (!(a in got)) delete hist.current[a]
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
  }, [names, tickSeq])
  useEffect(() => () => { void api.wall_stop() }, [])
  // 掉线的仍在 names 里照常重试，只是不画卡片，连上了自己回来
  useEffect(() => {
    const next = offline(down, shown.filter((h) => !h.local).map((h) => h.alias), samples, Math.floor(Date.now() / 1000))
    if (next) setDown(next)
  }, [samples])
  const live = shown.filter((h) => h.local || !down.includes(h.alias))

  const bad = (h: Host) => (trouble(samples[h.alias]) ? 1 : 0)
  const sorted = [...live].sort((a, b) => bad(b) - bad(a))
  const p = plan(sorted.length, box.w, box.h), at = Math.min(page, p.pages - 1)
  // 自动翻页；动过鼠标或正在操作弹窗/菜单时先停一会儿，让人看清楚
  const held = useRef(0)
  const pauseTurn = useRef(false)
  pauseTurn.current = !!dlg || importCode !== null || !!ctxMenu || !!remarkDlg || !!delDlg || !!pick
  useEffect(() => {
    if (p.pages < 2) return
    const move = () => { held.current = Date.now() + HOLD }
    const t = setInterval(() => { if (!pauseTurn.current && Date.now() > held.current) setPage((x) => (Math.min(x, p.pages - 1) + 1) % p.pages) }, TURN)
    window.addEventListener('pointermove', move)
    return () => { clearInterval(t); window.removeEventListener('pointermove', move) }
  }, [p.pages])

  const dropLocal = (aliases: string[]) => {
    const gone = aliases.filter(Boolean)
    if (!gone.length) return
    for (const a of gone) delete hist.current[a]
    if (gone.some((a) => down.includes(a))) setDown(down.filter((a) => !gone.includes(a)))
    setSamples((m) => {
      if (!gone.some((a) => a in m)) return m
      const next = { ...m }
      for (const a of gone) delete next[a]
      return next
    })
  }
  const openImport = (code = '') => { setDlg(null); setImportCode(code) }
  const onSaved = (h: Host) => {
    const oldAlias = dlg?.host?.alias || ''
    if (!h.alias) {
      dropLocal([oldAlias])
      if (oldAlias && hidden.includes(oldAlias)) setHidden(hidden.filter((x) => x !== oldAlias))
      emitLocal('hosts:synced')
      return
    }
    if (oldAlias && oldAlias !== h.alias) {
      dropLocal([oldAlias, h.alias])
      if (hidden.includes(oldAlias)) setHidden(hidden.map((x) => (x === oldAlias ? h.alias : x)))
    } else if (!oldAlias) {
      dropLocal([h.alias])
      if (hidden.includes(h.alias)) setHidden(hidden.filter((x) => x !== h.alias))
    } else if (samples[h.alias]?.state === 'error') {
      dropLocal([h.alias])
    }
    setTickSeq((n) => n + 1)
    emitLocal('hosts:synced')
  }
  const onImported = (saved: string[]) => {
    if (!saved.length) return
    dropLocal(saved)
    const set = new Set(saved)
    if (hidden.some((a) => set.has(a))) setHidden(hidden.filter((a) => !set.has(a)))
    setTickSeq((n) => n + 1)
    emitLocal('hosts:synced')
  }
  const editByAlias = useStable((alias: string) => {
    const h = (hosts || []).find((x) => x.alias === alias && !x.local)
    if (h) setDlg({ host: h })
  })
  const menuByAlias = useStable((alias: string, left: number, top: number) => {
    const h = (hosts || []).find((x) => x.alias === alias && !x.local)
    if (h) setCtxMenu({ host: h, left, top })
  })
  const submitRemark = async () => {
    if (!remarkDlg || remarkDlg.busy) return
    setRemarkDlg((d) => (d ? { ...d, busy: true, err: '' } : null))
    try {
      const r: any = await api.ssh_set_remark(remarkDlg.host.alias, remarkDlg.value.trim())
      if (!r?.ok) { setRemarkDlg((d) => (d ? { ...d, busy: false, err: r?.error || '保存备注失败' } : null)); return }
      setRemarkDlg(null)
      emitLocal('hosts:synced')
    } catch (e: any) {
      setRemarkDlg((d) => (d ? { ...d, busy: false, err: e?.message || '保存备注失败' } : null))
    }
  }
  const confirmDelete = async () => {
    if (!delDlg || delDlg.busy) return
    const alias = delDlg.host.alias
    setDelDlg((d) => (d ? { ...d, busy: true } : null))
    try {
      await api.ssh_delete(alias)
      dropLocal([alias])
      if (hidden.includes(alias)) setHidden(hidden.filter((x) => x !== alias))
      setDelDlg(null)
      emitLocal('hosts:synced')
    } catch (e: any) {
      setDelDlg(null)
      notify(`没删成功：${e?.message || e}`)
    }
  }

  const nBad = live.filter(bad).length, up = shown.filter((h) => samples[h.alias]?.state === 'ok').length
  const btn = (title: string, icon: ReactNode, onClick: (e: React.MouseEvent<HTMLElement>) => void, open = false) => <Tooltip title={open ? '' : title} placement="bottom" disableFocusListener><IconButton size="small" aria-label={title} onClick={onClick}>{icon}</IconButton></Tooltip>
  const toggle = (a: string) => setHidden(hidden.includes(a) ? hidden.filter((x) => x !== a) : [...hidden, a])
  return (
    <Box sx={{ position: 'absolute', inset: 0, zIndex: 1, display: 'flex', flexDirection: 'column', p: '10px', bgcolor: 'background.default', color: 'text.primary', fontVariantNumeric: 'tabular-nums', userSelect: 'none' }}>
      {slots && createPortal(
        <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1.4, whiteSpace: 'nowrap', fontSize: 13, color: 'text.secondary' }}>
          <Box sx={{ fontSize: 15, fontWeight: 700, color: 'text.primary' }}>大屏模式</Box>
          {!!shown.length && <span>{up}/{shown.length} 在线</span>}
          {nBad > 0 && <Box component="span" sx={{ color: 'error.main', fontWeight: 600 }}>{nBad} 台异常</Box>}
        </Box>, slots.name)}
      {slots && createPortal(
        <Box role="toolbar" sx={{ display: 'flex', alignItems: 'center' }}>
          {box.w >= 1080 && <Me />}
          <Clock />
          {btn('添加主机', <AddRounded sx={{ fontSize: 21 }} />, () => { setPick(null); setDlg({ host: null }) })}
          {btn('选择主机', <TuneRounded sx={{ fontSize: 19 }} />, (e) => setPick(e.currentTarget), !!pick)}
          {!fs && btn('全屏（F11）', <FullscreenRounded sx={{ fontSize: 21 }} />, onFs)}
          {btn('退出大屏', <LogoutRounded sx={{ fontSize: 18 }} />, onExit)}
        </Box>, slots.tools)}
      <Bubble anchor={pick} onClose={() => setPick(null)} width={260} label="选择主机">
        <Box sx={{ p: 0.8, maxHeight: 'min(420px, 70vh)', overflowY: 'auto' }}>
          {(hosts || []).map((h) => {
            const autoOff = releasedHidden(h.released_at, now)
            return (
              <Box key={h.alias} sx={{ display: 'flex', alignItems: 'center', borderRadius: 2, '&:hover': { bgcolor: 'action.hover' } }}>
                <ButtonBase role="checkbox" aria-checked={!autoOff && !hidden.includes(h.alias)} disabled={autoOff} onClick={() => toggle(h.alias)}
                  sx={{ flex: 1, minWidth: 0, justifyContent: 'flex-start', gap: 0.8, height: 32, px: 0.8, borderRadius: 2, fontFamily: 'inherit', fontSize: 13, fontWeight: 600, opacity: autoOff ? 0.55 : 1, '&:focus-visible': { bgcolor: 'action.hover' } }}>
                  <Checkbox size="small" checked={!autoOff && !hidden.includes(h.alias)} tabIndex={-1} disableRipple sx={{ p: 0, pointerEvents: 'none' }} />
                  <Box component="span" sx={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{h.remark || h.alias}</Box>
                  {(autoOff || down.includes(h.alias)) && <Box component="span" sx={{ ml: 'auto', flexShrink: 0, fontSize: 11.5, fontWeight: 500, color: 'text.secondary' }}>{autoOff ? '已释放' : '掉线'}</Box>}
                </ButtonBase>
                {!h.local && (
                  <Tooltip title="编辑主机">
                    <IconButton size="small" aria-label={`编辑 ${h.remark || h.alias}`} onClick={() => { setPick(null); setDlg({ host: h }) }}
                      sx={{ mr: 0.3, color: 'text.secondary', '&:hover': { color: 'text.primary' } }}>
                      <EditOutlined sx={{ fontSize: 16 }} />
                    </IconButton>
                  </Tooltip>
                )}
              </Box>
            )
          })}
        </Box>
      </Bubble>
      <Box ref={area} sx={{ flex: 1, minHeight: 0, display: 'grid', gap: `${GAP}px`, gridTemplateColumns: `repeat(${p.cols}, minmax(0, 1fr))`, gridTemplateRows: `repeat(${p.rows}, minmax(0, 1fr))` }} style={{ fontSize: 12 * p.scale }}>
        {box.w > 0 && sorted.slice(at * p.per, (at + 1) * p.per).map((h) => (
          <Card key={h.alias} alias={h.alias} name={h.remark || h.alias} os={h.os} editable={!h.local} releasedAt={h.released_at} s={samples[h.alias]} hist={hist.current[h.alias]} now={now} onEdit={editByAlias} onMenu={menuByAlias} />
        ))}
        {hosts && !live.length && <Box sx={{ m: 'auto', fontSize: 14, color: 'text.secondary' }}>{shown.length ? '都掉线了' : '没有要显示的主机'}</Box>}
      </Box>
      {p.pages > 1 && (
        <Box sx={{ position: 'absolute', left: 0, right: 0, bottom: 0, height: 10, display: 'flex', justifyContent: 'center', alignItems: 'center', gap: '6px' }}>
          {Array.from({ length: p.pages }, (_, i) => (
            <ButtonBase key={i} aria-label={`第 ${i + 1} 页`} aria-current={i === at || undefined} onClick={() => { held.current = Date.now() + HOLD; setPage(i) }}
              sx={{ width: 22, height: 10, '&::after': { content: '""', width: '100%', height: 4, borderRadius: 2, bgcolor: (th) => (i === at ? th.palette.primary.main : alpha(th.palette.text.primary, 0.25)) } }} />
          ))}
        </Box>
      )}
      <HostDialog open={!!dlg} host={dlg?.host || null} disconnected={!!dlg?.host && samples[dlg.host.alias]?.state === 'error'} noDesktop hosts={others} onImport={openImport} onClose={() => setDlg(null)} onSaved={onSaved} onDevice={(h) => onSaved(h)} />
      {importCode !== null && <ReceiveHosts initialCode={importCode} onClose={() => setImportCode(null)} onImported={onImported} />}
      <Menu
        open={!!ctxMenu}
        onClose={() => setCtxMenu(null)}
        disableRestoreFocus
        anchorReference="anchorPosition"
        anchorPosition={ctxMenu ? { top: ctxMenu.top, left: ctxMenu.left } : undefined}
        slots={{ transition: PopOut as any }}
        PaperProps={{
          className: 'mj-drop mj-mid',
          sx: {
            borderRadius: 2.5,
            minWidth: 156,
            py: 0.5,
            boxShadow: dark ? '0 10px 30px rgba(0,0,0,0.45)' : '0 8px 26px rgba(15,23,42,0.14)',
            '& .MuiMenuItem-root': { fontSize: 13.5, py: 0.85, px: 1.6, mx: 0.5, borderRadius: 1.5 },
            '& .MuiListItemIcon-root': { minWidth: 30, color: 'text.secondary' },
          },
        }}
      >
        <MenuItem onClick={() => { const h = ctxMenu!.host; setCtxMenu(null); setDlg({ host: h }) }}>
          <ListItemIcon><EditOutlined fontSize="small" /></ListItemIcon>
          <ListItemText>编辑</ListItemText>
        </MenuItem>
        <MenuItem onClick={() => { const h = ctxMenu!.host; setCtxMenu(null); setRemarkDlg({ host: h, value: h.remark || '', busy: false, err: '' }) }}>
          <ListItemIcon><DriveFileRenameOutline fontSize="small" /></ListItemIcon>
          <ListItemText>设置备注</ListItemText>
        </MenuItem>
        <MenuItem onClick={() => { const h = ctxMenu!.host; setCtxMenu(null); if (!hidden.includes(h.alias)) toggle(h.alias) }}>
          <ListItemIcon><VisibilityOffOutlined fontSize="small" /></ListItemIcon>
          <ListItemText>从大屏隐藏</ListItemText>
        </MenuItem>
        <Divider sx={{ my: 0.5, mx: 1.2 }} />
        <MenuItem onClick={() => { const h = ctxMenu!.host; setCtxMenu(null); setDelDlg({ host: h, busy: false }) }} sx={{ color: 'error.main', '& .MuiListItemIcon-root': { color: 'error.main' } }}>
          <ListItemIcon><DeleteOutline fontSize="small" /></ListItemIcon>
          <ListItemText>删除</ListItemText>
        </MenuItem>
      </Menu>
      <AskDialog open={!!remarkDlg} onClose={() => !remarkDlg?.busy && setRemarkDlg(null)} title={`${remarkDlg?.host.alias || ''} 的备注`}
        cancelDisabled={!!remarkDlg?.busy} ok={remarkDlg?.busy ? '保存中…' : '保存'} okDisabled={!!remarkDlg?.busy} onOk={() => void submitRemark()}>
        <TextField
          autoFocus
          fullWidth
          placeholder={remarkDlg?.host.alias}
          value={remarkDlg?.value || ''}
          onChange={(e) => setRemarkDlg((d) => (d ? { ...d, value: e.target.value, err: '' } : null))}
          onKeyDown={(e) => { if (e.key === 'Enter' && !remarkDlg?.busy) void submitRemark() }}
          inputProps={{ maxLength: 80, 'aria-label': '备注' }}
          sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 } }}
        />
        <Reveal show={!!remarkDlg?.err}><Alert severity="error" sx={{ mt: 1.2, borderRadius: 2, py: 0.25 }}>{remarkDlg?.err}</Alert></Reveal>
      </AskDialog>
      <AskDialog open={!!delDlg} onClose={() => !delDlg?.busy && setDelDlg(null)} title={`删除 ${delDlg?.host.alias || ''}？`} text={DELETE_EFFECT}
        cancelDisabled={!!delDlg?.busy} ok={delDlg?.busy ? '删除中…' : '删除'} okColor="error" okDisabled={!!delDlg?.busy} onOk={() => void confirmDelete()} />
    </Box>
  )
}
