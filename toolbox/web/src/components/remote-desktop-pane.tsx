// 内嵌远程桌面视图：直接替换主机右侧红框区域（文件树 + 编辑器 + 终端），不再额外弹窗。
// 使用自编译 RustDesk 1.5.5 无头核心（majing_rdesk_core）直出 WebCodecs 硬件解码 Canvas。
import { Box, useTheme } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { useEvent } from '../hooks'
import { notify } from './notice'
import { detectCodecSpec, H265_CODEC, hevcSpsSize } from './rdesk-codec'
import { RdeskGlRenderer, type GlRenderMode } from './rdesk-gl'
import { CODE_TO_CONTROL_KEY, codeToBaseChar, VK_OEM_CHR, VK_TO_CONTROL_KEY } from './rdesk-keys'
import { FullscreenBar, NotConnectedCard, ReconnectingCard } from './rdesk-overlays'
import { useRecovery, type DeskStatus } from './rdesk-recovery'
import { publishDeskStats, type StreamStats } from './rdesk-stats'

export type EmbeddedDesktopSession = {
  alias: string
  proto: 'rustdesk'
  kind?: string
  mode?: string
  ws_url: string
  peer_ip?: string
  codec?: string
  res?: string
  tempShare?: boolean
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
  standalone?: boolean
  fullscreen?: boolean
  closing?: boolean
  onExitFullscreen?: () => void
  onBackToIde?: () => void
  onReconnect: () => void
  onRecover?: () => Promise<{ ok: boolean; error?: string }>
  onRecoveryTimeout?: () => void
  onReconnectingChange?: (info: { active: boolean; remainingSec: number; attempt: number }) => void
  onClose: (stopRemote?: boolean) => void
  onMeta?: (meta: { mode?: string; peer_ip?: string; codec?: string; res?: string }) => void
  onStats?: (stats: StreamStats | null) => void
}

// 静止兜底刷新：静止且无操作满这么久才补关键帧；两次之间的最短间隔
const SETTLE_QUIET_MS = 3000
// 解码积压上限：送进解码器还没出画面的帧超过这么多、或最老的一帧等了这么久，就丢到下一个关键帧，
// 否则解码慢于来帧时画面会越积越晚（实测出现过十几秒），而鼠标键盘照常，看起来“控制正常画面很慢”
// 轻度积压（在途 ≥6 帧 / 最老一帧等了 450ms / 页面落后核心 500ms）：只让被控端降帧率；
// 重度积压（在途 ≥15 帧 / 落后 1.5 秒）才丢帧等关键帧——关键帧本身很大（2K 画面在 1.2M 线路上要传约 1 秒），
// 老电脑上一积压就丢会反复要关键帧，反而更卡（2026-12-15 oldpc：i3 M330 软解 2560×1600 每帧 150ms+）
const BACKLOG_FRAMES = 6
const BACKLOG_MS = 450
const WS_LAG_MS = 500
const DROP_FRAMES = 15
const DROP_MS = 1500
const SETTLE_COOLDOWN_MS = 20000
// 本机（主控）实测解 H.264 跟不上时记下来，之后连接直接要 VP9
const VP9_PREF_KEY = 'rdesk.preferVp9'

export default function RemoteDesktopPane({
  alias,
  session,
  active,
  standalone = false,
  fullscreen = false,
  closing = false,
  onExitFullscreen,
  onBackToIde,
  onReconnect,
  onRecover,
  onRecoveryTimeout,
  onReconnectingChange,
  onClose,
  onMeta,
  onStats,
}: Props) {
  const theme = useTheme()
  const canvasBg = theme.palette.background.paper
  const canvasDiv = theme.palette.mode === 'dark' ? '#3F4254' : '#D4D4D8'
  const canvasBgRef = useRef(canvasBg)
  canvasBgRef.current = canvasBg
  const canvasDivRef = useRef(canvasDiv)
  canvasDivRef.current = canvasDiv
  const rdWrapRef = useRef<HTMLDivElement>(null)
  const rdCanvasRef = useRef<HTMLCanvasElement>(null)
  const rdWsRef = useRef<WebSocket | null>(null)
  // 剪贴板双向同步（文本 + 图片）：clipLastSigRef = 最近一次两边同步过的内容签名（防止回环）；clipSeqRef = 本机剪贴板变化计数
  const clipLastSigRef = useRef<string | null>(null)
  const clipSeqRef = useRef<number | null>(null)
  const clipBusyRef = useRef(false)
  const clipWritingRef = useRef(0)
  const keyQRef = useRef<Promise<void>>(Promise.resolve())
  const rdDisplayRef = useRef<DisplayMeta>({ idx: 0, x: 0, y: 0, width: 1920, height: 1080 })
  const hasDisplayMetaRef = useRef(false)
  const srcSizeRef = useRef({ w: 1920, h: 1080 })
  const glRef = useRef<RdeskGlRenderer | null>(null)
  const renderModeRef = useRef<GlRenderMode>(session.mode === 'lan' ? 'lan' : 'fsr')
  // 最近一次发给被控端的鼠标/键盘输入时间（静止兜底刷新只在不操作时做）
  const lastInputAtRef = useRef(0)
  const lastMoveTsRef = useRef(0)
  const moveTimerRef = useRef(0)
  const cursorCacheRef = useRef<Record<string, string>>({})
  const onMetaRef = useRef(onMeta)
  onMetaRef.current = onMeta
  const onStatsRef = useRef(onStats)
  onStatsRef.current = onStats
  const connectedAtRef = useRef(0)
  const paneStatsKey = useRef(`pane:${Math.random().toString(36).slice(2)}`).current
  useEffect(() => () => publishDeskStats(paneStatsKey, null), [paneStatsKey])
  const [rdCursorCss, setRdCursorCss] = useState('default')
  const [use2dCanvas, setUse2dCanvas] = useState(false)
  const use2dCanvasRef = useRef(false)
  use2dCanvasRef.current = use2dCanvas

  // 局域网走方案 4（源头 Best 码率 + 4:4:4 无损色度 + 物理像素锐利采样），公网走方案 2（WebGL2 AMD FSR 1.0 EASU + RCAS 实时超分锐化）
  useEffect(() => {
    const next: GlRenderMode = session.mode === 'lan' ? 'lan' : 'fsr'
    if (renderModeRef.current !== next) {
      renderModeRef.current = next
      glRef.current?.redraw(next)
    }
  }, [session.mode])

  // 主题亮暗切换时同步更新适应比例填充底色与边界分割线（与工具箱同色）并即时重绘
  useEffect(() => {
    const gl = glRef.current
    if (!gl) return
    gl.setBackground(canvasBg, canvasDiv)
    gl.redraw(renderModeRef.current)
  }, [canvasBg, canvasDiv])

  // 监听容器尺寸/全屏/DPI 变化，立即按物理像素重绘 GPU 纹理（无需等待下一视频帧）
  useEffect(() => {
    const wrap = rdWrapRef.current
    if (!wrap || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => {
      glRef.current?.redraw(renderModeRef.current)
    })
    ro.observe(wrap)
    return () => ro.disconnect()
  }, [])

  const [status, setStatus] = useState<DeskStatus>('connecting')
  const [statusMsg, setStatusMsg] = useState('正在连接远程桌面…')
  /** 线路状态的一句话（网络卡住、正在传大图片）；空 = 正常 */
  const [netTip, setNetTip] = useState('')
  const [focused, setFocused] = useState(false)
  const [fsBarOpen, setFsBarOpen] = useState(false)
  const fsHideTimerRef = useRef<number | null>(null)
  const fsActive = Boolean(active && fullscreen && !closing)

  const closingRef = useRef(closing)
  closingRef.current = closing
  // 这个窗格是否连上过；当前链路（lan/p2p/relay），用来识别“公网中转线路被占用”
  const everConnectedRef = useRef(false)
  const linkModeRef = useRef('')
  const unmountedRef = useRef(false)
  const { recoverDeadlineRef, attempt: recoverAttempt, remainSec: recoverRemainSec, lastErr: recoverLastErr, beginRecovery, stopRecovery, clearRecoverTimers, retryNow } =
    useRecovery({ onRecover, onRecoveryTimeout, onReconnectingChange, closingRef, unmountedRef, setStatus, setStatusMsg })

  // 主动关闭动画开始时立即终止任何重连与 WebSocket，避免误触发掉线恢复
  useEffect(() => {
    if (!closing) return
    stopRecovery()
    try { rdWsRef.current?.close() } catch { /* */ }
    rdWsRef.current = null
  }, [closing])

  // 组件卸载时彻底释放 WebGL2 资源与重连定时器（重连换 ws_url 时保留最后一帧画面不闪黑）
  useEffect(() => {
    unmountedRef.current = false
    return () => {
      unmountedRef.current = true
      clearRecoverTimers()
      if (glRef.current) {
        glRef.current.dispose()
        glRef.current = null
      }
    }
  }, [])

  const clearFsTimer = () => {
    if (fsHideTimerRef.current !== null) {
      window.clearTimeout(fsHideTimerRef.current)
      fsHideTimerRef.current = null
    }
  }
  const showFsBar = (autoHideMs = 0) => {
    clearFsTimer()
    setFsBarOpen(true)
    if (autoHideMs > 0) {
      fsHideTimerRef.current = window.setTimeout(() => {
        setFsBarOpen(false)
        fsHideTimerRef.current = null
      }, autoHideMs)
    }
  }
  const scheduleHideFsBar = (delayMs = 360) => {
    clearFsTimer()
    fsHideTimerRef.current = window.setTimeout(() => {
      setFsBarOpen(false)
      fsHideTimerRef.current = null
    }, delayMs)
  }

  // 全屏切换同步原生窗口全屏（盖住任务栏与自定义标题栏）；进入全屏时短暂展示顶部工具栏提示
  useEffect(() => {
    if (!fsActive) {
      clearFsTimer()
      setFsBarOpen(false)
      return
    }
    api.win_fullscreen?.(true)?.catch?.(() => {})
    document.documentElement.dataset.rdFs = '1'          // 告诉 App：现在是远程桌面在全屏，F11 别处理
    showFsBar(2200)
    setTimeout(() => { try { rdWrapRef.current?.focus() } catch { /* */ } }, 80)
    return () => {
      clearFsTimer()
      delete document.documentElement.dataset.rdFs
      api.win_fullscreen?.(false)?.catch?.(() => {})
    }
  }, [fsActive])

  // 远控聚焦或全屏时启用低级键盘钩子，拦截 Win+E/R/D/Tab、Alt+Tab 等系统快捷键发往远端，避免误触发本机
  const grabKbd = Boolean(active && status === 'connected' && (focused || fsActive))
  useEffect(() => {
    if (!grabKbd) return
    api.rdesk_kbd_grab?.(true)?.catch?.(() => {})
    return () => {
      api.rdesk_kbd_grab?.(false)?.catch?.(() => {})
    }
  }, [grabKbd])

  useEvent('rdesk:llkey', (ev: any) => {
    if (!active || !ev || typeof ev.vk !== 'number') return
    const ws = rdWsRef.current
    if (!ws || ws.readyState !== WebSocket.OPEN) return
    lastInputAtRef.current = Date.now()
    const vk = ev.vk as number
    const down = !!ev.down
    const mods: number[] = []
    if (ev.ctrl && vk !== 0x11 && vk !== 0xA2 && vk !== 0xA3) mods.push(4)
    if (ev.alt && vk !== 0x12 && vk !== 0xA4 && vk !== 0xA5) mods.push(1)
    if (ev.shift && vk !== 0x10 && vk !== 0xA0 && vk !== 0xA1) mods.push(29)
    if (ev.win && vk !== 0x5B && vk !== 0x5C) mods.push(23)
    const ck = VK_TO_CONTROL_KEY[vk]
    if (ck) {
      try { ws.send(JSON.stringify({ type: 'key', down, control_key: ck, modifiers: mods })) } catch { /* */ }
      return
    }
    let chr = 0
    if (vk >= 0x41 && vk <= 0x5A) chr = vk + 32
    else if (vk >= 0x30 && vk <= 0x39) chr = vk
    else if (VK_OEM_CHR[vk]) chr = VK_OEM_CHR[vk]
    if (chr > 0) {
      try { ws.send(JSON.stringify({ type: 'key', down, chr, modifiers: mods })) } catch { /* */ }
    }
  })

  // ---------------- 自编译 RustDesk 无头核心 + WebCodecs 硬件解码 + WebGL2 零拷贝渲染（LAN 方案4 / 公网 FSR 1.0 方案2） ----------------
  useEffect(() => {
    if (closingRef.current) return
    // 若正在 5 分钟掉线自动恢复中，保持 reconnecting 态与冻结的最后一帧，直到 peer_info 到达才恢复 connected
    if (recoverDeadlineRef.current <= 0) {
      setStatus('connecting')
      setStatusMsg('正在连接内嵌 RustDesk 核心…')
    }

    let disposed = false
    let decoder: any = null
    let curCodecKey = ''
    setNetTip('')
    let relayBusy = false   // 中转线路被占用：已提示，本条连接的关闭/出错不再触发重试
    let curIs444 = false
    let fellBackI420 = false
    let h265Asked = false
    let h265Failed = false
    let noHwH264 = false    // 本机显卡解不了这个分辨率的 H.264 → 改要 VP9
    let vp9Asked = false
    let preferSwDecode = false
    let swTooSlow = false          // 软解也跟不上：之后不再切软解
    let glDrawFailCount = 0
    const stallTimes: number[] = []     // 硬解“卡住”的时间点（连着卡才切软解）
    const backlogTimes: number[] = []   // 解码积压丢帧的时间点
    const defaultFps = session.mode === 'lan' ? 60 : 30
    let fpsCap = 0                      // 0 = 默认帧率；跟不上时临时降低
    let lastFpsChange = 0
    let lastBacklogAt = 0
    let lastBacklogLog = 0
    let wsLagMs = 0
    const setFpsCap = (fps: number, why: string) => {
      fpsCap = fps >= defaultFps ? 0 : fps
      lastFpsChange = performance.now()
      sendJson({ type: 'fps', fps: fpsCap })
      api.log_js('info', `[rdesk] fps cap -> ${fpsCap || defaultFps} (${why})`).catch(() => {})
    }
    // 解码跟不上：记一次，短时间内反复出现就让被控端降帧率；软解也跟不上就换回硬解
    const noteBacklog = (inflight: number, ageMs: number) => {
      const now = performance.now()
      if (now - lastBacklogAt < 1000) return   // 每秒最多记一次（否则每个包都算一次）
      lastBacklogAt = now
      backlogTimes.push(now)
      while (backlogTimes.length && now - backlogTimes[0] > 20000) backlogTimes.shift()
      if (now - lastBacklogLog > 5000) {
        lastBacklogLog = now
        api.log_js('warn', `[rdesk] decode backlog: codec=${curCodecName} sw=${preferSwDecode} inflight=${inflight} age=${Math.round(ageMs)}ms decAvg=${Math.round(decodeAvgMs)}ms wsLag=${wsLagMs}ms n20s=${backlogTimes.length}`).catch(() => {})
      }
      // H.264/H.265 解得慢（老电脑上显卡硬解和软解都慢）→ 换 VP9，并记住这台电脑，下次直接要 VP9
      if (!vp9Asked && (curCodecName === 'H.264' || curCodecName === 'H.265') && backlogTimes.length >= 3 && decodeAvgMs > 60) {  // 解码本身慢（不是偶尔页面卡一下）才换
        vp9Asked = true
        noHwH264 = true
        try { localStorage.setItem(VP9_PREF_KEY, '1') } catch { /* ignore */ }
        api.log_js('warn', `[rdesk] ${curCodecName} too slow (decAvg=${Math.round(decodeAvgMs)}ms), switch to VP9`).catch(() => {})
        sendJson({ type: 'codec', prefer: 'vp9' })
        backlogTimes.length = 0
        return
      }
      if (preferSwDecode && backlogTimes.length >= 2) {
        preferSwDecode = false
        swTooSlow = true
        backlogTimes.length = 0
        api.log_js('warn', '[rdesk] software decode too slow, back to hardware').catch(() => {})
        return
      }
      if (backlogTimes.length >= 2 && now - lastFpsChange > 4000) {
        const cur = fpsCap || defaultFps
        const next = cur > 30 ? 30 : cur > 20 ? 20 : cur > 15 ? 15 : cur > 10 ? 10 : 5
        if (next < cur) setFpsCap(next, `backlog x${backlogTimes.length}`)
      }
    }
    // H.265 解不了 → 让被控端退回 H.264（只退一次）
    const h265Fallback = () => {
      if (h265Failed) return
      h265Failed = true
      sendJson({ type: 'codec', prefer: noHwH264 ? 'vp9' : 'h264' })
    }
    let waitingKey = true
    hasDisplayMetaRef.current = false
    let lastKeyframeReq = 0
    let configuredAt = 0
    let lastDecodeFeedAt = 0
    let lastDecodedAt = 0
    let fedSinceDecode = 0
    let decodedSinceConfig = 0
    let syntheticPts = 0
    let lastRes = ''
    let curCodecName = ''
    let dirtySinceMotion = false
    let lastSettleRefresh = 0
    let settleTimer: number | null = null
    let isConnected = false
    const frameTs: number[] = []
    const pktLog: { t: number; bytes: number; dropped: boolean }[] = []
    const decodeStartMap = new Map<number, number>()
    let netRttMs: number | null = null
    let decodeAvgMs = 0
    let smoothBitrateMbps = 0
    let lastValidLow1: number | null = null

    const pushStats = () => {
      if (disposed) return
      if (!isConnected || renderModeRef.current !== 'lan') {
        publishDeskStats(paneStatsKey, null)
        onStatsRef.current?.(null)
        return
      }
      const now = performance.now()
      while (frameTs.length && now - frameTs[0] > 5000) frameTs.shift()
      while (pktLog.length && now - pktLog[0].t > 10000) pktLog.shift()
      let fps = 0
      for (let i = frameTs.length - 1; i >= 0; i--) {
        if (now - frameTs[i] <= 1000) fps++
        else break
      }
      const intervals: number[] = []
      for (let i = 1; i < frameTs.length; i++) {
        const dt = frameTs[i] - frameTs[i - 1]
        if (dt > 1 && dt < 250) intervals.push(dt)
      }
      if (intervals.length >= 3) {
        intervals.sort((a, b) => b - a)
        const p99Dt = intervals[Math.min(intervals.length - 1, Math.floor(intervals.length * 0.01))]
        lastValidLow1 = Math.max(1, Math.round(1000 / p99Dt))
      }
      let bytes1s = 0
      let dropped10s = 0
      for (let i = pktLog.length - 1; i >= 0; i--) {
        const p = pktLog[i]
        if (p.dropped) dropped10s++
        if (now - p.t <= 1000) bytes1s += p.bytes
      }
      const instMbps = (bytes1s * 8) / 1_000_000
      smoothBitrateMbps = smoothBitrateMbps <= 0 ? instMbps : (smoothBitrateMbps * 0.55 + instMbps * 0.45)
      if (instMbps === 0 && smoothBitrateMbps < 0.02) smoothBitrateMbps = 0
      const dropPct = pktLog.length > 0 ? (dropped10s / pktLog.length) * 100 : 0
      const latencyMs = netRttMs !== null
        ? Math.max(1, Math.round(netRttMs + decodeAvgMs))
        : decodeAvgMs > 0
          ? Math.max(1, Math.round(decodeAvgMs))
          : null
      const resStr = lastRes || (srcSizeRef.current.w && srcSizeRef.current.h ? `${srcSizeRef.current.w}×${srcSizeRef.current.h}` : '')
      const elapsedSec = connectedAtRef.current > 0 ? Math.max(0, Math.floor((Date.now() - connectedAtRef.current) / 1000)) : 0
      const next: StreamStats = {
        res: resStr,
        codec: curCodecName,
        fps,
        low1Fps: lastValidLow1,
        latencyMs,
        dropPct,
        bitrateMbps: smoothBitrateMbps,
        elapsedSec,
      }
      publishDeskStats(paneStatsKey, next)
      onStatsRef.current?.(next)
    }
    const checkDecoderStall = () => {
      if (disposed || !isConnected) return
      const now = performance.now()
      // 在等关键帧（刚连上、丢过积压、解码器重建）：一直没等到就再要，不能只靠“又来了一帧”触发——
      // 对方画面静止时不会再来帧，画面就永远停在旧的那一张。频繁要没关系，核心保证同时只有一个请求在路上
      if (waitingKey && connectedAtRef.current > 0 && Date.now() - connectedAtRef.current > 2000) {
        const nowMs = Date.now()
        if (nowMs - lastKeyframeReq > 2200) {
          lastKeyframeReq = nowMs
          sendJson({ type: 'refresh_video' })
        }
      }
      if (!decoder || decoder.state !== 'configured') return
      const qSz = typeof decoder.decodeQueueSize === 'number' ? decoder.decodeQueueSize : 0
      const stuckNoFirst = fedSinceDecode >= 1 && decodedSinceConfig === 0 && (now - configuredAt) > 1800
      const stuckMid = fedSinceDecode >= 3 && decodedSinceConfig > 0 && (now - lastDecodedAt) > 2500
      const queueBacklog = qSz >= 12 && (now - lastDecodedAt) > 1500
      if (!stuckNoFirst && !stuckMid && !queueBacklog) return
      stallTimes.push(now)
      while (stallTimes.length && now - stallTimes[0] > 60000) stallTimes.shift()
      if (curCodecName === 'H.265') {
        h265Fallback()
      } else if (!preferSwDecode && !swTooSlow && stallTimes.length >= 3) {
        // 硬解 60 秒内卡住 3 次才换软解（软解 2K/4K 很吃 CPU，笔记本上会越积越慢）
        preferSwDecode = true
      }
      api.log_js('warn', `[rdesk] decoder stall: codec=${curCodecName} sw=${preferSwDecode} fed=${fedSinceDecode} out=${decodedSinceConfig} q=${qSz}`).catch(() => {})
      closeDecoder()
      const nowMs = Date.now()
      if (nowMs - lastKeyframeReq > 1000) {
        lastKeyframeReq = nowMs
        sendJson({ type: 'refresh_video' })
      }
    }
    const statsTimer = window.setInterval(() => {
      if (fpsCap && isConnected) {
        const now = performance.now()
        if (now - lastBacklogAt > 60000 && now - lastFpsChange > 60000) {
          setFpsCap(fpsCap >= 20 ? (fpsCap >= 30 ? defaultFps : 30) : fpsCap >= 10 ? fpsCap + 5 : 10, 'recovered')
        }
      }
      checkDecoderStall()
      pushStats()
    }, 500)

    const clearSettleTimer = () => {
      if (settleTimer !== null) {
        window.clearTimeout(settleTimer)
        settleTimer = null
      }
    }

    const ensureGl = (): RdeskGlRenderer | null => {
      const cv = rdCanvasRef.current
      if (!cv) return null
      if (glRef.current && glRef.current.canvas === cv) return glRef.current
      if (glRef.current) {
        try { glRef.current.dispose() } catch { /* */ }
        glRef.current = null
      }
      if (!use2dCanvasRef.current && !(cv as any).__glLossHooked) {
        // GPU 上下文丢失（驱动重置、显卡切换等）：先阻止默认行为让浏览器能恢复，恢复后下一帧重建渲染器
        (cv as any).__glLossHooked = true
        cv.addEventListener('webglcontextlost', (e) => { e.preventDefault() })
        cv.addEventListener('webglcontextrestored', () => { glRef.current = null })
      }
      glRef.current = new RdeskGlRenderer(cv, canvasBgRef.current, canvasDivRef.current, use2dCanvasRef.current)
      return glRef.current
    }

    const closeDecoder = () => {
      if (decoder) {
        try { decoder.close() } catch { /* */ }
        decoder = null
      }
      curCodecKey = ''
      curIs444 = false
      waitingKey = true
      decodeStartMap.clear()
      fedSinceDecode = 0
      decodedSinceConfig = 0
      configuredAt = 0
    }

    const ws = new WebSocket(session.ws_url)
    ws.binaryType = 'arraybuffer'
    rdWsRef.current = ws

    const sendJson = (obj: any) => {
      if (ws.readyState === WebSocket.OPEN) {
        try { ws.send(JSON.stringify(obj)) } catch { /* */ }
      }
    }

    const ensureDecoder = (codecId: number, payload: Uint8Array, isKey: boolean) => {
      const info = detectCodecSpec(codecId, payload, isKey)
      if (!info) return false
      // H.265 要把真实尺寸写进配置（见 hevcSpsSize），SPS 未解析出时回落到远端显示器尺寸，避免低分辨率/非标屏被 Edge 默认裁成 1280×720
      const hevcSize = codecId === 5 && isKey
        ? (hevcSpsSize(payload) || (hasDisplayMetaRef.current && rdDisplayRef.current.width > 0 && rdDisplayRef.current.height > 0
            ? { w: rdDisplayRef.current.width, h: rdDisplayRef.current.height }
            : null))
        : null
      const key = `${codecId}:${info.codec}:${preferSwDecode ? 'sw' : 'hw'}${hevcSize ? `:${hevcSize.w}x${hevcSize.h}` : ''}`
      if (decoder && decoder.state === 'configured' && (curCodecKey === key || (!isKey && curCodecKey.startsWith(`${codecId}:`) && curCodecKey.includes(preferSwDecode ? ':sw' : ':hw')))) {
        return true
      }
      if (!isKey && !decoder) return false
      closeDecoder()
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
            const outNow = performance.now()
            lastDecodedAt = outNow
            fedSinceDecode = 0
            decodedSinceConfig++
            frameTs.push(outNow)
            const tStart = decodeStartMap.get(frame.timestamp)
            if (tStart !== undefined) {
              decodeStartMap.delete(frame.timestamp)
              const dms = Math.max(0, Math.min(200, outNow - tStart))
              decodeAvgMs = decodeAvgMs <= 0 ? dms : (decodeAvgMs * 0.75 + dms * 0.25)
            }
            const vr = frame.visibleRect
            const visW = vr && vr.width > 0 ? vr.width : 0
            const visH = vr && vr.height > 0 ? vr.height : 0
            const fw = visW || frame.displayWidth || frame.codedWidth || 1920
            const fh = visH || frame.displayHeight || frame.codedHeight || 1080
            if (srcSizeRef.current.w !== fw || srcSizeRef.current.h !== fh) {
              srcSizeRef.current = { w: fw, h: fh }
              // 仅在尚未收到 PeerInfo/SwitchDisplay 权威坐标系时兜底，绝不用对齐/缩放后的视频帧尺寸覆盖远端桌面真实逻辑分辨率
              if (!hasDisplayMetaRef.current) {
                rdDisplayRef.current = { ...rdDisplayRef.current, width: fw, height: fh }
              }
            }
            const gl = ensureGl()
            if (gl) {
              // 上传失败（如 GPU 上下文丢失或驱动不兼容 WebGL2 VideoFrame 上传）也要把帧释放掉，连续失败则自动切回 2D 画布兜底
              let drawn = false
              try {
                drawn = gl.uploadAndDraw(
                  frame,
                  fw,
                  fh,
                  renderModeRef.current,
                  visW && visH ? { x: vr.x || 0, y: vr.y || 0, width: visW, height: visH } : null,
                )
              } catch { drawn = false }
              if (drawn) {
                glDrawFailCount = 0
              } else if (!use2dCanvasRef.current && ++glDrawFailCount >= 3) {
                use2dCanvasRef.current = true
                if (glRef.current) { try { glRef.current.dispose() } catch { /* */ }; glRef.current = null }
                setUse2dCanvas(true)
                api.log_js('warn', '[rdesk] WebGL2 VideoFrame upload failed, falling back to 2D canvas').catch(() => {})
              }
            }
            const metaW = hasDisplayMetaRef.current && rdDisplayRef.current.width > 0 ? rdDisplayRef.current.width : fw
            const metaH = hasDisplayMetaRef.current && rdDisplayRef.current.height > 0 ? rdDisplayRef.current.height : fh
            const resTag = `${metaW}×${metaH}`
            if (resTag !== lastRes) {
              lastRes = resTag
              onMetaRef.current?.({ codec: info.name, res: resTag })
            }
            try { frame.close() } catch { /* */ }
          },
          error: () => {
            if (disposed) return
            if (info.name === 'H.265') h265Fallback()
            else if (!preferSwDecode) preferSwDecode = true
            api.log_js('warn', `[rdesk] decoder error: codec=${info.name} sw=${preferSwDecode}`).catch(() => {})
            const was444 = curIs444
            waitingKey = true
            closeDecoder()
            if (was444 && !fellBackI420) {
              fellBackI420 = true
              sendJson({ type: 'chroma', chroma: 'i420' })
            }
            const now = Date.now()
            if (now - lastKeyframeReq > 1000) {
              lastKeyframeReq = now
              sendJson({ type: 'refresh_video' })
            }
          },
        })
        decoder.configure({
          codec: info.codec,
          optimizeForLatency: true,
          hardwareAcceleration: preferSwDecode ? 'prefer-software' : 'no-preference',
          ...(hevcSize ? { codedWidth: hevcSize.w, codedHeight: hevcSize.h } : {}),
        })
        curCodecKey = key
        curCodecName = info.name
        curIs444 = !!info.is444
        waitingKey = true
        configuredAt = performance.now()
        lastDecodedAt = configuredAt
        fedSinceDecode = 0
        decodedSinceConfig = 0
        onMetaRef.current?.({ codec: info.name })
        return true
      } catch {
        if (info.name === 'H.265') h265Fallback()
        if (info.is444 && !fellBackI420) {
          fellBackI420 = true
          sendJson({ type: 'chroma', chroma: 'i420' })
        }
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
        // 确保 WebCodecs timestamp 严格单调递增（refresh_video 触发的新关键帧 pts 会归零，避免硬件解码器回退丢帧）
        const rawUs = pts >= 0 ? pts * 1000 : 0
        syntheticPts = rawUs > syntheticPts ? rawUs : (syntheticPts + 16667)
        const tsUs = syntheticPts
        const pktNow = performance.now()
        const payload = new Uint8Array(buf, 12)
        if (!ensureDecoder(codecId, payload, isKey)) {
          pktLog.push({ t: pktNow, bytes: buf.byteLength, dropped: true })
          if (!isKey) {
            const now = Date.now()
            if (now - lastKeyframeReq > 1200) {
              lastKeyframeReq = now
              sendJson({ type: 'refresh_video' })
            }
          }
          return
        }
        if (waitingKey && !isKey) {
          pktLog.push({ t: pktNow, bytes: buf.byteLength, dropped: true })
          const now = Date.now()
          if (now - lastKeyframeReq > 1200) {
            lastKeyframeReq = now
            sendJson({ type: 'refresh_video' })
          }
          return
        }
        // 解码积压：丢掉这一帧（增量帧）直到下一个关键帧；关键帧到了还积压就重建解码器把旧的全扔掉
        if (decoder && decodeStartMap.size > 0) {
          let oldest = Infinity
          for (const t of decodeStartMap.values()) if (t < oldest) oldest = t
          const inflight = decodeStartMap.size
          // 用“最老在途帧 → 最近一次送帧”的间隔，画面静止时解码器留着一帧不算积压
          const age = lastDecodeFeedAt - oldest
          if (inflight >= BACKLOG_FRAMES || age > BACKLOG_MS) noteBacklog(inflight, age)
          if (inflight >= DROP_FRAMES || age > DROP_MS) {
            api.log_js('warn', `[rdesk] decode backlog drop: inflight=${inflight} age=${Math.round(age)}ms key=${isKey}`).catch(() => {})
            if (!isKey) {
              pktLog.push({ t: pktNow, bytes: buf.byteLength, dropped: true })
              waitingKey = true
              const now = Date.now()
              if (now - lastKeyframeReq > 1000) {
                lastKeyframeReq = now
                sendJson({ type: 'refresh_video' })
              }
              return
            }
            closeDecoder()
            if (!ensureDecoder(codecId, payload, true)) {
              pktLog.push({ t: pktNow, bytes: buf.byteLength, dropped: true })
              return
            }
          }
        }
        waitingKey = false
        pktLog.push({ t: pktNow, bytes: buf.byteLength, dropped: false })
        // 静止兜底：RustDesk 被控端画面一停就会把最后一帧原地重复编码几十次把方块修干净（static_refresh），
        // 所以这里不再“一停就刷新”（每次刷新都要重建采集和编码器，卡约 0.35 秒还要补一个大关键帧）。
        // 只有画面静止满 3 秒、且这 3 秒里没有任何鼠标键盘操作时，才补一次完整关键帧兜底，两次至少隔 20 秒。
        if (isKey) {
          dirtySinceMotion = false
          clearSettleTimer()
        } else if (payload.byteLength >= 4096 && renderModeRef.current === 'lan') {
          // 只在内网补：公网上一个完整关键帧要传一两秒，补它反而让人觉得卡
          dirtySinceMotion = true
          clearSettleTimer()
          const trySettle = () => {
            settleTimer = null
            if (disposed || !dirtySinceMotion) return
            const now = Date.now()
            const quietFor = now - lastInputAtRef.current
            if (quietFor < SETTLE_QUIET_MS) {
              settleTimer = window.setTimeout(trySettle, SETTLE_QUIET_MS - quietFor + 50)
              return
            }
            if (now - lastSettleRefresh < SETTLE_COOLDOWN_MS) return
            dirtySinceMotion = false
            lastSettleRefresh = now
            sendJson({ type: 'refresh_video' })
          }
          settleTimer = window.setTimeout(trySettle, SETTLE_QUIET_MS)
        }
        try {
          const Chunk = (window as any).EncodedVideoChunk
          const chunk = new Chunk({
            type: isKey ? 'key' : 'delta',
            timestamp: tsUs,
            data: payload,
          })
          if (decodeStartMap.size > 64) decodeStartMap.clear()
          const feedNow = performance.now()
          decodeStartMap.set(tsUs, feedNow)
          lastDecodeFeedAt = feedNow
          fedSinceDecode++
          decoder.decode(chunk)
        } catch {
          if (pktLog.length) pktLog[pktLog.length - 1].dropped = true
          waitingKey = true
          closeDecoder()
          sendJson({ type: 'refresh_video' })
        }
        return
      }

      if (typeof ev.data === 'string') {
        let msg: any = null
        try { msg = JSON.parse(ev.data) } catch { return }
        const pickPeerIp = (incoming?: string) => (incoming && !incoming.startsWith('127.') ? incoming : undefined)
        if (msg.type === 'tick') {
          // 核心（同一台电脑）发出这条消息的时间：现在才处理到它，说明页面里积压了这么久的视频消息
          const lag = Date.now() - Number(msg.t || 0)
          wsLagMs = lag
          if (lag > WS_LAG_MS && lag < 600000) {
            noteBacklog(-1, lag)
            if (lag > DROP_MS && !waitingKey) {
              waitingKey = true
              const now = Date.now()
              if (now - lastKeyframeReq > 1000) {
                lastKeyframeReq = now
                sendJson({ type: 'refresh_video' })
              }
            }
          }
          return
        }
        if (msg.type === 'net') {
          const pct = Math.max(0, Math.min(100, Number(msg.pct) || 0))
          setNetTip(msg.state === 'weak' ? '网络卡住了，正在等对方…'
            : msg.state === 'recv' ? `正在接收对方复制的图片 ${pct}%`
            : msg.state === 'send' ? `正在把图片传给对方 ${pct}%` : '')
          return
        }
        if (msg.type === 'notice') {
          if (msg.text) notify(String(msg.text), 'warning')
          return
        }
        if (msg.type === 'status') {
          if (msg.text) setStatusMsg(msg.text)
          if (msg.mode) {
            linkModeRef.current = String(msg.mode)
            renderModeRef.current = msg.mode === 'lan' ? 'lan' : 'fsr'
            onMetaRef.current?.({ mode: msg.mode, ...(pickPeerIp(msg.peer_ip) ? { peer_ip: pickPeerIp(msg.peer_ip) } : {}) })
          }
        } else if (msg.type === 'peer_info') {
          const displays: DisplayMeta[] = Array.isArray(msg.displays) ? msg.displays : []
          const curIdx = typeof msg.current_display === 'number' ? msg.current_display : 0
          const curD = displays[curIdx] || displays[0] || { idx: 0, x: 0, y: 0, width: 1920, height: 1080 }
          rdDisplayRef.current = curD
          if (curD.width > 0 && curD.height > 0) {
            hasDisplayMetaRef.current = true
            if (!everConnectedRef.current) srcSizeRef.current = { w: curD.width, h: curD.height }
          }
          if (msg.mode) renderModeRef.current = msg.mode === 'lan' ? 'lan' : 'fsr'
          onMetaRef.current?.({
            ...(msg.mode ? { mode: msg.mode } : {}),
            ...(pickPeerIp(msg.peer_ip) ? { peer_ip: pickPeerIp(msg.peer_ip) } : {}),
            ...(curD.width && curD.height ? { res: `${curD.width}×${curD.height}` } : {}),
          })
          // 选编码：公网下本机能硬解 H.265 → H.265（同样 1.2 Mbps 画质更好）；否则本机能硬解这个分辨率的 H.264 → 保持 H.264；
          // 都不能（老电脑，如 oldpc 的 2010 年核显解不了 2560×1600）→ 要 VP9：Chromium 低延迟模式软解 H.264 基本单线程，
          // 2K 每帧 150ms+，libvpx 软解 VP9 多线程快得多（2026-12-15 前一直是 VP9，那时老电脑能流畅看）
          if (!h265Asked) {
            h265Asked = true
            const VD = (window as any).VideoDecoder
            const dims = curD.width > 0 && curD.height > 0 ? { codedWidth: curD.width, codedHeight: curD.height } : {}
            const hw = (codec: string) => Promise.resolve(VD?.isConfigSupported?.({ codec, hardwareAcceleration: 'prefer-hardware', optimizeForLatency: true, ...dims }))
              .then((r: any) => !!r?.supported).catch(() => false)
            ;(async () => {
              let remembered = false
              try { remembered = localStorage.getItem(VP9_PREF_KEY) === '1' } catch { /* ignore */ }
              if (remembered) {
                // 这台电脑以前实测 H.264 跟不上：直接 VP9
                noHwH264 = true
                vp9Asked = true
                api.log_js('info', '[rdesk] remembered slow H.264 on this PC -> vp9').catch(() => {})
                sendJson({ type: 'codec', prefer: 'vp9' })
                return
              }
              const h265 = renderModeRef.current !== 'lan' && await hw(H265_CODEC)
              if (disposed) return
              if (h265 && !h265Failed) { sendJson({ type: 'codec', prefer: 'h265' }); return }
              const h264 = await hw('avc1.640033')
              if (disposed) return
              noHwH264 = !h264
              api.log_js('info', `[rdesk] decode caps ${curD.width}x${curD.height}: h265hw=${h265} h264hw=${h264} -> ${h264 ? 'h264' : 'vp9'}`).catch(() => {})
              if (!h264) { vp9Asked = true; sendJson({ type: 'codec', prefer: 'vp9' }) }
            })()
          }
          if (msg.no_clip) notify('对方复制的图片太大，把连接拖断了；这次先不同步剪贴板', 'warning')
          stopRecovery()
          isConnected = true
          if (connectedAtRef.current <= 0) connectedAtRef.current = Date.now()
          everConnectedRef.current = true
          setStatus('connected')
          setStatusMsg('')
          pushStats()
          setTimeout(() => { try { rdWrapRef.current?.focus() } catch { /* */ } }, 60)
        } else if (msg.type === 'rtt' && typeof msg.ms === 'number' && Number.isFinite(msg.ms) && msg.ms >= 0) {
          const m = Math.min(9999, msg.ms)
          netRttMs = netRttMs === null ? m : (netRttMs * 0.6 + m * 0.4)
        } else if (msg.type === 'cursor_data' && msg.rgba_b64 && msg.width > 0 && msg.height > 0 && msg.width <= 128 && msg.height <= 128) {
          try {
            const bin = atob(msg.rgba_b64)
            if (bin.length >= msg.width * msg.height * 4) {
              const arr = new Uint8ClampedArray(msg.width * msg.height * 4)
              for (let i = 0; i < arr.length; i++) arr[i] = bin.charCodeAt(i)
              const rawOff = document.createElement('canvas')
              rawOff.width = msg.width
              rawOff.height = msg.height
              const rctx = rawOff.getContext('2d')
              if (rctx) {
                rctx.putImageData(new ImageData(arr, msg.width, msg.height), 0, 0)
                // 高分屏远端常发 48/64/96px 指针；Windows WebView2 对超大 CSS 光标会缩放或丢弃，等比归到 ≤32px 并同步缩放热点避免指尖错位
                const maxDim = Math.max(msg.width, msg.height)
                const scale = maxDim > 32 ? 32 / maxDim : 1
                let outCanvas = rawOff
                if (scale < 1) {
                  const sc = document.createElement('canvas')
                  sc.width = Math.max(1, Math.round(msg.width * scale))
                  sc.height = Math.max(1, Math.round(msg.height * scale))
                  const sctx = sc.getContext('2d')
                  if (sctx) {
                    sctx.imageSmoothingEnabled = true
                    sctx.imageSmoothingQuality = 'high'
                    sctx.drawImage(rawOff, 0, 0, sc.width, sc.height)
                    outCanvas = sc
                  }
                }
                const hx = Math.max(0, Math.min(outCanvas.width - 1, Math.round((Number(msg.hotx) || 0) * scale)))
                const hy = Math.max(0, Math.min(outCanvas.height - 1, Math.round((Number(msg.hoty) || 0) * scale)))
                const css = `url(${outCanvas.toDataURL('image/png')}) ${hx} ${hy}, auto`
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
          if (d.width > 0 && d.height > 0) hasDisplayMetaRef.current = true
          waitingKey = true
          onMetaRef.current?.({ res: `${d.width}×${d.height}` })
        } else if (msg.type === 'clipboard') {
          // 被控端复制了文本或图片 → 直接写进本机剪贴板（不依赖网页剪贴板权限和焦点），写入期间屏蔽轮询防止回环
          const kind = msg.kind || (typeof msg.text === 'string' ? 'text' : '')
          if ((kind === 'image_png' || kind === 'image_rgba') && typeof msg.data_b64 === 'string' && msg.data_b64) {
            clipWritingRef.current += 1
            Promise.resolve(api.clip_set_image?.(kind, msg.data_b64, Number(msg.width) || 0, Number(msg.height) || 0)).then((r: any) => {
              if (r?.ok) {
                clipSeqRef.current = r.seq
                if (r.sig) clipLastSigRef.current = r.sig
              }
            }).catch(() => {}).finally(() => {
              clipWritingRef.current = Math.max(0, clipWritingRef.current - 1)
            })
          } else if (typeof msg.text === 'string' && msg.text) {
            clipWritingRef.current += 1
            Promise.resolve(api.clip_set?.(msg.text)).then((r: any) => {
              if (r?.ok) {
                clipSeqRef.current = r.seq
                if (r.sig) clipLastSigRef.current = r.sig
              } else {
                navigator.clipboard?.writeText?.(msg.text).catch(() => {})
              }
            }).catch(() => { navigator.clipboard?.writeText?.(msg.text).catch(() => {}) }).finally(() => {
              clipWritingRef.current = Math.max(0, clipWritingRef.current - 1)
            })
          }
        } else if (msg.type === 'error') {
          if (!closingRef.current) {
            // 中转总线路已满时提示原因、不再反复重试（掉线重连时照常重试，旧会话释放需要几秒）
            if (!everConnectedRef.current && /relay_busy|relay_full/.test(String(msg.message || ''))) {
              stopRecovery()
              relayBusy = true
              setStatus('error')
              setStatusMsg('公网中转线路已满（同时在用的人太多），请稍后再点「重新连接」。')
              return
            }
            beginRecovery(msg.message || '远程桌面连接异常，正在尝试恢复…')
          }
        } else if (msg.type === 'closed') {
          if (!closingRef.current) {
            beginRecovery(msg.reason || '被控端已掉线，正在尝试恢复连接…')
          }
        }
      }
    }

    ws.onerror = () => {
      if (disposed || closingRef.current || relayBusy) return
      beginRecovery('远程桌面通道中断，正在尝试恢复连接…')
    }
    ws.onclose = () => {
      if (disposed || closingRef.current || relayBusy) return
      beginRecovery('远程桌面连接已中断，正在尝试恢复连接…')
    }

    return () => {
      disposed = true
      isConnected = false
      window.clearInterval(statsTimer)
      clearSettleTimer()
      rdWsRef.current = null
      closeDecoder()
      publishDeskStats(paneStatsKey, null)
      onStatsRef.current?.(null)
      try { ws.close() } catch { /* */ }
    }
  }, [session.ws_url])

  // 切回激活态时自动聚焦画布并重绘当前物理分辨率
  useEffect(() => {
    if (!active) return
    const t = setTimeout(() => {
      try {
        window.dispatchEvent(new Event('resize'))
        glRef.current?.redraw(renderModeRef.current)
        rdWrapRef.current?.focus()
      } catch { /* */ }
    }, 60)
    return () => clearTimeout(t)
  }, [active])

  // RustDesk 鼠标坐标换算：严格复用 WebGL2/Canvas2D 实际渲染视口，并映射到 PeerInfo/SwitchDisplay 权威远端逻辑坐标系，
  // 彻底消除低分辨率、非标准宽高比（1366×768/1280×800/1440×900/2560×1600 等）、小数 DPI（125%/150%/175%）和视频对齐填充下的点击错位
  const rdPoint = (e: React.MouseEvent<HTMLCanvasElement>): { x: number; y: number } | null => {
    const cv = rdCanvasRef.current
    const src = srcSizeRef.current
    const d = rdDisplayRef.current
    const dw = d.width > 0 ? d.width : src.w
    const dh = d.height > 0 ? d.height : src.h
    if (!cv || !dw || !dh) return null
    const rect = cv.getBoundingClientRect()
    if (!rect.width || !rect.height) return null
    const vp = glRef.current?.getViewportCss()
    let relX: number
    let relY: number
    let drawW: number
    let drawH: number
    if (vp && vp.w > 0 && vp.h > 0) {
      relX = e.clientX - rect.left - vp.x
      relY = e.clientY - rect.top - vp.y
      drawW = vp.w
      drawH = vp.h
    } else {
      relX = e.clientX - rect.left
      relY = e.clientY - rect.top
      drawW = rect.width
      drawH = rect.height
      const fw = src.w || dw
      const fh = src.h || dh
      const ca = fw / fh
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
    return {
      x: Math.round(d.x + nx * Math.max(0, dw - 1)),
      y: Math.round(d.y + ny * Math.max(0, dh - 1)),
    }
  }

  // 本机剪贴板有新文本或图片就发给被控端（每 400ms 问一次后端，后端只比较变化计数，几乎零开销）
  const pushClip = async (): Promise<'text' | 'image' | null> => {
    if (clipBusyRef.current || clipWritingRef.current > 0) return null
    clipBusyRef.current = true
    try {
      const r: any = await api.clip_poll?.(clipSeqRef.current)
      if (!r) return null
      clipSeqRef.current = r.seq
      const sig = typeof r.sig === 'string' ? r.sig : ''
      if (sig && sig === clipLastSigRef.current) return null
      if (r.kind === 'image_png' && typeof r.data_b64 === 'string' && r.data_b64) {
        if (sig) clipLastSigRef.current = sig
        sendRdCmdNow({ type: 'clipboard', kind: 'image_png', data_b64: r.data_b64, width: Number(r.width) || 0, height: Number(r.height) || 0 })
        return 'image'
      }
      const t = r.text
      if (typeof t === 'string' && t) {
        if (sig) clipLastSigRef.current = sig
        sendRdCmdNow({ type: 'clipboard', kind: 'text', text: t })
        return 'text'
      }
      return null
    } catch {
      return null
    } finally {
      clipBusyRef.current = false
    }
  }
  useEffect(() => {
    if (!active || status !== 'connected') return
    clipSeqRef.current = null                    // 刚连上：把本机当前剪贴板（文本或图片）发过去一次
    void pushClip()
    const onWinFocus = () => { void pushClip() }
    window.addEventListener('focus', onWinFocus)
    const t = window.setInterval(() => { void pushClip() }, 400)
    return () => {
      window.removeEventListener('focus', onWinFocus)
      window.clearInterval(t)
    }
  }, [active, status])

  const sendRdCmdNow = (obj: any) => {
    if (obj && (obj.type === 'mouse' || obj.type === 'key')) lastInputAtRef.current = Date.now()
    const ws = rdWsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      try { ws.send(JSON.stringify(obj)) } catch { /* */ }
    }
  }

  const sendRdCmd = sendRdCmdNow

  const rdMouseBtn = (btn: number) => (btn === 0 ? 1 : btn === 2 ? 2 : btn === 1 ? 4 : 0)

  const onRdMouseMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (status !== 'connected') return
    const pt = rdPoint(e)
    if (!pt) return
    window.clearTimeout(moveTimerRef.current)
    const send = () => {
      lastMoveTsRef.current = performance.now()
      sendRdCmd({ type: 'mouse', mask: 0, x: pt.x, y: pt.y, alt: e.altKey, ctrl: e.ctrlKey, shift: e.shiftKey, meta: e.metaKey })
    }
    // 限频：高刷屏上别一秒发几百次。停下前的最后一下一定补发，不然对方的指针差一截、悬停不亮
    const left = 8 - (performance.now() - lastMoveTsRef.current)
    if (left <= 0) send()
    else moveTimerRef.current = window.setTimeout(send, left)
  }

  const onRdMouseDown = (e: React.MouseEvent<HTMLCanvasElement>) => {
    e.preventDefault()
    rdWrapRef.current?.focus()
    if (status !== 'connected') return
    const pt = rdPoint(e)
    if (!pt) return
    const b = rdMouseBtn(e.button)
    if (!b) return
    window.clearTimeout(moveTimerRef.current)
    sendRdCmd({ type: 'mouse', mask: 0, x: pt.x, y: pt.y, alt: e.altKey, ctrl: e.ctrlKey, shift: e.shiftKey, meta: e.metaKey })
    sendRdCmd({ type: 'mouse', mask: (b << 3) | 1, x: pt.x, y: pt.y, alt: e.altKey, ctrl: e.ctrlKey, shift: e.shiftKey, meta: e.metaKey })
  }

  const onRdMouseUp = (e: React.MouseEvent<HTMLCanvasElement>) => {
    e.preventDefault()
    if (status !== 'connected') return
    const pt = rdPoint(e)
    if (!pt) return
    const b = rdMouseBtn(e.button)
    if (!b) return
    window.clearTimeout(moveTimerRef.current)
    // 移动有节流，松手前最后一下移动可能被丢；被控端抬起按键时不看坐标、用的是最后一次移动的位置，
    // 所以先补发一次移动，拖放才落在松手的地方
    sendRdCmd({ type: 'mouse', mask: 0, x: pt.x, y: pt.y, alt: e.altKey, ctrl: e.ctrlKey, shift: e.shiftKey, meta: e.metaKey })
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
    const ck = CODE_TO_CONTROL_KEY[e.code]
    const baseChr = ck ? 0 : codeToBaseChar(e.code)
    // 已匹配物理控制键或主键区字符键时，即便本机输入法触发 e.key==='Process'/isComposing 也直接按物理键透传给远端输入法
    if (!ck && !baseChr && e.nativeEvent.isComposing) return
    e.preventDefault()
    e.stopPropagation()
    // 按键按顺序排队发送：Ctrl+V 前先同步最新本机剪贴板，若刚推送了新内容则短暂等待远端写入系统剪贴板再触发粘贴
    const sendRdCmd = (o: any) => { keyQRef.current = keyQRef.current.then(() => sendRdCmdNow(o)) }
    if (down && (((e.ctrlKey || e.metaKey) && e.code === 'KeyV') || (e.shiftKey && e.code === 'Insert'))) {
      keyQRef.current = keyQRef.current.then(async () => {
        const sent = await pushClip()
        if (sent === 'image') await new Promise((res) => setTimeout(res, 160))
        else if (sent === 'text') await new Promise((res) => setTimeout(res, 70))
      })
    }
    // 修饰键列表必须排除当前按键自身，否则 RustDesk 服务端 press_modifiers 会在 keydown 末尾立刻弹起该修饰键，
    // 导致 Shift/Ctrl/Alt 无法保持按下（会破坏 Shift 大小写/标点以及 Shift / Ctrl+Space 切换远端输入法）
    const mods: number[] = []
    if (e.altKey && e.code !== 'AltLeft' && e.code !== 'AltRight') mods.push(1)
    if (e.ctrlKey && e.code !== 'ControlLeft' && e.code !== 'ControlRight') mods.push(4)
    if (e.shiftKey && e.code !== 'ShiftLeft' && e.code !== 'ShiftRight') mods.push(29)
    if (e.metaKey && e.code !== 'MetaLeft' && e.code !== 'MetaRight') mods.push(23)

    if (ck) {
      sendRdCmd({ type: 'key', down, control_key: ck, modifiers: mods })
      return
    }
    if (baseChr > 0) {
      sendRdCmd({ type: 'key', down, chr: baseChr, modifiers: mods })
      return
    }
    if (e.ctrlKey || e.altKey || e.metaKey) {
      const ch = e.key && e.key.length === 1 ? e.key.toLowerCase().charCodeAt(0) : 0
      if (ch > 0) sendRdCmd({ type: 'key', down, chr: ch, modifiers: mods })
    } else if (e.key && e.key.length === 1) {
      const cp = e.key.codePointAt(0) || 0
      if (down && cp > 0) {
        // 仅对非标准物理键/直接 Unicode 字符走 Unicode 注入，且只在 keydown 发一次避免松键重打
        sendRdCmd({ type: 'key', down: true, press: true, unicode: cp, modifiers: [] })
      }
    }
  }

  const isLan = session.mode === 'lan'
  const isRelay = session.mode === 'relay'
  const closeDesk = () => { onExitFullscreen?.(); onClose(false) }
  const connLabel = isLan
    ? '内网直连'
    : isRelay
      ? '公网直连（速度慢，请将两台设备处于同一局域网下可以显著提升速度）'
      : '公网 P2P 直连'

  return (
    <Box
      onMouseMove={(e) => {
        if (fsActive && e.clientY <= 6) showFsBar(0)
      }}
      sx={{
        position: fsActive ? 'fixed' : 'absolute',
        inset: 0,
        display: active ? 'flex' : 'none',
        flexDirection: 'column',
        bgcolor: canvasBg,
        overflow: 'hidden',
        zIndex: fsActive ? 13000 : 5,
        opacity: closing ? 0 : 1,
        pointerEvents: closing ? 'none' : 'auto',
        transition: closing ? 'opacity 160ms ease 170ms' : 'none',
      }}
    >
      {/* 全屏状态：顶部边缘触发区 + 滑出悬浮工具栏 */}
      {fsActive && (
        <FullscreenBar
          alias={alias} isLan={isLan} isRelay={isRelay} connLabel={connLabel} statsKey={paneStatsKey} open={fsBarOpen}
          onShow={() => showFsBar(0)} onEnter={() => { clearFsTimer(); setFsBarOpen(true) }} onLeave={() => scheduleHideFsBar(360)}
          onExitFullscreen={() => onExitFullscreen?.()} onClose={closeDesk}
        />
      )}

      {/* 桌面画布区域（100% 占满红框区域 / 全屏整屏，留边与工具箱同色） */}
      <Box sx={{ flex: 1, minHeight: 0, position: 'relative', overflow: 'hidden', bgcolor: canvasBg }}>
        <div
          ref={rdWrapRef}
          tabIndex={0}
          data-rdesk="1"
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          onKeyDown={(e) => handleRdKey(e, true)}
          onKeyUp={(e) => handleRdKey(e, false)}
          style={{
            position: 'absolute', inset: 0, width: '100%', height: '100%',
            outline: 'none', display: 'flex', alignItems: 'center', justifyContent: 'center',
            overflow: 'hidden',
            transformOrigin: 'center center',
            transform: closing ? 'scale(0.94, 0.88)' : 'scale(1, 1)',
            opacity: closing ? 0 : 1,
            transition: closing ? 'transform 180ms cubic-bezier(0.4, 0, 0.2, 1), opacity 170ms ease' : 'none',
            willChange: closing ? 'transform, opacity' : undefined,
          }}
        >
          <canvas
            key={use2dCanvas ? 'canvas-2d' : 'canvas-gl'}
            ref={rdCanvasRef}
            // 按住期间锁住鼠标：拖到主机列表或顶栏上才松手，远端也能收到“松开”，不会一直按着
            onPointerDown={(e) => { try { e.currentTarget.setPointerCapture(e.pointerId) } catch { /* */ } }}
            onMouseMove={onRdMouseMove}
            onMouseDown={(e) => { setFocused(true); onRdMouseDown(e) }}
            onMouseUp={onRdMouseUp}
            onWheel={onRdWheel}
            onContextMenu={(e) => e.preventDefault()}
            style={{ width: '100%', height: '100%', display: 'block', cursor: rdCursorCss }}
          />
        </div>
        {!closing && status === 'connected' && netTip && (
          <Box sx={{
            position: 'absolute', top: 12, left: '50%', transform: 'translateX(-50%)', zIndex: 3, pointerEvents: 'none',
            px: 1.5, py: 0.6, borderRadius: 999, bgcolor: 'rgba(15, 23, 42, 0.86)', color: '#f8fafc',
            fontSize: 12.5, fontWeight: 600, whiteSpace: 'nowrap', boxShadow: '0 6px 20px rgba(0, 0, 0, 0.32)',
          }}>
            {netTip}
          </Box>
        )}
        {!closing && status === 'reconnecting' && (
          <ReconnectingCard
            alias={alias} statusMsg={statusMsg} attempt={recoverAttempt} remainSec={recoverRemainSec} lastErr={recoverLastErr}
            onRetry={retryNow} onBack={standalone ? undefined : onBackToIde} onClose={closeDesk}
          />
        )}
        {!closing && status !== 'connected' && status !== 'reconnecting' && (
          <NotConnectedCard
            connecting={status === 'connecting'} statusMsg={statusMsg}
            onReconnect={onReconnect} onBack={standalone ? undefined : onBackToIde} onClose={closeDesk}
          />
        )}
      </Box>
    </Box>
  )
}
