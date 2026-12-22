// 主机连通性：状态点的数据和检测节奏。真去连还是用上次结果由后端决定（py/majing/core/hostcheck.py）。
import { useEffect, useRef, useState } from 'react'

import { api } from '../../bridge'
import { useEvent } from '../../hooks'
import type { Host, PaneResult } from './shared'

export type Chk = { st: 'checking' | 'ok' | 'bad'; via?: string; ms?: number; error?: string; internal?: boolean; addr?: { host: string; port: number }; t?: number }
const toChk = (r: any, t = Date.now() / 1000): Chk => (r.ok ? { st: 'ok', via: r.via, ms: r.ms, internal: r.internal, addr: r.addr, t } : { st: 'bad', error: r.error, t })

export function useHostCheck() {
  const [chk, setChk] = useState<Record<string, Chk>>({})
  const [refreshing, setRefreshing] = useState(false)
  const running = useRef(false)
  const runId = useRef(0)
  const frozen = useRef<string[] | null>(null)                // 手动刷新期间冻住的列表顺序
  const order = useRef<string[]>([])                          // 列表当前显示的顺序（渲染时由页面写进来）
  const chkRef = useRef(chk); chkRef.current = chk

  // 全量测一遍连通性（并发 4 个）；进入页面、增删改主机、点刷新时都会跑
  const checkAll = async (list: Host[], silent = false) => {
    if (silent && running.current) return           // 后台复测不重叠；手动点刷新则直接接管（旧的那一轮发现被顶替就自己退出）
    const id = ++runId.current
    running.current = true
    if (!silent) { setRefreshing(true); frozen.current = [...order.current] }      // 手动刷新：全部转圈，但列表顺序先冻住，别乱跳
    setChk((cur) => Object.fromEntries(list.map((h) => [h.alias, silent && cur[h.alias] && cur[h.alias].st !== 'checking' ? cur[h.alias] : ({ st: 'checking' } as Chk)])))      // 静默复测保留上次结果，只有手动刷新才全部转圈
    const queue = [...list]
    const worker = async () => {
      for (let h = queue.shift(); h && id === runId.current; h = queue.shift()) {
        const alias = h.alias
        const r = await api.ssh_check(alias, silent)
        if (r.skipped) continue                      // 窗口缩到托盘/最小化时后端不测，保留上次结果
        setChk((c) => ({ ...c, [alias]: toChk(r) }))
      }
    }
    try { await Promise.all([worker(), worker(), worker(), worker()]) } finally {
      if (id === runId.current) { running.current = false; setRefreshing(false); frozen.current = null }      // 被新的一轮顶替了，收尾交给新的那轮
    }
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
    if (addr) setChk((c) => ({ ...c, [alias]: { st: 'ok', via: addr.via ?? c[alias]?.via, ms: c[alias]?.ms, internal: !!addr.internal, addr: { host: addr.host, port: addr.port }, t: Date.now() / 1000 } }))      // 文件页连上了：显示它实际用的地址
    else if (cur?.st !== 'ok' && cur?.st !== 'checking') checkOne(alias)
  }
  // 先走公网连上了、内网随后也通了：自动换成内网，状态点和地址跟着刷新
  useEvent('ssh:route', (d: any) => setChk((c) => (c[d.alias]?.st === 'ok' ? { ...c, [d.alias]: { ...c[d.alias], internal: !!d.internal, addr: d.addr, via: d.via ?? c[d.alias].via } } : c)))

  return { chk, refreshing, setRefreshing, frozen, order, checkAll, checkOne, forget, seed, paneResult }
}

/** 进入页面就测一遍；停留期间每 45 秒静默复测一次，从托盘叫回来时马上补测。 */
export function useCheckLoop(active: boolean | undefined, load: () => Promise<Host[] | undefined>, hosts: { current: Host[] }, checkAll: (l: Host[], silent?: boolean) => void) {
  useEffect(() => {
    if (!active) return
    load().then((l) => { if (l) checkAll(l, true) })
    const again = () => { if (hosts.current.length && !document.hidden) checkAll(hosts.current, true) }
    const t = setInterval(again, 45000)
    document.addEventListener('visibilitychange', again)
    return () => { clearInterval(t); document.removeEventListener('visibilitychange', again) }
  }, [active])
}
