// 顶栏「硬盘」：每块盘用了多少。只显示，没有操作（用户定的）
import { Box, Typography } from '@mui/material'

import type { SysInfo } from '../../components/sysinfo-bar'

type Disk = NonNullable<SysInfo['disks']>[number]
const size = (b: number) => { const g = b / 1073741824; return g >= 1024 ? `${(g / 1024).toFixed(1)} TB` : `${g >= 10 ? g.toFixed(0) : g.toFixed(1)} GB` }
const used = (d: Disk) => (d.total > 0 ? Math.min(100, Math.round((d.used / d.total) * 100)) : 0)
const tone = (v: number) => (v >= 95 ? 'error.main' : v >= 85 ? 'warning.main' : 'primary.main')

/** 最满的那块盘到了要留意的程度时返回颜色，图标上点一个点。 */
export const diskAlert = (info: SysInfo | null) => { const m = Math.max(0, ...(info?.ok ? info.disks || [] : []).map(used)); return m >= 85 ? tone(m) : '' }

export function DiskPop({ info }: { info: SysInfo | null }) {
  const list = info?.ok ? info.disks || [] : []
  if (!list.length) return <Typography sx={{ px: 2, py: 2.4, textAlign: 'center', fontSize: 13.5, color: 'text.secondary' }}>{info && !info.ok ? info.error || '没读到硬盘' : '正在读取…'}</Typography>
  const local = list.filter((d) => d.kind !== 'cloud').length > 0
  return (
    <Box sx={{ px: 1.9, py: 1 }}>
      {list.map((d) => {
        const v = used(d), name = d.kind === 'system' ? '系统盘' : d.kind === 'cloud' ? '云盘' : d.mount
        return (
          <Box key={d.kind + d.mount} sx={{ py: 0.9 }}>
            <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1 }}>
              <Typography noWrap title={d.mount} sx={{ flex: 1, minWidth: 0, fontSize: 13.5, fontWeight: 700 }}>{name}</Typography>
              <Typography sx={{ fontSize: 12.5, color: 'text.secondary', flexShrink: 0, fontVariantNumeric: 'tabular-nums' }}>{size(d.used)} / {size(d.total)}</Typography>
            </Box>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.2, mt: 0.6 }}>
              <Box sx={{ flex: 1, height: 6, borderRadius: 3, bgcolor: 'action.selected', overflow: 'hidden' }}><Box sx={{ width: `${v}%`, height: '100%', borderRadius: 3, bgcolor: tone(v) }} /></Box>
              <Typography sx={{ minWidth: 36, textAlign: 'right', fontSize: 13.5, fontWeight: 700, color: v >= 85 ? tone(v) : 'text.primary', fontVariantNumeric: 'tabular-nums' }}>{v}%</Typography>
            </Box>
          </Box>
        )
      })}
      {info?.container && local && <Typography sx={{ fontSize: 12.5, color: 'warning.main', pt: 0.4, pb: 0.6 }}>实例销毁后，云盘以外的内容会被清掉</Typography>}
    </Box>
  )
}
