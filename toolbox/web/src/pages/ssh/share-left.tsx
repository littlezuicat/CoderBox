// 别人限时共享的电脑：主机卡片上还剩多久。平时按分钟走，最后五分钟变橙、按秒走；到点就重测一次，状态点马上变灰
import TimerOutlined from '@mui/icons-material/TimerOutlined'
import { Box } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

const left = (until: number) => Math.max(0, Math.ceil(until - Date.now() / 1000))
export const leftText = (until: number) => { const s = left(until); return s >= 300 ? `剩余 ${Math.ceil(s / 60)} 分钟` : `剩余 ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` }

export function ShareLeft({ until, onEnd }: { until: number; onEnd: () => void }) {
  const [, tick] = useState(0)
  const end = useRef(onEnd); end.current = onEnd
  useEffect(() => {
    if (!left(until)) return
    const t = window.setInterval(() => {
      if (left(until)) return tick((n) => n + 1)
      window.clearInterval(t); tick((n) => n + 1)
      window.setTimeout(() => end.current(), 1500)            // 对方每秒收一次，等它断干净再测
    }, 1000)
    return () => window.clearInterval(t)
  }, [until])
  const s = left(until)
  if (!s) return null
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mt: 0.5, fontSize: 12.5, lineHeight: '18px', fontWeight: 600, fontVariantNumeric: 'tabular-nums', color: s < 300 ? 'warning.main' : 'text.secondary' }}>
      <TimerOutlined sx={{ fontSize: 15 }} />{leftText(until)}
    </Box>
  )
}
