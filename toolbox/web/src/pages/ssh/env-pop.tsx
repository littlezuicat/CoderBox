// 顶栏「环境」：新终端进哪个 conda 环境（可切换，只影响之后新开的终端），以及哪些工具装了、哪些没装（只显示）
import CheckRounded from '@mui/icons-material/CheckRounded'
import { Box, ButtonBase, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../../bridge'
import { notify } from '../../components/notice'

type Info = { ok: boolean; error?: string; cur?: string; can?: boolean; envs?: { id: string; name: string; py: string; torch: string }[]; tools?: { id: string; name: string; on: boolean; ver: string }[] }
const seen = new Map<string, Info>()      // 上次读到的先显示，再后台刷新一遍

/** 三层叠起来的方块 */
export const EnvIcon = () => (
  <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 3.200 3.500 7.600 12 12l8.500-4.400zM3.500 12.100 12 16.500l8.500-4.400M3.500 16.500 12 20.900l8.500-4.400" />
  </svg>
)

const Title = ({ children }: { children: string }) => <Box sx={{ px: 1.75, fontSize: 12, color: 'text.secondary' }}>{children}</Box>

export function EnvPop({ alias }: { alias: string }) {
  const [info, setInfo] = useState<Info | null>(seen.get(alias) || null)
  const list = useRef<HTMLDivElement>(null)
  const ready = !!info?.ok
  useEffect(() => {
    let on = true
    void api.ssh_env(alias).then((r: Info) => { if (r.ok) seen.set(alias, r); if (on && (r.ok || !seen.has(alias))) setInfo(r) })
    return () => { on = false }
  }, [alias])
  useEffect(() => { if (ready) list.current?.querySelector('[aria-checked=true]')?.scrollIntoView({ block: 'nearest' }) }, [ready])

  if (!info?.ok) return <Typography sx={{ px: 1.75, py: 1.75, textAlign: 'center', fontSize: 13, color: 'text.secondary' }}>{info ? info.error || '没读到环境信息' : '正在读取…'}</Typography>
  const pick = async (id: string) => {
    if (id === info.cur) return
    const put = (cur?: string) => setInfo((i) => { const n = { ...i!, cur }; seen.set(alias, n); return n })
    put(id)
    const r = await api.ssh_set_env(alias, id)
    if (!r.ok) { put(info.cur); notify(r.error || '没切换成功') }
  }
  const envs = info.envs || [], tools = info.tools || []
  return (
    <Box sx={{ py: 1.25, lineHeight: 1.35 }}>
      <Title>新终端的环境</Title>
      <Box ref={list} role="radiogroup" aria-label="新终端的环境" sx={{ mt: 0.4, px: 0.75, maxHeight: 226, overflow: 'hidden auto' }}>
        {envs.map((e) => {
          const on = e.id === info.cur
          return (
            <ButtonBase key={e.id} role="radio" aria-checked={on} disabled={!info.can && !on} title={e.id === 'system' ? undefined : e.id} onClick={() => void pick(e.id)}
              sx={{ width: '100%', height: 30, px: 1, borderRadius: 1.5, display: 'flex', alignItems: 'center', gap: 1, textAlign: 'left', fontFamily: 'inherit', '&:hover': { bgcolor: 'action.hover' }, '&.Mui-disabled': { opacity: 0.5 } }}>
              <Box sx={{ flex: 1, minWidth: 0, fontSize: 13, fontWeight: on ? 600 : 400, color: on ? 'primary.main' : 'text.primary', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{e.name}</Box>
              <Box sx={{ fontSize: 12, color: 'text.secondary', flexShrink: 0, fontVariantNumeric: 'tabular-nums' }}>{[e.py && `Python ${e.py.split('.').slice(0, 2).join('.')}`, e.torch && `Torch ${e.torch}`].filter(Boolean).join(' · ') || '没有 Python'}</Box>
              <CheckRounded sx={{ fontSize: 16, flexShrink: 0, color: 'primary.main', visibility: on ? 'visible' : 'hidden' }} />
            </ButtonBase>
          )
        })}
      </Box>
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
