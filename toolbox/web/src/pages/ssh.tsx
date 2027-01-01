// 主机页：左边主机列表和头像菜单，顶栏是当前主机的图标（host-bar.tsx），右边每台主机一个工作区（文件树、编辑器、终端）或远程桌面。各部分在 ./ssh/ 下
import { Alert, Box, Button, LinearProgress, Typography, useTheme } from '@mui/material'
import { memo, startTransition, useDeferredValue, useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { api, emitLocal } from '../bridge'
import { useGpu } from '../components/gpu-board'
import { EASE, MOVE, quiet, still } from '../components/motion'
import { publishDeskStats } from '../components/rdesk-stats'
import RemoteDesktopPane from '../components/remote-desktop-pane'
import SysInfoBar, { type SysInfo } from '../components/sysinfo-bar'
import { CUR_DIR } from '../ide/explorer'
import IdePane from '../ide/ide-pane'
import { Splitter } from '../ide/splitter'
import { applyWorkspaceZoom, getWorkspaceZoom, ZOOM_STEP } from '../ide/workspace-zoom'
import { UserMenu } from '../components/user-menu'
import { groupSessions } from '../components/share-people'
import { getSetting, putSetting, useEvent } from '../hooks'
import { isShared, soft, type Host, type PaneResult, target } from './ssh/shared'
import { ReceiveHosts, SendHosts } from './ssh/host-transfer'
import { FirstHost, HostDialog, PickHost } from './ssh/host-dialog'
import { TermPane } from './ssh/term-pane'
import { ShareDialog } from './ssh/share-dialog'
import { notify } from '../components/notice'
import { HostBar } from './ssh/host-bar'
import { DesktopSetupDialog } from './ssh/desktop-setup-dialog'
import { HostList } from './ssh/host-list'
import { HostRail } from './ssh/host-rail'
import { HostManageDialogs, useHostManage } from './ssh/host-manage'
import { useDesktop } from './ssh/use-desktop'
import { useCheckLoop, useHostCheck } from './ssh/use-host-check'

const RAIL_W = 56                      // 主机列表收起后的窄边
const MAC_RAIL_W = 58                  // macOS 通透窄轨宽（紧贴窗口左沿，无外框边距）

// 一台主机的工作区（文件树、编辑器、终端）。单独 memo：别的主机来了显卡数据、主机列表变了，都不用重算它
type WorkProps = { alias: string; active: boolean; connected: boolean; dark: boolean; info: SysInfo | null; preview: boolean; initialFile?: string; result: RefObject<PaneResult> }
const WorkBody = memo(function WorkBody({ alias, active, connected, dark, info, preview, initialFile, result }: WorkProps) {
  const onResult: PaneResult = (...a) => result.current(...a)
  return <IdePane alias={alias} active={active} connected={connected} dark={dark} info={info} preview={preview} initialFile={initialFile} onResult={(al, ok, conn, e) => onResult(al, ok, conn, e)}
    renderTerm={(shown, on, collapse, tabsSlot, req) => <TermPane alias={alias} shown={shown} active={on} onResult={onResult} onEmpty={collapse} tabsSlot={tabsSlot} req={req} />} />
})
// 切主机时先把整块显示出来 / 藏起来（只改一个 display），里面的重算排到后面分段做，点下去马上有反应
const Workspace = memo(function Workspace({ active, connected, info, ...rest }: WorkProps) {
  const on = useDeferredValue(active), conn = useDeferredValue(connected), sys = useDeferredValue(info)
  return <div style={{ position: 'absolute', inset: 0, display: active ? 'block' : 'none' }}><WorkBody {...rest} active={on} connected={conn} info={sys} /></div>
})

export default function SshPage({ active, initialHost = '', initialFile, macGlass = false }: { active?: boolean; initialHost?: string; initialFile?: string; macGlass?: boolean }) {
  const dark = useTheme().palette.mode === 'dark'
  const preview = Boolean(initialFile)
  const [ideHosts, setIdeHosts] = useState<string[]>([])         // 打开过的主机（各自保留文件树、编辑器、终端）
  const [hosts, setHosts] = useState<Host[]>([])
  const [loaded, setLoaded] = useState(false)                      // 列表读到过一次（没读到之前不能当成“没有主机”）
  const [err, setErr] = useState('')
  const [sel, setSel] = useState(initialHost)
  const { samples: gpuSamples } = useGpu(!!active)
  const [sysInfo, setSysInfo] = useState<SysInfo | null>(null)     // 当前主机的系统信息（头部名称 + 下面一行的 CPU/内存/硬盘）
  const [dlg, setDlg] = useState<null | { host: Host | null; way?: 'ssh' | 'device'; code?: string }>(null)
  const [share, setShare] = useState<any>({ on: false })
  const [importCode, setImportCode] = useState<string | null>(null)
  const openImport = (code = '') => { setDlg(null); setImportCode(code) }
  const [shareOpen, setShareOpen] = useState(false)
  const people = groupSessions(share.sessions || []).length          // 现在连着的人数（不是连接数）
  const hostsRef = useRef(hosts); hostsRef.current = hosts
  const { chk, checkAll, checkOne, forget, seed, paneResult } = useHostCheck()
  const paneRef = useRef(paneResult); paneRef.current = paneResult
  const desk = useDesktop(hostsRef, sel)
  const { rdBusy, rdProg, deskSessions, setDeskSessions, deskPopWins, deskView, setDeskView, deskClosing, deskReconn, setDeskReconn, deskFs, setDeskFs, activateEmbeddedDesktop, openDesktop, recoverDesktop, closeDesktop } = desk

  const restored = useRef(false)
  const load = async (keep?: string) => {
    const r = await api.ssh_hosts()
    if (!r.ok) { setErr(r.error); return }
    setErr(''); setLoaded(true); setHosts((r.hosts as Host[]).filter((h) => !h.self_host))      // 本机自己不显示
    seed(r.hosts, r.status)
    // 第一次加载：回到上次用的那台（上次就连不上的不自动选，免得一开就去等超时）
    const last = !restored.current && !keep && !preview ? String(getSetting('ide.last_host', '')) : ''
    restored.current = true
    setSel((cur) => { const c = keep ?? (cur || (r.status?.[last]?.ok ? last : '')); return r.hosts.some((h: Host) => h.alias === c && !h.self_host) ? c : '' })
    return r.hosts as Host[]
  }
  useCheckLoop(active, load, hostsRef, checkAll)
  useEvent('share:state', (d: any) => setShare(d))
  // 后台动过主机列表（比如升级后收走旧账号带来的设备），重新读一遍
  useEvent('hosts:os', (d: any) => setHosts((l) => l.map((h) => (h.alias === d.alias ? { ...h, os: d.os } : h))))      // 采样时认出了操作系统
  useEvent('hosts:synced', () => { load().then((l) => { if (l && active) checkAll(l) }) })
  // 后台自动配好通用密钥后静默刷新主机与密钥徽标
  useEvent('ssh:keyauto', (e: any) => { if (e?.ok && e?.alias) { load().then(() => checkOne(e.alias)) } })
  useEffect(() => { api.share_info().then(setShare) }, [])
  useEffect(() => { if (sel) startTransition(() => setIdeHosts((l) => (l.includes(sel) ? l : [...l, sel]))) }, [sel])
  useEffect(() => { if (sel && !preview) putSetting('ide.last_host', sel) }, [sel])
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
    setVscBusy((m) => ({ ...m, [alias]: true })); setVscProg((m) => ({ ...m, [alias]: { pct: 0, text: hostsRef.current.find((h) => h.alias === alias)?.local ? '正在打开 VS Code…' : `正在检查 ${alias} 的环境…` } }))
    const r = await api.open_vscode(alias, CUR_DIR[alias] || '')       // 先在后台修复/确认服务器环境，没问题才启动 VS Code；结束时收到 vsc:open
    if (!r?.ok) { setVscBusy((m) => ({ ...m, [alias]: false })); setVscProg((m) => { const n = { ...m }; delete n[alias]; return n }); notify(`${alias}：${r?.error || '没能打开 VS Code'}`) }
  }

  // ---- 左栏宽度
  const [hostListOpen, setHostListOpen] = useState(true)      // 左边主机列表收起/展开：每次启动都展开，收起只在本次运行内有效
  const toggleHostList = () => setHostListOpen((o) => !o)
  // 主机列表左右拖着改宽度（和文件栏一样：太窄先卡住，再往左拽过阈值才收起；收起后按住往右拽能一路拉出来）
  const HOST_MIN = macGlass ? 264 : 180                           // macOS 侧栏需容纳 92px 红绿灯安全区 + Logo + 38px 原生饱满双按钮胶囊
  const [hostW, setHostW] = useState(() => {
    const saved = Number(getSetting('ide.hostlist_w2', 0))
    return saved ? Math.max(saved, HOST_MIN) : (macGlass ? 272 : HOST_MIN)
  })
  useEffect(() => {
    setHostW((w) => Math.max(w, HOST_MIN))
  }, [HOST_MIN])
  // ---- 右侧工作区 Safari 式缩放（Cmd + / Cmd - / Cmd 0），保持顶栏与左侧栏比例稳如磐石
  const zoomRef = useRef<number>(getWorkspaceZoom())
  const [zoomHud, setZoomHud] = useState<number | null>(null)
  const zoomHudTimer = useRef(0)
  useEffect(() => {
    if (preview) {
      document.documentElement.style.setProperty('--mj-zoom', '1')
      return
    }
    const z = getWorkspaceZoom()
    zoomRef.current = z
    applyWorkspaceZoom(z, false)
  }, [preview])
  useEffect(() => {
    if (!macGlass || !active || preview) return      // 只有 Mac：Windows 上 metaKey 是 Win 键，Win + 加号是系统放大镜
    const showHud = (z: number) => {
      setZoomHud(Math.round(z * 100))
      window.clearTimeout(zoomHudTimer.current)
      zoomHudTimer.current = window.setTimeout(() => setZoomHud(null), 1200)
    }
    const onKey = (e: KeyboardEvent) => {
      if (!e.metaKey || e.ctrlKey || e.altKey || document.documentElement.dataset.rdFs) return
      let next: number | null = null
      if (e.code === 'Equal' || e.code === 'NumpadAdd' || e.key === '+' || e.key === '=') {
        next = zoomRef.current + ZOOM_STEP
      } else if (e.code === 'Minus' || e.code === 'NumpadSubtract' || e.key === '-' || e.key === '_') {
        next = zoomRef.current - ZOOM_STEP
      } else if (e.code === 'Digit0' || e.code === 'Numpad0' || e.key === '0') {
        next = 1
      }
      if (next === null) return
      e.preventDefault()
      e.stopPropagation()
      const applied = applyWorkspaceZoom(next, true)
      zoomRef.current = applied
      showHud(applied)
    }
    window.addEventListener('keydown', onKey, true)
    return () => {
      window.removeEventListener('keydown', onKey, true)
      window.clearTimeout(zoomHudTimer.current)
    }
  }, [macGlass, active, preview])
  const railW = macGlass ? MAC_RAIL_W : RAIL_W
  const [hostDragging, setHostDragging] = useState(false)             // 拖的时候宽度要紧跟鼠标，不能有过渡动画
  const hostRoot = useRef<HTMLDivElement>(null)
  const hostOpenRef = useRef(hostListOpen); hostOpenRef.current = hostListOpen
  const listBox = useRef<HTMLDivElement>(null), liveW = useRef(0)
  // 左栏宽度只写给用到它的几个元素（顶栏里带 data-mj-left 的）：写在 <html> 上，一改就要把整页几百个元素的样式都重算一遍
  const setLeft = (v: number) => document.querySelectorAll<HTMLElement>('[data-mj-left]').forEach((e) => e.style.setProperty('--mj-left', `${v}px`))
  // 拖着的时候直接改这几个元素的宽度，松手才交给 React：每移动一像素都让整页重算一遍的话会跟不上鼠标
  const showW = (v: number) => {
    if (liveW.current === v) return
    liveW.current = v
    if (listBox.current) listBox.current.style.width = `${v}px`
    setLeft(v)
  }
  const hostDragEnd = () => {
    const v = liveW.current
    liveW.current = 0; setHostDragging(false)
    if (v && hostOpenRef.current) { setHostW(v); putSetting('ide.hostlist_w2', v) }
  }
  const hostDrag = (abs: number) => {
    const MIN = HOST_MIN, MAX = 460, PULL = 70
    const w = abs - (hostRoot.current?.getBoundingClientRect().left ?? 0)
    const open = (v: boolean) => { if (hostOpenRef.current !== v) { hostOpenRef.current = v; setHostListOpen(v) } }
    if (w >= MIN) { open(true); showW(Math.min(w, MAX)) }
    else if (w > MIN - PULL) { open(true); showW(MIN) }
    else { open(false); showW(railW) }
  }

  const onSaved = (h: Host) => {
    forget([dlg?.host?.alias || '', h.alias])       // 改过的主机状态先作废，保存后马上自动重测这一台
    if (h.alias) load(h.alias).then(() => { setSel(h.alias); checkOne(h.alias); emitLocal('host:saved', { alias: h.alias }) })
    else load()
  }
  // 用分享码导入的：马上测一遍能不能连，只有一台就直接打开
  const onImported = async (saved: string[]) => {
    manage.exitMulti()
    await load(saved.length === 1 ? saved[0] : undefined)
    for (const a of saved) await checkOne(a)
  }
  const manage = useHostManage(load, (gone) => {
    setIdeHosts((l) => l.filter((x) => !gone.has(x)))
    forget([...gone])
    if (gone.has(sel)) setSel('')
  })
  useEffect(() => { if (manage.multiMode) setHostListOpen(true) }, [manage.multiMode])
  // 本机永远第一；然后是置顶的（按置顶时间倒序）、测通的，再按总显存与字母
  const vram = (al: string) => { const s = gpuSamples[al]; return s?.state === 'ok' ? s.gpus.reduce((t, g) => t + g.mem_total, 0) : 0 }
  const sorted = [...hosts].sort((a, b) => ((b.local ? 1 : 0) - (a.local ? 1 : 0))
      || ((b.pinned ? 1 : 0) - (a.pinned ? 1 : 0))
      || ((b.pinned_at || 0) - (a.pinned_at || 0))
      || ((chk[a.alias]?.st === 'ok' ? 0 : 1) - (chk[b.alias]?.st === 'ok' ? 0 : 1))
      || (vram(b.alias) - vram(a.alias))
      || a.alias.localeCompare(b.alias, undefined, { sensitivity: 'base' }))
  const cur = hosts.find((h) => h.alias === sel)
  const others = hosts.filter((h) => !h.local)

  const addrOf = (h: Host) => h.local ? '' : target(chk[h.alias]?.st === 'ok' && chk[h.alias].addr ? { ...h, host: chk[h.alias].addr!.host, port: chk[h.alias].addr!.port } : h)
  const choose = (alias: string) => { setSel(alias); if (chk[alias]?.st === 'bad') void checkOne(alias) }        // 点了没连上的那台：顺手再试一次
  const listW = hostListOpen ? hostW : railW
  // 顶栏左上角和主机列表一样宽；要在下面的动画之前设好
  useLayoutEffect(() => { const d = document.documentElement; setLeft(liveW.current || listW); if (hostListOpen) delete d.dataset.rail; else d.dataset.rail = '1' }, [listW, hostListOpen, hostDragging, macGlass])
  // 收起 / 展开时右边整块平移过去，宽度只改一次：收起是先改好再滑到位，展开是滑到位再改。一帧帧改宽度的话编辑器和终端每帧都要重排，会卡
  const right = useRef<HTMLDivElement>(null), wasOpen = useRef(hostListOpen)
  useLayoutEffect(() => {
    const n = right.current
    if (wasOpen.current === hostListOpen) return
    wasOpen.current = hostListOpen
    if (!n || hostDragging || still()) return
    const dx = hostW - railW, how = { duration: MOVE.exit, easing: EASE }
    quiet()
    // 顶栏左上角那一块和主机名跟着一起动
    if (!macGlass) {
      document.getElementById('mj-corner')?.animate([{ width: `${(hostListOpen ? railW : hostW) + 1}px` }, { width: `${(hostListOpen ? hostW : railW) + 1}px` }], how)
    }
    document.getElementById('mj-bar-host')?.animate([{ transform: `translateX(${hostListOpen ? -dx : dx}px)` }, { transform: 'none' }], how)
    if (!hostListOpen) { const a = n.animate([{ transform: `translateX(${dx}px)` }, { transform: 'none' }], how); return () => a.cancel() }
    n.style.marginLeft = `${-dx}px`
    const a = n.animate([{ transform: 'none' }, { transform: `translateX(${dx}px)` }], { ...how, fill: 'forwards' })
    const done = () => { n.style.marginLeft = ''; a.cancel() }
    a.onfinish = done
    return done
  }, [hostListOpen])

  return (
    <Box ref={hostRoot} sx={{ display: 'flex', height: '100%', minHeight: 0, overflow: macGlass ? 'visible' : 'hidden', bgcolor: macGlass ? 'transparent' : 'background.default' }}>
      {active && cur && <HostBar macGlass={macGlass} desk={desk} cur={cur} addr={addrOf(cur)} sysInfo={sysInfo} sample={gpuSamples[cur.alias]} dark={dark} checking={chk[cur.alias]?.st === 'checking'} vscBusy={!!vscBusy[cur.alias]}
        onVscode={() => void openVscode(cur.alias)} onMore={(x, y) => manage.openMenu(cur, x, y)} />}
      <Box ref={listBox} className={macGlass ? 'lg-sidebar-shell' : undefined} style={{ width: liveW.current || listW }} sx={macGlass ? {
        flexShrink: 0, minHeight: 0,
        mt: hostListOpen ? '-52px' : 0,
        height: hostListOpen ? 'calc(100% + 52px)' : '100%',
        overflow: 'visible',
      } : { flexShrink: 0, minHeight: 0, overflow: 'hidden', bgcolor: 'background.default' }}>
        <Box key={hostListOpen ? 'list' : 'rail'} className={macGlass ? 'mj-fade lg-sidebar-glass' : 'mj-fade'} sx={macGlass ? {
          width: '100%', height: '100%', boxSizing: 'border-box', px: hostListOpen ? 1.25 : 0.75, pb: 1.25, pt: hostListOpen ? '52px' : 0.75, display: 'flex', flexDirection: 'column',
        } : { width: '100%', height: '100%', boxSizing: 'border-box', p: 0.5, pt: 0, display: 'flex', flexDirection: 'column' }}>
          {hostListOpen
            ? <HostList macGlass={macGlass} hosts={sorted} sel={sel} chk={chk} gpuSamples={gpuSamples} active={!!active} preview={preview} desk={desk} manage={manage} onChoose={choose} onEdit={(h) => setDlg({ host: h })} onAdd={() => setDlg({ host: null })} onCollapse={toggleHostList} onCheck={checkOne} />
            : <HostRail macGlass={macGlass} hosts={sorted} sel={sel} chk={chk} gpuSamples={gpuSamples} desk={desk} manage={manage} onChoose={choose} onAdd={() => setDlg({ host: null })} onExpand={toggleHostList} />}
          <UserMenu macGlass={macGlass} compact={!hostListOpen} sharing={!!share.sharing} people={people} onShare={() => setShareOpen(true)} />
        </Box>
      </Box>
      <Box ref={right} sx={{ flex: 1, minWidth: 0, display: 'flex', position: 'relative', bgcolor: macGlass ? 'transparent' : 'background.paper' }}>
      <Splitter dir="v" className={macGlass ? 'lg-splitter-pane' : undefined} flush={macGlass ? undefined : 'left'} onDragStart={() => setHostDragging(true)} onDragEnd={hostDragEnd} onDragTotal={(_t, _stop, abs) => hostDrag(abs)} />
      <Box className={macGlass ? 'lg-content-frame' : undefined} sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', position: 'relative' }}>
        {zoomHud !== null && (
          <Box sx={{
            position: 'absolute', top: 12, right: 16, zIndex: 30, pointerEvents: 'none',
            px: 1.5, py: 0.45, borderRadius: 999, fontSize: 12.5, fontWeight: 600, fontVariantNumeric: 'tabular-nums',
            color: dark ? '#f4f6fc' : '#1d1d1f',
            bgcolor: dark ? 'rgba(40, 43, 54, 0.86)' : 'rgba(255, 255, 255, 0.88)',
            border: '0.5px solid', borderColor: dark ? 'rgba(255,255,255,0.18)' : 'rgba(15,23,42,0.12)',
            boxShadow: dark ? '0 8px 24px rgba(0,0,0,0.42)' : '0 8px 22px rgba(15,23,42,0.14)',
            backdropFilter: 'blur(18px) saturate(180%)',
          }}>
            {zoomHud}%
          </Box>
        )}
        {err && <Alert severity="error" sx={{ mb: 1, borderRadius: 2 }}>{err}</Alert>}
        {!cur ? (loaded && !others.length && !preview ? <FirstHost onImport={() => openImport()} onPick={(way) => setDlg({ host: null, way })} />
          : loaded && !preview && sorted.every((h) => chk[h.alias] && chk[h.alias].st !== 'checking') ? <PickHost hosts={sorted} live={(a) => chk[a]?.st === 'ok'} onPick={setSel} /> : null) : (
          <>
            {isShared(cur) && chk[cur.alias]?.st === 'bad' && (
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 1.5, py: 0.6, borderBottom: 1, borderColor: 'divider', bgcolor: 'action.hover', flex: '0 0 auto' }}>
                <Typography noWrap sx={{ flex: 1, fontSize: 13, color: 'text.secondary' }}>{soft(chk[cur.alias].error)}</Typography>
                <Button size="small" onClick={() => setDlg({ host: null, way: 'device', code: cur.user })} sx={{ borderRadius: 2, py: 0.2, flexShrink: 0, textTransform: 'none', fontWeight: 700 }}>重新连接</Button>
              </Box>
            )}
            <SysInfoBar alias={cur.alias} connected={chk[cur.alias]?.st === 'ok'} info={sysInfo} setInfo={setSysInfo} hidden />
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
                <Workspace key={a} alias={a} active={!!active && a === sel && (!deskView[a] || !!deskClosing[a])} connected={chk[a]?.st === 'ok'} dark={dark} info={a === sel ? sysInfo : null} preview={preview} initialFile={a === initialHost ? initialFile : undefined} result={paneRef} />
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
      </Box>
      {manage.shareAliases.length > 0 && <SendHosts hosts={others} aliases={manage.shareAliases} onClose={() => manage.setShareAliases([])} />}
      {importCode !== null && <ReceiveHosts initialCode={importCode} onClose={() => setImportCode(null)} onImported={onImported} />}
      <HostDialog onImport={openImport} open={!!dlg} host={dlg?.host || null} disconnected={!!dlg?.host && chk[dlg.host.alias]?.st === 'bad'} startWay={dlg?.way} startCode={dlg?.code} hosts={others} onClose={() => setDlg(null)} onSaved={onSaved} onDevice={(h, rd) => { onSaved(h); if (h?.alias && rd) activateEmbeddedDesktop(h.alias, rd) }} />
      <ShareDialog open={shareOpen} st={share} onClose={() => setShareOpen(false)} />
      <DesktopSetupDialog {...desk} />
      <HostManageDialogs m={manage} dark={dark} onEdit={(h) => setDlg({ host: h })} />
    </Box>
  )
}
