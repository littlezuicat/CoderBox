// 版式取自 clash-verge-rev（GPL-3.0）：pages/_layout.tsx、components/layout/layout-sidebar.tsx、layout-item.tsx
import CloseRounded from '@mui/icons-material/CloseRounded'
import CropSquareRounded from '@mui/icons-material/CropSquareRounded'
import FilterNoneRounded from '@mui/icons-material/FilterNoneRounded'
import FullscreenExitRounded from '@mui/icons-material/FullscreenExitRounded'
import HorizontalRuleRounded from '@mui/icons-material/HorizontalRuleRounded'
import SyncRounded from '@mui/icons-material/SyncRounded'
import SystemUpdateAltRounded from '@mui/icons-material/SystemUpdateAltRounded'
import { Alert, alpha, Box, LinearProgress, Paper, ThemeProvider, Typography } from '@mui/material'
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'

import Logo from './components/logo'
import { api, emitLocal, isReal } from './bridge'
import { initSettings, putSetting, useEvent } from './hooks'
import { previewExperiment } from './mock'
import { ShareApprovalDialog, ShareToast } from './components/share-people'
import RemoteDesktopWindow from './components/remote-desktop-window'
import { Reveal } from './components/reveal'
import { ErrorBoundary } from './components/error-boundary'
import { NoticeHost, notify } from './components/notice'
import { AskDialog } from './components/common'
import { useMorph } from './components/morph'
import { Installer, Uninstaller } from './pages/installer'
import { PanelDialog } from './components/panel-dialog'
import MonitorWall from './pages/monitor'
import SettingsPage from './pages/settings'
import { elsewhere, match } from './shortcuts'
import SshPage from './pages/ssh'
import { queryTool, ToolsDialog } from './pages/tools'
import { buildTheme } from './theme'

// 整个窗口就是主机页；小工具和设置是从左下角头像打开的大弹窗。窗口最上面一条归当前主机，由主机页（ssh/host-bar.tsx）挂进来
const Hosts = memo(SshPage)
const Settings = memo(SettingsPage)

// 网页被弹窗遮罩压暗后剩下的亮度（1 = 没压暗）。按遮罩当前的真实不透明度判断；弹窗里再弹确认框时两层叠加
function backdropKeep() {
  let keep = 1
  for (const b of document.querySelectorAll('.MuiBackdrop-root:not(.MuiBackdrop-invisible)')) {
    const cs = getComputedStyle(b)
    if (parseFloat(cs.opacity) <= 0.5) continue
    const m = cs.backgroundColor.match(/rgba?\(([^)]+)\)/)
    const a = m ? parseFloat(m[1].split(',')[3] ?? '1') : 0
    if (a > 0) keep *= 1 - Math.min(1, a)
  }
  return Math.round(keep * 100) / 100
}

// 元素在客户区里的位置（物理像素 [左,上,右,下]）
function physicalRect(el: Element) {
  const r = el.getBoundingClientRect(), k = window.devicePixelRatio || 1
  return [Math.round(r.left * k), Math.round(r.top * k), Math.round(r.right * k), Math.round(r.bottom * k)]
}

export default function App() {
  const [ready, setReady] = useState(false)
  // 设置读回来之前先用 index.html 定好的深浅色（地址里的 ?t=）。写死浅色的话，深色用户开屏时网页会先白一下，和原生画的右上角、拖动区对不上
  const [pref, setPref] = useState<'light' | 'dark' | 'system'>(() => document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light')
  const [sysDark, setSysDark] = useState(() => window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false)
  const mode: 'light' | 'dark' = pref === 'system' ? (sysDark ? 'dark' : 'light') : pref
  const [panel, setPanel] = useState<'' | 'tools' | 'settings'>('')
  const [upd, setUpd] = useState<{ state: string; text: string; pct?: number; version?: string; current?: string; notes?: string; mode?: string; size?: number; can_install?: boolean; url?: string; force?: boolean; force_message?: string }>({ state: 'ok', text: '最新' })
  const [updatePrompt, setUpdatePrompt] = useState<{ version: string; current: string; notes: string; mode: string; size: number; can_install: boolean; force?: boolean; force_message?: string; ready?: boolean } | null>(null)
  const [updBusy, setUpdBusy] = useState(false)
  const [updErr, setUpdErr] = useState('')
  const [macRelease, setMacRelease] = useState<{ text: string; url: string; version?: string; force?: boolean; force_message?: string } | null>(null)
  const [version, setVersion] = useState('')
  const [platform, setPlatform] = useState('')
  const [linuxFrame, setLinuxFrame] = useState(false)
  const [macNativeGlass, setMacNativeGlass] = useState(false)
  const [macNativePills, setMacNativePills] = useState(false)
  const [appMode, setAppMode] = useState<'app' | 'installer' | 'uninstaller'>('app')
  const [rdeskWinAlias, setRdeskWinAlias] = useState(() => {
    const q = new URLSearchParams(location.search)
    if (q.get('rdesk_win') === '1') return (q.get('alias') || '').trim()
    const h = new URLSearchParams(location.hash.replace(/^#/, ''))
    return h.get('rdesk_win') === '1' ? (h.get('alias') || '').trim() : ''
  })
  useEffect(() => {
    const onHash = () => {
      const h = new URLSearchParams(location.hash.replace(/^#/, ''))
      if (h.get('rdesk_win') === '1') {
        const al = (h.get('alias') || '').trim()
        if (al) setRdeskWinAlias(al)
      }
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])
  const isRdeskWin = Boolean(rdeskWinAlias)
  const windowsPreview = !isReal() && new URLSearchParams(location.search).get('preview') === 'windows'
  const panelRef = useRef(panel); panelRef.current = panel
  const [wall, setWall] = useState(false)                       // 监控页：盖住整个主机页；重启、更新后还在
  const wallRef = useRef(wall); wallRef.current = wall
  const openWall = useCallback((on: boolean) => { setWall(on); putSetting('wall.on', on) }, [])

  useEffect(() => {
    api.app_info().then((i: any) => {
      initSettings(i.settings); setVersion(i.version); setPlatform(i.platform || ''); setAppMode(i.mode || 'app')
      document.documentElement.dataset.platform = i.platform || ''
      setLinuxFrame(i.platform === 'linux' && (i.linux_frame ?? !isReal()))
      if (typeof i.system_dark === 'boolean') setSysDark(i.system_dark)
      const q = new URLSearchParams(location.search)
      const t = i.settings?.theme
      // 真实桌面端 URL 里的 ?t=dark|light 仅用于首帧开屏动画配色，不可覆盖用户保存的 theme='system' 偏好
      setPref(!isReal() && (q.get('dark') || q.get('t') === 'dark') ? 'dark' : !isReal() && q.get('t') === 'light' ? 'light' : t === 'dark' || t === 'system' ? t : 'light')
      if (!windowsPreview) setPanel(q.get('page') === 'settings' ? 'settings' : queryTool() ? 'tools' : '')
      setWall(!!i.settings?.['wall.on'] || (!isReal() && q.get('page') === 'monitor'))
      setReady(true)
    })
  }, [windowsPreview])
  const isMac = platform === 'darwin'
  const macGlass = isMac && !windowsPreview && !isRdeskWin && appMode === 'app'
  const theme = useMemo(() => buildTheme(mode, macGlass), [mode, macGlass])
  useEffect(() => {
    const d = document.documentElement.dataset
    d.theme = mode
    if (macGlass) d.macGlass = '1'
    else delete d.macGlass
    if (macGlass && macNativeGlass) d.macNativeGlass = '1'
    else delete d.macNativeGlass
    if (macGlass && macNativePills) d.macNativePills = '1'
    else delete d.macNativePills
    return () => { delete d.macGlass; delete d.macNativeGlass; delete d.macNativePills }
  }, [mode, macGlass, macNativeGlass, macNativePills])
  // 启动动画（index.html 里的 #splash）：界面就绪后，至少放满 1.1 秒再淡出；先按真实主题校正深浅色。只在启动时出现，从托盘叫回窗口不会重来
  useEffect(() => {
    if (!ready) return
    const el = document.getElementById('splash'); if (!el) return
    document.documentElement.dataset.theme = mode
    if (isRdeskWin) { el.remove(); return }
    // 预加载：动画一直停在起始帧，等界面这一轮渲染提交并画出来、主线程空闲了才开始放（index.html 里 __splashGo），计时从那一刻算起
    let t1: any, t2: any, r1 = 0, r2 = 0, raf = 0, idle: any
    const w = window as any
    const show = appMode === 'app' && !new URLSearchParams(location.search).get('nosplash')
    const finish = () => {
      const t0 = w.__splashT0 ?? performance.now()
      const wait = show ? Math.max(0, 1100 - (performance.now() - t0)) : 0
      t1 = setTimeout(() => {
        el.classList.add('leaving')
        // 淡出的 0.28 秒里，网页顶栏是“开屏色×不透明度 + 顶栏色”：原生那几块按同样的不透明度换色，才不会和网页对不上
        let last = 0
        const tick = () => {
          if (!el.isConnected) return
          const now = performance.now(), op = parseFloat(getComputedStyle(el).opacity)
          if (now - last > 30) { last = now; api.win_splash(op) }
          if (op > 0.01) raf = requestAnimationFrame(tick)
        }
        raf = requestAnimationFrame(tick)
      }, wait)
      t2 = setTimeout(() => { el.remove(); api.win_splash(false) }, wait + 340)
    }
    if (show && w.__splashT0 === undefined) {
      const go = () => { w.__splashGo?.(); finish() }
      r1 = requestAnimationFrame(() => { r2 = requestAnimationFrame(() => {
        if ('requestIdleCallback' in window) idle = (window as any).requestIdleCallback(go, { timeout: 400 }); else t1 = setTimeout(go, 60)
      }) })
    } else finish()
    return () => { clearTimeout(t1); clearTimeout(t2); cancelAnimationFrame(r1); cancelAnimationFrame(r2); cancelAnimationFrame(raf); if (idle) (window as any).cancelIdleCallback?.(idle) }
  }, [ready, appMode, mode])
  // 顶栏原生那一块（空白拖动区 + 右上角按钮）跟着换色：等网页这一帧真的画出新主题后再通知后端。
  // 以前是先换原生再切网页，整页换主题要重算样式，网页要晚 30~110ms 才变，原生那块先跳色很扎眼；现在只差一次接口调用（几毫秒）
  // macOS 选“系统”时传 'system' 解除 NSWindow 显式外观锁定，使其与系统深浅色保持同步。
  useEffect(() => {
    if (!(ready && appMode === 'app') || isRdeskWin) return
    const barMode = isMac && pref === 'system' ? 'system' : mode
    // 第一帧画新主题，第二帧之后 WebView2 才把它合成上屏（实测只等一帧时原生那块仍会早 20~40ms），所以等两帧
    let t: any, r2 = 0
    const r = requestAnimationFrame(() => { r2 = requestAnimationFrame(() => { t = setTimeout(() => api.set_titlebar(barMode), 0) }) })
    return () => { cancelAnimationFrame(r); cancelAnimationFrame(r2); clearTimeout(t) }
  }, [mode, pref, isMac, ready, appMode, isRdeskWin])
  // 弹窗（MUI 遮罩）打开时，顶栏里原生的那一块也要压暗：监听遮罩出现/消失，告诉后端。（菜单的遮罩是透明的，不算）
  useEffect(() => {
    if (!ready || appMode !== 'app' || !isReal() || isRdeskWin) return
    let dim = 1
    // 按遮罩当前的真实不透明度判断（关闭时 MUI 会让遮罩留在 DOM 里一小会儿，只是 opacity 变 0），所以 style/class 变化也要看；下一帧合并一次。
    // 传给后端的是网页被压暗后剩下的亮度：弹窗里再弹确认框时两层遮罩叠加（50% × 50% = 25%），原生那块也要跟着压到同样暗，不然右上角发白
    const check = () => {
      const keep = backdropKeep()
      if (keep !== dim) { dim = keep; api.win_dim(keep < 1 ? keep : false) }
    }
    let raf = 0
    const sched = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; check() }) }
    const mo = new MutationObserver(sched)
    mo.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['style', 'class'] })
    return () => { mo.disconnect(); cancelAnimationFrame(raf); if (dim < 1) api.win_dim(false) }
  }, [ready, appMode])
  // 允许把文件拖进窗口。这里必须是页面自己的轻量监听：pywebview 的 DOM dragover 处理器每次都要把整个事件序列化发给 Python，
  // 拖动时会把页面主线程占满（定时器停摆、框不变色、入队要等几秒），所以 main.py 只登记 drop，dragover 由这里放行。
  useEffect(() => {
    const allow = (e: DragEvent) => { if (Array.from(e.dataTransfer?.types || []).includes('Files')) { e.preventDefault(); if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy' } }
    window.addEventListener('dragover', allow, true)
    return () => window.removeEventListener('dragover', allow, true)
  }, [])
  useEffect(() => {
    // macOS 真实窗体中，set_titlebar('light'/'dark') 会显式设置 NSWindow.appearance，
    // 进而污染 WKWebView 的 matchMedia('(prefers-color-scheme: dark)')；因此 macOS 真机由后端
    // app_info().system_dark + AppleInterfaceThemeChangedNotification (theme:system) 权威同步。
    if (isMac && isReal()) return
    const mq = window.matchMedia?.('(prefers-color-scheme: dark)'); if (!mq) return
    const f = (e: MediaQueryListEvent) => setSysDark(e.matches)
    mq.addEventListener('change', f); return () => mq.removeEventListener('change', f)
  }, [isMac])
  useEvent('theme:system', (d: any) => { if (typeof d?.dark === 'boolean') setSysDark(d.dark) })
  useEvent('update:state', (d: any) => {
    setUpd(d)
    if (d?.state === 'busy') { setUpdBusy(true); setUpdErr('') }
    else if (d?.state === 'err') { setUpdBusy(false); setUpdErr(d?.text || '更新失败，请稍后重试') }
    else if (d?.state === 'ok') { setUpdBusy(false); setUpdErr('') }
    // 确认窗开着时又出了更新的版本、或后台下好了：换成新的，装的就是它
    if (d?.state === 'ready') { setUpdBusy(false); setUpdErr('') }
    if (d?.state === 'available' || d?.state === 'ready') setUpdatePrompt((p) => (p && (p.version !== d.version || !!p.ready !== (d.state === 'ready')) ? { ...p, version: String(d.version), notes: String(d.notes || ''), mode: String(d.mode || 'payload'), size: Number(d.size || 0), force: !!(p.force || d.force), force_message: String(d.force_message || p.force_message || ''), ready: d.state === 'ready' } : p))
  })
  useEvent('update:prompt', (d: any) => {
    if (!d?.version) return
    setUpdErr('')
    setUpdatePrompt({
      version: String(d.version),
      current: String(d.current || version || ''),
      notes: String(d.notes || ''),
      mode: String(d.mode || 'payload'),
      size: Number(d.size || 0),
      can_install: d.can_install !== false,
      force: !!d.force,
      force_message: String(d.force_message || ''),
      ready: d.state === 'ready',
    })
  })
  useEvent('update:mac-release', (d: any) => setMacRelease(d))
  const fmtUpdSize = (b: number) => (b >= 1024 * 1024 ? `${(b / (1024 * 1024)).toFixed(1)} MB` : b >= 1024 ? `${Math.round(b / 1024)} KB` : '')
  // 兜底：更新过程里 90 秒没有任何动静，就别让按钮一直灰着
  useEffect(() => {
    if (!updBusy) return
    const t = window.setTimeout(() => { setUpdBusy(false); setUpdErr('更新没有响应，请重试') }, 90000)
    return () => window.clearTimeout(t)
  }, [updBusy, upd])
  const startUpdate = () => {
    setUpdErr('')
    setUpdBusy(true)
    setUpd((u: any) => ({ ...u, text: '正在准备更新…', pct: undefined }))
    api.update_install().catch(() => { setUpdBusy(false); setUpdErr('发起更新失败，请稍后重试') })
  }
  const notes = String(updatePrompt?.notes || '修复已知问题。').split(/[；\n]/).map((x) => x.trim()).filter(Boolean)
  const updMorph = useMorph(`${updBusy}${updErr}${updatePrompt?.version}${updatePrompt?.force}${updatePrompt?.ready}`)
  const forceUpd = !!updatePrompt?.force
  const updateDialog = (
    <AskDialog open={!!updatePrompt} className="lg-clear-dialog" paperRef={updMorph} width={410} center onClose={forceUpd ? undefined : () => { if (!updBusy) setUpdatePrompt(null) }}
      top={<Box sx={({ palette }) => ({ width: 60, height: 60, borderRadius: '50%', mx: 'auto', mb: 1.6, flexShrink: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'primary.main', bgcolor: alpha(palette.primary.main, 0.12) })}><SystemUpdateAltRounded sx={{ fontSize: 28 }} /></Box>}
      title={forceUpd ? `版本过旧，请更新到 v${updatePrompt?.version}` : `新版本 v${updatePrompt?.version}`}
      text={[updatePrompt?.current && `现在是 v${updatePrompt.current}`, updatePrompt && !updatePrompt.ready && updatePrompt.size > 0 && `下载 ${fmtUpdSize(updatePrompt.size)}`].filter(Boolean).join(' · ')}
      closeTip={!forceUpd && updBusy ? '转到后台更新' : undefined} onCancel={forceUpd ? undefined : () => setUpdatePrompt(null)}
      ok={updBusy ? '更新中…' : updErr ? '重试' : updatePrompt?.ready ? '立即重启' : '立即更新'} okDisabled={updBusy || !updatePrompt?.can_install} onOk={startUpdate}>
      {forceUpd && (
        <Box sx={({ palette }) => ({ mb: 1.4, px: 1.6, py: 1.15, borderRadius: 2, fontSize: 13, lineHeight: 1.7, color: 'text.primary', bgcolor: alpha(palette.primary.main, palette.mode === 'dark' ? 0.16 : 0.08) })}>
          {updatePrompt?.force_message || '求求你点一下更新吧 🥺 当前版本已经太旧啦，点一下几秒钟就自动升好，升级完才能继续愉快地用新功能哦～'}
        </Box>
      )}
      <Box data-morph-scroll sx={{ maxHeight: 190, overflowY: 'auto', px: 1.8, py: 1.3, borderRadius: 2, bgcolor: 'action.hover', userSelect: 'text' }}>
        {notes.map((t, i) => (
          <Box key={i} sx={{ display: 'flex', gap: 1, py: 0.35, fontSize: 13.5, lineHeight: 1.6 }}>
            {notes.length > 1 && <Box component="span" sx={{ width: 5, height: 5, borderRadius: '50%', bgcolor: 'primary.main', flexShrink: 0, mt: '8.5px' }} />}<span>{t}</span>
          </Box>
        ))}
      </Box>
      {updBusy && (
        <Box data-morph-in sx={{ mt: 1.8 }}>
          <Box sx={{ display: 'flex', fontSize: 12.5, fontWeight: 600, color: 'text.secondary', mb: 0.6 }}>
            <Box component="span" sx={{ flex: 1 }}>{upd.text || '正在下载更新…'}</Box>
            {typeof upd.pct === 'number' && <Box component="span" sx={{ color: 'primary.main', fontVariantNumeric: 'tabular-nums' }}>{upd.pct}%</Box>}
          </Box>
          <LinearProgress variant={typeof upd.pct === 'number' ? 'determinate' : 'indeterminate'} value={typeof upd.pct === 'number' ? upd.pct : undefined} sx={{ height: 6, borderRadius: 999 }} />
        </Box>
      )}
      <Reveal show={!!updErr}><Alert severity="error" sx={{ mt: 1.5, borderRadius: 2, py: 0.25 }}>{updErr}</Alert></Reveal>
      {updatePrompt && !updatePrompt.can_install && <Typography sx={{ fontSize: 12.5, color: 'warning.main', textAlign: 'center', mt: 1.2 }}>源码版不能自动更新</Typography>}
    </AskDialog>
  )
  const forceRel = !!macRelease?.force
  const releaseDialog = (
    <AskDialog open={!!macRelease} className="lg-clear-dialog" onClose={forceRel ? undefined : () => setMacRelease(null)} width={400} center={forceRel}
      top={forceRel ? <Box sx={({ palette }) => ({ width: 56, height: 56, borderRadius: '50%', mx: 'auto', mb: 1.4, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'primary.main', bgcolor: alpha(palette.primary.main, 0.12) })}><SystemUpdateAltRounded sx={{ fontSize: 26 }} /></Box> : undefined}
      title={forceRel ? '当前版本过旧，请更新到最新版' : macRelease?.text}
      text={platform.startsWith('linux') ? '下载最新的 .deb 或 .AppImage 覆盖安装，装好这一版之后就自带自动更新啦～' : '下载后替换「应用程序」里的工具箱，装好这一版之后就自带自动更新啦～'}
      ok={forceRel ? '去官网下载新版' : '打开下载页'}
      onOk={() => { if (macRelease) void api.open_url(macRelease.url); if (!forceRel) setMacRelease(null) }}>
      {forceRel && (
        <Box sx={({ palette }) => ({ px: 1.6, py: 1.15, borderRadius: 2, fontSize: 13, lineHeight: 1.7, color: 'text.primary', bgcolor: alpha(palette.primary.main, palette.mode === 'dark' ? 0.16 : 0.08) })}>
          {macRelease?.force_message || '求求你更新一下吧 🥺 这次升级之后就自带自动更新啦，以后再也不用手动去官网重装了～'}
        </Box>
      )}
    </AskDialog>
  )

  // 拖进窗口的文件：小工具开着就给它（按类型换到对应的那一页），否则上传到当前主机
  useEvent('drop:files', (paths: string[]) => {
    if (panelRef.current === 'tools') emitLocal('files:tools', paths)
    else if (!panelRef.current && !wallRef.current) emitLocal('files:ssh', paths)
  })
  const openUpdate = () => {
    if (upd.state === 'download') setMacRelease({ text: String(upd.text || ''), url: String(upd.url || ''), version: upd.version, force: upd.force, force_message: upd.force_message })
    else if (upd.version) setUpdatePrompt({
      version: String(upd.version), current: String(upd.current || version || ''), notes: String(upd.notes || ''),
      mode: String(upd.mode || 'payload'), size: Number(upd.size || 0), can_install: upd.can_install !== false,
      force: upd.force, force_message: upd.force_message, ready: upd.state === 'ready',
    })
  }
  useEvent('ui:open', (k: string) => { if (k === 'update') openUpdate(); else if (k === 'wall') openWall(true); else if (k === 'tools' || k === 'settings') setPanel(k) })
  useEvent('lan:received', (d: any) => {
    const add = d?.saved?.length || 0, upd = d?.updated?.length || 0
    if (!add && !upd) return
    const undo = async () => {
      const r: any = await api.host_share_lan_undo(d.undo).catch(() => null)
      if (!r?.ok) notify(r?.error || '撤销失败，请重试。')
      else if (r.kept?.length) notify(`${r.kept.join('、')} 之后又改过，没有撤销。`, 'warning')
    }
    notify(`${d.from || '局域网设备'} 发来主机：${[add && `新增 ${add} 台`, upd && `更新 ${upd} 台`].filter(Boolean).join('，')}`, 'success', d.undo ? { label: '撤销', run: () => void undo() } : undefined)
  })
  const closePanel = useCallback(() => setPanel(''), [])

  // 用顶部栏当标题栏：去掉系统标题栏；最大化状态要跟着窗口变化，好换最大化/还原图标
  const [zoomed, setZoomed] = useState(false)
  // 原生标题栏按钮（最小化/最大化/关闭由 Windows 画在右上角，悬停最大化有贴靠布局浮层）：后端返回按钮区大小（CSS 像素），这里给它留出位置
  const [cap, setCap] = useState<{ w: number; h: number } | null>(null)
  useEffect(() => {
    if (!ready || appMode !== 'app' || isRdeskWin) return
    if (platform === 'win32') {
      Promise.resolve(api.win_borderless(true)).then((r: any) => setCap(r && r.w ? r : null)).catch(() => setCap(null))
    } else if (platform === 'darwin') {
      setCap(null)
      Promise.resolve(api.win_borderless(macGlass)).then((r: any) => {
        setMacNativeGlass(Boolean(macGlass && r && r.native_glass))
        setMacNativePills(Boolean(macGlass && r && r.native_pills))
      }).catch(() => { setMacNativeGlass(false); setMacNativePills(false) })
    }
  }, [ready, appMode, platform, isRdeskWin, macGlass])
  // macOS 26+ 原生 NSGlassEffectView 胶囊同步：把顶栏内可见的 .lg-pill-group 精确坐标同步给 AppKit
  useEffect(() => {
    if (!macGlass || !macNativePills || !isReal()) return
    let raf = 0, lastKey = ''
    const collect = () => {
      raf = 0
      const nodes = document.querySelectorAll<HTMLElement>('#mj-corner .lg-pill-group, .lg-topbar .lg-pill-group')
      const rects: { x: number; y: number; w: number; h: number; r: number }[] = []
      for (const el of nodes) {
        const cs = getComputedStyle(el)
        if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) < 0.05) continue
        const r = el.getBoundingClientRect()
        if (r.width < 10 || r.height < 10) continue
        rects.push({
          x: Math.round(r.left * 2) / 2,
          y: Math.round(r.top * 2) / 2,
          w: Math.round(r.width * 2) / 2,
          h: Math.round(r.height * 2) / 2,
          r: Math.round((r.height / 2) * 2) / 2,
        })
      }
      const key = JSON.stringify(rects)
      if (key === lastKey) return
      lastKey = key
      void Promise.resolve((api as any).win_glass_rects?.(rects)).catch(() => { /* */ })
    }
    const sched = () => { if (!raf) raf = requestAnimationFrame(collect) }
    sched()
    const ro = new ResizeObserver(sched)
    const mo = new MutationObserver(sched)
    const corner = document.getElementById('mj-corner')
    const topbar = document.querySelector<HTMLElement>('.lg-topbar')
    if (corner) { ro.observe(corner); mo.observe(corner, { childList: true, subtree: true, attributes: true, attributeFilter: ['style', 'class'] }) }
    if (topbar) { ro.observe(topbar); mo.observe(topbar, { childList: true, subtree: true, attributes: true, attributeFilter: ['style', 'class'] }) }
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-rail', 'data-mac-fs', 'style'] })
    window.addEventListener('resize', sched)
    return () => {
      cancelAnimationFrame(raf); ro.disconnect(); mo.disconnect(); window.removeEventListener('resize', sched)
      void Promise.resolve((api as any).win_glass_rects?.([])).catch(() => { /* */ })
    }
  }, [macGlass, macNativePills])
  // 顶栏空白处：按下 = 交给 Windows 的标题栏拖动（移动 / 最大化时下拖还原 / 拖到屏幕边缘贴边分屏）；系统拖动会吞掉鼠标松开，所以双击自己用时间间隔判断
  const [nativeDrag, setNativeDrag] = useState(false)
  useEffect(() => { if (ready && appMode === 'app' && !isRdeskWin && isReal() && platform === 'win32') Promise.resolve(api.win_native_drag()).then((ok: any) => setNativeDrag(!!ok)).catch(() => { /* */ }) }, [ready, appMode, platform, isRdeskWin])
  // 顶栏空白处（主机名和右边图标之间）：把它的位置告诉后端，后端把这块从网页控件上挖掉，让 Windows 当真正的标题栏处理（拖动、贴边、顶端布局条、双击最大化）
  const blankRef = useRef<HTMLDivElement>(null)
  // 睡眠唤醒、切回来、从托盘叫回时后端发 chrome:resync：把网页现在的样子报一次，原生那几块记的旧状态以这里为准
  useEvent('chrome:resync', () => {
    const el = blankRef.current
    if (cap && el) void api.win_resync(backdropKeep(), physicalRect(el), !!document.getElementById('splash'))
  })
  useEffect(() => {
    if (!cap) return
    const send = () => {
      const el = blankRef.current; if (!el) return
      api.win_blank(physicalRect(el))
    }
    send()
    const ro = new ResizeObserver(send)
    for (const el of blankRef.current?.parentElement?.children || []) ro.observe(el)          // 左右两边一个变宽一个变窄时，空白处大小不变、位置会变
    window.addEventListener('resize', send)
    return () => { ro.disconnect(); window.removeEventListener('resize', send) }
  }, [cap])
  // F11 全屏（整个窗口盖住显示器和任务栏）：再按 F11 或点顶栏右边的按钮退出。远程桌面自己在全屏时（html[data-rd-fs]）F11 不处理，免得两边抢状态
  const [fs, setFs] = useState(false)
  useEffect(() => {
    const d = document.documentElement.dataset
    if (macGlass && fs) d.macFs = '1'
    else delete d.macFs
    return () => { delete d.macFs }
  }, [macGlass, fs])
  const toggleFs = useCallback(async () => {
    if (document.documentElement.dataset.rdFs) return
    if (document.fullscreenElement) { await document.exitFullscreen().catch(() => {}); return }      // 视频正全屏：先退出视频
    const cur = !!(await Promise.resolve(api.win_fs?.()).catch(() => false))
    const r = await Promise.resolve(api.win_fullscreen?.(!cur)).catch(() => cur)
    setFs(!!r)
  }, [])
  useEffect(() => {
    if (isRdeskWin) return
    const h = (e: KeyboardEvent) => {
      const id = match(e)
      if (id !== 'fullscreen' && (id !== 'settings' || elsewhere(e))) return
      e.preventDefault(); e.stopPropagation()      // 捕获阶段先拿到，终端/编辑器不会把它当普通按键
      if (e.repeat) return
      if (id === 'fullscreen') void toggleFs()
      else setPanel('settings')
    }
    window.addEventListener('keydown', h, true)
    return () => window.removeEventListener('keydown', h, true)
  }, [isRdeskWin, toggleFs])
  // 视频点了自己的全屏按钮：网页只能铺满工具箱窗口，顶栏挖开的两块（空白处、窗口按钮）还会露在画面上，所以把窗口一起切成整屏；退出时恢复原样（原来就是 F11 全屏的不动）
  useEffect(() => {
    if (isRdeskWin || macGlass) return
    let ours = false, busy = Promise.resolve()
    const sync = () => {
      busy = busy.then(async () => {
        const want = !!document.fullscreenElement
        if (want === ours) return
        if (want && (await api.win_fs?.())) return
        ours = !!(await api.win_fullscreen?.(want))
        setFs(ours)
      }).catch(() => {})
    }
    document.addEventListener('fullscreenchange', sync)
    return () => document.removeEventListener('fullscreenchange', sync)
  }, [isRdeskWin, macGlass])
  const lastBarDown = useRef(0)
  const barDown = useCallback((e: { button: number; target: unknown; currentTarget: unknown }) => {
    if (nativeDrag || e.button !== 0 || e.target !== e.currentTarget) return
    const now = Date.now()
    if (now - lastBarDown.current < 450) { lastBarDown.current = 0; api.win_cmd('toggle'); return }
    lastBarDown.current = now
    api.win_drag()
  }, [nativeDrag])
  useEffect(() => {
    if (isRdeskWin) return
    let t: any
    const f = () => { clearTimeout(t); t = setTimeout(() => api.win_zoomed().then((z: boolean) => setZoomed(!!z)), 120) }
    if (isReal()) api.win_zoomed().then((z: boolean) => setZoomed(!!z))
    const syncFs = () => { Promise.resolve(api.win_fs?.()).then((v: any) => setFs(!!v)).catch(() => { /* */ }) }       // 远程桌面全屏退出等也会改窗口状态，随窗口大小变化同步一次
    window.addEventListener('resize', syncFs)
    window.addEventListener('resize', f); return () => { window.removeEventListener('resize', f); window.removeEventListener('resize', syncFs); clearTimeout(t) }
  }, [isRdeskWin])
  // 原生顶栏区域的换色在上面按 mode 变化后做（等网页画完新主题）
  const changePref = useCallback((m: 'light' | 'dark' | 'system') => {
    setPref(m); api.settings_set('theme', m)
  }, [])      // 引用要稳定，页面组件才能 memo
  if (!ready) return null
  if (isRdeskWin) return <ThemeProvider theme={theme}><RemoteDesktopWindow alias={rdeskWinAlias} dark={mode === 'dark'} /></ThemeProvider>
  if (appMode !== 'app') return <ThemeProvider theme={theme}>{appMode === 'installer' ? <Installer /> : <Uninstaller />}</ThemeProvider>
  const showWinBtns = linuxFrame || windowsPreview || (isReal() && !cap && platform === 'win32')
  // macOS 26/27 原生 SDK 下红绿灯为 close(19..33) mini(42..56) zoom(65..79) cy=26，右沿 79px + 13px 呼吸安全区 = 92px
  const macTrafficW = fs ? 14 : 92
  return (
    <ThemeProvider theme={theme}>
      {updateDialog}
      {releaseDialog}
      <Paper square elevation={0} className={macGlass ? 'macos mac-glass layout' : 'windows layout'} sx={({ palette }) => ({ bgcolor: macGlass ? 'transparent' : palette.background.paper })}>
        {/* 左上角：Windows 与主机列表同底贴边；macOS Liquid Glass 通顶通左连续侧栏，预留红绿灯安全区并与 52px 顶栏同轴居中 */}
        <Box id="mj-corner" data-mj-left className={macGlass ? 'lg-corner' : undefined} onMouseDown={barDown}
          sx={macGlass ? {
            position: 'absolute', left: 0, top: 0, zIndex: 4, width: 'var(--mj-left, 272px)', height: 52,
            boxSizing: 'border-box', pl: `${macTrafficW}px`, pr: '10px', display: 'flex', alignItems: 'center', gap: 0.75, overflow: 'hidden', userSelect: 'none',
            'html[data-rail] &': { width: `${macTrafficW}px`, pl: 0, pr: 0, pointerEvents: 'none' },
            'html[data-rail] & .full, html[data-rail] & .mark': { display: 'none !important' },
            'html:not([data-rail]) & .mark': { display: 'none !important' },
          } : {
            position: 'absolute', left: 0, top: 0, zIndex: 2, height: 47, boxSizing: 'border-box',
            // 右边这 1px 是主机列表旁的竖线接到顶栏里的那一段，正好和分隔条上的线同一列
            width: wall ? 'var(--mj-left, 180px)' : 'calc(var(--mj-left, 180px) + 1px)', borderRight: wall ? 0 : 1, borderColor: 'divider', pl: 1.5, pr: 0.6, display: 'flex', alignItems: 'center', overflow: 'hidden', userSelect: 'none', bgcolor: wall ? 'transparent' : 'background.default',
            'html[data-rail] &': { pl: '10px', pr: 0 }, 'html[data-rail] & .full, html:not([data-rail]) & .mark': { display: 'none !important' },
            ...(nativeDrag ? { WebkitAppRegion: 'drag', '& > *': { WebkitAppRegion: 'no-drag' } } : {}),
          }}>
          <Logo className="full" dark={mode === 'dark'} height={macGlass ? 15 : 17} style={{ display: 'block', flexShrink: 0, pointerEvents: 'none' }} />
          <Logo className="mark" mark dark={mode === 'dark'} height={17} style={{ display: 'block', flexShrink: 0, pointerEvents: 'none' }} />
          <Box id="mj-bar-list" onMouseDown={(e) => e.stopPropagation()} sx={{ ml: 'auto', display: wall ? 'none' : 'flex', alignItems: 'center', flexShrink: 0 }} />
        </Box>
        <Box className={macGlass ? 'lg-topbar' : undefined} onMouseDown={barDown}
          sx={macGlass ? {
            flex: '0 0 52px', display: 'flex', alignItems: 'center', gap: 1, pl: 0, pr: '12px', userSelect: 'none', overflow: 'visible',
          } : {
            flex: '0 0 46px', display: 'flex', alignItems: 'center', gap: 0.3, pl: 0, pr: fs ? 1.5 : cap ? `${cap.w}px` : showWinBtns ? 0 : 1.5, borderBottom: 1, borderColor: 'divider', userSelect: 'none', overflow: 'hidden',
            ...(nativeDrag ? { WebkitAppRegion: 'drag', '& > *:not(.btns)': { WebkitAppRegion: 'no-drag' } } : {}),
          }}>
          {macGlass && <Box className="lg-topbar-right-bg" data-mj-left />}
          <Box data-mj-left sx={{
            width: macGlass ? 'calc(var(--mj-left, 272px) + 14px)' : 'calc(var(--mj-left, 180px) + 14px)',
            flexShrink: 0, pointerEvents: 'none', position: 'relative', zIndex: 1,
            ...(macGlass ? { 'html[data-rail] &': { width: `${macTrafficW}px` } } : {}),
          }} />
          {macGlass && <Box id="mj-bar-rail-tools" onMouseDown={(e) => e.stopPropagation()} sx={{ display: wall ? 'none' : 'flex', alignItems: 'center', flexShrink: 0, position: 'relative', zIndex: 1, '&:empty': { display: 'none' } }} />}
          <Box id="mj-bar-host" onMouseDown={(e) => e.stopPropagation()} sx={{ display: 'flex', alignItems: 'center', minWidth: 0, position: 'relative', zIndex: 1, '&:empty': { display: 'none' } }} />
          <Box ref={blankRef} sx={{ flex: '1 0 24px', alignSelf: 'stretch', position: 'relative', zIndex: 1, ...(nativeDrag ? { WebkitAppRegion: 'drag' } : {}) }} onMouseDown={barDown} />
          {/* 当前主机的图标，由主机页挂进来 */}
          <Box
            id="mj-bar-tools"
            onMouseDown={(e) => e.stopPropagation()}
            sx={{
              display: 'flex',
              alignItems: 'center',
              flexShrink: 0,
              position: 'relative',
              zIndex: 1,
              '&:empty': { display: 'none' },
              mr: macGlass ? 0 : 1,
              ...(nativeDrag ? { WebkitAppRegion: 'no-drag' } : {}),
            }}
          />
          {/* 有新版本或正在更新时才出现；平时版本号和检查更新在头像菜单里 */}
          {(upd.state === 'available' || upd.state === 'download' || upd.state === 'ready') && upd.version ? (
            <Box
              className={macGlass ? 'lg-pill-group lg-upd-pill' : undefined}
              onMouseDown={(e) => e.stopPropagation()}
              onClick={openUpdate}
              title={`当前 v${version} · 点击查看并更新到 v${upd.version}`}
              sx={({ palette }) => ({
                position: 'relative', zIndex: 1,
                display: 'flex', alignItems: 'center', gap: 0.55, px: 1, height: macGlass ? 38 : 25, borderRadius: 999,
                cursor: 'pointer', flexShrink: 0, mr: showWinBtns ? 1.2 : macGlass ? 0 : 0.6, fontSize: macGlass ? 12.5 : 12, fontWeight: 600,
                color: palette.primary.main,
                ...(macGlass ? {} : { background: alpha(palette.primary.main, mode === 'dark' ? 0.18 : 0.1), '&:hover': { bgcolor: alpha(palette.primary.main, mode === 'dark' ? 0.28 : 0.16) } }),
                ...(nativeDrag ? { WebkitAppRegion: 'no-drag' } : {}),
              })}
            >
              <span>新版本 v{upd.version}</span>
            </Box>
          ) : upd.state === 'busy' ? (
            <Box
              className={macGlass ? 'lg-pill-group lg-upd-pill' : undefined}
              onMouseDown={(e) => e.stopPropagation()}
              title={upd.text}
              sx={{
                position: 'relative', zIndex: 1,
                display: 'flex', alignItems: 'center', gap: 0.6, px: 1, height: macGlass ? 38 : 25, borderRadius: 999,
                color: 'primary.main', bgcolor: macGlass ? undefined : 'action.hover', fontSize: macGlass ? 12.5 : 12, fontWeight: 600, flexShrink: 0,
                mr: showWinBtns ? 1.2 : macGlass ? 0 : 0.6,
                ...(nativeDrag ? { WebkitAppRegion: 'no-drag' } : {}),
              }}
            >
              <SyncRounded sx={{ fontSize: 14, animation: 'mj-upd-spin 0.9s linear infinite', '@keyframes mj-upd-spin': { from: { transform: 'rotate(0deg)' }, to: { transform: 'rotate(360deg)' } } }} />
              <span>{upd.text || '正在更新…'}</span>
            </Box>
          ) : null}
          {fs && (
            <Box className={macGlass ? 'lg-pill-group' : undefined} onMouseDown={(e) => e.stopPropagation()} onClick={() => void toggleFs()} title="退出全屏（F11）"
              sx={{ position: 'relative', zIndex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', width: macGlass ? 38 : 28, height: macGlass ? 38 : 28, borderRadius: macGlass ? 999 : 1.5, cursor: 'pointer', flexShrink: 0, color: 'text.secondary', '&:hover': { bgcolor: macGlass ? 'var(--lg-glass-btn-hover)' : 'action.hover', color: 'text.primary' }, ...(nativeDrag ? { WebkitAppRegion: 'no-drag' } : {}) }}>
              <FullscreenExitRounded sx={{ fontSize: macGlass ? 20 : 19 }} />
            </Box>
          )}
          {showWinBtns && !fs && (
            <Box className="btns" aria-hidden={windowsPreview || undefined} sx={{ display: 'flex', alignSelf: 'stretch', flexShrink: 0,
              ...(linuxFrame && { alignItems: 'center', gap: 1, pl: 0.75, pr: 1.25 }) }}>
              {[
                { t: '最小化', f: () => api.win_cmd('min'), i: <HorizontalRuleRounded sx={{ fontSize: 18 }} /> },
                { t: zoomed ? '还原' : '最大化', f: () => api.win_cmd('toggle'), i: zoomed ? <FilterNoneRounded sx={{ fontSize: 14 }} /> : <CropSquareRounded sx={{ fontSize: 16 }} /> },
                { t: '关闭', f: () => api.win_cmd('close'), i: <CloseRounded sx={{ fontSize: 17 }} />, close: true },
              ].map((b) => (
                linuxFrame ? <Box component="button" type="button" key={b.t} title={b.t} aria-label={b.t} onClick={b.f}
                  sx={{ width: 25, height: 25, p: 0, border: 0, borderRadius: '50%', display: 'grid', placeItems: 'center',
                    color: 'text.primary', bgcolor: 'action.selected', cursor: 'default', '& svg': { fontSize: 16 },
                    '&:hover': { bgcolor: b.close ? 'error.main' : 'action.disabledBackground', ...(b.close && { color: '#fff' }) } }}>{b.i}</Box> :
                <Box key={b.t} title={windowsPreview ? undefined : b.t} onClick={windowsPreview ? undefined : b.f}
                  sx={{ width: 46, display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'default', color: 'text.secondary',
                    ...(!windowsPreview && { '&:hover': { bgcolor: b.close ? '#e81123' : 'action.hover', color: b.close ? '#fff' : 'text.primary' } }) }}>{b.i}</Box>
              ))}
            </Box>
          )}
        </Box>
        <Box sx={{ flex: 1, minHeight: 0, position: 'relative' }}>
          {/* 看监控时主机页藏起来但不卸载：开着的终端、文件都留着；visibility 不改大小，回来不用重排 */}
          <Box sx={{ height: '100%', visibility: wall ? 'hidden' : 'visible' }}>
            <ErrorBoundary name="“主机”页">
              {windowsPreview ? <SshPage active initialHost={previewExperiment.host} initialFile={previewExperiment.file} /> : <Hosts active={!wall} macGlass={macGlass} />}
            </ErrorBoundary>
          </Box>
          {wall && <ErrorBoundary name="大屏模式"><MonitorWall fs={fs} onFs={toggleFs} onExit={() => openWall(false)} /></ErrorBoundary>}
        </Box>
      </Paper>
      {!windowsPreview && <>
        <ToolsDialog open={panel === 'tools'} onClose={closePanel} />
        <PanelDialog open={panel === 'settings'} onClose={closePanel} label="设置" width={720} height={486} head={<Typography sx={{ fontSize: 17, fontWeight: 700 }}>设置</Typography>}>
          <ErrorBoundary name="设置"><Settings pref={pref} setPref={changePref} version={version} /></ErrorBoundary>
        </PanelDialog>
      </>}
      <NoticeHost />
      <ShareToast />
      <ShareApprovalDialog />
    </ThemeProvider>
  )
}
