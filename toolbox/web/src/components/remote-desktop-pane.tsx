// 内嵌远程桌面视图：直接替换主机右侧红框区域（文件树 + 编辑器 + 终端），不再额外弹窗。
// 阶段一支持无桌面 Linux 轻量图形桌面（@novnc/novnc 走本机 WS↔SSH 加密隧道）；
// 阶段二自编译 RustDesk 无头核心（proto: 'rustdesk'）将无缝接入同一个内嵌容器与工具栏。
import AspectRatioRounded from '@mui/icons-material/AspectRatioRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import ContentPasteRounded from '@mui/icons-material/ContentPasteRounded'
import FolderOpenOutlined from '@mui/icons-material/FolderOpenOutlined'
import KeyboardRounded from '@mui/icons-material/KeyboardRounded'
import PowerSettingsNewRounded from '@mui/icons-material/PowerSettingsNewRounded'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import { Box, Button, CircularProgress, IconButton, Tooltip, Typography } from '@mui/material'
import RFB from '@novnc/novnc'
import { useEffect, useRef, useState } from 'react'

export type EmbeddedDesktopSession = {
  alias: string
  proto: 'vnc' | 'rustdesk'
  kind?: string
  mode?: string
  ws_url: string
  password?: string
  display?: string
  wm?: string
  peer_ip?: string
}

type Props = {
  alias: string
  session: EmbeddedDesktopSession
  active: boolean
  onBackToIde: () => void
  onReconnect: () => void
  onClose: (stopRemote?: boolean) => void
}

export default function RemoteDesktopPane({ alias, session, active, onBackToIde, onReconnect, onClose }: Props) {
  const hostRef = useRef<HTMLDivElement>(null)
  const rfbRef = useRef<RFB | null>(null)
  const [status, setStatus] = useState<'connecting' | 'connected' | 'disconnected' | 'error'>('connecting')
  const [statusMsg, setStatusMsg] = useState('正在连接远程桌面…')
  const [scaleFit, setScaleFit] = useState(true)
  const [copiedDisp, setCopiedDisp] = useState(false)
  const [clipTip, setClipTip] = useState('')

  // 建立 / 重建 noVNC 连接（当 ws_url 变化时重新连接）
  useEffect(() => {
    if (session.proto !== 'vnc') return
    const el = hostRef.current
    if (!el) return
    el.innerHTML = ''
    setStatus('connecting')
    setStatusMsg('正在连接远程桌面…')

    let disposed = false
    let rfb: RFB | null = null
    try {
      rfb = new RFB(el, session.ws_url, {
        shared: true,
        credentials: session.password ? { password: session.password } : undefined,
        wsProtocols: ['binary'],
      })
      rfb.viewOnly = false
      rfb.focusOnClick = true
      rfb.scaleViewport = scaleFit
      rfb.resizeSession = true
      rfb.clipViewport = false
      rfb.background = '#0f172a'
      rfb.qualityLevel = 6
      rfb.compressionLevel = 2
      rfbRef.current = rfb

      rfb.addEventListener('connect', () => {
        if (disposed) return
        setStatus('connected')
        setStatusMsg('')
        setTimeout(() => { try { rfb?.focus() } catch { /* */ } }, 60)
      })
      rfb.addEventListener('disconnect', (e: any) => {
        if (disposed) return
        const clean = !!e?.detail?.clean
        setStatus(clean ? 'disconnected' : 'error')
        setStatusMsg(clean ? '远程桌面已断开' : '桌面连接意外断开，可点击重连')
      })
      rfb.addEventListener('credentialsrequired', () => {
        if (disposed || !rfb) return
        if (session.password) rfb.sendCredentials({ password: session.password })
        else { setStatus('error'); setStatusMsg('远端要求 VNC 认证密码') }
      })
      rfb.addEventListener('securityfailure', (e: any) => {
        if (disposed) return
        setStatus('error')
        setStatusMsg(`安全认证失败：${e?.detail?.reason || '未知错误'}`)
      })
      rfb.addEventListener('clipboard', (e: any) => {
        const text = e?.detail?.text
        if (typeof text === 'string' && text && navigator.clipboard?.writeText) {
          navigator.clipboard.writeText(text).catch(() => {})
        }
      })
    } catch (e: any) {
      setStatus('error')
      setStatusMsg(`初始化桌面渲染器失败：${e?.message || e}`)
    }

    return () => {
      disposed = true
      rfbRef.current = null
      try { rfb?.disconnect() } catch { /* */ }
      if (el) el.innerHTML = ''
    }
  }, [session.ws_url, session.password, session.proto])

  // 同步缩放模式
  useEffect(() => {
    const rfb = rfbRef.current
    if (!rfb) return
    rfb.scaleViewport = scaleFit
    rfb.resizeSession = scaleFit
  }, [scaleFit])

  // 切回激活态时自动聚焦画布并触发一次窗口 resize 让 noVNC 适配尺寸
  useEffect(() => {
    if (!active) return
    const t = setTimeout(() => {
      try {
        window.dispatchEvent(new Event('resize'))
        rfbRef.current?.focus()
      } catch { /* */ }
    }, 60)
    return () => clearTimeout(t)
  }, [active])

  const sendLocalClipboard = async () => {
    try {
      const text = await navigator.clipboard.readText()
      if (!text) return
      rfbRef.current?.clipboardPasteFrom(text)
      setClipTip('已同步到远端剪贴板')
      setTimeout(() => setClipTip(''), 1800)
    } catch {
      setClipTip('读取本机剪贴板失败')
      setTimeout(() => setClipTip(''), 1800)
    }
  }

  const copyDisplayEnv = () => {
    if (!session.display) return
    const cmd = `export DISPLAY=${session.display}`
    navigator.clipboard?.writeText(cmd).catch(() => {})
    setCopiedDisp(true)
    setTimeout(() => setCopiedDisp(false), 1600)
  }

  const dotColor = status === 'connected' ? '#22c55e' : status === 'connecting' ? '#f59e0b' : '#ef4444'
  const modeBadge = session.proto === 'vnc'
    ? `Linux 图形桌面${session.wm ? ` · ${session.wm}` : ''} · SSH 加密隧道`
    : (session.mode === 'lan' ? `RustDesk · 内网直连${session.peer_ip ? ` (${session.peer_ip})` : ''}` : session.mode === 'relay' ? 'RustDesk · 中转' : 'RustDesk · P2P 直连')

  return (
    <Box sx={{ position: 'absolute', inset: 0, display: active ? 'flex' : 'none', flexDirection: 'column', bgcolor: '#0f172a', zIndex: 5 }}>
      {/* 内嵌桌面紧凑控制条 */}
      <Box sx={{
        flex: '0 0 34px', display: 'flex', alignItems: 'center', gap: 0.8, px: 1.2,
        bgcolor: 'background.paper', borderBottom: 1, borderColor: 'divider', userSelect: 'none',
      }}>
        <Box sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: dotColor, flexShrink: 0 }} />
        <Typography sx={{ fontSize: 12.5, fontWeight: 600, color: 'text.primary' }} noWrap>
          {modeBadge}
        </Typography>
        {session.display && (
          <Tooltip title="点击复制 export DISPLAY 命令（在终端运行 GUI 程序即可显示到此桌面）">
            <Box onClick={copyDisplayEnv} sx={{
              px: 0.75, py: 0.15, borderRadius: 1, fontSize: 11.5, fontFamily: 'Consolas, monospace',
              bgcolor: 'action.hover', color: copiedDisp ? 'success.main' : 'text.secondary', cursor: 'pointer', flexShrink: 0,
              '&:hover': { bgcolor: 'action.selected', color: 'text.primary' },
            }}>
              {copiedDisp ? `已复制 export DISPLAY=${session.display}` : `DISPLAY=${session.display}`}
            </Box>
          </Tooltip>
        )}
        {clipTip && (
          <Typography variant="caption" color="primary.main" noWrap sx={{ ml: 0.5 }}>{clipTip}</Typography>
        )}
        <Box sx={{ flex: 1 }} />
        <Tooltip title={scaleFit ? '当前：自适应窗口分辨率（点击切 1:1）' : '当前：1:1 原始像素（点击切自适应）'}>
          <IconButton size="small" color={scaleFit ? 'primary' : 'default'} onClick={() => setScaleFit((v) => !v)}>
            <AspectRatioRounded sx={{ fontSize: 17 }} />
          </IconButton>
        </Tooltip>
        <Tooltip title="把本机剪贴板文字发送到远端桌面">
          <IconButton size="small" disabled={status !== 'connected'} onClick={sendLocalClipboard}>
            <ContentPasteRounded sx={{ fontSize: 16 }} />
          </IconButton>
        </Tooltip>
        <Tooltip title="发送 Ctrl+Alt+Del">
          <IconButton size="small" disabled={status !== 'connected'} onClick={() => rfbRef.current?.sendCtrlAltDel()}>
            <KeyboardRounded sx={{ fontSize: 17 }} />
          </IconButton>
        </Tooltip>
        <Tooltip title="重新连接桌面">
          <IconButton size="small" onClick={onReconnect}>
            <RefreshRounded sx={{ fontSize: 17 }} />
          </IconButton>
        </Tooltip>
        <Button size="small" variant="text" startIcon={<FolderOpenOutlined sx={{ fontSize: 15 }} />} onClick={onBackToIde}
          sx={{ minWidth: 0, px: 0.9, py: 0.25, fontSize: 12, fontWeight: 600, textTransform: 'none', borderRadius: 1.2 }}>
          文件与终端
        </Button>
        {session.proto === 'vnc' && (
          <Tooltip title={`关闭并停止 ${alias} 上的虚拟桌面进程（释放服务器内存）`}>
            <IconButton size="small" color="warning" onClick={() => onClose(true)}>
              <PowerSettingsNewRounded sx={{ fontSize: 17 }} />
            </IconButton>
          </Tooltip>
        )}
        <Tooltip title="断开桌面连接">
          <IconButton size="small" onClick={() => onClose(false)}>
            <CloseRounded sx={{ fontSize: 17 }} />
          </IconButton>
        </Tooltip>
      </Box>

      {/* 桌面画布区域（100% 占满红框剩余空间） */}
      <Box sx={{ flex: 1, minHeight: 0, position: 'relative', overflow: 'hidden', bgcolor: '#0f172a' }}>
        <div
          ref={hostRef}
          style={{
            position: 'absolute',
            inset: 0,
            width: '100%',
            height: '100%',
            overflow: 'hidden',
          }}
        />
        {status !== 'connected' && (
          <Box sx={{
            position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
            gap: 1.5, bgcolor: 'rgba(15, 23, 42, 0.86)', color: '#e2e8f0', zIndex: 2, p: 2, textAlign: 'center',
          }}>
            {status === 'connecting' && <CircularProgress size={28} sx={{ color: '#60a5fa' }} />}
            <Typography sx={{ fontSize: 14, fontWeight: 600 }}>{statusMsg || '正在连接远程桌面…'}</Typography>
            {status !== 'connecting' && (
              <Box sx={{ display: 'flex', gap: 1 }}>
                <Button size="small" variant="contained" onClick={onReconnect} sx={{ textTransform: 'none', borderRadius: 1.5 }}>
                  重新连接
                </Button>
                <Button size="small" variant="outlined" color="inherit" onClick={onBackToIde} sx={{ textTransform: 'none', borderRadius: 1.5 }}>
                  返回文件与终端
                </Button>
              </Box>
            )}
          </Box>
        )}
      </Box>
    </Box>
  )
}
