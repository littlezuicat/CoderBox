// 主机连通性：状态点的数据和检测节奏。真去连还是用上次结果由后端决定（py/majing/core/hostcheck.py）。
import { useEffect, useRef } from 'react'

import { api } from '../../bridge'
import { useSteadyState } from '../../components/motion'
import { useEvent } from '../../hooks'
import type { Host, PaneResult } from './shared'

export type Chk = { st: 'checking' | 'ok' | 'bad'; via?: string; ms?: number; error?: string; internal?: boolean; addr?: { host: string; port: number }; t?: number; until?: number }      // until：别人限时共享的电脑，什么时候断
const toChk = (r: any, t = Date.now() / 1000): Chk => (r.ok ? { st: 'ok', via: r.via, ms: r.ms, internal: r.internal, addr: r.addr, t, until: r.share_until } : { st: 'bad', error: r.error, t })

export function useHostCheck() {
  const [chk, setChk] = useSteadyState<Record<string, Chk>>({})
  const running = useRef(false)
  const chkRef = useRef(chk); chkRef.current = chk

  // 静默测一遍连通性（并发 4 个），保留上次结果直到新结果回来；进入页面、同步到新主机、每 45 秒都会跑，不重叠
  const checkAll = async (list: Host[]) => {
    if (running.current) return
    running.current = true
    setChk((cur) => Object.fromEntries(list.map((h) => [h.alias, cur[h.alias] && cur[h.alias].st !== 'checking' ? cur[h.alias] : ({ st: 'checking' } as Chk)])))
    const queue = [...list]
    const worker = async () => {
      for (let h = queue.shift(); h; h = queue.shift()) {
        const alias = h.alias
        const r = await api.ssh_check(alias, true)
        if (r.skipped) continue                      // 窗口缩到托盘/最小化时后端不测，保留上次结果
        setChk((c) => ({ ...c, [alias]: toChk(r) }))
      }
    }
    try { await Promise.all([worker(), worker(), worker(), worker()]) } finally { running.current = false }
  }
  // 单台主机配置变了（新增/修改）：马上自动测一次
  const checkOne = async (alias: string) => {
    setChk((c) => ({ ...c, [alias]: { st: 'checking' } }))
    const r = await api.ssh_check(alias)
    setChk((c) => ({ ...c, [alias]: toChk(r) }))
  }
  const forget = (aliases: string[]) => setChk((c) => { const x = { ...c }; for (const a of aliases) delete x[a]; return x })
  // 上次测试的结果是存在文件里的：打开就显示，不用再测；已经有结果或正在测的保持不动
  const seed = (hosts: Host[], status: Record<string, any> = {}) => setChk((cur) => {
    const x: Record<string, Chk> = {}
    for (const h of hosts) { if (cur[h.alias]) x[h.alias] = cur[h.alias]; else if (status[h.alias]) x[h.alias] = toChk(status[h.alias], status[h.alias].t) }
    return x
  })
  // 文件/命令行连接的结果直接同步到主机状态点：连不上→马上变红；连上了而之前是红的→重测这一台，恢复成绿
  const paneResult: PaneResult = (alias, ok, conn, error, addr) => {
    if (!ok) { if (conn) setChk((c) => ({ ...c, [alias]: { st: 'bad', error, t: Date.now() / 1000 } })); return }
    const cur = chkRef.current[alias]
    if (addr) setChk((c) => ({ ...c, [alias]: { st: 'ok', via: addr.via ?? c[alias]?.via, ms: c[alias]?.ms, internal: !!addr.internal, addr: { host: addr.host, port: addr.port }, t: Date.now() / 1000, until: c[alias]?.until } }))      // 文件页连上了：显示它实际用的地址
    else if (cur?.st !== 'ok' && cur?.st !== 'checking') checkOne(alias)
  }
  // 先走公网连上了、内网随后也通了：自动换成内网，状态点和地址跟着刷新
  useEvent('ssh:route', (d: any) => setChk((c) => (c[d.alias]?.st === 'ok' ? { ...c, [d.alias]: { ...c[d.alias], internal: !!d.internal, addr: d.addr, via: d.via ?? c[d.alias].via } } : c)))

  return { chk, checkAll, checkOne, forget, seed, paneResult }
}

/** 进入页面就测一遍；停留期间每 45 秒静默复测一次，从托盘叫回来时马上补测。 */
export function useCheckLoop(active: boolean | undefined, load: () => Promise<Host[] | undefined>, hosts: { current: Host[] }, checkAll: (l: Host[]) => void) {
  useEffect(() => {
    if (!active) return
    load().then((l) => { if (l) checkAll(l) })
    const again = () => { if (hosts.current.length && !document.hidden) checkAll(hosts.current) }
    const t = setInterval(again, 45000)
    document.addEventListener('visibilitychange', again)
    return () => { clearInterval(t); document.removeEventListener('visibilitychange', again) }
  }, [active])
}
