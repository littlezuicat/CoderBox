// 主机页：左边主机列表，右边每台主机一个工作区（文件树、编辑器、终端）或远程桌面。各部分在 ./ssh/ 下
import DesktopWindowsOutlined from '@mui/icons-material/DesktopWindowsOutlined'
import PowerSettingsNewRounded from '@mui/icons-material/PowerSettingsNewRounded'
import { Alert, Box, Button, CircularProgress, LinearProgress, Tooltip, Typography, useTheme } from '@mui/material'
import { useEffect, useRef, useState } from 'react'
import { api, emitLocal } from '../bridge'
import { rounded } from '../components/common'
import { useGpu } from '../components/gpu-board'
import RemoteDesktopPane, { publishDeskStats } from '../components/remote-desktop-pane'
import SysInfoBar, { SysInfoBadge, type SysInfo } from '../components/sysinfo-bar'
import { CUR_DIR } from '../ide/explorer'
import IdePane from '../ide/ide-pane'
import PanelToggleButton from '../ide/panel-toggle'
import { Splitter } from '../ide/splitter'
import VsCodeIcon from '../components/vscode-icon'
import { groupSessions } from '../components/share-people'
import { getSetting, putSetting, useEvent } from '../hooks'
import { type Host, target } from './ssh/shared'
import { HostDialog } from './ssh/host-dialog'
import { TermPane } from './ssh/term-pane'
import { ShareDialog } from './ssh/share-dialog'
import { notify } from '../components/notice'
import { DeskTitlebar } from './ssh/desk-titlebar'
import { DesktopSetupDialog } from './ssh/desktop-setup-dialog'
import { HostList } from './ssh/host-list'
import { HostManageDialogs, useHostManage } from './ssh/host-manage'
import { useDesktop } from './ssh/use-desktop'
import { useCheckLoop, useHostCheck } from './ssh/use-host-check'
import { type Goto, WS } from '../ide/workspace'

export default function SshPage({ active, initialHost = '', initialFile }: { active?: boolean; initialHost?: string; initialFile?: string }) {
  const dark = useTheme().palette.mode === 'dark'
  const preview = Boolean(initialFile)
  const [ideHosts, setIdeHosts] = useState<string[]>([])         // 打开过的主机（各自保留文件树、编辑器、终端）
  const [hosts, setHosts] = useState<Host[]>([])
  const [err, setErr] = useState('')
  const [sel, setSel] = useState(initialHost)
  const { samples: gpuSamples } = useGpu(!!active)
  const [sysInfo, setSysInfo] = useState<SysInfo | null>(null)     // 当前主机的系统信息（头部名称 + 下面一行的 CPU/内存/硬盘）
  const [dlg, setDlg] = useState<null | { host: Host | null }>(null)
  const [share, setShare] = useState<any>({ on: false })
  const [shareOpen, setShareOpen] = useState(false)
  const people = groupSessions(share.sessions || []).length          // 现在连着的人数（不是连接数）
  const hostsRef = useRef(hosts); hostsRef.current = hosts
  const { chk, refreshing, setRefreshing, frozen, order, checkAll, checkOne, forget, seed, paneResult } = useHostCheck()
  const desk = useDesktop(hostsRef, sel)
  const { rdBusy, rdProg, deskSessions, setDeskSessions, deskPopWins, deskView, setDeskView, deskClosing, deskReconn, setDeskReconn, deskFs, setDeskFs, activateEmbeddedDesktop, openDesktop, recoverDesktop, closeDesktop } = desk

  const restored = useRef(false)
  const load = async (keep?: string) => {
    const r = await api.ssh_hosts()
    if (!r.ok) { setErr(r.error); return }
    setErr(''); setHosts((r.hosts as Host[]).filter((h) => !h.self_host))      // 本机自己（如 622 上同步下来的“622”）不显示
    seed(r.hosts, r.status)
    // 第一次加载：回到上次用的那台（上次就连不上的不自动选，免得一开就去等超时）
    const last = !restored.current && !keep && !preview ? String(getSetting('ide.last_host', '')) : ''
    restored.current = true
    setSel((cur) => { const c = keep ?? (cur || (r.status?.[last]?.ok ? last : '')); return r.hosts.some((h: Host) => h.alias === c && !h.self_host) ? c : '' })
    return r.hosts as Host[]
  }
  const refresh = async () => {          // 点刷新按钮：主动触发一次云同步，再全量测试连通性
    if (refreshing) return
    setRefreshing(true)
    try { await api.host_sync_now() } catch { /* 未登录或离线时照常刷新本地列表 */ }
    const l = await load()
    if (l) checkAll(l)
    else setRefreshing(false)
  }
  useCheckLoop(active, load, hostsRef, checkAll)
  useEvent('share:state', (d: any) => setShare(d))
  // 多端云同步拉到远端变更后自动无感刷新主机列表
  useEvent('hosts:synced', () => { load().then((l) => { if (l && active) checkAll(l, true) }) })
  // 后台自动配好通用密钥后静默刷新主机与密钥徽标
  useEvent('ssh:keyauto', (e: any) => { if (e?.ok && e?.alias) { load().then(() => checkOne(e.alias)) } })
  useEffect(() => { api.share_info().then(setShare) }, [])
  useEffect(() => { if (sel) setIdeHosts((l) => (l.includes(sel) ? l : [...l, sel])) }, [sel])
  useEffect(() => { WS.host = sel; if (sel && !preview) putSetting('ide.last_host', sel) }, [sel])
  // 快速跳转（Ctrl+K）：切主机，顺便打开文件 / 终端 / 远程桌面 / VS Code
  const [gotos, setGotos] = useState<Record<string, Goto>>({})
  useEvent('ssh:goto', (g: Goto) => {
    setSel(g.alias)
    if (g.path || g.term) { setDeskView((m) => ({ ...m, [g.alias]: false })); setGotos((m) => ({ ...m, [g.alias]: { ...g } })) }
    if (g.desktop && !deskView[g.alias]) void openDesktop(g.alias)
    if (g.vscode) void openVscode(g.alias)
  })

  // ---- 用 VS Code 打开
  const [vscProg, setVscProg] = useState<Record<string, { pct: number; text: string }>>({})      // 点“在 VSCode 打开”后的进度（含需要时安装 VSCode Server）
  const [vscBusy, setVscBusy] = useState<Record<string, boolean>>({})      // 正在“准备环境并用 VS Code 打开”的主机
  useEvent('vsc:progress', (e: any) => {
    if (e.auto) return                          // 后台自动安装不打扰，只在点了“在 VSCode 打开”时显示进度
    // 点“在 VSCode 打开”之后的进度条：各步骤折成一条 0~100%（检查 → 下载 → 上传 → 解压 → 确认 → 打开），只增不减；装服务端的几步统一写成“正在安装 VSCode Server”
    const R: Record<string, [number, number]> = { check: [0, 8], wait: [8, 8], download: [8, 55], upload: [55, 88], extract: [88, 94], verify: [94, 98], done: [98, 98], launch: [100, 100] }
    const [lo, hi] = R[e.step] || [0, 0]
    const installing = e.step === 'download' || e.step === 'upload' || e.step === 'extract'
    setVscProg((m) => ({ ...m, [e.alias]: { pct: Math.max(m[e.alias]?.pct || 0, Math.round(lo + (hi - lo) * Math.min(100, Math.max(0, e.pct || 0)) / 100)), text: installing ? `正在安装 VSCode Server：${e.text}` : String(e.text || '') } }))
  })
  useEvent('vsc:open', (e: any) => {
    setVscBusy((m) => ({ ...m, [e.alias]: false })); setVscProg((m) => { const n = { ...m }; delete n[e.alias]; return n })
    if (!e.ok) notify(`${e.alias}：${e.error || '没能打开 VS Code'}`)
  })
  // 用本机的 VS Code（Remote-SSH）打开这台主机；连接和密钥用的就是 ~/.ssh/config 里这台的配置
  const openVscode = async (alias: string) => {
    setVscBusy((m) => ({ ...m, [alias]: true })); setVscProg((m) => ({ ...m, [alias]: { pct: 0, text: `正在检查 ${alias} 的环境…` } }))
    const r = await api.open_vscode(alias, CUR_DIR[alias] || '')       // 先在后台修复/确认服务器环境，没问题才启动 VS Code；结束时收到 vsc:open
    if (!r?.ok) { setVscBusy((m) => ({ ...m, [alias]: false })); setVscProg((m) => { const n = { ...m }; delete n[alias]; return n }); notify(`${alias}：${r?.error || '没能打开 VS Code'}`) }
  }

  // ---- 左栏宽度
  const [hostListOpen, setHostListOpen] = useState(true)      // 左边主机列表收起/展开：每次启动都展开，收起只在本次运行内有效
  const toggleHostList = () => setHostListOpen((o) => !o)
  // 主机列表左右拖着改宽度（和文件栏一样：太窄先卡住，再往左拽过阈值才收起；收起后按住往右拽能一路拉出来）
  const HOST_MIN = 180                                            // 左边拽到最窄的宽度，也是默认宽度（再宽用户自己往右拉，记在 ide.hostlist_w2）
  const [hostW, setHostW] = useState(() => Number(getSetting('ide.hostlist_w2', 0)) || HOST_MIN)
  const [hostDragging, setHostDragging] = useState(false)             // 拖的时候宽度要紧跟鼠标，不能有过渡动画
  const hostRoot = useRef<HTMLDivElement>(null)
  const hostOpenRef = useRef(hostListOpen); hostOpenRef.current = hostListOpen
  const hostWSave = useRef(0)
  const hostDrag = (abs: number) => {
    const MIN = HOST_MIN, MAX = 460, PULL = 70
    const w = abs - (hostRoot.current?.getBoundingClientRect().left ?? 0)
    const open = (v: boolean) => { if (hostOpenRef.current !== v) { hostOpenRef.current = v; setHostListOpen(v) } }
    if (w >= MIN) { open(true); const v = Math.min(w, MAX); setHostW(v); window.clearTimeout(hostWSave.current); hostWSave.current = window.setTimeout(() => putSetting('ide.hostlist_w2', v), 400) }
    else if (w > MIN - PULL) { open(true); setHostW(MIN) }
    else open(false)
  }

  const onSaved = (h: Host) => {
    forget([dlg?.host?.alias || '', h.alias])       // 改过的主机状态先作废，保存后马上自动重测这一台
    if (h.alias) load(h.alias).then(() => { setSel(h.alias); checkOne(h.alias); emitLocal('host:saved', { alias: h.alias }) })
    else load()
  }
  const manage = useHostManage(load, (gone) => {
    setIdeHosts((l) => l.filter((x) => !gone.has(x)))
    forget([...gone])
    if (gone.has(sel)) setSel('')
  })
  // 置顶主机排最前（按置顶时间倒序），其次同账号设备，其次测通的，再按总显存与字母
  const vram = (al: string) => { const s = gpuSamples[al]; return s?.state === 'ok' ? s.gpus.reduce((t, g) => t + g.mem_total, 0) : 0 }
  const sorted = [...hosts].sort((a, b) => frozen.current
    ? frozen.current.indexOf(a.alias) - frozen.current.indexOf(b.alias)
    : ((b.pinned ? 1 : 0) - (a.pinned ? 1 : 0))
      || ((b.pinned_at || 0) - (a.pinned_at || 0))
      || ((b.same_account ? 1 : 0) - (a.same_account ? 1 : 0))
      || ((chk[a.alias]?.st === 'ok' ? 0 : 1) - (chk[b.alias]?.st === 'ok' ? 0 : 1))
      || (vram(b.alias) - vram(a.alias))
      || a.alias.localeCompare(b.alias, undefined, { sensitivity: 'base' }))
  order.current = sorted.map((h) => h.alias)
  const cur = hosts.find((h) => h.alias === sel)

  const previewToolbar = preview ? {
    '@media (max-width: 880px)': {
      minWidth: 32,
      px: 0.6,
      '& .MuiButton-startIcon': { m: 0 },
      '& .host-action-label': { display: 'none' },
    },
  } : {}
  const addrOf = (h: Host) => target(chk[h.alias]?.st === 'ok' && chk[h.alias].addr ? { ...h, host: chk[h.alias].addr!.host, port: chk[h.alias].addr!.port } : h)
  // 开启远控后隐藏左侧主机列表和下方 50px 二级工具栏，把远控信息与操作按钮移入顶部标题栏右侧，最大化远程桌面可视区域
  const hideHostSidebar = Boolean(cur && deskView[cur.alias] && deskSessions[cur.alias] && !deskClosing[cur.alias])

  const hostList = (
    <HostList hosts={sorted} sel={sel} chk={chk} gpuSamples={gpuSamples} active={!!active} preview={preview} people={people} refreshing={refreshing} desk={desk} manage={manage}
      onChoose={setSel} onEdit={(h) => setDlg({ host: h })} onAdd={() => setDlg({ host: null })} onShare={() => setShareOpen(true)} onRefresh={refresh} onCollapse={toggleHostList} />
  )

  return (
    <Box ref={hostRoot} sx={{ display: 'flex', height: '100%', minHeight: 0 }}>
      {active && hideHostSidebar && cur && <DeskTitlebar desk={desk} cur={cur} addr={addrOf(cur)} sysInfo={sysInfo} dark={dark} toolbarSx={previewToolbar} />}
      <Box sx={{ width: hostListOpen ? hostW : 44, boxSizing: 'border-box', flexShrink: 0, minHeight: 0, p: hostListOpen ? 0.5 : 0, pt: hostListOpen ? 0.5 : 1, display: hideHostSidebar ? 'none' : 'flex', flexDirection: 'column', alignItems: hostListOpen ? 'stretch' : 'center', bgcolor: 'background.default', transition: hostDragging ? 'none' : 'width .16s ease' }}>
        {hostListOpen ? hostList : <PanelToggleButton open={false} onClick={toggleHostList} label="主机列表" placement="right" />}
      </Box>
      {!hideHostSidebar && <Splitter dir="v" onDragStart={() => setHostDragging(true)} onDragEnd={() => setHostDragging(false)} onDragTotal={(_t, _stop, abs) => hostDrag(abs)} />}
      <Box sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
        {err && <Alert severity="error" sx={{ mb: 1, borderRadius: 2 }}>{err}</Alert>}
        {!cur ? <Typography color="text.secondary" sx={{ textAlign: 'center', pt: 10 }}>{hosts.length ? '从左边选一台主机开始' : '添加一个主机开始'}</Typography> : (
          <>
            <SysInfoBar alias={cur.alias} connected={chk[cur.alias]?.st === 'ok'} info={sysInfo} setInfo={setSysInfo} hidden />
            {!hideHostSidebar && (
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 1.5, height: 50, flex: '0 0 auto', borderBottom: 1, borderColor: 'divider' }}>
                <Typography sx={{ fontWeight: 700, fontSize: 14.5 }}>{cur.remark || cur.alias}</Typography>
                <SysInfoBadge info={sysInfo} addr={addrOf(cur)} />
                <Box sx={{ flex: 1, minWidth: 8 }} />
                <Tooltip title={(deskPopWins[cur.alias] || deskSessions[cur.alias]) ? '切回已打开的远程桌面' : '在右侧打开远程桌面（也可双击左侧主机卡片）'}><span>
                  <Button size="small" variant="text" color={deskReconn[cur.alias]?.active ? 'warning' : 'inherit'} aria-label="远程桌面" startIcon={rdBusy[cur.alias] || deskReconn[cur.alias]?.active ? <CircularProgress size={14} color={deskReconn[cur.alias]?.active ? 'warning' : 'inherit'} /> : <DesktopWindowsOutlined sx={{ fontSize: 16 }} />} sx={{ ...rounded, flexShrink: 0, whiteSpace: 'nowrap', minWidth: 'max-content', fontWeight: 600, px: 1.2, textTransform: 'none', ...previewToolbar }} disabled={chk[cur.alias]?.st === 'checking' || !!rdBusy[cur.alias] || !!deskClosing[cur.alias]} onClick={() => openDesktop(cur.alias)}><span className="host-action-label">{rdBusy[cur.alias] ? '准备桌面…' : deskReconn[cur.alias]?.active ? '重连中…' : (deskPopWins[cur.alias] || deskSessions[cur.alias]) ? '切回桌面' : '远程桌面'}</span></Button>
                </span></Tooltip>
                {deskPopWins[cur.alias] && (
                  <Tooltip title="关闭该主机的远程桌面窗口"><span>
                    <Button size="small" color="error" disabled={!!deskClosing[cur.alias]} startIcon={<PowerSettingsNewRounded sx={{ fontSize: 16 }} />} sx={{ ...rounded, flexShrink: 0, whiteSpace: 'nowrap', minWidth: 'max-content', fontWeight: 600, px: 1.2, textTransform: 'none', ...previewToolbar }} onClick={() => closeDesktop(cur.alias, false)}><span className="host-action-label">关闭远控</span></Button>
                  </span></Tooltip>
                )}
                <Tooltip title="用本机的 VS Code（Remote-SSH）打开这台主机"><span>
                  <Button size="small" color="inherit" aria-label="在 VSCode 打开" startIcon={<VsCodeIcon />} sx={{ ...rounded, flexShrink: 0, whiteSpace: 'nowrap', minWidth: 'max-content', fontWeight: 600, px: 1.2, textTransform: 'none', ...previewToolbar }} disabled={chk[cur.alias]?.st === 'checking' || !!vscBusy[cur.alias]} onClick={() => openVscode(cur.alias)}><span className="host-action-label">{vscBusy[cur.alias] ? '正在准备环境…' : '在 VSCode 打开'}</span></Button>
                </span></Tooltip>
              </Box>
            )}
            {vscBusy[cur.alias] && (
              <Box sx={{ px: 1.5, py: 0.75, borderBottom: 1, borderColor: 'divider', bgcolor: 'action.hover', flex: '0 0 auto' }}>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.45 }}>
                  <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.primary' }} noWrap>{vscProg[cur.alias]?.text || '正在准备 VS Code…'}</Typography>
                  <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'Consolas, monospace', ml: 1, flexShrink: 0 }}>{vscProg[cur.alias]?.pct ?? 0}%</Typography>
                </Box>
                <LinearProgress variant="determinate" value={vscProg[cur.alias]?.pct ?? 0} sx={{ borderRadius: 1, height: 5 }} />
              </Box>
            )}
            {rdBusy[cur.alias] && (
              <Box sx={{ px: 1.5, py: 0.75, borderBottom: 1, borderColor: 'divider', bgcolor: 'action.hover', flex: '0 0 auto' }}>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.45 }}>
                  <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.primary' }} noWrap>
                    {rdProg[cur.alias]?.text || '正在准备远程桌面…'}
                  </Typography>
                  <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'Consolas, monospace', ml: 1, flexShrink: 0 }}>
                    {rdProg[cur.alias]?.pct ?? 5}%
                  </Typography>
                </Box>
                <LinearProgress variant="determinate" value={rdProg[cur.alias]?.pct ?? 5} sx={{ borderRadius: 1, height: 5 }} />
              </Box>
            )}
            <Box sx={{ flex: 1, minHeight: 0, position: 'relative', overflow: 'hidden' }}>
              {ideHosts.filter((a) => hosts.some((h) => h.alias === a)).map((a) => (
                <IdePane key={a} alias={a} active={!!active && a === sel && (!deskView[a] || !!deskClosing[a])} dark={dark} info={a === sel ? sysInfo : null}
                  preview={preview} initialFile={a === initialHost ? initialFile : undefined} goto={gotos[a]}
                  renderTerm={(v, collapse, tabsSlot, req) => <TermPane alias={a} active={v} onResult={paneResult} onEmpty={collapse} tabsSlot={tabsSlot} req={req} />}
                  onResult={(al, ok, conn, e) => paneResult(al, ok, conn, e)} />
              ))}
              {Object.entries(deskSessions).filter(([a]) => hosts.some((h) => h.alias === a)).map(([a, sess]) => (
                <RemoteDesktopPane
                  key={a}
                  alias={a}
                  session={sess}
                  active={!!active && a === sel && !!deskView[a]}
                  fullscreen={deskFs === a}
                  closing={!!deskClosing[a]}
                  onExitFullscreen={() => setDeskFs((f) => (f === a ? '' : f))}
                  onBackToIde={() => { setDeskFs((f) => (f === a ? '' : f)); setDeskView((m) => ({ ...m, [a]: false })) }}
                  onReconnect={() => openDesktop(a, true)}
                  onRecover={() => recoverDesktop(a)}
                  onRecoveryTimeout={() => closeDesktop(a, false, `与 ${a} 的远程连接已断开（重连超过 5 分钟未恢复）`)}
                  onReconnectingChange={(info) => setDeskReconn((m) => (info.active ? { ...m, [a]: info } : (() => { if (!m[a]) return m; const n = { ...m }; delete n[a]; return n })()))}
                  onClose={(stopRemote) => closeDesktop(a, stopRemote)}
                  onMeta={(meta) => setDeskSessions((m) => (m[a] ? { ...m, [a]: { ...m[a], ...meta } } : m))}
                  onStats={(st) => publishDeskStats(`host:${a}`, st)}
                />
              ))}
            </Box>
          </>
        )}
      </Box>
      <HostDialog open={!!dlg} host={dlg?.host || null} hosts={hosts} onClose={() => setDlg(null)} onSaved={onSaved} />
      <ShareDialog open={shareOpen} st={share} hosts={hosts} onClose={() => setShareOpen(false)} onConnected={(h, _n, rd) => { onSaved(h); if (h?.alias && rd) activateEmbeddedDesktop(h.alias, rd) }} />
      <DesktopSetupDialog {...desk} />
      <HostManageDialogs m={manage} hosts={hosts} dark={dark} onEdit={(h) => setDlg({ host: h })} />
    </Box>
  )
}
