// 版式取自 clash-verge-rev（GPL-3.0）：pages/_layout.tsx、components/layout/layout-sidebar.tsx、layout-item.tsx
import CloseRounded from '@mui/icons-material/CloseRounded'
import CropSquareRounded from '@mui/icons-material/CropSquareRounded'
import FilterNoneRounded from '@mui/icons-material/FilterNoneRounded'
import FullscreenExitRounded from '@mui/icons-material/FullscreenExitRounded'
import HorizontalRuleRounded from '@mui/icons-material/HorizontalRuleRounded'
import ErrorOutline from '@mui/icons-material/ErrorOutline'
import SyncRounded from '@mui/icons-material/SyncRounded'
import SystemUpdateAltRounded from '@mui/icons-material/SystemUpdateAltRounded'
import { Alert, alpha, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle, LinearProgress, Paper, ThemeProvider, Typography } from '@mui/material'
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'

import Logo from './components/logo'
import { api, emitLocal, isReal } from './bridge'
import { NavIcon } from './components/nav-icons'
import { initSettings, useEvent } from './hooks'
import { previewExperiment } from './mock'
import { HostShareNotice, ShareApprovalDialog, ShareToast } from './components/share-people'
import RemoteDesktopWindow from './components/remote-desktop-window'
import FilesPage from './pages/files'
import { ErrorBoundary } from './components/error-boundary'
import { NoticeHost } from './components/notice'
import { QuickOpen } from './components/quick-open'
import SearchRounded from '@mui/icons-material/SearchRounded'
import LibraryPage from './pages/library'
import OnlinePage from './pages/online'
import { Installer, Uninstaller } from './pages/installer'
import SecurityPage from './pages/security'
import SettingsPage from './pages/settings'
import SshPage from './pages/ssh'
import { buildTheme } from './theme'

// 图书馆页（检索 + 服务器取 PDF）先关闭：页面还在，要恢复把它改成 true
const SHOW_LIBRARY = false

const NAV = [
  { key: 'ssh', label: 'SSH管理', icon: <NavIcon k="ssh" />, Page: memo(SshPage), files: 'files:ssh' },
  { key: 'files', label: '文件处理', icon: <NavIcon k="files" />, Page: memo(FilesPage), files: '' },
  { key: 'security', label: '设备安全', icon: <NavIcon k="security" />, Page: memo(SecurityPage), files: '' },
  ...(SHOW_LIBRARY ? [{ key: 'library', label: '图书馆', icon: <NavIcon k="library" />, Page: memo(LibraryPage), files: '' }] : []),
  { key: 'online', label: '在线工具', icon: <NavIcon k="online" />, Page: memo(OnlinePage), files: '' },
  { key: 'settings', label: '设置', icon: <NavIcon k="settings" />, Page: memo(SettingsPage), files: '' },
]

// 顶部栏里每项压成两个字，完整名字放在悬停提示里
const SHORT: Record<string, string> = { files: '文件', ssh: '主机', security: '安全', library: '图书馆', online: '工具', settings: '设置' }

export default function App() {
  const [ready, setReady] = useState(false)
  const [pref, setPref] = useState<'light' | 'dark' | 'system'>('light')
  const [sysDark, setSysDark] = useState(() => window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false)
  const mode: 'light' | 'dark' = pref === 'system' ? (sysDark ? 'dark' : 'light') : pref
  const [page, setPage] = useState(0)
  const [upd, setUpd] = useState<{ state: string; text: string; pct?: number; version?: string; current?: string; notes?: string; mode?: string; size?: number; can_install?: boolean; url?: string }>({ state: 'ok', text: '最新' })
  const [updatePrompt, setUpdatePrompt] = useState<{ version: string; current: string; notes: string; mode: string; size: number; can_install: boolean } | null>(null)
  const [updBusy, setUpdBusy] = useState(false)
  const [updErr, setUpdErr] = useState('')
  const [updCheckMsg, setUpdCheckMsg] = useState('')
  const manualUpdCheckRef = useRef(false)
  const updMsgTimerRef = useRef<number | null>(null)
  const [macRelease, setMacRelease] = useState<{ text: string; url: string } | null>(null)
  const [version, setVersion] = useState('')
  const [platform, setPlatform] = useState('')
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
  const pageRef = useRef(0); pageRef.current = page

  useEffect(() => {
    api.app_info().then((i: any) => {
      initSettings(i.settings); setVersion(i.version); setPlatform(i.platform || ''); setAppMode(i.mode || 'app')
      const q = new URLSearchParams(location.search)
      const t = i.settings?.theme
      setPref(q.get('dark') || q.get('t') === 'dark' ? 'dark' : q.get('t') === 'light' ? 'light' : t === 'dark' || t === 'system' ? t : 'light')
      const pq = windowsPreview ? 'ssh' : q.get('page')
      const pk = pq === 'ppt' || pq === 'convert' || pq === 'pdf' ? 'files' : pq
      const k = NAV.findIndex((n) => n.key === pk); if (k >= 0) setPage(k)
      setReady(true)
    })
  }, [windowsPreview])
  // 浏览器里第一次 new RTCPeerConnection 要初始化 WebRTC，实测约 700ms 会卡住主线程；设备安全页要用它测 WebRTC 泄露。
  // 启动后趁空闲先热身一次，避免用户第一次点“设备安全”时卡住切页。
  useEffect(() => {
    if (!ready || windowsPreview || isRdeskWin) return
    const t = setTimeout(() => { try { new RTCPeerConnection({}).close() } catch { /* */ } }, 2500)
    return () => clearTimeout(t)
  }, [ready, windowsPreview, isRdeskWin])
  const theme = useMemo(() => buildTheme(mode), [mode])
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
  useEffect(() => {
    if (!(ready && appMode === 'app') || isRdeskWin) return
    // 第一帧画新主题，第二帧之后 WebView2 才把它合成上屏（实测只等一帧时原生那块仍会早 20~40ms），所以等两帧
    let t: any, r2 = 0
    const r = requestAnimationFrame(() => { r2 = requestAnimationFrame(() => { t = setTimeout(() => api.set_titlebar(mode), 0) }) })
    return () => { cancelAnimationFrame(r); cancelAnimationFrame(r2); clearTimeout(t) }
  }, [mode, ready, appMode, isRdeskWin])
  // 弹窗（MUI 遮罩）打开时，顶栏里原生的那一块也要压暗：监听遮罩出现/消失，告诉后端。（菜单的遮罩是透明的，不算）
  useEffect(() => {
    if (!ready || appMode !== 'app' || !isReal() || isRdeskWin) return
    let dim = 1
    // 按遮罩当前的真实不透明度判断（关闭时 MUI 会让遮罩留在 DOM 里一小会儿，只是 opacity 变 0），所以 style/class 变化也要看；下一帧合并一次。
    // 传给后端的是网页被压暗后剩下的亮度：弹窗里再弹确认框时两层遮罩叠加（50% × 50% = 25%），原生那块也要跟着压到同样暗，不然右上角发白
    const check = () => {
      let keep = 1
      for (const b of document.querySelectorAll('.MuiBackdrop-root:not(.MuiBackdrop-invisible)')) {
        const cs = getComputedStyle(b)
        if (parseFloat(cs.opacity) <= 0.5) continue
        const m = cs.backgroundColor.match(/rgba?\(([^)]+)\)/)
        const a = m ? parseFloat(m[1].split(',')[3] ?? '1') : 0
        if (a > 0) keep *= 1 - Math.min(1, a)
      }
      keep = Math.round(keep * 100) / 100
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
    const mq = window.matchMedia?.('(prefers-color-scheme: dark)'); if (!mq) return
    const f = (e: MediaQueryListEvent) => setSysDark(e.matches)
    mq.addEventListener('change', f); return () => mq.removeEventListener('change', f)
  }, [])
  useEvent('update:state', (d: any) => {
    setUpd(d)
    if (d?.state === 'busy') { setUpdBusy(true); setUpdErr('') }
    else if (d?.state === 'err') { setUpdBusy(false); setUpdErr(d?.text || '更新失败，请稍后重试') }
    else if (d?.state === 'ok') { setUpdBusy(false); setUpdErr('') }
    // 确认窗开着时又出了更新的版本：换成新的，装的就是它
    else if (d?.state === 'available') setUpdatePrompt((p) => (p && p.version !== d.version ? { ...p, version: String(d.version), notes: String(d.notes || ''), mode: String(d.mode || 'payload'), size: Number(d.size || 0) } : p))
    if (manualUpdCheckRef.current && d?.state !== 'busy') {
      manualUpdCheckRef.current = false
      if (updMsgTimerRef.current !== null) window.clearTimeout(updMsgTimerRef.current)
      if (d?.state === 'ok') {
        setUpdCheckMsg('已是最新')
        updMsgTimerRef.current = window.setTimeout(() => setUpdCheckMsg(''), 3000)
      } else if (d?.state === 'err') {
        setUpdCheckMsg('检查失败')
        updMsgTimerRef.current = window.setTimeout(() => setUpdCheckMsg(''), 3500)
      } else {
        setUpdCheckMsg('')
      }
    }
  })
  const triggerManualCheck = () => {
    if (updBusy) return
    if (updMsgTimerRef.current !== null) {
      window.clearTimeout(updMsgTimerRef.current)
      updMsgTimerRef.current = null
    }
    manualUpdCheckRef.current = true
    setUpdCheckMsg('检查中…')
    api.update_check().catch(() => {
      manualUpdCheckRef.current = false
      setUpdCheckMsg('检查失败')
      updMsgTimerRef.current = window.setTimeout(() => setUpdCheckMsg(''), 3500)
    })
  }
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
  const updateDialog = (
    <Dialog
      open={!!updatePrompt}
      onClose={() => { if (!updBusy) setUpdatePrompt(null) }}
      maxWidth="xs"
      fullWidth
      PaperProps={{ sx: { borderRadius: 3 } }}
    >
      <DialogTitle sx={{ display: 'flex', alignItems: 'center', gap: 1, pb: 1, fontWeight: 700 }}>
        <SystemUpdateAltRounded color="primary" sx={{ fontSize: 22 }} />
        <span>发现新版本 v{updatePrompt?.version}</span>
      </DialogTitle>
      <DialogContent sx={{ pt: 0.5 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.8, flexWrap: 'wrap', mb: 1.5 }}>
          {updatePrompt?.current && (
            <Chip size="small" label={`当前 v${updatePrompt.current}`} variant="outlined" sx={{ height: 22, fontSize: 12 }} />
          )}
          {updatePrompt && updatePrompt.size > 0 && (
            <Chip
              size="small"
              color="primary"
              variant="outlined"
              label={`${updatePrompt.mode === 'payload' ? '增量更新' : '完整安装包'} · ${fmtUpdSize(updatePrompt.size)}`}
              sx={{ height: 22, fontSize: 12 }}
            />
          )}
        </Box>
        <Box sx={{
          p: 1.4, borderRadius: 2, bgcolor: 'action.hover', border: 1, borderColor: 'divider',
          maxHeight: 180, overflowY: 'auto',
        }}>
          <Typography variant="body2" sx={{ color: 'text.primary', whiteSpace: 'pre-wrap', lineHeight: 1.6 }}>
            {updatePrompt?.notes || '修复若干已知问题并优化使用体验。'}
          </Typography>
        </Box>
        {updBusy && (
          <Box sx={{ mt: 2 }}>
            <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.5 }}>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                {upd.text || '正在下载更新…'}
              </Typography>
              {typeof upd.pct === 'number' && (
                <Typography variant="caption" color="primary" sx={{ fontFamily: 'Consolas, monospace', fontWeight: 700 }}>
                  {upd.pct}%
                </Typography>
              )}
            </Box>
            <LinearProgress
              variant={typeof upd.pct === 'number' ? 'determinate' : 'indeterminate'}
              value={typeof upd.pct === 'number' ? upd.pct : undefined}
              sx={{ height: 6, borderRadius: 999 }}
            />
          </Box>
        )}
        {updErr && (
          <Alert severity="error" sx={{ mt: 1.5, borderRadius: 2, py: 0.25 }}>{updErr}</Alert>
        )}
        {updatePrompt && !updatePrompt.can_install && (
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1.2 }}>
            当前为源码开发模式，暂不支持自动替换安装。
          </Typography>
        )}
      </DialogContent>
      <DialogActions sx={{ px: 2.5, pb: 2, pt: 0.5 }}>
        <Button onClick={() => setUpdatePrompt(null)} sx={{ borderRadius: 2, textTransform: 'none' }}>
          {updBusy ? '后台更新' : '暂不更新'}
        </Button>
        {updatePrompt?.can_install && (
          <Button
            variant="contained"
            disabled={updBusy}
            onClick={startUpdate}
            sx={{ borderRadius: 2, textTransform: 'none', fontWeight: 600, px: 2 }}
          >
            {updBusy ? '更新中…' : updErr ? '重试更新' : '立即更新'}
          </Button>
        )}
      </DialogActions>
    </Dialog>
  )
  const releaseDialog = <Dialog open={!!macRelease} onClose={() => setMacRelease(null)}>
    <DialogTitle>{macRelease?.text}</DialogTitle>
    <DialogContent><DialogContentText>{platform.startsWith('linux') ? '打开发布页，下载最新版 .deb 或 .AppImage 安装包更新工具箱。' : '打开发布页，下载 Apple 芯片或 Intel 的安装包，然后替换「应用程序」里的工具箱。'}</DialogContentText></DialogContent>
    <DialogActions>
      <Button onClick={() => setMacRelease(null)}>稍后</Button>
      <Button variant="contained" onClick={() => { if (macRelease) void api.open_url(macRelease.url); setMacRelease(null) }}>打开下载页</Button>
    </DialogActions>
  </Dialog>

  // 拖进窗口的文件：SSH 页直接上传；其余页面按文件类型自动切到「文件处理」里对应的子功能（PDF / 演示文稿 / 音视频图片）
  useEvent('drop:files', async (paths: string[]) => {
    const cur = NAV[pageRef.current]
    const at = (k: string) => NAV.findIndex((n) => n.key === k)
    if (cur.key === 'ssh') {
      emitLocal('files:ssh', paths)
      return
    }
    const fIdx = at('files')
    if (fIdx < 0) return
    if ((await api.file_info(paths, 'pdf')).length) {
      setPage(fIdx)
      setTimeout(() => emitLocal('files:pdf', paths), 0)
    } else if ((await api.file_info(paths, 'ppt')).length) {
      setPage(fIdx)
      setTimeout(() => emitLocal('files:ppt', paths), 0)
    } else if ((await api.file_info(paths, 'media')).length) {
      setPage(fIdx)
      setTimeout(() => emitLocal('files:convert', paths), 0)
    } else if (cur.key === 'files') {
      emitLocal('files:active', paths)
    }
  })

  // 用顶部栏当标题栏：去掉系统标题栏；最大化状态要跟着窗口变化，好换最大化/还原图标
  const [zoomed, setZoomed] = useState(false)
  // 原生标题栏按钮（最小化/最大化/关闭由 Windows 画在右上角，悬停最大化有贴靠布局浮层）：后端返回按钮区大小（CSS 像素），这里给它留出位置
  const [cap, setCap] = useState<{ w: number; h: number } | null>(null)
  useEffect(() => { if (ready && appMode === 'app' && !isRdeskWin && platform === 'win32') Promise.resolve(api.win_borderless(true)).then((r: any) => setCap(r && r.w ? r : null)).catch(() => setCap(null)) }, [ready, appMode, platform, isRdeskWin])
  // 顶栏空白处：按下 = 交给 Windows 的标题栏拖动（移动 / 最大化时下拖还原 / 拖到屏幕边缘贴边分屏）；系统拖动会吞掉鼠标松开，所以双击自己用时间间隔判断
  const [nativeDrag, setNativeDrag] = useState(false)
  useEffect(() => { if (ready && appMode === 'app' && !isRdeskWin && isReal() && platform === 'win32') Promise.resolve(api.win_native_drag()).then((ok: any) => setNativeDrag(!!ok)).catch(() => { /* */ }) }, [ready, appMode, platform, isRdeskWin])
  // 顶栏空白处（导航和版本号之间）：把它的位置告诉后端，后端把这块从网页控件上挖掉，让 Windows 当真正的标题栏处理（拖动、贴边、顶端布局条、双击最大化）
  const blankRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!cap) return
    const send = () => {
      const el = blankRef.current; if (!el) return
      const r = el.getBoundingClientRect(), k = window.devicePixelRatio || 1
      api.win_blank([Math.round(r.left * k), Math.round(r.top * k), Math.round(r.right * k), Math.round(r.bottom * k)])
    }
    send()
    const ro = new ResizeObserver(send)
    if (blankRef.current) ro.observe(blankRef.current)
    window.addEventListener('resize', send)
    return () => { ro.disconnect(); window.removeEventListener('resize', send) }
  }, [cap])
  // F11 全屏（整个窗口盖住显示器和任务栏）：再按 F11 或点顶栏右边的按钮退出。远程桌面自己在全屏时（html[data-rd-fs]）F11 不处理，免得两边抢状态
  const [fs, setFs] = useState(false)
  const toggleFs = useCallback(async () => {
    if (document.documentElement.dataset.rdFs) return
    const cur = !!(await Promise.resolve(api.win_fs?.()).catch(() => false))
    const r = await Promise.resolve(api.win_fullscreen?.(!cur)).catch(() => cur)
    setFs(!!r)
  }, [])
  useEffect(() => {
    if (isRdeskWin) return
    const h = (e: KeyboardEvent) => {
      if (e.key !== 'F11' || e.ctrlKey || e.altKey || e.shiftKey || e.metaKey) return
      e.preventDefault(); e.stopPropagation(); void toggleFs()      // 捕获阶段先拿到，终端/编辑器不会把它当普通按键
    }
    window.addEventListener('keydown', h, true)
    return () => window.removeEventListener('keydown', h, true)
  }, [isRdeskWin, toggleFs])
  const lastBarDown = useRef(0)
  const barDown = useCallback((e: { button: number; target: unknown; currentTarget: unknown }) => {
    if (nativeDrag || e.button !== 0 || e.target !== e.currentTarget) return
    const now = Date.now()
    if (now - lastBarDown.current < 450) { lastBarDown.current = 0; api.win_cmd('toggle'); return }
    lastBarDown.current = now
    api.win_drag()
  }, [])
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
  const showWinBtns = windowsPreview || (isReal() && !cap && platform === 'win32')
  return (
    <ThemeProvider theme={theme}>
      {updateDialog}
      {releaseDialog}
      <Paper square elevation={0} className="windows layout" sx={({ palette }) => ({ bgcolor: palette.background.paper })}>
        <Box onMouseDown={barDown}
          sx={{ flex: '0 0 46px', display: 'flex', alignItems: 'center', gap: 0.3, pl: 1.5, pr: fs ? 1.5 : cap ? `${cap.w}px` : showWinBtns ? 0 : 1.5, borderBottom: 1, borderColor: 'divider', userSelect: 'none', overflow: 'hidden',
            ...(nativeDrag ? { WebkitAppRegion: 'drag', '& > *:not(.btns)': { WebkitAppRegion: 'no-drag' } } : {}) }}>
          <Logo dark={mode === 'dark'} height={17} style={{ display: 'block', marginRight: 12, flexShrink: 0 }} />
          {NAV.map((n, i) => (
            <Box key={n.key} onClick={() => setPage(i)} title={n.label}
              sx={({ palette: { mode: m, primary } }) => ({ display: 'flex', alignItems: 'center', gap: 0.6, px: 1.1, height: 28, borderRadius: 1.5, cursor: 'pointer', flexShrink: 0, whiteSpace: 'nowrap', fontSize: 13, fontWeight: 600, color: 'text.primary',
                '& svg': { fontSize: 15 }, bgcolor: i === page ? alpha(primary.main, m === 'light' ? 0.1 : 0.25) : 'transparent', '&:hover': { bgcolor: i === page ? undefined : 'action.hover' } })}>
              {n.icon}{SHORT[n.key] || n.label}
            </Box>
          ))}
          {!windowsPreview && (
            <Box component="button" type="button" aria-label="快速跳转" title="快速跳转：主机、文件、页面（Ctrl+K）" onMouseDown={(e) => e.stopPropagation()} onClick={() => window.dispatchEvent(new Event('mj-quick-open'))}
              sx={{ display: 'flex', alignItems: 'center', justifyContent: 'center', width: 30, height: 28, ml: 0.3, border: 0, borderRadius: 1.5, bgcolor: 'transparent', cursor: 'pointer', flexShrink: 0, color: 'text.secondary', '&:hover': { bgcolor: 'action.hover', color: 'text.primary' } }}>
              <SearchRounded sx={{ fontSize: 18 }} />
            </Box>
          )}
          <Box ref={blankRef} sx={{ flex: 1, alignSelf: 'stretch', ...(nativeDrag ? { WebkitAppRegion: 'drag' } : {}) }} onMouseDown={barDown} />
          {/* 远程桌面进行中时由主机页通过 Portal 挂入顶栏右侧，省去下方 50px 二级工具栏 */}
          <Box
            id="mj-titlebar-rdesk-slot"
            onMouseDown={(e) => e.stopPropagation()}
            sx={{
              display: 'flex',
              alignItems: 'center',
              flexShrink: 0,
              '&:empty': { display: 'none' },
              mr: 1,
              ...(nativeDrag ? { WebkitAppRegion: 'no-drag' } : {}),
            }}
          />
          {/* 顶栏右上角：常驻当前版本号 + 检查更新入口；有新版时高亮提示，点击弹出更新窗口 */}
          {(upd.state === 'available' || upd.state === 'download') && upd.version ? (
            <Box
              onMouseDown={(e) => e.stopPropagation()}
              onClick={() => upd.state === 'download' ? setMacRelease({ text: String(upd.text || ''), url: String(upd.url || '') }) : setUpdatePrompt({
                version: String(upd.version),
                current: String(upd.current || version || ''),
                notes: String(upd.notes || ''),
                mode: String(upd.mode || 'payload'),
                size: Number(upd.size || 0),
                can_install: upd.can_install !== false,
              })}
              title={`当前 v${version} · 点击查看并更新到 v${upd.version}`}
              sx={({ palette }) => ({
                display: 'flex', alignItems: 'center', gap: 0.55, px: 1, height: 25, borderRadius: 999,
                cursor: 'pointer', flexShrink: 0, mr: showWinBtns ? 1.2 : 0.6, fontSize: 12, fontWeight: 600,
                color: palette.primary.main,
                bgcolor: alpha(palette.primary.main, mode === 'dark' ? 0.18 : 0.1),
                '&:hover': { bgcolor: alpha(palette.primary.main, mode === 'dark' ? 0.28 : 0.16) },
                ...(nativeDrag ? { WebkitAppRegion: 'no-drag' } : {}),
              })}
            >
              <span>{version ? `v${version} · ` : ''}有新版 v{upd.version}</span>
            </Box>
          ) : upd.state === 'busy' ? (
            <Box
              onMouseDown={(e) => e.stopPropagation()}
              title={upd.text}
              sx={{
                display: 'flex', alignItems: 'center', gap: 0.6, px: 1, height: 25, borderRadius: 999,
                color: 'primary.main', bgcolor: 'action.hover', fontSize: 12, fontWeight: 600, flexShrink: 0,
                mr: showWinBtns ? 1.2 : 0.6,
                ...(nativeDrag ? { WebkitAppRegion: 'no-drag' } : {}),
              }}
            >
              <SyncRounded sx={{ fontSize: 14, animation: 'mj-upd-spin 0.9s linear infinite', '@keyframes mj-upd-spin': { from: { transform: 'rotate(0deg)' }, to: { transform: 'rotate(360deg)' } } }} />
              <span>{upd.text || '正在更新…'}</span>
            </Box>
          ) : (
            <Box
              onMouseDown={(e) => e.stopPropagation()}
              onClick={triggerManualCheck}
              title={`当前版本 v${version}，点击检查更新`}
              sx={{
                display: 'flex', alignItems: 'center', gap: 0.55, px: 1, height: 25, borderRadius: 999,
                cursor: 'pointer', flexShrink: 0, mr: showWinBtns ? 1.2 : 0.6, fontSize: 12, fontWeight: 600,
                color: upd.state === 'err' ? 'error.main' : 'text.secondary',
                bgcolor: 'transparent',
                '&:hover': { bgcolor: 'action.hover', color: upd.state === 'err' ? 'error.main' : 'text.primary' },
                ...(nativeDrag ? { WebkitAppRegion: 'no-drag' } : {}),
              }}
            >
              {updCheckMsg === '检查中…'
                ? <SyncRounded sx={{ fontSize: 13.5, animation: 'mj-upd-spin 0.9s linear infinite', '@keyframes mj-upd-spin': { from: { transform: 'rotate(0deg)' }, to: { transform: 'rotate(360deg)' } } }} />
                : upd.state === 'err'
                  ? <ErrorOutline sx={{ fontSize: 13.5 }} />
                  : null}
              <span style={{ fontFamily: 'Consolas, monospace' }}>{version ? `v${version}` : ''}</span>
              <span style={{ opacity: 0.72 }}>{updCheckMsg || (upd.state === 'err' ? '检查失败' : '检查更新')}</span>
            </Box>
          )}
          {fs && (
            <Box onMouseDown={(e) => e.stopPropagation()} onClick={() => void toggleFs()} title="退出全屏（F11）"
              sx={{ display: 'flex', alignItems: 'center', justifyContent: 'center', width: 28, height: 28, borderRadius: 1.5, cursor: 'pointer', flexShrink: 0, color: 'text.secondary', '&:hover': { bgcolor: 'action.hover', color: 'text.primary' }, ...(nativeDrag ? { WebkitAppRegion: 'no-drag' } : {}) }}>
              <FullscreenExitRounded sx={{ fontSize: 19 }} />
            </Box>
          )}
          {showWinBtns && !fs && (
            <Box className="btns" aria-hidden={windowsPreview || undefined} sx={{ display: 'flex', alignSelf: 'stretch', flexShrink: 0 }}>
              {[
                { t: '最小化', f: () => api.win_cmd('min'), i: <HorizontalRuleRounded sx={{ fontSize: 18 }} /> },
                { t: zoomed ? '还原' : '最大化', f: () => api.win_cmd('toggle'), i: zoomed ? <FilterNoneRounded sx={{ fontSize: 14 }} /> : <CropSquareRounded sx={{ fontSize: 16 }} /> },
                { t: '关闭', f: () => api.win_cmd('close'), i: <CloseRounded sx={{ fontSize: 17 }} />, close: true },
              ].map((b) => (
                <Box key={b.t} title={windowsPreview ? undefined : b.t} onClick={windowsPreview ? undefined : b.f}
                  sx={{ width: 46, display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'default', color: 'text.secondary',
                    ...(!windowsPreview && { '&:hover': { bgcolor: b.close ? '#e81123' : 'action.hover', color: b.close ? '#fff' : 'text.primary' } }) }}>{b.i}</Box>
              ))}
            </Box>
          )}
        </Box>
        <Box sx={{ flex: 1, minHeight: 0, position: 'relative' }}>
          {NAV.map((n, i) => (
            <div key={n.key} style={{ display: i === page ? 'block' : 'none', height: '100%' }}>
              <ErrorBoundary name={`“${n.label}”页`}>
                {windowsPreview && n.key === 'ssh'
                  ? <SshPage active={i === page} initialHost={previewExperiment.host} initialFile={previewExperiment.file} />
                  : <n.Page pref={pref} setPref={changePref} version={version} active={i === page} />}
              </ErrorBoundary>
            </div>
          ))}
        </Box>
      </Paper>
      <NoticeHost />
      {!windowsPreview && <ErrorBoundary name="快速跳转"><QuickOpen pages={NAV} onPage={(k) => { const i = NAV.findIndex((n) => n.key === k); if (i >= 0) setPage(i) }} /></ErrorBoundary>}
      <ShareToast />
      <ShareApprovalDialog />
      <HostShareNotice />
    </ThemeProvider>
  )
}
