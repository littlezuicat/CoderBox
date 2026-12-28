// 内嵌远程桌面：每台主机的会话、显示/全屏/重连状态，以及打开、恢复、关闭
import { useRef, useState } from 'react'

import { api } from '../../bridge'
import { notify } from '../../components/notice'
import { publishDeskStats } from '../../components/rdesk-stats'
import type { EmbeddedDesktopSession } from '../../components/remote-desktop-pane'
import { useEvent } from '../../hooks'
import type { Host } from './shared'

// 远程桌面用独立窗口打开（false = 内嵌在主窗口右侧，2026-12-15 用户要求改回内嵌）
const RD_POPUP_WINDOW = false

export type RdSetup = { alias: string; installed: boolean; platform?: string }

export function useDesktop(hostsRef: { current: Host[] }, sel: string) {
  const [rdBusy, setRdBusy] = useState<Record<string, boolean>>({})        // 正在拉起内置远程桌面的主机
  const [rdProg, setRdProg] = useState<Record<string, { pct: number; text: string }>>({})   // 拉起远程桌面的实时进度
  const [deskSessions, setDeskSessions] = useState<Record<string, EmbeddedDesktopSession>>({})   // 内嵌远程桌面会话（仅非独立窗口兜底）
  const [deskPopWins, setDeskPopWins] = useState<Record<string, boolean>>({})                      // 已在独立原生窗口打开远程桌面的主机
  const [deskView, setDeskView] = useState<Record<string, boolean>>({})                          // 当前主机右侧红框是否显示远程桌面
  const [deskClosing, setDeskClosing] = useState<Record<string, boolean>>({})                    // 主动关闭远控时的过渡退场动画态
  const [deskReconn, setDeskReconn] = useState<Record<string, { active: boolean; remainingSec: number; attempt: number }>>({})
  const [deskFs, setDeskFs] = useState<string>('')                                               // 当前处于全屏远控的主机别名
  const [noDesk, setNoDesk] = useState<Record<string, boolean>>({})                              // 试过、确实没有图形桌面的主机
  const closeTimersRef = useRef<Record<string, number>>({})
  const deskClosingRef = useRef(deskClosing); deskClosingRef.current = deskClosing
  const deskViewRef = useRef(deskView); deskViewRef.current = deskView
  const selRef = useRef(sel); selRef.current = sel
  const [rdSetup, setRdSetup] = useState<RdSetup | null>(null)
  const [rdSetupBusy, setRdSetupBusy] = useState(false)
  const [rdSetupProg, setRdSetupProg] = useState<{ pct: number; text: string }>({ pct: 0, text: '' })
  const [rdSetupErr, setRdSetupErr] = useState('')
  useEvent('rdesk:progress', (e: any) => {
    if (!e?.alias) return
    if (e.done) setRdProg((m) => { const n = { ...m }; delete n[e.alias]; return n })
    else if (typeof e.pct === 'number') setRdProg((m) => ({ ...m, [e.alias]: { pct: e.pct, text: e.text || '' } }))
  })
  useEvent('rdesk:win-closed', (e: any) => {
    const al = e?.alias
    if (!al) return
    setDeskPopWins((m) => { if (!m[al]) return m; const n = { ...m }; delete n[al]; return n })
    setDeskReconn((m) => { if (!m[al]) return m; const n = { ...m }; delete n[al]; return n })
    if (e.error) notify(e.error)
    else if (e.failed) notify('没能打开远控窗口')
    else if (e.by_peer) notify('对方断开了远控', 'warning')
  })
  useEvent('rdesk:swap', (e: any) => {
    notify(e?.stuck ? '对方的桌面重启了，请关掉这个标签再重新打开' : '对方的桌面重启了，正在重新连接', 'warning')
  })
  useEvent('rdesk:setup', (e: any) => {
    if (e && typeof e.pct === 'number') setRdSetupProg({ pct: e.pct, text: e.text || '' })
  })
  const activateEmbeddedDesktop = (alias: string, r: any): boolean => {
    if (r?.ok && r.desk_users?.length) notify(`${r.desk_users.join('、')} 也在用这台电脑的桌面`, 'warning')      // 屏幕只有一个，会抢鼠标
    if (r?.ok && r.note) notify(r.note, 'warning')
    if (r?.ok && r.native) {                 // Windows：画面开在原版 RustDesk 窗口里，这边只记着它开着
      setDeskPopWins((m) => ({ ...m, [alias]: true }))
      return true
    }
    if (!r?.ok || !r.embed || !r.ws_url) return false
    if (closeTimersRef.current[alias]) {
      window.clearTimeout(closeTimersRef.current[alias])
      delete closeTimersRef.current[alias]
    }
    const hostObj = hostsRef.current.find((h) => h.alias === alias)
    const displayName = hostObj?.remark || alias
    // 桌面端在独立新窗口中弹出远程桌面（带码境图标），主窗口保留主机列表/文件/终端；
    // 若新窗口因环境异常创建失败，给出精确报错并自动回退到主窗口内嵌远控，绝不阻断使用
    const openEmbeddedFallback = () => {
      setDeskClosing((m) => (m[alias] ? { ...m, [alias]: false } : m))
      setDeskSessions((m) => ({
        ...m,
        [alias]: {
          alias,
          proto: 'rustdesk',
          kind: r.kind,
          mode: r.mode,
          ws_url: r.ws_url,
          peer_ip: r.peer_ip || '',
          tempShare: false,
        },
      }))
      setDeskView((m) => ({ ...m, [alias]: true }))
    }
    if (RD_POPUP_WINDOW && (window as any).pywebview?.api) {
      setDeskPopWins((m) => ({ ...m, [alias]: true }))
      api.rdesk_open_window(alias, {
        alias,
        display_name: displayName,
        proto: 'rustdesk',
        kind: r.kind,
        mode: r.mode,
        ws_url: r.ws_url,
        peer_ip: r.peer_ip || '',
      }).then((wr: any) => {
        if (wr && wr.ok === false) {
          setDeskPopWins((m) => { const n = { ...m }; delete n[alias]; return n })
          notify(`${wr.error || '弹出远程桌面窗口失败'}（已自动回退内嵌显示）`)
          api.log_js('error', `[rdesk] rdesk_open_window failed: ${JSON.stringify(wr)}`).catch(() => {})
          openEmbeddedFallback()
        }
      }).catch((e: any) => {
        setDeskPopWins((m) => { const n = { ...m }; delete n[alias]; return n })
        notify(`${e?.message || '弹出远程桌面窗口失败'}（已自动回退内嵌显示）`)
        api.log_js('error', `[rdesk] rdesk_open_window threw: ${String(e)}`).catch(() => {})
        openEmbeddedFallback()
      })
      return true
    }
    openEmbeddedFallback()
    return true
  }
  // 一键打开/聚焦这台主机的独立远程桌面窗口（也可双击左侧主机卡片触发）
  const openDesktop = async (alias: string, forceReconnect = false) => {
    if (!forceReconnect && deskPopWins[alias]) {
      const shown = await api.rdesk_show(alias).catch(() => null)
      if (shown?.ok) return
    }
    if (!forceReconnect && deskSessions[alias]) {
      setDeskView((m) => ({ ...m, [alias]: !m[alias] }))
      return
    }
    if (rdBusy[alias]) return
    setRdBusy((m) => ({ ...m, [alias]: true }))
    setRdProg((m) => ({ ...m, [alias]: { pct: 5, text: '正在准备远程桌面…' } }))
    try {
      const r = await api.rdesk_open(alias)
      if (r?.ok) {
        activateEmbeddedDesktop(alias, r)
      } else if (r?.need_setup) {
        setRdSetupErr('')
        setRdSetupProg({ pct: 0, text: '' })
        setRdSetup({ alias, installed: !!r.installed, platform: r.platform })
      } else if (r?.no_desktop || String(r?.error || '').includes('未检测到')) {
        setNoDesk((m) => ({ ...m, [alias]: true }))          // 不提示，把「远控」图标收起来就行（用户定的）
      } else {
        notify(r?.error || '没能打开远程桌面')
      }
    } finally {
      setRdBusy((m) => ({ ...m, [alias]: false }))
      setRdProg((m) => { const n = { ...m }; delete n[alias]; return n })
    }
  }
  const recoverDesktop = async (alias: string): Promise<{ ok: boolean; error?: string }> => {
    try {
      const r = await api.rdesk_open(alias, false, true)
      if (r?.ok && r.embed && r.ws_url) {
        if (deskClosingRef.current[alias]) {
          api.rdesk_close(alias, false).catch(() => {})
          return { ok: false, error: '已取消' }
        }
        setDeskSessions((m) => (m[alias] ? {
          ...m,
          [alias]: {
            ...m[alias],
            kind: r.kind || m[alias].kind,
            mode: r.mode || m[alias].mode,
            ws_url: r.ws_url,
            peer_ip: r.peer_ip || m[alias].peer_ip || '',
          },
        } : m))
        return { ok: true }
      }
      return { ok: false, error: r?.error || '目标主机暂不可达' }
    } catch (e: any) {
      return { ok: false, error: e?.message || '重连失败' }
    }
  }
  const closeDesktop = (alias: string, stopRemote = false, toastMsg?: string) => {
    if (deskClosingRef.current[alias]) return
    setDeskFs((f) => (f === alias ? '' : f))
    setDeskReconn((m) => { if (!m[alias]) return m; const n = { ...m }; delete n[alias]; return n })
    setDeskPopWins((m) => { if (!m[alias]) return m; const n = { ...m }; delete n[alias]; return n })
    publishDeskStats(`host:${alias}`, null)
    if (toastMsg) notify(toastMsg, 'warning')
    // 仅关闭远控窗口与会话，保留主机在左侧列表与 SSH 连接
    api.rdesk_close(alias, stopRemote, false).catch(() => {})
    const finalize = () => {
      delete closeTimersRef.current[alias]
      setDeskView((m) => { const n = { ...m }; delete n[alias]; return n })
      setDeskSessions((m) => { const n = { ...m }; delete n[alias]; return n })
      setDeskClosing((m) => { if (!m[alias]) return m; const n = { ...m }; delete n[alias]; return n })
    }
    if (deskViewRef.current[alias] && selRef.current === alias) {
      setDeskClosing((m) => ({ ...m, [alias]: true }))
      closeTimersRef.current[alias] = window.setTimeout(finalize, 340)
    } else {
      finalize()
    }
  }
  const runRemoteSetup = async () => {
    if (!rdSetup || rdSetupBusy) return
    const targetAlias = rdSetup.alias
    setRdSetupBusy(true); setRdSetupErr(''); setRdSetupProg({ pct: 2, text: '正在准备…' })
    try {
      const r = await api.rdesk_setup(targetAlias)
      if (r?.ok) {
        activateEmbeddedDesktop(targetAlias, r)
        setRdSetup(null)
      } else {
        setRdSetupErr(r?.error || '安装没有完成')
      }
    } finally {
      setRdSetupBusy(false)
    }
  }

  return {
    noDesk, rdBusy, rdProg, deskSessions, setDeskSessions, deskPopWins, deskView, setDeskView, deskClosing, deskReconn, setDeskReconn, deskFs, setDeskFs,
    rdSetup, setRdSetup, rdSetupBusy, rdSetupProg, rdSetupErr, runRemoteSetup, activateEmbeddedDesktop, openDesktop, recoverDesktop, closeDesktop,
  }
}
export type Desktop = ReturnType<typeof useDesktop>
