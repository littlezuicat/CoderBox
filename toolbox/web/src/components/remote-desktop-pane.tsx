// 内嵌远程桌面视图：直接替换主机右侧红框区域（文件树 + 编辑器 + 终端），不再额外弹窗。
// · proto === 'vnc'      : 无桌面 Linux 轻量真图形桌面（@novnc/novnc 走本机 WS↔SSH 加密隧道）
// · proto === 'rustdesk' : 自编译 RustDesk 1.5.5 无头核心（majing_rdesk_core）直出 WebCodecs 硬件解码 Canvas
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

type DisplayMeta = {
  idx: number
  x: number
  y: number
  width: number
  height: number
  name?: string
  online?: boolean
  cursor_embedded?: boolean
  scale?: number
}

type Props = {
  alias: string
  session: EmbeddedDesktopSession
  active: boolean
  onBackToIde: () => void
  onReconnect: () => void
  onClose: (stopRemote?: boolean) => void
}

// RustDesk ControlKey protobuf 枚举值映射（与 message.proto 保持一致）
const CODE_TO_CONTROL_KEY: Record<string, number> = {
  AltLeft: 1, AltRight: 75, Backspace: 2, CapsLock: 3, ControlLeft: 4, ControlRight: 74,
  Delete: 5, ArrowDown: 6, End: 7, Escape: 8,
  F1: 9, F2: 13, F3: 14, F4: 15, F5: 16, F6: 17, F7: 18, F8: 19, F9: 20, F10: 10, F11: 11, F12: 12,
  Home: 21, ArrowLeft: 22, MetaLeft: 23, MetaRight: 64, PageDown: 25, PageUp: 26,
  Enter: 27, NumpadEnter: 72, ArrowRight: 28, ShiftLeft: 29, ShiftRight: 73,
  Space: 30, Tab: 31, ArrowUp: 32, Insert: 58, Pause: 46, ScrollLock: 62, NumLock: 63,
  ContextMenu: 65, PrintScreen: 57,
}

const CODEC_CONFIG: Record<number, { name: string; codec: string }> = {
  1: { name: 'VP9', codec: 'vp09.00.10.08' },
  2: { name: 'VP8', codec: 'vp8' },
  3: { name: 'H.264', codec: 'avc1.640028' },
  4: { name: 'AV1', codec: 'av01.0.04M.08' },
  5: { name: 'H.265', codec: 'hvc1.1.6.L93.B0' },
}

export default function RemoteDesktopPane({ alias, session, active, onBackToIde, onReconnect, onClose }: Props) {
  const vncHostRef = useRef<HTMLDivElement>(null)
  const rfbRef = useRef<RFB | null>(null)

  const rdWrapRef = useRef<HTMLDivElement>(null)
  const rdCanvasRef = useRef<HTMLCanvasElement>(null)
  const rdWsRef = useRef<WebSocket | null>(null)
  const rdDisplayRef = useRef<DisplayMeta>({ idx: 0, x: 0, y: 0, width: 1920, height: 1080 })
  const lastMoveTsRef = useRef(0)
  const cursorCacheRef = useRef<Record<string, string>>({})
  const [rdCursorCss, setRdCursorCss] = useState('default')

  const [status, setStatus] = useState<'connecting' | 'connected' | 'disconnected' | 'error'>('connecting')
  const [statusMsg, setStatusMsg] = useState('正在连接远程桌面…')
  const [scaleFit, setScaleFit] = useState(true)
  const [copiedDisp, setCopiedDisp] = useState(false)
  const [clipTip, setClipTip] = useState('')
  const [rdMeta, setRdMeta] = useState<{ mode?: string; peerIp?: string; codec?: string; res?: string; displays: DisplayMeta[]; curDisp: number }>({
    mode: session.mode,
    peerIp: session.peer_ip,
    displays: [],
    curDisp: 0,
  })
  const [quality, setQuality] = useState<'low' | 'balanced' | 'best'>('balanced')

  // ---------------- 1. noVNC (无桌面 Linux 图形桌面) ----------------
  useEffect(() => {
    if (session.proto !== 'vnc') return
    const el = vncHostRef.current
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

  // ---------------- 2. 自编译 RustDesk 无头核心 + WebCodecs 硬件解码 Canvas ----------------
  useEffect(() => {
    if (session.proto !== 'rustdesk') return
    setStatus('connecting')
    setStatusMsg('正在连接内嵌 RustDesk 核心…')
    setRdMeta({ mode: session.mode, peerIp: session.peer_ip, displays: [], curDisp: 0 })

    let disposed = false
    let decoder: any = null
    let curCodecId = 0
    let waitingKey = true
    let lastKeyframeReq = 0
    let syntheticPts = 0
    let lastRes = ''

    const closeDecoder = () => {
      if (decoder) {
        try { decoder.close() } catch { /* */ }
        decoder = null
      }
      curCodecId = 0
      waitingKey = true
    }

    const ws = new WebSocket(session.ws_url)
    ws.binaryType = 'arraybuffer'
    rdWsRef.current = ws

    const sendJson = (obj: any) => {
      if (ws.readyState === WebSocket.OPEN) {
        try { ws.send(JSON.stringify(obj)) } catch { /* */ }
      }
    }

    const ensureDecoder = (codecId: number) => {
      if (decoder && decoder.state === 'configured' && curCodecId === codecId) return true
      closeDecoder()
      const info = CODEC_CONFIG[codecId]
      if (!info) return false
      const VD = (window as any).VideoDecoder
      if (!VD) {
        setStatus('error')
        setStatusMsg('当前 WebView2 不支持 WebCodecs 硬件解码')
        return false
      }
      try {
        decoder = new VD({
          output: (frame: any) => {
            if (disposed) { try { frame.close() } catch { /* */ } return }
            const cv = rdCanvasRef.current
            if (cv) {
              const fw = frame.displayWidth || frame.codedWidth || 1920
              const fh = frame.displayHeight || frame.codedHeight || 1080
              if (cv.width !== fw || cv.height !== fh) {
                cv.width = fw
                cv.height = fh
                rdDisplayRef.current = { ...rdDisplayRef.current, width: fw, height: fh }
              }
              const ctx = cv.getContext('2d')
              if (ctx) ctx.drawImage(frame, 0, 0, fw, fh)
              const resTag = `${fw}×${fh}`
              if (resTag !== lastRes) {
                lastRes = resTag
                setRdMeta((m) => ({ ...m, codec: info.name, res: resTag }))
              }
            }
            try { frame.close() } catch { /* */ }
          },
          error: () => {
            if (disposed) return
            waitingKey = true
            closeDecoder()
            const now = Date.now()
            if (now - lastKeyframeReq > 1000) {
              lastKeyframeReq = now
              sendJson({ type: 'refresh_video' })
            }
          },
        })
        decoder.configure({ codec: info.codec, optimizeForLatency: true })
        curCodecId = codecId
        waitingKey = true
        setRdMeta((m) => ({ ...m, codec: info.name }))
        return true
      } catch {
        return false
      }
    }

    ws.onmessage = (ev) => {
      if (disposed) return
      if (ev.data instanceof ArrayBuffer) {
        const buf = ev.data
        if (buf.byteLength <= 12) return
        const view = new DataView(buf)
        const pktType = view.getUint8(0)
        if (pktType !== 0x01) return
        const codecId = view.getUint8(1)
        const isKey = (view.getUint8(2) & 1) === 1
        let pts = -1
        try { pts = Number(view.getBigInt64(4, false)) } catch { pts = -1 }
        const tsUs = pts >= 0 ? pts * 1000 : (syntheticPts += 33333)
        if (!ensureDecoder(codecId)) return
        if (waitingKey && !isKey) {
          const now = Date.now()
          if (now - lastKeyframeReq > 1200) {
            lastKeyframeReq = now
            sendJson({ type: 'refresh_video' })
          }
          return
        }
        waitingKey = false
        try {
          const Chunk = (window as any).EncodedVideoChunk
          const chunk = new Chunk({
            type: isKey ? 'key' : 'delta',
            timestamp: tsUs,
            data: new Uint8Array(buf, 12),
          })
          decoder.decode(chunk)
        } catch {
          waitingKey = true
          closeDecoder()
          sendJson({ type: 'refresh_video' })
        }
        return
      }

      if (typeof ev.data === 'string') {
        let msg: any = null
        try { msg = JSON.parse(ev.data) } catch { return }
        const pickPeerIp = (incoming?: string, prev?: string) => (incoming && !incoming.startsWith('127.') ? incoming : (prev || incoming || ''))
        if (msg.type === 'status') {
          if (msg.text) setStatusMsg(msg.text)
          if (msg.mode) setRdMeta((m) => ({ ...m, mode: msg.mode, peerIp: pickPeerIp(msg.peer_ip, m.peerIp) }))
        } else if (msg.type === 'peer_info') {
          const displays: DisplayMeta[] = Array.isArray(msg.displays) ? msg.displays : []
          const curIdx = typeof msg.current_display === 'number' ? msg.current_display : 0
          const curD = displays[curIdx] || displays[0] || { idx: 0, x: 0, y: 0, width: 1920, height: 1080 }
          rdDisplayRef.current = curD
          setRdMeta((m) => ({
            ...m,
            mode: msg.mode || m.mode,
            peerIp: pickPeerIp(msg.peer_ip, m.peerIp),
            displays,
            curDisp: curIdx,
            res: curD.width && curD.height ? `${curD.width}×${curD.height}` : m.res,
          }))
          setStatus('connected')
          setStatusMsg('')
          setTimeout(() => { try { rdWrapRef.current?.focus() } catch { /* */ } }, 60)
        } else if (msg.type === 'cursor_data' && msg.rgba_b64 && msg.width > 0 && msg.height > 0 && msg.width <= 128 && msg.height <= 128) {
          try {
            const bin = atob(msg.rgba_b64)
            if (bin.length >= msg.width * msg.height * 4) {
              const arr = new Uint8ClampedArray(msg.width * msg.height * 4)
              for (let i = 0; i < arr.length; i++) arr[i] = bin.charCodeAt(i)
              const off = document.createElement('canvas')
              off.width = msg.width
              off.height = msg.height
              const octx = off.getContext('2d')
              if (octx) {
                octx.putImageData(new ImageData(arr, msg.width, msg.height), 0, 0)
                const hx = Math.max(0, Math.min(msg.width - 1, Number(msg.hotx) || 0))
                const hy = Math.max(0, Math.min(msg.height - 1, Number(msg.hoty) || 0))
                const css = `url(${off.toDataURL('image/png')}) ${hx} ${hy}, auto`
                cursorCacheRef.current[String(msg.id)] = css
                setRdCursorCss(css)
              }
            }
          } catch { /* */ }
        } else if (msg.type === 'cursor_id') {
          const css = cursorCacheRef.current[String(msg.id)]
          if (css) setRdCursorCss(css)
        } else if (msg.type === 'switch_display') {
          const d: DisplayMeta = { idx: msg.display || 0, x: msg.x || 0, y: msg.y || 0, width: msg.width || 1920, height: msg.height || 1080 }
          rdDisplayRef.current = d
          waitingKey = true
          setRdMeta((m) => ({ ...m, curDisp: d.idx, res: `${d.width}×${d.height}` }))
        } else if (msg.type === 'clipboard' && typeof msg.text === 'string') {
          if (msg.text && navigator.clipboard?.writeText) navigator.clipboard.writeText(msg.text).catch(() => {})
        } else if (msg.type === 'error') {
          setStatus('error')
          setStatusMsg(msg.message || '远程桌面连接失败')
        } else if (msg.type === 'closed') {
          setStatus('disconnected')
          setStatusMsg(msg.reason || '远程桌面已断开')
        }
      }
    }

    ws.onerror = () => {
      if (disposed) return
      setStatus('error')
      setStatusMsg('无法连接到本机 RustDesk 协议引擎')
    }
    ws.onclose = () => {
      if (disposed) return
      setStatus((prev) => (prev === 'error' ? prev : 'disconnected'))
      setStatusMsg((prev) => prev || '远程桌面连接已关闭')
    }

    return () => {
      disposed = true
      rdWsRef.current = null
      closeDecoder()
      try { ws.close() } catch { /* */ }
    }
  }, [session.ws_url, session.proto])

  // 同步缩放模式（noVNC）
  useEffect(() => {
    const rfb = rfbRef.current
    if (!rfb) return
    rfb.scaleViewport = scaleFit
    rfb.resizeSession = scaleFit
  }, [scaleFit])

  // 切回激活态时自动聚焦画布
  useEffect(() => {
    if (!active) return
    const t = setTimeout(() => {
      try {
        window.dispatchEvent(new Event('resize'))
        if (session.proto === 'vnc') rfbRef.current?.focus()
        else rdWrapRef.current?.focus()
      } catch { /* */ }
    }, 60)
    return () => clearTimeout(t)
  }, [active, session.proto])

  // RustDesk 鼠标坐标换算（处理 object-fit: contain 留黑边与多屏偏移）
  const rdPoint = (e: React.MouseEvent<HTMLCanvasElement>): { x: number; y: number } | null => {
    const cv = rdCanvasRef.current
    if (!cv || !cv.width || !cv.height) return null
    const rect = cv.getBoundingClientRect()
    if (!rect.width || !rect.height) return null
    let relX = e.clientX - rect.left
    let relY = e.clientY - rect.top
    let drawW = rect.width
    let drawH = rect.height
    if (scaleFit) {
      const ca = cv.width / cv.height
      const ra = rect.width / rect.height
      if (ra > ca) {
        drawW = rect.height * ca
        relX -= (rect.width - drawW) / 2
      } else {
        drawH = rect.width / ca
        relY -= (rect.height - drawH) / 2
      }
    }
    const nx = Math.max(0, Math.min(1, relX / drawW))
    const ny = Math.max(0, Math.min(1, relY / drawH))
    const d = rdDisplayRef.current
    return {
      x: Math.round(d.x + nx * cv.width),
      y: Math.round(d.y + ny * cv.height),
    }
  }

  const sendRdCmd = (obj: any) => {
    const ws = rdWsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      try { ws.send(JSON.stringify(obj)) } catch { /* */ }
    }
  }

  const rdMouseBtn = (btn: number) => (btn === 0 ? 1 : btn === 2 ? 2 : btn === 1 ? 4 : 0)

  const onRdMouseMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (status !== 'connected') return
    const now = performance.now()
    if (now - lastMoveTsRef.current < 14) return
    lastMoveTsRef.current = now
    const pt = rdPoint(e)
    if (!pt) return
    sendRdCmd({ type: 'mouse', mask: 0, x: pt.x, y: pt.y, alt: e.altKey, ctrl: e.ctrlKey, shift: e.shiftKey, meta: e.metaKey })
  }

  const onRdMouseDown = (e: React.MouseEvent<HTMLCanvasElement>) => {
    e.preventDefault()
    rdWrapRef.current?.focus()
    if (status !== 'connected') return
    const pt = rdPoint(e)
    if (!pt) return
    const b = rdMouseBtn(e.button)
    if (!b) return
    sendRdCmd({ type: 'mouse', mask: (b << 3) | 1, x: pt.x, y: pt.y, alt: e.altKey, ctrl: e.ctrlKey, shift: e.shiftKey, meta: e.metaKey })
  }

  const onRdMouseUp = (e: React.MouseEvent<HTMLCanvasElement>) => {
    e.preventDefault()
    if (status !== 'connected') return
    const pt = rdPoint(e)
    if (!pt) return
    const b = rdMouseBtn(e.button)
    if (!b) return
    sendRdCmd({ type: 'mouse', mask: (b << 3) | 2, x: pt.x, y: pt.y, alt: e.altKey, ctrl: e.ctrlKey, shift: e.shiftKey, meta: e.metaKey })
  }

  const onRdWheel = (e: React.WheelEvent<HTMLCanvasElement>) => {
    e.preventDefault()
    if (status !== 'connected') return
    const dx = e.deltaX > 0 ? -1 : e.deltaX < 0 ? 1 : 0
    const dy = e.deltaY > 0 ? -1 : e.deltaY < 0 ? 1 : 0
    if (!dx && !dy) return
    sendRdCmd({ type: 'mouse', mask: 3, x: dx, y: dy, alt: e.altKey, ctrl: e.ctrlKey, shift: e.shiftKey, meta: e.metaKey })
  }

  const handleRdKey = (e: React.KeyboardEvent<HTMLDivElement>, down: boolean) => {
    if (status !== 'connected') return
    e.preventDefault()
    e.stopPropagation()
    const mods: number[] = []
    if (e.altKey) mods.push(1)
    if (e.ctrlKey) mods.push(4)
    if (e.shiftKey) mods.push(29)
    if (e.metaKey) mods.push(23)

    const ck = CODE_TO_CONTROL_KEY[e.code]
    if (ck) {
      sendRdCmd({ type: 'key', down, control_key: ck, modifiers: mods })
      return
    }
    if (e.key && e.key.length === 1) {
      const cp = e.key.codePointAt(0) || 0
      if (e.ctrlKey || e.altKey || e.metaKey) {
        const ch = e.key.toLowerCase().charCodeAt(0)
        sendRdCmd({ type: 'key', down, chr: ch, modifiers: mods })
      } else if (cp > 0) {
        sendRdCmd({ type: 'key', down, unicode: cp, modifiers: mods })
      }
    }
  }

  const sendLocalClipboard = async () => {
    try {
      const text = await navigator.clipboard.readText()
      if (!text) return
      if (session.proto === 'vnc') rfbRef.current?.clipboardPasteFrom(text)
      else sendRdCmd({ type: 'clipboard', text })
      setClipTip('已同步到远端剪贴板')
      setTimeout(() => setClipTip(''), 1800)
    } catch {
      setClipTip('读取本机剪贴板失败')
      setTimeout(() => setClipTip(''), 1800)
    }
  }

  const sendCtrlAltDel = () => {
    if (session.proto === 'vnc') rfbRef.current?.sendCtrlAltDel()
    else sendRdCmd({ type: 'ctrl_alt_del' })
  }

  const cycleQuality = () => {
    const next = quality === 'balanced' ? 'best' : quality === 'best' ? 'low' : 'balanced'
    setQuality(next)
    sendRdCmd({ type: 'quality', level: next })
  }

  const copyDisplayEnv = () => {
    if (!session.display) return
    const cmd = `export DISPLAY=${session.display}`
    navigator.clipboard?.writeText(cmd).catch(() => {})
    setCopiedDisp(true)
    setTimeout(() => setCopiedDisp(false), 1600)
  }

  const dotColor = status === 'connected' ? '#22c55e' : status === 'connecting' ? '#f59e0b' : '#ef4444'
  const rdMode = rdMeta.mode || session.mode
  const rdPeer = rdMeta.peerIp || session.peer_ip
  const modeBadge = session.proto === 'vnc'
    ? `Linux 图形桌面${session.wm ? ` · ${session.wm}` : ''} · SSH 加密隧道`
    : `内置 RustDesk · ${rdMode === 'lan' ? (rdPeer ? `内网直连 (${rdPeer})` : '内网直连') : rdMode === 'relay' ? '中转' : 'P2P 直连'}${rdMeta.codec ? ` · ${rdMeta.codec}` : ''}${rdMeta.res ? ` · ${rdMeta.res}` : ''}`

  return (
    <Box sx={{ position: 'absolute', inset: 0, display: active ? 'flex' : 'none', flexDirection: 'column', bgcolor: '#0f172a', zIndex: 5 }}>
      {/* 内嵌桌面紧凑控制条 */}
      <Box sx={{
        flex: '0 0 34px', display: 'flex', alignItems: 'center', gap: 0.7, px: 1.2,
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
        {session.proto === 'rustdesk' && rdMeta.displays.length > 1 && (
          <Box sx={{ display: 'flex', gap: 0.4, ml: 0.5 }}>
            {rdMeta.displays.map((d) => (
              <Box key={d.idx} onClick={() => sendRdCmd({ type: 'switch_display', display: d.idx })} sx={{
                px: 0.7, py: 0.1, borderRadius: 1, fontSize: 11.5, cursor: 'pointer', fontWeight: 600,
                bgcolor: rdMeta.curDisp === d.idx ? 'primary.main' : 'action.hover',
                color: rdMeta.curDisp === d.idx ? '#fff' : 'text.secondary',
              }}>
                屏 {d.idx + 1}
              </Box>
            ))}
          </Box>
        )}
        {clipTip && (
          <Typography variant="caption" color="primary.main" noWrap sx={{ ml: 0.5 }}>{clipTip}</Typography>
        )}
        <Box sx={{ flex: 1 }} />
        {session.proto === 'rustdesk' && (
          <Tooltip title="点击切换画质（均衡 / 高清 / 流畅）">
            <Button size="small" variant="text" onClick={cycleQuality} disabled={status !== 'connected'}
              sx={{ minWidth: 0, px: 0.7, py: 0.15, fontSize: 11.5, fontWeight: 600, color: 'text.secondary', textTransform: 'none' }}>
              {quality === 'best' ? '高清' : quality === 'low' ? '流畅' : '均衡'}
            </Button>
          </Tooltip>
        )}
        <Tooltip title={scaleFit ? '当前：自适应窗口缩放（点击切 1:1）' : '当前：1:1 原始像素（点击切自适应）'}>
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
          <IconButton size="small" disabled={status !== 'connected'} onClick={sendCtrlAltDel}>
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
      <Box sx={{ flex: 1, minHeight: 0, position: 'relative', overflow: scaleFit ? 'hidden' : 'auto', bgcolor: '#0f172a' }}>
        {session.proto === 'vnc' ? (
          <div
            ref={vncHostRef}
            style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', overflow: 'hidden' }}
          />
        ) : (
          <div
            ref={rdWrapRef}
            tabIndex={0}
            onKeyDown={(e) => handleRdKey(e, true)}
            onKeyUp={(e) => handleRdKey(e, false)}
            style={{
              position: 'absolute', inset: 0, width: '100%', height: '100%',
              outline: 'none', display: 'flex', alignItems: 'center', justifyContent: 'center',
              overflow: scaleFit ? 'hidden' : 'auto',
            }}
          >
            <canvas
              ref={rdCanvasRef}
              onMouseMove={onRdMouseMove}
              onMouseDown={onRdMouseDown}
              onMouseUp={onRdMouseUp}
              onWheel={onRdWheel}
              onContextMenu={(e) => e.preventDefault()}
              style={scaleFit
                ? { width: '100%', height: '100%', objectFit: 'contain', display: 'block', cursor: rdCursorCss }
                : { display: 'block', cursor: rdCursorCss }}
            />
          </div>
        )}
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
