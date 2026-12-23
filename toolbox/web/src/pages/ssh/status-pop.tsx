// 顶栏「硬盘」：每块盘用了多少。只显示，没有操作（用户定的）
import { Box, Typography } from '@mui/material'

import type { SysInfo } from '../../components/sysinfo-bar'

type Disk = NonNullable<SysInfo['disks']>[number]
const G = 1073741824
const num = (b: number, tb: boolean) => { const v = tb ? b / G / 1024 : b / G; return tb ? v.toFixed(v < 10 ? 1 : 0) : v >= 10 || !v ? v.toFixed(0) : v.toFixed(1) }
/** 65 / 200 GB；两边单位一样就只写一次 */
const amount = (d: Disk) => { const tb = d.total / G >= 1024, ub = d.used / G >= 1024; return `${num(d.used, ub)}${tb !== ub ? (ub ? ' TB' : ' GB') : ''} / ${num(d.total, tb)} ${tb ? 'TB' : 'GB'}` }
const used = (d: Disk) => (d.total > 0 ? Math.min(100, Math.round((d.used / d.total) * 100)) : 0)
const tone = (v: number) => (v >= 95 ? 'error.main' : v >= 85 ? 'warning.main' : 'primary.main')

/** 最满的那块盘到了要留意的程度时返回颜色，图标上点一个点。 */
export const diskAlert = (info: SysInfo | null) => { const m = Math.max(0, ...(info?.ok ? info.disks || [] : []).map(used)); return m >= 85 ? tone(m) : '' }

export function DiskPop({ info }: { info: SysInfo | null }) {
  const list = info?.ok ? info.disks || [] : []
  if (!list.length) return <Typography sx={{ px: 1.75, py: 1.75, textAlign: 'center', fontSize: 13, color: 'text.secondary' }}>{info && !info.ok ? info.error || '没读到硬盘' : '正在读取…'}</Typography>
  const local = list.filter((d) => d.kind !== 'cloud').length > 0
  return (
    <Box sx={{ px: 1.75, py: 1.4, display: 'flex', flexDirection: 'column', gap: 1.25, lineHeight: 1.35 }}>
      {list.map((d) => {
        const v = used(d), name = d.kind === 'system' ? '系统盘' : d.kind === 'cloud' ? '云盘' : d.mount
        return (
          <Box key={d.kind + d.mount}>
            <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1, fontVariantNumeric: 'tabular-nums' }}>
              <Box title={d.mount} sx={{ flex: 1, minWidth: 0, fontSize: 13, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name}</Box>
              <Box sx={{ fontSize: 12, color: 'text.secondary', flexShrink: 0 }}>{amount(d)}</Box>
              <Box sx={{ minWidth: 34, textAlign: 'right', fontSize: 13, fontWeight: 600, color: v >= 85 ? tone(v) : 'text.primary' }}>{v}%</Box>
            </Box>
            <Box sx={{ mt: '5px', height: 4, borderRadius: 2, bgcolor: 'action.selected', overflow: 'hidden' }}><Box sx={{ width: `${v}%`, height: '100%', borderRadius: 2, bgcolor: tone(v) }} /></Box>
          </Box>
        )
      })}
      {info?.container && local && <Box sx={{ fontSize: 12, color: 'warning.main' }}>实例销毁后，云盘以外的内容会被清掉</Box>}
    </Box>
  )
}
