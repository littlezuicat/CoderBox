// 主机的系统信息：感叹号里是 SSH 地址和系统、CPU 型号；CPU / 内存 / 硬盘的占用在顶栏的「服务器状态」里（pages/ssh/status-pop.tsx）。
// 结果会缓存（切走再切回来不用重新读）；超过 5 分钟才在打开时后台刷新一次，也可以手动点刷新。
import InfoOutlined from '@mui/icons-material/InfoOutlined'
import { Box, Tooltip } from '@mui/material'
import { useEffect, useRef } from 'react'

import { api } from '../bridge'
import { useEvent } from '../hooks'

export type SysInfo = {
  ok: boolean; error?: string; alias?: string; family?: 'linux' | 'windows' | 'macos'; name?: string; arch?: string; at?: number
  hasDesktop?: boolean
  cpu?: { model: string; cores: number; usage: number }
  mem?: { total: number; used: number }
  container?: boolean; gpus?: number
  disks?: { kind: 'system' | 'mount' | 'cloud'; mount: string; total: number; used: number; nominal?: boolean }[]      // system 系统盘；mount 挂载盘（本地盘、/data0 这类）；cloud 云盘
  cloudPath?: string                       // 云盘的挂载目录（有就默认打开它）
}

const FRESH_MS = 5 * 60 * 1000                       // 缓存超过这么久，打开主机时后台刷新一次

const hm = (t: number) => new Date(t).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })

// ---- 缓存：内存里一份，同时存到 localStorage（重启应用也还在）
const memCache = new Map<string, SysInfo>()
const KEY = (alias: string) => `sysinfo:${alias}`
function readCache(alias: string): SysInfo | null {
  const m = memCache.get(alias)
  if (m) return m.ok && (!m.disks || typeof m.hasDesktop !== 'boolean') ? null : m
  try {
    const raw = localStorage.getItem(KEY(alias))
    if (!raw) return null
    const v = JSON.parse(raw) as SysInfo
    if (v.ok && (!v.disks || typeof v.hasDesktop !== 'boolean')) return null            // 旧版缓存里没有分盘或桌面检测信息
    const withAlias = v.alias ? v : { ...v, alias }
    memCache.set(alias, withAlias)
    return withAlias
  } catch { return null }
}
function writeCache(alias: string, info: SysInfo) {
  memCache.set(alias, info)
  try { localStorage.setItem(KEY(alias), JSON.stringify(info)) } catch { /* 存不下就只留内存里 */ }
}

// 悬停提示：一行一行的文字
const CopyLines = ({ lines }: { lines: string[] }) => <Box sx={{ fontSize: 12, lineHeight: 1.7 }}>{lines.map((l, i) => <Box key={i} sx={{ whiteSpace: 'pre' }}>{l}</Box>)}</Box>

// 感叹号：悬停看 SSH 连接信息和系统信息（系统、架构、CPU 型号、更新时间），可选附带远控实时串流数据
export function SysInfoBadge({ info, addr, extra, placement = 'bottom-start' }: { info: SysInfo | null; addr: string; extra?: React.ReactNode; placement?: 'bottom-start' | 'bottom' | 'bottom-end' }) {
  const lines = addr ? [`SSH  ${addr}`] : []
  if (info?.ok && info.name) {
    lines.push(`系统  ${info.name}${info.arch ? ` · ${info.arch}` : ''}`)
    if (info.cpu?.model) lines.push(`CPU  ${info.cpu.model}`)
    if (info.at) lines.push(`更新于 ${hm(info.at)}`)
  }
  return (
    <Tooltip title={<><CopyLines lines={lines} />{extra}</>} placement={placement} slotProps={{ tooltip: { sx: { maxWidth: 'none' } } }}>
      <InfoOutlined sx={{ fontSize: 15, color: 'text.disabled', cursor: 'default', flexShrink: 0 }} />
    </Tooltip>
  )
}

export default function SysInfoBar({ alias, connected, setInfo }: { alias: string; connected: boolean; info?: SysInfo | null; setInfo: (i: SysInfo | null) => void; hidden?: boolean }) {
  const busy = useRef('')
  const aliasRef = useRef(alias)
  aliasRef.current = alias

  // 手动刷新，或者需要时后台刷新。结果只在还停在这台主机上时才显示，但都会写进缓存
  const load = () => {
    if (!connected || busy.current === alias) return
    const cur = alias
    busy.current = cur
    api.ssh_sysinfo(cur)
      .then((r: SysInfo) => {
        if (r?.ok) {
          const e = { ...r, alias: cur, at: Date.now() }
          writeCache(cur, e)
          if (aliasRef.current === cur) setInfo(e)
        } else if (aliasRef.current === cur && !readCache(cur)?.ok) {
          setInfo(r)                                   // 没有旧数据时才显示错误；有旧数据就保留旧的
        }
      })
      .catch((e: any) => { if (aliasRef.current === cur && !readCache(cur)?.ok) setInfo({ ok: false, error: String(e) }) })
      .finally(() => { if (busy.current === cur) busy.current = '' })
  }

  useEvent('sysinfo:refresh', (a: string) => { if (a === alias) load() })          // 点开「服务器状态」时读最新的

  // 换主机：先用缓存顶上；缓存没有或超过 5 分钟，才在后台读一次
  useEffect(() => {
    const c = readCache(alias)
    setInfo(c ?? null)
    if (!connected) return
    if (!c || !c.at || Date.now() - c.at > FRESH_MS) load()
  }, [alias, connected])

  return null          // 只负责读取和缓存
}
