// 顶栏「环境」：新终端进哪个 conda 环境（可切换，只影响之后新开的终端），以及哪些工具装了、哪些没装（只显示）
import { Box, Typography } from '@mui/material'

import { EnvList, useEnv } from '../../ide/env'

/** 三层叠起来的方块 */
export const EnvIcon = () => (
  <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 3.200 3.500 7.600 12 12l8.500-4.400zM3.500 12.100 12 16.500l8.500-4.400M3.500 16.500 12 20.900l8.500-4.400" />
  </svg>
)

const Title = ({ children }: { children: string }) => <Box sx={{ px: 1.75, fontSize: 12, color: 'text.secondary' }}>{children}</Box>

export function EnvPop({ alias }: { alias: string }) {
  const info = useEnv(alias, true, true)
  if (!info?.ok) return <Typography sx={{ px: 1.75, py: 1.75, textAlign: 'center', fontSize: 13, color: 'text.secondary' }}>{info ? info.error || '没读到环境信息' : '正在读取…'}</Typography>
  const tools = info.tools || []
  return (
    <Box sx={{ py: 1.25, lineHeight: 1.35 }}>
      <Title>新终端的环境</Title>
      <EnvList alias={alias} info={info} label="新终端的环境" />
      <Box sx={{ height: '1px', bgcolor: 'divider', mx: 1.75, mt: 0.9, mb: 1.1 }} />
      <Title>工具</Title>
      <Box sx={{ mt: 0.6, px: 1.75, display: 'grid', gridTemplateColumns: '1fr 1fr', columnGap: 2.5, rowGap: '7px', fontSize: 13 }}>
        {[...tools.filter((t) => t.on), ...tools.filter((t) => !t.on)].map((t) => (
          <Box key={t.id} sx={{ display: 'flex', alignItems: 'baseline', gap: 1, minWidth: 0, color: t.on ? 'text.primary' : 'text.disabled' }}>
            <Box sx={{ flex: 1, whiteSpace: 'nowrap' }}>{t.name}</Box>
            <Box title={t.ver || undefined} sx={{ minWidth: 0, fontSize: 12, color: t.on ? 'text.secondary' : 'inherit', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>{t.on ? t.ver || '已装' : '没装'}</Box>
          </Box>
        ))}
      </Box>
    </Box>
  )
}
