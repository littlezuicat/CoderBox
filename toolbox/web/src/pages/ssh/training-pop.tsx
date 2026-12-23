// 顶栏「训练」：图标外圈是进度环，点开看每个训练。只显示、只能看日志，不提供结束训练的入口（用户定的）
import ArticleOutlined from '@mui/icons-material/ArticleOutlined'
import LocalFireDepartmentRounded from '@mui/icons-material/LocalFireDepartmentRounded'
import { Box, Button, LinearProgress, Typography } from '@mui/material'
import { useEffect } from 'react'

import { api } from '../../bridge'
import { fmtDur, stale, trainRuns, type Sample, type TrainRun } from '../../components/gpu-board'

const pct = (f: number) => `${Math.floor(f * 1000) / 10}%`

/** 进度环画的是最快跑完的那个训练。 */
export const leading = (runs: TrainRun[]) => runs.reduce<number | null>((a, r) => (r.fraction !== null && (a === null || r.fraction > a) ? r.fraction : a), null)

export function TrainIcon({ runs }: { runs: TrainRun[] }) {
  const f = leading(runs), R = 13.5
  return (
    <>
      {runs.length > 0 && (
        <Box component="svg" viewBox="0 0 30 30" aria-hidden sx={{ position: 'absolute', inset: 0, width: '100%', height: '100%', transform: 'rotate(-90deg)', color: 'primary.main' }}>
          <circle cx="15" cy="15" r={R} fill="none" stroke="currentColor" strokeOpacity={0.2} strokeWidth="2.2" />
          <circle cx="15" cy="15" r={R} fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" pathLength={1} strokeDasharray="1 1" strokeDashoffset={1 - (f ?? 0)} style={{ transition: 'stroke-dashoffset .6s ease', opacity: f ? 1 : 0 }} />
        </Box>
      )}
      <LocalFireDepartmentRounded sx={{ fontSize: runs.length ? '17px !important' : undefined, color: runs.length ? 'primary.main' : undefined }} />
    </>
  )
}

function left(r: TrainRun, now: number) {
  if (r.fraction === null) return '认不出进度'
  if (r.fraction >= 1) return '收尾中'
  if (r.eta === null || r.eta < now) return '正在估算结束时间'
  const end = new Date(r.eta * 1000), days = Math.round((new Date(end).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 86400000)
  const hm = end.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
  return `剩 ${r.eta - now < 60 ? '不到 1 分' : fmtDur(r.eta - now)} · ${days === 0 ? '今天' : days === 1 ? '明天' : `${end.getMonth() + 1} 月 ${end.getDate()} 日`} ${hm} 结束`
}

export function TrainingPop({ alias, sample, onLog }: { alias: string; sample?: Sample; onLog: (r: TrainRun) => void }) {
  useEffect(() => {
    const go = () => { void api.gpu_training_now(alias) }
    go()
    const t = setInterval(go, 1000)
    return () => clearInterval(t)
  }, [alias])
  const runs = trainRuns(sample), now = Date.now() / 1000
  if (!runs.length) {
    const busy = sample?.state === 'ok' && !stale(sample) && sample.gpus.some((g) => g.util >= 10 || g.mem_used >= g.mem_total * 0.1)
    return <Typography sx={{ px: 2, py: 2.4, textAlign: 'center', fontSize: 13.5, color: 'text.secondary' }}>{!sample || stale(sample) || sample.state === 'error' ? '还没读到这台的训练' : busy ? '显卡占用中，没认出训练' : '没有在跑的训练'}</Typography>
  }
  return (
    <Box sx={{ px: 1.9, py: 0.6 }}>
      {runs.map((r, i) => (
        <Box key={r.key} sx={{ py: 1.3, borderTop: i ? 1 : 0, borderColor: 'divider' }}>
          <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1 }}>
            <Typography noWrap title={r.name} sx={{ flex: 1, minWidth: 0, fontSize: 14, fontWeight: 700 }}>{r.name}</Typography>
            <Typography sx={{ fontSize: 12.5, color: 'text.secondary', flexShrink: 0 }}>卡 {r.gpus.join('、')}</Typography>
          </Box>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.2, mt: 0.7 }}>
            <LinearProgress aria-label={`${r.name} 的进度`} variant="determinate" value={(r.fraction ?? 0) * 100} sx={{ flex: 1, height: 6, borderRadius: 3, '& .MuiLinearProgress-bar': { borderRadius: 3 } }} />
            <Typography sx={{ minWidth: 44, textAlign: 'right', fontSize: 14, fontWeight: 700, fontVariantNumeric: 'tabular-nums' }}>{r.fraction === null ? '—' : pct(r.fraction)}</Typography>
          </Box>
          <Box sx={{ display: 'flex', alignItems: 'center', mt: 0.5, minHeight: 28 }}>
            <Typography noWrap sx={{ flex: 1, minWidth: 0, fontSize: 12.5, color: 'text.secondary', fontVariantNumeric: 'tabular-nums' }}>{left(r, now)}</Typography>
            {r.log && <Button size="small" startIcon={<ArticleOutlined />} onClick={() => onLog(r)} sx={{ borderRadius: 2, fontWeight: 700, py: 0.2, mr: -0.8, minWidth: 0 }}>日志</Button>}
          </Box>
        </Box>
      ))}
    </Box>
  )
}
