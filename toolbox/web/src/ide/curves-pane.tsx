// 训练曲线：占用编辑区，把一次训练里 wandb 记下的全部数值都画出来。只看，不改任何东西
import ArrowBackRounded from '@mui/icons-material/ArrowBackRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import ExpandMoreRounded from '@mui/icons-material/ExpandMoreRounded'
import ShowChartRounded from '@mui/icons-material/ShowChartRounded'
import { Alert, Box, ButtonBase, CircularProgress, IconButton, LinearProgress, Menu, MenuItem, Typography } from '@mui/material'
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'

import { api } from '../bridge'
import { EASE } from '../components/motion'
import { useSetting } from '../hooks'
import { Chart, Hover, Now } from './curve-chart'
import { groupSeries, num, type Series, shortName } from './curve-math'
import { WS } from './workspace'

type Run = { path: string; id: string; name: string; dir: string; started: string; mtime: number; size: number; live: boolean }
type Data = { rev: string; name: string; more: boolean; got: number; size: number; finished: boolean; note: string; step: number | null; series: Series[] }
const lists = new Map<string, Run[]>()                     // 每台主机上次列出来的，先显示再刷新
const when = (r: Run) => (r.started.startsWith(String(new Date().getFullYear())) ? r.started.slice(5) : r.started)

function Toggle({ on, onClick, children }: { on: boolean; onClick: () => void; children: ReactNode }) {
  return <ButtonBase aria-pressed={on} onClick={onClick} sx={{ height: 22, px: 1, flexShrink: 0, whiteSpace: 'nowrap', borderRadius: 1.2, fontSize: 12, fontFamily: 'inherit', fontWeight: on ? 600 : 400, color: on ? 'primary.main' : 'text.secondary', bgcolor: on ? 'action.selected' : 'transparent', '&:hover': { bgcolor: on ? 'action.selected' : 'action.hover' } }}>{children}</ButtonBase>
}
const Live = ({ on }: { on: boolean }) => <Box component="span" sx={{ width: 7, height: 7, borderRadius: '50%', flexShrink: 0, bgcolor: on ? 'success.main' : 'transparent' }} />

export default function CurvesPane({ alias, path: want, active, onClose }: { alias: string; path?: string; active: boolean; onClose: () => void }) {
  const [runs, setRuns] = useState<Run[] | null>(lists.get(alias) || null)
  const [path, setPath] = useState(want || lists.get(alias)?.[0]?.path || '')
  const [data, setData] = useState<Data | null>(null)
  const [err, setErr] = useState('')
  const [menu, setMenu] = useState<HTMLElement | null>(null)
  const [axis, setAxis] = useSetting<'x' | 't'>('curve.axis', 'x')
  const [smooth, setSmooth] = useSetting('curve.smooth', false)
  const [fold, setFold] = useSetting<string[]>('curve.fold', [])
  const [big, setBig] = useState('')
  const [fine, setFine] = useState<Series | null>(null)    // 放大看时单独取的更密的点
  const [box, setBox] = useState({ w: 0, h: 0 })
  const body = useRef<HTMLDivElement>(null)
  const hover = useRef(new Hover()).current

  const list = async () => {
    const r: any = await api.ssh_curve_runs(alias, WS.roots[alias] || '').catch((e: any) => ({ ok: false, error: String(e) }))
    if (r.ok) { lists.set(alias, r.runs); setRuns(r.runs); setPath((p) => p || r.runs[0]?.path || '') } else { setRuns((old) => old || []); setErr((e) => e || r.error || '没读到训练记录') }
  }
  useEffect(() => { void list() }, [alias])
  useEffect(() => { if (want) setPath(want) }, [want])
  const run = runs?.find((r) => r.path === path), live = !!data && !data.finished && (run ? run.live : true)

  // 读数据：没读完就接着读，边读边画；读完后还在跑的每 10 秒取一次新增
  useEffect(() => { setData(null); setErr(''); setBig('') }, [path])
  const rev = useRef('')
  useEffect(() => { rev.current = '' }, [path])
  useEffect(() => {
    if (!active || !path) return
    let dead = false, timer = 0
    const read = async () => {
      let wait = 10_000
      if (!document.hidden) {
        const r: any = await api.ssh_curve_read(alias, path, rev.current).catch((e: any) => ({ ok: false, error: String(e) }))
        if (dead) return
        if (r.ok) { setErr(''); rev.current = r.rev; setData((d) => ({ ...r, series: r.same ? d?.series || [] : r.series })); if (r.more) wait = 0; else if (r.finished || r.note) return } else setErr(r.error || '读取失败')
      }
      timer = window.setTimeout(read, wait)
    }
    void read()
    return () => { dead = true; window.clearTimeout(timer) }
  }, [alias, path, active])
  useEffect(() => {
    if (!big) { setFine(null); return }
    let dead = false
    void api.ssh_curve_read(alias, path, '', 3000, big).then((r: any) => { if (!dead && r.ok && r.series[0]) setFine(r.series[0]) }).catch(() => { /* 用已有的点先画着 */ })
    return () => { dead = true }
  }, [big, data?.rev])

  useLayoutEffect(() => {
    const el = body.current; if (!el) return
    const put = () => { if (el.clientWidth) setBox({ w: el.clientWidth, h: el.clientHeight }) }
    put(); const ro = new ResizeObserver(put); ro.observe(el)
    return () => ro.disconnect()
  }, [])
  const { groups, still } = useMemo(() => groupSeries(data?.series || []), [data?.series])
  const GAP = 12, PAD = 14, inner = box.w - PAD * 2, cols = Math.max(1, Math.floor((inner + GAP) / (270 + GAP))), cw = Math.floor((inner - GAP * (cols - 1)) / cols)
  const one = big ? (fine?.key === big ? fine : data?.series.find((s) => s.key === big)) : undefined
  const nothing = runs !== null && !path

  const head = (s: Series, full = false) => (
    <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1, px: '10px', height: 22, fontVariantNumeric: 'tabular-nums' }}>
      <Box title={s.key} sx={{ flex: 1, minWidth: 0, fontSize: full ? 14 : 13, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{full ? s.key : shortName(s.key)}</Box>
      {s.bad > 0 && <Box title={`从第 ${num(s.bad_step)} 步开始出现 NaN 或无穷大`} sx={{ fontSize: 11.5, fontWeight: 700, color: 'error.main' }}>NaN × {s.bad}</Box>}
      {full && s.n > 1 && <Box sx={{ fontSize: 12, color: 'text.secondary' }}>最低 {num(s.min)} · 最高 {num(s.max)}</Box>}
      <Box sx={{ fontSize: 13, color: full ? 'text.primary' : 'text.secondary', fontWeight: full ? 600 : 400 }}><Now s={s} axis={axis} hover={hover} /></Box>
    </Box>
  )

  return (
    <Box role="region" aria-label="训练曲线" tabIndex={-1} onKeyDown={(e) => { if (e.key === 'Escape' && big) { e.stopPropagation(); setBig('') } }}
      sx={{ position: 'absolute', inset: 0, zIndex: 5, display: 'flex', flexDirection: 'column', outline: 'none', bgcolor: (th) => (th.palette.mode === 'light' ? '#ffffff' : '#282A36') }}>
      <Box sx={{ flex: '0 0 36px', display: 'flex', alignItems: 'center', gap: 0.5, pl: 1.4, pr: 0.6, borderBottom: 1, borderColor: 'divider' }}>
        <ShowChartRounded sx={{ fontSize: 18, color: 'primary.main', mr: 0.4 }} />
        {path ? (
          <ButtonBase aria-label="选择训练" onClick={(e) => { setMenu(e.currentTarget); void list() }} disabled={!runs} sx={{ minWidth: 0, height: 26, px: 0.8, borderRadius: 1.2, fontFamily: 'inherit', gap: 0.7, '&:hover': { bgcolor: 'action.hover' } }}>
            {live && <Live on />}
            <Typography noWrap sx={{ fontSize: 13, fontWeight: 700 }}>{run?.name || data?.name || '正在读取…'}</Typography>
            {run && box.w > 440 && <Typography noWrap sx={{ fontSize: 12, color: 'text.secondary', flexShrink: 0 }}>{when(run)}</Typography>}
            <ExpandMoreRounded sx={{ fontSize: 17, color: 'text.secondary', flexShrink: 0 }} />
          </ButtonBase>
        ) : <Typography sx={{ fontSize: 13, fontWeight: 700 }}>曲线</Typography>}
        <Box sx={{ flex: 1 }} />
        {data?.step !== null && data?.step !== undefined && box.w > 560 && <Typography noWrap sx={{ fontSize: 12, color: 'text.secondary', mr: 0.6, fontVariantNumeric: 'tabular-nums' }}>第 {num(data.step)} 步</Typography>}
        {path && <><Toggle on={axis === 'x'} onClick={() => setAxis('x')}>步数</Toggle><Toggle on={axis === 't'} onClick={() => setAxis('t')}>时间</Toggle>
          <Box sx={{ width: '1px', height: 14, bgcolor: 'divider', mx: 0.3 }} /><Toggle on={smooth} onClick={() => setSmooth(!smooth)}>平滑</Toggle></>}
        <IconButton size="small" aria-label="关闭曲线" title="关闭" onClick={onClose}><CloseRounded sx={{ fontSize: 17 }} /></IconButton>
      </Box>
      {data?.more && <LinearProgress variant="determinate" value={(data.got / (data.size || 1)) * 100} sx={{ height: 2, flexShrink: 0 }} />}
      {err && <Alert severity="error" sx={{ m: 1.2, borderRadius: 2, py: 0.2 }}>{err}</Alert>}
      {data?.note && <Alert severity="warning" sx={{ m: 1.2, borderRadius: 2, py: 0.2 }}>{data.note}</Alert>}
      <Box ref={body} sx={{ flex: 1, minHeight: 0, overflow: one ? 'hidden' : 'hidden auto', scrollbarGutter: 'stable' }}>
        {!data && !err && (nothing ? <Typography sx={{ p: 4, textAlign: 'center', fontSize: 13, color: 'text.secondary' }}>没找到 wandb 记录</Typography> : <Box sx={{ p: 3 }}><CircularProgress size={18} /></Box>)}
        {data && !data.more && !data.series.length && <Typography sx={{ p: 4, textAlign: 'center', fontSize: 13, color: 'text.secondary' }}>这次训练还没有记下数值</Typography>}
        {box.w > 0 && one && (
          <Box sx={{ height: '100%', display: 'flex', flexDirection: 'column', px: `${PAD}px`, pt: 1 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', mb: 0.6 }}><IconButton size="small" aria-label="返回全部曲线" title="返回" onClick={() => setBig('')}><ArrowBackRounded sx={{ fontSize: 18 }} /></IconButton><Box sx={{ flex: 1, minWidth: 0 }}>{head(one, true)}</Box></Box>
            <Chart s={one} axis={axis} smooth={smooth} w={inner} h={Math.max(120, box.h - 52)} hover={hover} />
          </Box>
        )}
        {box.w > 0 && !one && groups.map((g) => {
          const shut = fold.includes(g.name), only = groups.length === 1
          return (
            <Box key={g.name} sx={{ px: `${PAD}px`, pt: only ? 1.4 : 0.8 }}>
              {!only && (
                <ButtonBase aria-expanded={!shut} onClick={() => setFold(shut ? fold.filter((x) => x !== g.name) : [...fold, g.name])} sx={{ height: 28, pr: 1, borderRadius: 1.2, fontFamily: 'inherit', fontSize: 13, fontWeight: 700, gap: 0.4, '&:hover': { bgcolor: 'action.hover' } }}>
                  <ExpandMoreRounded sx={{ fontSize: 18, color: 'text.secondary', transform: shut ? 'rotate(-90deg)' : 'none', transition: `transform .2s ${EASE}` }} />{g.name || '其他'}
                  <Box component="span" sx={{ fontWeight: 400, color: 'text.secondary', ml: 0.3 }}>{g.list.length}</Box>
                </ButtonBase>
              )}
              {(!shut || only) && (
                <Box sx={{ display: 'grid', gridTemplateColumns: `repeat(${cols}, ${cw}px)`, gap: `${GAP}px`, pt: 0.5, pb: 1 }}>
                  {g.list.map((s) => (
                    <Box key={s.key} role="button" tabIndex={0} aria-label={`放大 ${s.key}`} onClick={() => setBig(s.key)} onKeyDown={(e) => { if (e.key === 'Enter') setBig(s.key) }}
                      sx={{ pt: 0.8, border: 1, borderColor: 'divider', borderRadius: 2, cursor: 'pointer', transition: 'border-color .15s', '&:hover, &:focus-visible': { borderColor: 'primary.main', outline: 'none' } }}>
                      {head(s)}
                      <Chart s={s} axis={axis} smooth={smooth} w={cw - 2} h={138} hover={hover} />
                    </Box>
                  ))}
                </Box>
              )}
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
      <Menu anchorEl={menu} open={!!menu} onClose={() => setMenu(null)} slotProps={{ paper: { sx: { maxHeight: 380, minWidth: 260, maxWidth: 460 } } }}>
        {(runs || []).map((r) => (
          <MenuItem key={r.path} dense selected={r.path === path} title={r.dir} onClick={() => { setPath(r.path); setMenu(null) }} sx={{ gap: 1 }}>
            <Live on={r.live} />
            <Box sx={{ flex: 1, minWidth: 0, fontSize: 13, overflow: 'hidden', textOverflow: 'ellipsis' }}>{r.name}</Box>
            <Box sx={{ fontSize: 12, color: 'text.secondary', fontVariantNumeric: 'tabular-nums' }}>{when(r)}</Box>
          </MenuItem>
        ))}
      </Menu>
    </Box>
  )
}
