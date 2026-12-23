// 顶栏「训练」：图标外圈是进度环，点开看每个训练。只显示、只能看日志，不提供结束训练的入口（用户定的）
import LocalFireDepartmentRounded from '@mui/icons-material/LocalFireDepartmentRounded'
import { Box, Button, LinearProgress, Typography } from '@mui/material'
import { useEffect } from 'react'

import { api } from '../../bridge'
import { endClock, fmtDur, stale, trainRuns, type Sample, type TrainRun } from '../../components/gpu-board'

const pct = (f: number) => `${Math.floor(f * 1000) / 10}%`

/** 进度环画的是最快跑完的那个训练。 */
export const leading = (runs: TrainRun[]) => runs.reduce<number | null>((a, r) => (r.fraction !== null && (a === null || r.fraction > a) ? r.fraction : a), null)

export function TrainIcon({ runs, macGlass = false }: { runs: TrainRun[]; macGlass?: boolean }) {
  const f = leading(runs), R = 13.5
  const ring = macGlass ? 30 : 26
  return (
    <>
      {runs.length > 0 && (
        <Box component="svg" viewBox="0 0 30 30" aria-hidden sx={{ position: 'absolute', left: '50%', top: '50%', width: ring, height: ring, transform: 'translate(-50%, -50%) rotate(-90deg)', color: 'primary.main' }}>
          <circle cx="15" cy="15" r={R} fill="none" stroke="currentColor" strokeOpacity={0.2} strokeWidth="2.2" />
          <circle cx="15" cy="15" r={R} fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" pathLength={1} strokeDasharray="1 1" strokeDashoffset={1 - (f ?? 0)} style={{ transition: 'stroke-dashoffset .6s ease', opacity: f ? 1 : 0 }} />
        </Box>
      )}
      <LocalFireDepartmentRounded sx={{ fontSize: runs.length ? (macGlass ? '18px !important' : '16px !important') : (macGlass ? '20px !important' : undefined), color: runs.length ? 'primary.main' : undefined }} />
    </>
  )
}

const cut = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } as const

function left(r: TrainRun, now: number) {
  if (r.fraction === null) return '认不出进度'
  if (r.fraction >= 1) return '收尾中'
  if (r.eta === null || r.eta < now) return '正在估算结束时间'
  return `剩 ${r.eta - now < 60 ? '不到 1 分' : fmtDur(r.eta - now)} · ${endClock(r.eta)} 结束`
}

export function TrainingPop({ alias, sample, onLog, onCurve }: { alias: string; sample?: Sample; onLog: (r: TrainRun) => void; onCurve: (r: TrainRun) => void }) {
  useEffect(() => {
    // 刚打开时每秒读一次；面板可以一直开着，之后每 5 秒读一次，窗口藏起来时不读，免得一直占着服务器
    let t = 0
    const from = Date.now()
    const go = () => { if (!document.hidden) void api.gpu_training_now(alias); t = window.setTimeout(go, Date.now() - from < 20000 ? 1000 : 5000) }
    go()
    return () => clearTimeout(t)
  }, [alias])
  const runs = trainRuns(sample), now = Date.now() / 1000
  if (!runs.length) {
    const busy = sample?.state === 'ok' && !stale(sample) && sample.gpus.some((g) => g.util >= 10 || g.mem_used >= g.mem_total * 0.1)
    return <Typography sx={{ px: 1.75, py: 1.75, textAlign: 'center', fontSize: 13, color: 'text.secondary' }}>{!sample || stale(sample) || sample.state === 'error' ? '还没读到这台的训练' : busy ? '显卡占用中，没认出训练' : '没有在跑的训练'}</Typography>
  }
  return (
    <Box sx={{ px: 1.75, py: 1.4, display: 'flex', flexDirection: 'column', gap: 1.5, lineHeight: 1.35 }}>
      {runs.map((r) => {
        const links = ([['曲线', r.curve, onCurve], ['日志', r.log, onLog]] as const).map(([t, has, go]) => has && <Button key={t} size="small" onClick={() => go(r)} sx={{ borderRadius: 1.5, fontSize: 12, fontWeight: 600, lineHeight: '20px', py: 0, px: 0.8, minWidth: 0, '&:last-child': { mr: -0.8 } }}>{t}</Button>)
        const head = (
          <>
            <Box title={r.name} sx={{ flex: 1, minWidth: 0, fontSize: 13, fontWeight: 600, ...cut }}>{r.name}</Box>
            <Box sx={{ fontSize: 12, color: 'text.secondary', flexShrink: 0 }}>卡 {r.gpus.join('、')}</Box>
          </>
        )
        const percent = <Box sx={{ minWidth: 34, textAlign: 'right', fontSize: 13, fontWeight: 600 }}>{r.fraction === null ? '—' : pct(r.fraction)}</Box>
        const bar = <LinearProgress aria-label={`${r.run || r.name} 的进度`} variant="determinate" value={(r.fraction ?? 0) * 100} sx={{ mt: '5px', height: 4, borderRadius: 2, '& .MuiLinearProgress-bar': { borderRadius: 2 } }} />
        // 一个任务连跑几组：正在跑的那组有进度，没跑的只列名字、进度条留空。结束时间说的是当前这组，没跑的不估
        if (r.run) return (
          <Box key={r.key} sx={{ fontVariantNumeric: 'tabular-nums' }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, height: 20 }}>{head}<Box sx={{ display: 'flex', flexShrink: 0 }}>{links}</Box></Box>
            <Box sx={{ mt: '5px' }}>
              <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1 }}><Box title={r.run} sx={{ flex: 1, minWidth: 0, fontSize: 12, ...cut }}>{r.run}</Box>{percent}</Box>
              {bar}
              <Box sx={{ mt: '4px', fontSize: 12, color: 'text.secondary', ...cut }}>{left(r, now).replace(/^剩/, '本组剩')}</Box>
            </Box>
            {r.pending.length > 0 && (
              <Box role="list" aria-label="还没跑的" sx={{ mt: 1, mr: '-12px', pr: '2px', scrollbarGutter: 'stable', display: 'flex', flexDirection: 'column', gap: 1, maxHeight: 250, overflowY: 'auto' }}>
                {r.pending.map((n) => (
                  <Box key={n} role="listitem">
                    <Box title={n} sx={{ fontSize: 12, color: 'text.secondary', ...cut }}>{n}</Box>
                    <Box sx={{ mt: '4px', height: 4, borderRadius: 2, bgcolor: 'action.selected' }} />
                  </Box>
                ))}
              </Box>
            )}
          </Box>
        )
        return (
          <Box key={r.key}>
            <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1, fontVariantNumeric: 'tabular-nums' }}>{head}{percent}</Box>
            {bar}
            <Box sx={{ display: 'flex', alignItems: 'center', mt: '4px', height: 20 }}>
              <Box sx={{ flex: 1, minWidth: 0, fontSize: 12, color: 'text.secondary', fontVariantNumeric: 'tabular-nums', ...cut }}>{left(r, now)}</Box>
              {links}
            </Box>
          </Box>
        )
      })}
    </Box>
  )
}
