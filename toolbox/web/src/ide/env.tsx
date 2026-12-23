// 主机上的 Python 环境：在编辑器右下角切换；终端、运行脚本、代码分析都按这个选择走
import CheckRounded from '@mui/icons-material/CheckRounded'
import { Box, ButtonBase } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api, emitLocal } from '../bridge'
import { notify } from '../components/notice'
import { useEvent } from '../hooks'

export type Env = { id: string; name: string; py: string; torch: string; exe: string }
export type EnvInfo = { ok: boolean; error?: string; cur?: string; can?: boolean; envs?: Env[] }
const seen = new Map<string, EnvInfo>()                    // 上次读到的先显示，再后台刷新一遍
const busy = new Map<string, Promise<void>>()
const put = (alias: string, info: EnvInfo) => { seen.set(alias, info); emitLocal('env:info', { alias }) }

export function loadEnv(alias: string) {
  let p = busy.get(alias)
  if (!p) {
    p = api.ssh_env(alias).then((r: EnvInfo) => { if (r.ok || !seen.get(alias)?.ok) put(alias, r) }).finally(() => busy.delete(alias)) as Promise<void>
    busy.set(alias, p)
  }
  return p
}

/** on = 现在用得着才去读；fresh = 已经读过也再刷新一遍。 */
export function useEnv(alias: string, on: boolean, fresh = false) {
  const [, bump] = useState(0)
  useEvent('env:info', (d: any) => { if (d?.alias === alias) bump((v) => v + 1) })
  useEffect(() => { if (on && (fresh || !seen.get(alias)?.ok)) void loadEnv(alias) }, [alias, on, fresh])
  return seen.get(alias) || null
}
export const curEnv = (info: EnvInfo | null) => info?.envs?.find((e) => e.id === info.cur)
const short = (py: string) => py.split('.').slice(0, 2).join('.')
/** 状态栏上的写法：Python 3.10 (sr) */
export const envLabel = (e?: Env) => (e ? `${e.py ? `Python ${short(e.py)}` : '没有 Python'} (${e.name})` : '')

async function pick(alias: string, id: string) {
  const old = seen.get(alias)
  if (!old || id === old.cur) return
  put(alias, { ...old, cur: id })
  const r = await api.ssh_set_env(alias, id)
  if (!r.ok) { put(alias, { ...seen.get(alias)!, cur: old.cur }); notify(r.error || '没切换成功'); return }
  emitLocal('env:changed', { alias })                      // 已经开着的终端也换过去；正在跑程序的不动，运行脚本时不再复用它
}

/** 环境列表，点一下就选中 */
export function EnvList({ alias, info, onPicked }: { alias: string; info: EnvInfo; onPicked?: () => void }) {
  const list = useRef<HTMLDivElement>(null)
  useEffect(() => { list.current?.querySelector('[aria-checked=true]')?.scrollIntoView({ block: 'nearest' }) }, [])
  return (
    <Box ref={list} role="radiogroup" aria-label="环境" sx={{ px: 0.75, maxHeight: 286, overflow: 'hidden auto' }}>
      {(info.envs || []).map((e) => {
        const on = e.id === info.cur
        return (
          <ButtonBase key={e.id} role="radio" aria-checked={on} disabled={!info.can && !on} title={e.exe || (e.id === 'system' ? undefined : e.id)} onClick={() => { void pick(alias, e.id); onPicked?.() }}
            sx={{ width: '100%', height: 30, px: 1, borderRadius: 1.5, display: 'flex', alignItems: 'center', gap: 1, textAlign: 'left', fontFamily: 'inherit', '&:hover': { bgcolor: 'action.hover' }, '&.Mui-disabled': { opacity: 0.5 } }}>
            <Box sx={{ flex: 1, minWidth: 0, fontSize: 13, fontWeight: on ? 600 : 400, color: on ? 'primary.main' : 'text.primary', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{e.name}</Box>
            <Box sx={{ fontSize: 12, color: 'text.secondary', flexShrink: 0, fontVariantNumeric: 'tabular-nums' }}>{[e.py && `Python ${short(e.py)}`, e.torch && `Torch ${e.torch}`].filter(Boolean).join(' · ') || '没有 Python'}</Box>
            <CheckRounded sx={{ fontSize: 16, flexShrink: 0, color: 'primary.main', visibility: on ? 'visible' : 'hidden' }} />
          </ButtonBase>
        )
      })}
    </Box>
  )
}
