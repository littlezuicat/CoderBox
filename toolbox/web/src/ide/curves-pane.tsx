// 训练曲线：占用编辑区，把一次训练里 wandb 记下的全部数值都画出来，布局和交互照 wandb 的单次训练页。只看，不改任何东西
import ArrowBackRounded from '@mui/icons-material/ArrowBackRounded'
import ChevronLeftRounded from '@mui/icons-material/ChevronLeftRounded'
import ChevronRightRounded from '@mui/icons-material/ChevronRightRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import ExpandMoreRounded from '@mui/icons-material/ExpandMoreRounded'
import FullscreenRounded from '@mui/icons-material/FullscreenRounded'
import SearchRounded from '@mui/icons-material/SearchRounded'
import ShowChartRounded from '@mui/icons-material/ShowChartRounded'
import TuneRounded from '@mui/icons-material/TuneRounded'
import ZoomOutMapRounded from '@mui/icons-material/ZoomOutMapRounded'
import { Alert, Box, ButtonBase, CircularProgress, IconButton, InputBase, LinearProgress, Menu, MenuItem, Select, Slider, Typography } from '@mui/material'
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'

import { api } from '../bridge'
import { Switch } from '../components/base-switch'
import { Bubble } from '../components/bubble'
import { EASE } from '../components/motion'
import { useSetting } from '../hooks'
import { Chart, Hover, Now, type Look } from './curve-chart'
import { axisName, groupSeries, matcher, num, type Series, shortName, type Zoom } from './curve-math'
import { WS } from './workspace'

type Run = { path: string; id: string; name: string; dir: string; started: string; mtime: number; size: number; live: boolean }
type Data = { rev: string; name: string; more: boolean; got: number; size: number; finished: boolean; state: string; note: string; step: number | null; axes: string[]; series: Series[] }
const lists = new Map<string, Run[]>()                     // 每台主机上次列出来的，先显示再刷新
const when = (r: Run) => (r.started.startsWith(String(new Date().getFullYear())) ? r.started.slice(5) : r.started)
const STATE = { running: ['运行中', 'success.main'], finished: ['已完成', 'text.secondary'], failed: ['失败', 'error.main'], crashed: ['中断', 'warning.main'] } as const

const Live = ({ on }: { on: boolean }) => <Box component="span" sx={{ width: 7, height: 7, borderRadius: '50%', flexShrink: 0, bgcolor: on ? 'success.main' : 'transparent' }} />
const Line = ({ label, children }: { label: string; children: ReactNode }) => <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, minHeight: 34, fontSize: 13 }}><Box sx={{ width: 74, flexShrink: 0 }}>{label}</Box><Box sx={{ flex: 1, minWidth: 0, display: 'flex', alignItems: 'center', justifyContent: 'flex-end' }}>{children}</Box></Box>

type CardProps = { alias: string; path: string; s: Series; axis: string; rev: string; look: Look; zoom?: Zoom; onZoom: (z?: Zoom) => void; w: number; h: number; hover: Hover; full?: boolean; onFull?: () => void; lead?: ReactNode; tail?: ReactNode }

/** 一张图。放大之后（或者全屏时）原来那些点不够细，单独把这一段重新取一遍。 */
function Card({ alias, path, s, axis, rev, look, zoom, onZoom, w, h, hover, full, onFull, lead, tail }: CardProps) {
  const box = useRef<HTMLDivElement>(null), [near, setNear] = useState(!!full)            // 快滚到眼前才画，上百个指标也不卡
  useEffect(() => {
    if (near || !box.current) return
    const io = new IntersectionObserver((e) => { if (e.some((x) => x.isIntersecting)) setNear(true) }, { rootMargin: '400px' })
    io.observe(box.current)
    return () => io.disconnect()
  }, [near])
  const [fine, setFine] = useState<{ s: Series; of: string } | null>(null)
  const range = zoom?.x, of = `${s.key}|${s.axis}|${full ? 1 : 0}|${range || ''}`, points = Math.round(Math.max(full ? 400 : 250, w - 54))
  const want = !!s.lo && (!!range || !!full)
  useEffect(() => {
    if (!want) return
    let dead = false
    void api.ssh_curve_read(alias, path, '', { cached: true, axis, only: s.key, points, lo: range?.[0] ?? null, hi: range?.[1] ?? null })
      .then((r: any) => { if (!dead && r.ok && r.series[0]) setFine({ s: r.series[0], of }) }).catch(() => { /* 取不到就用已有的点 */ })
    return () => { dead = true }
  }, [want, of, rev, points])
  const show = want && fine?.of === of ? fine.s : s
  return (
    <Box ref={box} sx={full ? {} : { pt: 0.8, border: 1, borderColor: 'divider', borderRadius: 2, transition: 'border-color .15s', '&:hover, &:focus-within': { borderColor: 'primary.main' }, '&:hover .curve-act, &:focus-within .curve-act': { opacity: 1 } }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, pl: full ? 0 : '10px', pr: full ? 0 : '10px', height: full ? 34 : 24, fontVariantNumeric: 'tabular-nums' }}>
        {lead}
        <Box title={s.key} sx={{ flex: 1, minWidth: 0, fontSize: full ? 14 : 13, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{full ? s.key : shortName(s.key)}</Box>
        {zoom && <IconButton size="small" aria-label="还原缩放" title="还原" onClick={() => onZoom(undefined)} sx={{ p: '2px', color: 'primary.main' }}><ZoomOutMapRounded sx={{ fontSize: 16 }} /></IconButton>}
        {onFull && <IconButton className="curve-act" size="small" aria-label={`全屏看 ${s.key}`} title="全屏" onClick={onFull} sx={{ p: '2px', opacity: 0, transition: 'opacity .15s' }}><FullscreenRounded sx={{ fontSize: 18 }} /></IconButton>}
        {s.bad > 0 && <Box title={`从第 ${num(s.bad_step)} 步开始出现 NaN 或无穷大`} sx={{ fontSize: 11.5, fontWeight: 700, color: 'error.main' }}>NaN × {s.bad}</Box>}
        {full && s.n > 1 && <Box sx={{ fontSize: 12, color: 'text.secondary' }}>最低 {num(s.min)} · 最高 {num(s.max)}</Box>}
        <Box sx={{ fontSize: 13, color: full ? 'text.primary' : 'text.secondary', fontWeight: full ? 600 : 400 }}><Now s={show} last={s.y[s.y.length - 1]} hover={hover} /></Box>
        {tail}
      </Box>
      {near ? <Chart s={show} look={look} zoom={zoom} onZoom={onZoom} w={w} h={h} hover={hover} /> : <Box sx={{ height: h }} />}
    </Box>
  )
}

export default function CurvesPane({ alias, path: want, active, onClose }: { alias: string; path?: string; active: boolean; onClose: () => void }) {
  const [runs, setRuns] = useState<Run[] | null>(lists.get(alias) || null)
  const [path, setPath] = useState(want || lists.get(alias)?.[0]?.path || '')
  const [data, setData] = useState<Data | null>(null)
  const [err, setErr] = useState('')
  const [cut, setCut] = useState(false)                             // 文件夹太大，到时间没找完
  const [menu, setMenu] = useState<HTMLElement | null>(null)
  const [tune, setTune] = useState<HTMLElement | null>(null)
  const [axis, setAxis] = useSetting('curve.xaxis', 'auto')         // auto = 训练代码 define_metric 指定的，没指定就是步数
  const [savedSmooth, saveSmooth] = useSetting('curve.twema', 0), [smooth, setSmooth] = useState(savedSmooth)
  const [log, setLog] = useSetting('curve.log', false)
  const [calm, setCalm] = useSetting('curve.calm', false)
  const [fold, setFold] = useSetting<string[]>('curve.fold', [])
  const [find, setFind] = useState('')
  const [zooms, setZooms] = useState<Record<string, Zoom | undefined>>({})
  const [big, setBig] = useState('')
  const [box, setBox] = useState({ w: 0, h: 0 })
  const root = useRef<HTMLDivElement>(null), body = useRef<HTMLDivElement>(null)
  const hover = useRef(new Hover()).current
  const look = useMemo<Look>(() => ({ smooth, log, calm }), [smooth, log, calm])

  const list = async () => {
    const r: any = await api.ssh_curve_runs(alias, WS.roots[alias] || '').catch((e: any) => ({ ok: false, error: String(e) }))
    if (r.ok) { setCut(!!r.cut); lists.set(alias, r.runs); setRuns(r.runs); setPath((p) => p || r.runs[0]?.path || '') } else { setRuns((old) => old || []); setErr((e) => e || r.error || '没读到训练记录') }
  }
  useEffect(() => { void list() }, [alias])
  useEffect(() => { if (want) setPath(want) }, [want])
  const run = runs?.find((r) => r.path === path)
  const state = !data || data.more ? null : data.state === 'failed' ? 'failed' : data.state === 'finished' ? 'finished' : !run || run.live ? 'running' : 'crashed'

  // 读数据：没读完就接着读，边读边画；读完后还在跑的每 10 秒取一次新增
  useEffect(() => { setData(null); setErr(''); setBig('') }, [path])
  useEffect(() => { setZooms({}) }, [path, axis])
  const rev = useRef('')
  useEffect(() => { rev.current = '' }, [path])
  useEffect(() => {
    if (!active || !path) return
    let dead = false, timer = 0
    const read = async () => {
      let wait = 10_000
      if (!document.hidden) {
        const r: any = await api.ssh_curve_read(alias, path, rev.current, { axis }).catch((e: any) => ({ ok: false, error: String(e) }))
        if (dead) return
        if (r.ok) { setErr(''); rev.current = r.rev; setData((d) => ({ ...r, series: r.same ? d?.series || [] : r.series, axes: r.same ? d?.axes || [] : r.axes })); if (r.more) wait = 0; else if (r.finished || r.note) return } else setErr(r.error || '读取失败')
      }
      timer = window.setTimeout(read, wait)
    }
    void read()
    return () => { dead = true; window.clearTimeout(timer) }
  }, [alias, path, active, axis])

  useLayoutEffect(() => {
    const el = body.current; if (!el) return
    const put = () => { if (el.clientWidth) setBox({ w: el.clientWidth, h: el.clientHeight }) }
    put(); const ro = new ResizeObserver(put); ro.observe(el)
    return () => ro.disconnect()
  }, [])
  const { groups, still } = useMemo(() => { const hit = matcher(find); return groupSeries((data?.series || []).filter((s) => hit(s.key))) }, [data?.series, find])
  const GAP = 12, PAD = 14, inner = box.w - PAD * 2, cols = Math.max(1, Math.floor((inner + GAP) / (270 + GAP))), cw = Math.floor((inner - GAP * (cols - 1)) / cols)
  const order = groups.flatMap((g) => g.list.map((s) => s.key)), one = big ? data?.series.find((s) => s.key === big) : undefined, nth = order.indexOf(big)
  const turn = (d: number) => { const k = order[nth + d]; if (k) setBig(k) }
  useEffect(() => { if (big) root.current?.focus() }, [big])
  const nothing = runs !== null && !path, tuned = axis !== 'auto' || smooth > 0 || log || calm
  const card = (s: Series) => ({ alias, path, s, axis, rev: data!.rev, look, zoom: zooms[s.key], onZoom: (z?: Zoom) => setZooms((m) => ({ ...m, [s.key]: z })), hover })
  const axes = ['auto', 'step', 'time', 'wall', ...(data?.axes || [])]; if (!axes.includes(axis)) axes.push(axis)

  return (
    <Box ref={root} role="region" aria-label="训练曲线" tabIndex={-1} onKeyDown={(e) => { if (!big || (e.target as HTMLElement).tagName === 'INPUT') return; if (e.key === 'Escape') { e.stopPropagation(); setBig('') } else if (e.key === 'ArrowLeft') turn(-1); else if (e.key === 'ArrowRight') turn(1) }}
      sx={{ position: 'absolute', inset: 0, zIndex: 5, display: 'flex', flexDirection: 'column', outline: 'none', bgcolor: (th) => (th.palette.mode === 'light' ? '#ffffff' : '#282A36') }}>
      <Box sx={{ flex: '0 0 36px', display: 'flex', alignItems: 'center', gap: 0.5, pl: 1.4, pr: 0.6, borderBottom: 1, borderColor: 'divider' }}>
        <ShowChartRounded sx={{ fontSize: 18, color: 'primary.main', mr: 0.4 }} />
        {path ? (
          <ButtonBase aria-label="选择训练" onClick={(e) => { setMenu(e.currentTarget); void list() }} disabled={!runs} sx={{ minWidth: 0, height: 26, px: 0.8, borderRadius: 1.2, fontFamily: 'inherit', gap: 0.7, '&:hover': { bgcolor: 'action.hover' } }}>
            <Typography noWrap sx={{ fontSize: 13, fontWeight: 700 }}>{run?.name || data?.name || '正在读取…'}</Typography>
            {run && box.w > 560 && <Typography noWrap sx={{ fontSize: 12, color: 'text.secondary', flexShrink: 0 }}>{when(run)}</Typography>}
            {runs ? <ExpandMoreRounded sx={{ fontSize: 17, color: 'text.secondary', flexShrink: 0 }} /> : <CircularProgress size={11} thickness={5} aria-label="正在找其他训练" sx={{ ml: 0.3, color: 'text.secondary' }} />}
          </ButtonBase>
        ) : <Typography sx={{ fontSize: 13, fontWeight: 700 }}>曲线</Typography>}
        {state && box.w > 440 && <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.6, fontSize: 12, color: STATE[state][1], flexShrink: 0, whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>{state === 'running' && <Live on />}{STATE[state][0]}{data?.step != null && box.w > 640 && <Box component="span" sx={{ color: 'text.secondary', ml: 0.4 }}>第 {num(data.step)} 步</Box>}</Box>}
        <Box sx={{ flex: 1 }} />
        {path && <>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, width: 150, minWidth: 64, flexShrink: 1, height: 24, px: 0.8, borderRadius: 1.2, bgcolor: 'action.hover' }}>
            <SearchRounded sx={{ fontSize: 15, color: 'text.secondary' }} />
            <InputBase value={find} onChange={(e) => { setFind(e.target.value); setBig('') }} onKeyDown={(e) => { if (e.key === 'Escape' && find) { e.stopPropagation(); setFind('') } }} placeholder="搜索指标" inputProps={{ 'aria-label': '搜索指标', spellCheck: false }} sx={{ flex: 1, fontSize: 12.5, '& input': { p: 0 } }} />
          </Box>
          <IconButton size="small" aria-label="图表设置" title="图表设置" onClick={(e) => setTune(e.currentTarget)} sx={{ color: tuned ? 'primary.main' : undefined }}><TuneRounded sx={{ fontSize: 17 }} /></IconButton>
        </>}
        <IconButton size="small" aria-label="关闭曲线" title="关闭" onClick={onClose}><CloseRounded sx={{ fontSize: 17 }} /></IconButton>
      </Box>
      {data?.more && <LinearProgress variant="determinate" value={(data.got / (data.size || 1)) * 100} sx={{ height: 2, flexShrink: 0 }} />}
      {err && <Alert severity="error" sx={{ m: 1.2, borderRadius: 2, py: 0.2 }}>{err}</Alert>}
      {data?.note && <Alert severity="warning" sx={{ m: 1.2, borderRadius: 2, py: 0.2 }}>{data.note}</Alert>}
      <Box ref={body} sx={{ flex: 1, minHeight: 0, overflow: one ? 'hidden' : 'hidden auto', scrollbarGutter: 'stable' }}>
        {!data && !err && (nothing ? <Typography sx={{ p: 4, textAlign: 'center', fontSize: 13, color: 'text.secondary' }}>{cut ? '文件夹太大，没找完，也还没找到 wandb 记录' : '没找到 wandb 记录'}</Typography> : <Box sx={{ p: 3 }}><CircularProgress size={18} /></Box>)}
        {data && !data.more && !groups.length && !still.length && <Typography sx={{ p: 4, textAlign: 'center', fontSize: 13, color: 'text.secondary' }}>{data.series.length ? '没有匹配的指标' : '这次训练还没有记下数值'}</Typography>}
        {box.w > 0 && one && (
          <Box sx={{ height: '100%', px: `${PAD}px`, pt: 0.6 }}>
            <Card key={one.key} {...card(one)} w={inner} h={Math.max(110, box.h - 46)} full
              lead={<IconButton size="small" aria-label="返回全部曲线" title="返回" onClick={() => setBig('')} sx={{ mr: -0.6 }}><ArrowBackRounded sx={{ fontSize: 18 }} /></IconButton>}
              tail={<Box sx={{ display: 'flex', mr: -0.6 }}>
                <IconButton size="small" aria-label="上一张" title="上一张" disabled={nth <= 0} onClick={() => turn(-1)}><ChevronLeftRounded sx={{ fontSize: 20 }} /></IconButton>
                <IconButton size="small" aria-label="下一张" title="下一张" disabled={nth < 0 || nth >= order.length - 1} onClick={() => turn(1)}><ChevronRightRounded sx={{ fontSize: 20 }} /></IconButton>
              </Box>} />
          </Box>
        )}
        {box.w > 0 && !one && groups.map((g) => {
          const only = groups.length === 1, shut = !only && !find.trim() && fold.includes(g.name)          // 搜索时折叠的分组也展开
          return (
            <Box key={g.name} sx={{ px: `${PAD}px`, pt: only ? 1.4 : 0.8 }}>
              {!only && (
                <ButtonBase aria-expanded={!shut} onClick={() => setFold(fold.includes(g.name) ? fold.filter((x) => x !== g.name) : [...fold, g.name])} sx={{ height: 28, pr: 1, borderRadius: 1.2, fontFamily: 'inherit', fontSize: 13, fontWeight: 700, gap: 0.4, '&:hover': { bgcolor: 'action.hover' } }}>
                  <ExpandMoreRounded sx={{ fontSize: 18, color: 'text.secondary', transform: shut ? 'rotate(-90deg)' : 'none', transition: `transform .2s ${EASE}` }} />{g.name || '其他'}
                  <Box component="span" sx={{ fontWeight: 400, color: 'text.secondary', ml: 0.3 }}>{g.list.length}</Box>
                </ButtonBase>
              )}
              {!shut && <Box sx={{ display: 'grid', gridTemplateColumns: `repeat(${cols}, ${cw}px)`, gap: `${GAP}px`, pt: 0.5, pb: 1 }}>{g.list.map((s) => <Card key={s.key} {...card(s)} w={cw - 2} h={144} onFull={() => setBig(s.key)} />)}</Box>}
            </Box>
          )
        })}
        {!one && still.length > 0 && (
          <Box sx={{ px: `${PAD}px`, pt: 0.8, pb: 2 }}>
            <Box sx={{ height: 28, display: 'flex', alignItems: 'center', fontSize: 13, fontWeight: 700, pl: 0.6 }}>没变过的</Box>
            <Box sx={{ pl: 0.6, display: 'flex', flexWrap: 'wrap', columnGap: 2.5, rowGap: 0.4, fontSize: 12.5, fontVariantNumeric: 'tabular-nums' }}>
              {still.map((s) => <span key={s.key}><Box component="span" sx={{ color: 'text.secondary' }}>{s.key}</Box> {num(s.min)}</span>)}
            </Box>
          </Box>
        )}
      </Box>
      <Bubble anchor={tune} onClose={() => setTune(null)} width={264} label="图表设置">
        <Box sx={{ px: 1.75, py: 1 }}>
          <Line label="横轴">
            <Select size="small" variant="standard" disableUnderline value={axis} onChange={(e) => setAxis(e.target.value)} inputProps={{ 'aria-label': '横轴' }} sx={{ fontSize: 13, maxWidth: 150 }}>
              {axes.map((a) => <MenuItem key={a} value={a} dense sx={{ fontSize: 13 }}>{a === 'auto' ? '自动' : axisName(a)}</MenuItem>)}
            </Select>
          </Line>
          <Line label="平滑">
            <Slider size="small" aria-label="平滑" min={0} max={1} step={0.01} value={smooth} onChange={(_, v) => setSmooth(v as number)} onChangeCommitted={(_, v) => saveSmooth(v as number)} sx={{ flex: 1, mx: 1 }} />
            <Box sx={{ width: 28, textAlign: 'right', color: 'text.secondary', fontVariantNumeric: 'tabular-nums' }}>{smooth ? smooth.toFixed(2) : '关'}</Box>
          </Line>
          <Line label="对数纵轴"><Switch checked={log} onChange={(_, v) => setLog(v)} slotProps={{ input: { 'aria-label': '对数纵轴' } }} /></Line>
          <Line label="忽略离群值"><Switch checked={calm} onChange={(_, v) => setCalm(v)} slotProps={{ input: { 'aria-label': '忽略离群值' } }} /></Line>
        </Box>
      </Bubble>
      <Menu anchorEl={menu} open={!!menu} onClose={() => setMenu(null)} slotProps={{ paper: { sx: { maxHeight: 380, minWidth: 260, maxWidth: 460 } } }}>
        {(runs || []).map((r) => (
          <MenuItem key={r.path} dense selected={r.path === path} title={r.dir} onClick={() => { setPath(r.path); setMenu(null) }} sx={{ gap: 1 }}>
            <Live on={r.live} />
            <Box sx={{ flex: 1, minWidth: 0, fontSize: 13, overflow: 'hidden', textOverflow: 'ellipsis' }}>{r.name}</Box>
            <Box sx={{ fontSize: 12, color: 'text.secondary', fontVariantNumeric: 'tabular-nums' }}>{when(r)}</Box>
          </MenuItem>
        ))}
        {cut && <Box component="li" sx={{ px: 2, pt: 0.6, pb: 0.4, fontSize: 12, color: 'text.secondary' }}>文件夹太大，没找完</Box>}
      </Menu>
    </Box>
  )
}
