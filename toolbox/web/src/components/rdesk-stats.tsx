// 远程桌面的实时串流数据：小仓库、统计条、悬停浮窗里的指标
import { Box } from '@mui/material'
import { useSyncExternalStore } from 'react'

export type StreamStats = {
  res: string
  codec: string
  fps: number
  low1Fps: number | null
  latencyMs: number | null
  dropPct: number
  bitrateMbps: number
  elapsedSec: number
}

function formatDurationHms(sec: number): string {
  const s = Math.max(0, Math.floor(sec))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const r = s % 60
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`
}

// 内网直连实时串流数据条（仅在内网直连模式下展示：分辨率/编码 | 帧率 & 1%低帧 | 串流延迟/丢帧数/码率 | 连接时长）
// 实时串流数据单独放一个小仓库：每 0.5 秒刷新一次，只让订阅它的统计条重绘。
// 以前放在主机页 / 远控面板的 state 里，每次刷新整页重渲染 50～90 ms，期间解码好的画面出不来（延迟尖峰）。
const deskStatsMap = new Map<string, StreamStats>()
const deskStatsSubs = new Set<() => void>()
export function publishDeskStats(key: string, st: StreamStats | null) {
  if (st) deskStatsMap.set(key, st)
  else if (deskStatsMap.has(key)) deskStatsMap.delete(key)
  else return
  deskStatsSubs.forEach((f) => f())
}
const subscribeDeskStats = (f: () => void) => { deskStatsSubs.add(f); return () => { deskStatsSubs.delete(f) } }

export function LiveStreamStatsBar({ statsKey, darkSurface = false, compact = false }: { statsKey: string; darkSurface?: boolean; compact?: boolean }) {
  const st = useSyncExternalStore(subscribeDeskStats, () => deskStatsMap.get(statsKey) ?? null)
  return st ? <StreamStatsBar stats={st} darkSurface={darkSurface} compact={compact} /> : null
}

// 供顶栏 (i) 悬停浮窗复用的实时串流指标块：仅在鼠标悬停展开 Tooltip 时才挂载订阅，平时零重渲染
export function LiveStreamStatsTooltip({ statsKey }: { statsKey: string }) {
  const st = useSyncExternalStore(subscribeDeskStats, () => deskStatsMap.get(statsKey) ?? null)
  if (!st) return null
  const bitrateText = st.bitrateMbps >= 0.05
    ? `${st.bitrateMbps.toFixed(1)} Mbps`
    : st.bitrateMbps > 0
      ? `${Math.round(st.bitrateMbps * 1000)} Kbps`
      : '0.0 Mbps'
  return (
    <Box sx={{ mt: 0.7, pt: 0.7, borderTop: '1px solid rgba(255,255,255,0.16)', fontSize: 12, lineHeight: 1.7, fontVariantNumeric: 'tabular-nums' }}>
      <Box sx={{ whiteSpace: 'pre' }}>{`画面  ${st.res || '--'}${st.codec ? ` · ${st.codec}` : ''}`}</Box>
      <Box sx={{ whiteSpace: 'pre' }}>{`帧率  ${st.fps} fps${st.low1Fps !== null ? ` · 1% 低帧 ${st.low1Fps} fps` : ''}`}</Box>
      <Box sx={{ whiteSpace: 'pre' }}>{`延迟  ${st.latencyMs !== null ? `${st.latencyMs} ms` : '--'} · 丢帧 ${st.dropPct.toFixed(1)}% · 码率 ${bitrateText}`}</Box>
      <Box sx={{ whiteSpace: 'pre' }}>{`时长  ${formatDurationHms(st.elapsedSec)}`}</Box>
    </Box>
  )
}

export function StreamStatsBar({ stats, darkSurface = false, compact = false }: { stats: StreamStats; darkSurface?: boolean; compact?: boolean }) {
  const mono = {
    fontFamily: 'Consolas, "JetBrains Mono", ui-monospace, monospace',
    fontVariantNumeric: 'tabular-nums',
  } as const
  const labelColor = darkSurface ? 'rgba(226, 232, 240, 0.62)' : 'rgba(51, 65, 85, 0.65)'
  const valColor = darkSurface ? '#f8fafc' : '#0f172a'
  const unitColor = darkSurface ? 'rgba(226, 232, 240, 0.72)' : 'rgba(51, 65, 85, 0.72)'
  const divColor = darkSurface ? 'rgba(255, 255, 255, 0.16)' : 'rgba(15, 23, 42, 0.13)'
  const dropColor = stats.dropPct >= 1 ? (darkSurface ? '#fbbf24' : '#d97706') : valColor
  const latColor = stats.latencyMs !== null && stats.latencyMs >= 40 ? (darkSurface ? '#fbbf24' : '#d97706') : valColor
  const bitrateText = stats.bitrateMbps >= 0.05
    ? `${stats.bitrateMbps.toFixed(1)}`
    : stats.bitrateMbps > 0
      ? `${Math.round(stats.bitrateMbps * 1000)}`
      : '0.0'
  const bitrateUnit = stats.bitrateMbps > 0 && stats.bitrateMbps < 0.05 ? 'Kbps' : 'Mbps'
  const sep = <Box component="span" sx={{ width: '1px', height: 11, bgcolor: divColor, mx: compact ? 0.55 : 0.75, flexShrink: 0 }} />

  return (
    <Box
      sx={{
        display: 'inline-flex',
        alignItems: 'center',
        minWidth: 0,
        overflow: 'hidden',
        whiteSpace: 'nowrap',
        px: compact ? 0.9 : 1.15,
        py: compact ? 0.25 : 0.35,
        borderRadius: 999,
        bgcolor: darkSurface ? 'rgba(15, 23, 42, 0.72)' : 'rgba(15, 23, 42, 0.045)',
        border: '1px solid',
        borderColor: darkSurface ? 'rgba(255, 255, 255, 0.12)' : 'rgba(15, 23, 42, 0.08)',
        fontSize: compact ? 11 : 11.5,
        lineHeight: 1.2,
        userSelect: 'none',
        flexShrink: 1,
      }}
    >
      <Box component="span" sx={{ ...mono, fontWeight: 700, color: valColor }}>
        {stats.res || '--'}
      </Box>
      {stats.codec && (
        <Box component="span" sx={{ ...mono, fontWeight: 700, color: valColor, ml: 0.7 }}>
          {stats.codec}
        </Box>
      )}
      {sep}
      <Box component="span" sx={{ color: labelColor, mr: 0.45 }}>帧率</Box>
      <Box component="span" sx={{ ...mono, fontWeight: 700, color: valColor }}>{stats.fps}</Box>
      <Box component="span" sx={{ ...mono, fontSize: 10.5, color: unitColor, ml: 0.25 }}>fps</Box>
      <Box component="span" sx={{ color: labelColor, ml: 0.85, mr: 0.45 }}>1% 低帧</Box>
      <Box component="span" sx={{ ...mono, fontWeight: 700, color: valColor }}>{stats.low1Fps !== null ? stats.low1Fps : '--'}</Box>
      {stats.low1Fps !== null && <Box component="span" sx={{ ...mono, fontSize: 10.5, color: unitColor, ml: 0.25 }}>fps</Box>}
      {sep}
      <Box component="span" sx={{ color: labelColor, mr: 0.45 }}>串流延迟</Box>
      <Box component="span" sx={{ ...mono, fontWeight: 700, color: latColor }}>{stats.latencyMs !== null ? stats.latencyMs : '--'}</Box>
      {stats.latencyMs !== null && <Box component="span" sx={{ ...mono, fontSize: 10.5, color: unitColor, ml: 0.25 }}>ms</Box>}
      <Box component="span" sx={{ color: labelColor, ml: 0.85, mr: 0.45 }}>丢帧数</Box>
      <Box component="span" sx={{ ...mono, fontWeight: 700, color: dropColor }}>{stats.dropPct.toFixed(1)}%</Box>
      <Box component="span" sx={{ color: labelColor, ml: 0.85, mr: 0.45 }}>码率</Box>
      <Box component="span" sx={{ ...mono, fontWeight: 700, color: valColor }}>{bitrateText}</Box>
      <Box component="span" sx={{ ...mono, fontSize: 10.5, color: unitColor, ml: 0.25 }}>{bitrateUnit}</Box>
      {sep}
      <Box component="span" sx={{ ...mono, fontWeight: 600, color: valColor }}>
        {formatDurationHms(stats.elapsedSec)}
      </Box>
    </Box>
  )
}
