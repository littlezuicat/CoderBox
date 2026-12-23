// 顶栏「服务器状态」：CPU、内存和每块盘用了多少。只显示，没有操作（用户定的）
import { Box, Typography } from '@mui/material'
import { useEffect } from 'react'

import { emitLocal } from '../../bridge'
import type { SysInfo } from '../../components/sysinfo-bar'

type Disk = NonNullable<SysInfo['disks']>[number]
const G = 1073741824
const num = (b: number, tb: boolean) => { const v = tb ? b / G / 1024 : b / G; return tb ? v.toFixed(v < 10 ? 1 : 0) : v >= 10 || !v ? v.toFixed(0) : v.toFixed(1) }
/** 65 / 200 GB；两边单位一样就只写一次 */
const amount = (d: { used: number; total: number }) => { const tb = d.total / G >= 1024, ub = d.used / G >= 1024; return `${num(d.used, ub)}${tb !== ub ? (ub ? ' TB' : ' GB') : ''} / ${num(d.total, tb)} ${tb ? 'TB' : 'GB'}` }
const used = (d: { used: number; total: number }) => (d.total > 0 ? Math.min(100, Math.round((d.used / d.total) * 100)) : 0)
const tone = (v: number) => (v >= 95 ? 'error.main' : v >= 85 ? 'warning.main' : 'primary.main')

/** 最满的那块盘到了要留意的程度时返回颜色，图标上点一个点。 */
export const diskAlert = (info: SysInfo | null) => { const m = Math.max(0, ...(info?.ok ? info.disks || [] : []).map(used)); return m >= 85 ? tone(m) : '' }

function Row({ name, tip, text, v, color }: { name: string; tip?: string; text: string; v: number; color: string }) {
  return (
    <Box>
      <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1, fontVariantNumeric: 'tabular-nums' }}>
        <Box title={tip} sx={{ flex: 1, minWidth: 0, fontSize: 13, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name}</Box>
        <Box sx={{ fontSize: 12, color: 'text.secondary', flexShrink: 0 }}>{text}</Box>
        <Box sx={{ minWidth: 34, textAlign: 'right', fontSize: 13, fontWeight: 600, color: color === 'primary.main' ? 'text.primary' : color }}>{v}%</Box>
      </Box>
      <Box sx={{ mt: '5px', height: 4, borderRadius: 2, bgcolor: 'action.selected', overflow: 'hidden' }}><Box sx={{ width: '100%', height: '100%', borderRadius: 2, bgcolor: color, transform: `translateX(${v - 100}%)`, transition: 'transform .4s ease' }} /></Box>
    </Box>
  )
}

export function StatusPop({ alias, info }: { alias: string; info: SysInfo | null }) {
  // 开着的时候每 4 秒读一次，关上就停
  useEffect(() => { const t = window.setInterval(() => emitLocal('sysinfo:refresh', alias), 4000); return () => window.clearInterval(t) }, [alias])
  const list = info?.ok ? info.disks || [] : [], cpu = info?.ok ? info.cpu : undefined, mem = info?.ok ? info.mem : undefined
  if (!info?.ok) return <Typography sx={{ px: 1.75, py: 1.75, textAlign: 'center', fontSize: 13, color: 'text.secondary' }}>{info ? info.error || '没读到服务器状态' : '正在读取…'}</Typography>
  const local = list.some((d) => d.kind !== 'cloud'), m = mem ? used(mem) : 0
  return (
    <Box sx={{ px: 1.75, py: 1.4, display: 'flex', flexDirection: 'column', gap: 1.25, lineHeight: 1.35 }}>
      {cpu && <Row name="CPU" tip={cpu.model} text={cpu.cores ? `${cpu.cores} ${info.family === 'windows' ? '线程' : '核'}` : ''} v={Math.min(100, Math.round(cpu.usage || 0))} color="primary.main" />}
      {mem && <Row name="内存" text={amount(mem)} v={m} color={tone(m)} />}
      {!!list.length && <Box sx={{ height: '1px', bgcolor: 'divider', my: 0.25 }} />}
      {list.map((d) => <Row key={d.kind + d.mount} name={d.kind === 'system' ? '系统盘' : d.kind === 'cloud' ? '云盘' : d.mount} tip={d.mount} text={amount(d)} v={used(d)} color={tone(used(d))} />)}
      {info.container && local && <Box sx={{ fontSize: 12, color: 'warning.main' }}>实例销毁后，云盘以外的内容会被清掉</Box>}
    </Box>
  )
}
