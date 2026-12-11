// GPU 总览：每台服务器一张卡片，每张显卡一行（负载条 + 显存条）。打开页面时采样，之后每 8 秒自动采一次（页面关了就停）。
// 同时导出左侧主机列表里用的迷你双条（GpuMini / GpuBars）和状态 hook（useGpu）。
import AddChartRounded from '@mui/icons-material/AddChartRounded'
import LocalFireDepartmentRounded from '@mui/icons-material/LocalFireDepartmentRounded'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import { alpha, Box, Button, CircularProgress, Divider, IconButton, LinearProgress, Portal, Stack, TextField, Tooltip, Typography, useTheme } from '@mui/material'
import { keyframes } from '@mui/material/styles'
import { useEffect, useState, type ReactElement } from 'react'

import { api } from '../bridge'
import { useEvent } from '../hooks'
import { CornerNotice, HostDialogLayout, rounded } from './common'

export type Gpu = { index: number; uuid: string; name: string; util: number; mem_used: number; mem_total: number; temp: number }
type Training = {
  name: string
  fraction: number | null
  eta: number | null
}
export type Sample = {
  t: number; state: 'ok' | 'nogpu' | 'error'; os?: string; error?: string; gpus: Gpu[]
  training?: Record<string, Training>; training_untracked?: string[]
}

const STALE = 180                                     // 超过这么多秒没更新的采样，淡显并标注
export const barColor = (v: number) => (v < 50 ? 'success.main' : v < 85 ? 'warning.main' : 'error.main')
export const gb = (mb: number) => { const x = mb / 1024; return x >= 100 ? String(Math.round(x)) : x >= 10 ? x.toFixed(0) : x.toFixed(1) }
export const fmtDur = (s: number) => { s = Math.max(0, Math.floor(s)); const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60); return d ? `${d}天${h}小时` : h ? `${h}小时${m}分` : m ? `${m}分钟` : `${s}秒` }
const isIdle = (g: Gpu) => g.util < 10 && g.mem_used < g.mem_total * 0.1
const stale = (s?: Sample) => !!s && Date.now() / 1000 - s.t > STALE
const needsTrainingSetup = (sample: Sample, gpu: Gpu) =>
  sample.training_untracked?.includes(gpu.uuid) || (!sample.training?.[gpu.uuid] && gpu.util > 10)

export function Bar({ v, h = 6, dim }: { v: number; h?: number; dim?: boolean }) {
  return (
    <Box sx={{ height: h, borderRadius: h / 2, bgcolor: 'action.hover', overflow: 'hidden', opacity: dim ? 0.45 : 1 }}>
      <Box sx={{ height: '100%', width: `${Math.max(0, Math.min(100, v))}%`, borderRadius: h / 2, bgcolor: barColor(v), transition: 'width .4s, background-color .4s' }} />
    </Box>
  )
}

// ----------------------------------------------------------------------------------- 状态
// 打开时（watch 变成 true）采样一次，之后每 8 秒自动采一次（离开页面就停）；结果到了才更新。
const AUTO_MS = 8 * 1000
export function useGpu(watch: boolean) {
  const [samples, setSamples] = useState<Record<string, Sample>>({})
  useEffect(() => {
    if (!watch) return
    api.gpu_state().then((s: any) => setSamples(s?.samples || {}))
    api.gpu_sample_now()
    const timer = setInterval(() => api.gpu_sample_now(), AUTO_MS)
    return () => clearInterval(timer)
  }, [watch])
  useEvent('gpu:sample', (d: any) => setSamples((c) => ({ ...c, [d.alias]: d.sample })))
  return { samples }
}

function trainingEta(eta: number, now: number) {
  const remaining = eta - now
  if (remaining < 60) return '预计 1m 内结束'
  const duration = remaining < 3600
    ? Math.floor(remaining / 60) + 'm'
    : Math.round(remaining / 360) / 10 + 'h'
  return '预计 ' + duration + ' 后结束'
}

const flameTip = keyframes({
  '0%, 100%': { transform: 'scaleY(0.97)' },
  '24%': { transform: 'scaleY(1.15)' },
  '49%': { transform: 'scaleY(0.89)' },
  '73%': { transform: 'scaleY(1.09)' },
})
const flameGlow = keyframes({
  from: { maskPosition: 'center top' },
  to: { maskPosition: 'center bottom' },
})
const flameGlowStyle = {
  position: 'absolute', inset: 0, fontSize: 16, color: '#ffe2a3',
  maskImage: 'linear-gradient(to top, transparent 39%, black 49%, transparent 60%)',
  maskSize: '100% 240%', maskRepeat: 'no-repeat', maskPosition: 'center top',
  animation: `${flameGlow} 2.7s linear infinite`,
  '@media (prefers-reduced-motion: reduce)': { display: 'none' },
} as const

function TrainingFlame() {
  return (
    <Box role="img" aria-label="训练中" sx={{ position: 'relative', display: 'flex', width: 16, height: 16, color: '#ffab65' }}>
      <LocalFireDepartmentRounded sx={{ fontSize: 16, clipPath: 'inset(50% 0 0)' }} />
      <LocalFireDepartmentRounded sx={{ ...flameGlowStyle, clipPath: 'inset(50% 0 0)' }} />
      <Box sx={{
        position: 'absolute', inset: 0, display: 'flex', clipPath: 'inset(0 0 50%)',
        transformOrigin: 'center', animation: `${flameTip} 3.2s ease-in-out infinite`,
        '@media (prefers-reduced-motion: reduce)': { animation: 'none' },
      }}>
        <LocalFireDepartmentRounded sx={{ fontSize: 16 }} />
        <LocalFireDepartmentRounded sx={flameGlowStyle} />
      </Box>
    </Box>
  )
}

function TrainingLine({ gpu, training, now, isStale }: { gpu: Gpu; training?: Training; now: number; isStale: boolean }) {
  const fraction = training?.fraction ?? null
  const eta = training?.eta ?? null
  const hasTotal = fraction !== null
  const finishing = fraction === 1
  const estimated = eta !== null && eta >= now
  const estimating = hasTotal && !finishing && !estimated
  let label = isStale ? '状态未更新' : '空闲'
  if (hasTotal) {
    label = finishing ? '收尾中' : estimated ? trainingEta(eta, now) : '正在估算结束时间'
  }

  return (
    <Box title={training?.name || undefined} sx={{ display: 'flex', alignItems: 'center', gap: 0.85, mt: 0.35,
      fontSize: 13, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>
      <Box sx={{ display: 'flex', flex: '0 0 16px' }}>
        {training && <TrainingFlame />}
      </Box>
      <Box component="strong" sx={{ minWidth: '4.5ch' }}>{hasTotal ? Math.floor(fraction * 1000) / 10 + '%' : '—'}</Box>
      <LinearProgress
        aria-hidden={!hasTotal}
        aria-label={hasTotal ? 'GPU' + gpu.index + (estimating ? ' 正在估算结束时间' : ' 训练进度') : undefined}
        variant={estimating ? 'indeterminate' : 'determinate'} value={(fraction ?? 0) * 100}
        sx={{ flex: 1, minWidth: 32, height: 4, borderRadius: 2, bgcolor: 'rgba(255,255,255,.22)',
          '& .MuiLinearProgress-bar': { bgcolor: '#8cc2ff', borderRadius: 2, animationDuration: '4s' },
          '@media (prefers-reduced-motion: reduce)': { '& .MuiLinearProgress-bar': { animation: 'none' } },
        }} />
      <Box component="span" sx={{ color: hasTotal ? 'rgba(255,255,255,.86)' : 'inherit' }}>{label}</Box>
    </Box>
  )
}

const wandbAgentPrompt = '安装wandb，微调训练代码，离线记录实验（含已完成epoch和总epochs）。软件会自动读取。'

export function TrainingSetup({ sample }: { sample?: Sample }) {
  const [open, setOpen] = useState(false)
  const [copyNotice, setCopyNotice] = useState<{ kind: 'success' | 'error'; id: number }>()
  const available = sample?.state === 'ok' && !stale(sample) && sample.gpus.some(gpu => needsTrainingSetup(sample, gpu))
  if (!available && !open && !copyNotice) return null

  const copyPrompt = async () => {
    try {
      await navigator.clipboard.writeText(wandbAgentPrompt)
      setCopyNotice(previous => ({ kind: 'success', id: (previous?.id ?? 0) + 1 }))
    } catch {
      setCopyNotice(previous => ({ kind: 'error', id: (previous?.id ?? 0) + 1 }))
    }
  }
  return (
    <>
      {available && <Tooltip title="接入训练监控">
        <IconButton size="small" color="primary" aria-label="接入训练监控" aria-haspopup="dialog"
          sx={{ ml: 'auto', flexShrink: 0 }}
          onClick={(event) => { event.stopPropagation(); setOpen(true) }}
          onDoubleClick={(event) => event.stopPropagation()}>
          <AddChartRounded sx={{ fontSize: 16 }} />
        </IconButton>
      </Tooltip>}
      <HostDialogLayout open={open} onClose={() => setOpen(false)} heading="接入训练监控"
        onClick={(event) => event.stopPropagation()} onDoubleClick={(event) => event.stopPropagation()}
        actions={<>
          <Button onClick={() => setOpen(false)} sx={rounded}>关闭</Button>
          <Button variant="contained" onClick={copyPrompt} sx={rounded}>复制提示词</Button>
        </>}>
        <Typography variant="body2" sx={{ mb: 1.5 }}>请把下面这句话发给Agent</Typography>
        <TextField fullWidth size="small" multiline label="提示词" value={wandbAgentPrompt} slotProps={{ input: { readOnly: true } }} />
      </HostDialogLayout>
      {copyNotice && <Portal>
        <Box onClick={event => event.stopPropagation()} onDoubleClick={event => event.stopPropagation()}>
          <CornerNotice key={copyNotice.id} open severity={copyNotice.kind}
            onClose={() => setCopyNotice(undefined)}>
            {copyNotice.kind === 'error' ? '复制失败，请重试' : '已复制提示词'}
          </CornerNotice>
        </Box>
      </Portal>}
    </>
  )
}

function GpuTooltip({ sample, watchAlias, children }: { sample: Sample; watchAlias?: string; children: ReactElement }) {
  const [open, setOpen] = useState(false)
  const linux = sample.os === 'linux'
  useEffect(() => {
    if (!open || !watchAlias || !linux) return
    const refresh = () => api.gpu_training_now(watchAlias)
    refresh()
    const timer = setInterval(refresh, 500)
    return () => clearInterval(timer)
  }, [open, watchAlias, linux])
  const now = Date.now() / 1000
  const isStale = stale(sample)
  const details = (
    <Stack sx={{ borderRadius: 'inherit' }} divider={<Divider sx={{ mx: '15px', borderColor: 'rgba(255,255,255,.16)' }} />}>
      {sample.gpus.map((gpu) => {
        const training = isStale ? undefined : sample.training?.[gpu.uuid]
        const hasTraining = !!training || needsTrainingSetup(sample, gpu)
        const noProgress = !isStale && training?.fraction == null && (hasTraining || !isIdle(gpu))
        const status = hasTraining ? '暂无训练进度' : '显卡占用中'
        return (
          <Box key={gpu.uuid || gpu.index} sx={{ px: '8px', py: '4px' }}>
            <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1.1, fontSize: 12, whiteSpace: 'nowrap',
              fontVariantNumeric: 'tabular-nums', '& small': { fontSize: 'inherit', color: 'rgba(255,255,255,.77)' } }}>
              <strong>GPU{gpu.index}</strong>
              <span><small>负载</small> {gpu.util}%</span>
              <span><small>显存</small> {gb(gpu.mem_used)}/{gb(gpu.mem_total)} GB</span>
            </Box>
            {noProgress ? <Box sx={{ mt: 0.35, fontSize: 13, color: hasTraining ? '#c5e3ff' : '#ffe09a' }}>{status}</Box>
              : <TrainingLine gpu={gpu} training={training} now={now} isStale={isStale} />}
          </Box>
        )
      })}
    </Stack>
  )
  return <Tooltip title={details} placement="right" disableInteractive
    slotProps={{ tooltip: { sx: { p: 0, bgcolor: theme => alpha(theme.palette.grey[700], 0.98) } } }}
    onOpen={() => setOpen(true)} onClose={() => setOpen(false)}>{children}</Tooltip>
}

// ----------------------------------------------------------------------------------- 左侧主机列表里的迷你双条（上：负载，下：显存）
export function GpuMini({ sample, fallback, watchAlias }: { sample?: Sample; fallback: string; watchAlias?: string }) {
  if (!sample || sample.state !== 'ok' || !sample.gpus.length) {
    return <Typography noWrap sx={{ fontSize: 12.5, color: 'text.secondary', mt: 0.3 }}>{!sample ? fallback : sample.state === 'nogpu' ? '没有 NVIDIA 显卡' : sample.state === 'error' ? '采样失败' : fallback}</Typography>
  }
  const g = sample.gpus
  const util = Math.round(g.reduce((a, x) => a + x.util, 0) / g.length)
  const used = g.reduce((a, x) => a + x.mem_used, 0), total = g.reduce((a, x) => a + x.mem_total, 0) || 1
  const mem = Math.round((used / total) * 100)
  const dim = stale(sample)
  const line = (label: string, v: number) => (
    <Box sx={{ display: 'grid', gridTemplateColumns: '28px minmax(0,1fr) 30px', alignItems: 'center', gap: 0.6, lineHeight: 1 }}>
      <Typography sx={{ fontSize: 10.5, color: 'text.secondary' }}>{label}</Typography>
      <Bar v={v} h={5} dim={dim} />
      <Typography sx={{ fontSize: 10.5, color: 'text.secondary', textAlign: 'right' }}>{v}%</Typography>
    </Box>
  )
  return (
    <GpuTooltip sample={sample} watchAlias={watchAlias}>
      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5, mt: 0.4 }}>{line('负载', util)}{line('显存', mem)}</Box>
    </GpuTooltip>
  )
}

// “NVIDIA GeForce RTX 4090” → “RTX 4090”；同型号合并成“8 × A100-SXM4-80GB”，混着的用 “ + ” 连起来
const shortName = (n: string) => n.replace(/^NVIDIA\s+/i, '').replace(/^GeForce\s+/i, '').trim()
export function modelSummary(g: Gpu[]) {
  const m = new Map<string, number>()
  g.forEach((x) => m.set(shortName(x.name), (m.get(shortName(x.name)) || 0) + 1))
  return [...m].map(([n, c]) => (c > 1 ? `${c} × ${n}` : n)).join(' + ')
}

// 新布局的主机列表里：两条（负载 / 显存），百分比写在条里，右边是已用显存/总显存（多卡求和，悬停看每张卡）
export function GpuBars({ sample, fallback, compact, watchAlias }: { sample?: Sample; fallback: string; compact?: boolean; watchAlias?: string }) {
  const theme = useTheme()
  if (!sample || sample.state !== 'ok' || !sample.gpus.length) {
    return <Typography noWrap variant="caption" color="text.secondary">{!sample ? fallback : sample.state === 'nogpu' ? '没有 NVIDIA 显卡' : sample.state === 'error' ? '采样失败' : fallback}</Typography>
  }
  const g = sample.gpus
  const util = Math.round(g.reduce((a, x) => a + x.util, 0) / g.length)
  const used = g.reduce((a, x) => a + x.mem_used, 0), total = g.reduce((a, x) => a + x.mem_total, 0) || 1
  const mem = Math.round((used / total) * 100)
  const dim = stale(sample)
  const line = (label: string, v: number, right: string) => (
    <Box sx={{ display: 'grid', gridTemplateColumns: compact ? '24px minmax(0,1fr) 56px' : '30px minmax(0,1fr) 68px', alignItems: 'center', gap: compact ? 0.5 : 0.7, lineHeight: 1 }}>
      <Typography sx={{ fontSize: compact ? 11 : 11.5, color: 'text.secondary' }}>{label}</Typography>
      <Box sx={{ position: 'relative', height: compact ? 13 : 17, borderRadius: 1, bgcolor: 'action.hover', overflow: 'hidden', opacity: dim ? 0.45 : 1 }}>
        <Box sx={{ height: '100%', width: `${Math.max(0, Math.min(100, v))}%`, bgcolor: alpha(theme.palette[barColor(v).split('.')[0] as 'success'].main, 0.55), transition: 'width .4s, background-color .4s' }} />
        <Typography sx={{ position: 'absolute', left: 6, top: 0, bottom: 0, display: 'flex', alignItems: 'center', fontSize: compact ? 10.5 : 11.5, fontWeight: 700, color: 'text.primary' }}>{v}%</Typography>
      </Box>
      <Typography noWrap sx={{ fontSize: compact ? 10.5 : 11.5, color: 'text.secondary', textAlign: 'right' }}>{right}</Typography>
    </Box>
  )
  return (
    <GpuTooltip sample={sample} watchAlias={watchAlias}>
      <Box sx={{ display: 'flex', flexDirection: 'column', gap: compact ? 0.3 : 0.6, mt: compact ? 0.2 : 0.6 }}>
        <Typography noWrap sx={{ fontSize: compact ? 12 : 13, fontWeight: 600, color: 'text.primary', lineHeight: 1.2 }}>{modelSummary(g)}</Typography>
        {line('负载', util, `${Math.max(...g.map((x) => x.temp))}°C`)}
        {line('显存', mem, `${gb(used)}/${gb(total)} G`)}
      </Box>
    </GpuTooltip>
  )
}

// ----------------------------------------------------------------------------------- 主机卡片
function HostCard({ alias, sample, selected, onPick }: { alias: string; sample?: Sample; selected: boolean; onPick: (a: string) => void }) {
  const idle = sample ? sample.gpus.filter(isIdle).length : 0
  const busy = !!sample?.gpus.length && sample!.gpus.every((g) => g.util >= 85)
  const dim = stale(sample)
  return (
    <Box id={`gpu-card-${alias}`} onClick={() => onPick(alias)}
      sx={{ p: 1.5, borderRadius: 2.5, cursor: 'pointer', bgcolor: (th) => alpha(th.palette.text.primary, 0.04), border: 2, borderColor: selected ? 'primary.main' : 'transparent', transition: 'border-color .2s', minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.6 }}>
        <Typography noWrap sx={{ fontWeight: 700, fontSize: 15, flex: 1, minWidth: 0 }}>{alias}</Typography>
        {dim && <Typography sx={{ fontSize: 11.5, color: 'warning.main' }}>{fmtDur(Date.now() / 1000 - sample!.t)}前的数据</Typography>}
        {sample?.state === 'ok' && (busy ? <Typography sx={{ fontSize: 12, fontWeight: 700, color: 'error.main' }}>满载</Typography>
          : idle > 0 ? <Typography sx={{ fontSize: 12, fontWeight: 700, color: 'success.main' }}>{idle} 张空闲</Typography> : null)}
      </Box>
      {!sample && <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 1, color: 'text.secondary' }}><Typography sx={{ fontSize: 13 }}>还没采样，点上方的刷新</Typography></Box>}
      {sample?.state === 'error' && <Typography sx={{ fontSize: 12.5, color: 'error.main', py: 0.5 }}>采样失败：{sample.error}</Typography>}
      {sample?.state === 'ok' && (
        <Box sx={{ opacity: dim ? 0.55 : 1, flex: 1, minHeight: 0 }}>
          <Box sx={{ display: 'grid', gridTemplateColumns: '58px minmax(0,1fr) minmax(0,1fr)', columnGap: 1.2, rowGap: 0.9, alignItems: 'center' }}>
            <span /><Typography sx={{ fontSize: 11, color: 'text.disabled' }}>显存</Typography><Typography sx={{ fontSize: 11, color: 'text.disabled' }}>负载</Typography>
            {sample.gpus.map((g) => {
              const pct = Math.round((g.mem_used / (g.mem_total || 1)) * 100)
              return (
                <Box key={g.index} sx={{ display: 'contents' }}>
                  <Tooltip title={g.name} placement="left"><Box sx={{ minWidth: 0 }}>
                    <Typography sx={{ fontSize: 12.5, fontWeight: 700, lineHeight: 1.2 }}>GPU{g.index}</Typography>
                    {isIdle(g) && <Typography sx={{ fontSize: 11, color: 'success.main', lineHeight: 1.2 }}>空闲</Typography>}
                  </Box></Tooltip>
                  <Box><Bar v={pct} h={7} /><Typography sx={{ fontSize: 13.5, fontWeight: 700, mt: 0.2 }}>{gb(g.mem_used)} <Box component="span" sx={{ fontWeight: 400, fontSize: 12, color: 'text.secondary' }}>/ {gb(g.mem_total)} GB</Box></Typography></Box>
                  <Box><Bar v={g.util} /><Typography sx={{ fontSize: 11.5, color: 'text.secondary', mt: 0.2 }}>{g.util}% · {g.temp}°C</Typography></Box>
                </Box>
              )
            })}
          </Box>
          <TrainingSetup sample={sample} />
          {sample.os === 'windows' && <Typography sx={{ fontSize: 11.5, color: 'text.disabled', mt: 0.8 }}>Windows 主机只显示显卡占用，看不到是谁在用。</Typography>}
        </Box>
      )}
    </Box>
  )
}

// ----------------------------------------------------------------------------------- 总览页
export function GpuBoard({ aliases, connected, samples, sel, onPick, active }: { aliases: string[]; connected: Record<string, boolean>; samples: Record<string, Sample>; sel: string; onPick: (a: string) => void; active: boolean }) {
  const [refreshing, setRefreshing] = useState(false)
  useEffect(() => { if (active && sel) document.getElementById(`gpu-card-${sel}`)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }) }, [sel, active])
  // 手动刷新：采样一次，过几秒再把按钮恢复（结果走 gpu:sample 事件陆续到达）
  const refresh = () => { setRefreshing(true); api.gpu_sample_now(); setTimeout(() => setRefreshing(false), 3000) }

  const ok = aliases.filter((a) => samples[a]?.state === 'ok')
  const pending = aliases.filter((a) => connected[a] && (!samples[a] || samples[a].state === 'error'))
  const noGpu = aliases.filter((a) => samples[a]?.state === 'nogpu')
  const offline = aliases.filter((a) => !connected[a] && !samples[a])
  const idleCount = (a: string) => samples[a].gpus.filter(isIdle).length
  const shown = [...ok].sort((a, b) => idleCount(b) - idleCount(a) || a.localeCompare(b)).concat(pending)
  const all = ok.flatMap((a) => samples[a].gpus)
  const stat = (label: string, v: React.ReactNode, color?: string) => (
    <Box sx={{ px: 1.4, py: 0.6, borderRadius: 2, bgcolor: (th) => alpha(th.palette.text.primary, 0.05) }}>
      <Typography sx={{ fontSize: 11.5, color: 'text.secondary', lineHeight: 1.3 }}>{label}</Typography>
      <Typography sx={{ fontSize: 17, fontWeight: 700, lineHeight: 1.3, color }}>{v}</Typography>
    </Box>
  )
  return (
    <Box sx={{ height: '100%', overflow: 'auto', pr: 0.5 }}>
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center', mb: 1.2 }}>
        {stat('显卡', `${all.length} 张`)}
        {stat('空闲', `${all.filter(isIdle).length} 张`, 'success.main')}
        <Box sx={{ ml: 'auto', display: 'flex', alignItems: 'center', gap: 1 }}>
          {refreshing && <CircularProgress size={14} />}
          <Tooltip title="重新采样一次（不会定时刷新）"><span><IconButton size="small" disabled={refreshing || !aliases.length} onClick={refresh}><RefreshRounded sx={{ fontSize: 18 }} /></IconButton></span></Tooltip>
        </Box>
      </Box>
      {!aliases.length && <Typography color="text.secondary" sx={{ textAlign: 'center', pt: 6 }}>还没有主机</Typography>}
      <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(330px, 1fr))', gridAutoRows: '1fr', gap: 1.2, alignItems: 'stretch' }}>
        {shown.map((a) => <HostCard key={a} alias={a} sample={samples[a]} selected={a === sel} onPick={onPick} />)}
      </Box>
      {(noGpu.length > 0 || offline.length > 0) && (
        <Typography sx={{ fontSize: 12, color: 'text.disabled', mt: 1.5, lineHeight: 1.8 }}>
          {noGpu.length > 0 && <>没有 NVIDIA 显卡：{noGpu.join('、')}。</>}{noGpu.length > 0 && offline.length > 0 && ' '}{offline.length > 0 && <>未连接（不采样）：{offline.join('、')}。</>}
        </Typography>
      )}
    </Box>
  )
}
