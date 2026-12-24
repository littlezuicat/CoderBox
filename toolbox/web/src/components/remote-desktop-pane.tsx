// 内嵌远程桌面视图：直接替换主机右侧红框区域（文件树 + 编辑器 + 终端），不再额外弹窗。
// 使用自编译 RustDesk 1.5.5 无头核心（majing_rdesk_core）直出 WebCodecs 硬件解码 Canvas。
import ErrorOutline from '@mui/icons-material/ErrorOutline'
import FullscreenExitRounded from '@mui/icons-material/FullscreenExitRounded'
import PowerSettingsNewRounded from '@mui/icons-material/PowerSettingsNewRounded'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import { alpha, Box, Button, CircularProgress, Divider, LinearProgress, Tooltip, Typography, useTheme } from '@mui/material'
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'

import { api } from '../bridge'
import { useEvent } from '../hooks'
import { notify } from './notice'
import { RdeskGlRenderer, type GlRenderMode } from './rdesk-gl'

// 动感极速闪电图标（前倾锐角 + 左侧速度流线，体现内网直连速度感）
export function FastBoltIcon({ size = 16 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" style={{ display: 'block', flexShrink: 0 }}>
      <path d="M2.2 8.2H7.0" stroke="currentColor" strokeWidth="2" strokeLinecap="round" opacity="0.6" />
      <path d="M1.0 13.4H5.0" stroke="currentColor" strokeWidth="2" strokeLinecap="round" opacity="0.38" />
      <path d="M15.8 2.0L6.6 13.1H12.2L10.1 22.0L20.8 10.0H14.9L15.8 2.0Z" fill="currentColor" />
    </svg>
  )
}

// 正在远程桌面控制中的动态蓝色窗口图标（替代主机列表绿点：屏幕微光脉冲 + 窗口内鼠标指针持续游动）
// still：正在看桌面时不要动画，免得一直重绘、跟视频画面抢主线程
export function ActiveRdeskIcon({ reconnecting = false, still = false }: { reconnecting?: boolean; still?: boolean }) {
  return (
    <Box
      component="span"
      sx={(th) => {
        const col = reconnecting ? th.palette.warning.main : th.palette.primary.main
        return {
          position: 'relative',
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          width: 16,
          height: 16,
          mr: 0.55,
          ml: -0.25,
          flexShrink: 0,
          color: col,
          '&::before': {
            content: '""',
            position: 'absolute',
            inset: -2,
            borderRadius: '5px',
            bgcolor: alpha(col, 0.22),
            animation: 'mj-rd-halo 1.8s ease-in-out infinite',
          },
          // 指针和小点各放一层：svg 里面的元素不能由显卡合成，桌面连着的时候会一直占着主线程重画
          '& .mj-rd-cur, & .mj-rd-dot': { position: 'absolute', left: 0.5, top: 0.5, width: 15, height: 15, zIndex: 1 },
          '& .mj-rd-cur': {
            animation: 'mj-rd-cursor 2.2s ease-in-out infinite',
          },
          '& .mj-rd-dot': {
            animation: 'mj-rd-blink 1.2s ease-in-out infinite',
          },
          ...(still && { '&&::before, && .mj-rd-cur, && .mj-rd-dot': { animation: 'none' } }),
          '@keyframes mj-rd-halo': {
            '0%, 100%': { opacity: 0.25, transform: 'scale(0.92)' },
            '50%': { opacity: 0.85, transform: 'scale(1.12)' },
          },
          '@keyframes mj-rd-cursor': {
            '0%, 100%': { transform: 'translate(-1.125px, -0.75px)' },
            '35%': { transform: 'translate(1.5px, 0.25px)' },
            '70%': { transform: 'translate(0.3125px, 1.375px)' },
          },
          '@keyframes mj-rd-blink': {
            '0%, 100%': { opacity: 0.35 },
            '50%': { opacity: 1 },
          },
        }
      }}
    >
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" style={{ position: 'relative', zIndex: 1, display: 'block' }}>
        <rect x="2.2" y="3.5" width="19.6" height="13.5" rx="2.8" fill="currentColor" fillOpacity="0.16" stroke="currentColor" strokeWidth="2.1" />
        <path d="M8.5 20.5H15.5M12 17V20.5" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" />
      </svg>
      <span className="mj-rd-dot"><svg width="15" height="15" viewBox="0 0 24 24" style={{ display: 'block' }}><circle cx="5.7" cy="6.8" r="1.15" fill="currentColor" /></svg></span>
      <span className="mj-rd-cur"><svg width="15" height="15" viewBox="0 0 24 24" style={{ display: 'block' }}><path d="M10.2 7.2L15.4 10.6L12.7 11.3L14.2 13.7L12.9 14.5L11.4 12.1L9.8 13.6Z" fill="currentColor" /></svg></span>
    </Box>
  )
}

export type StreamStats = {
  res: string
  codec: string
  fps: number
  low1Fps: number | null
  latencyMs: number | null
  dropPct: number
  bitrateMbps: number
  elapsedSec: number
}

function formatDurationHms(sec: number): string {
  const s = Math.max(0, Math.floor(sec))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const r = s % 60
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`
}

// 内网直连实时串流数据条（仅在内网直连模式下展示：分辨率/编码 | 帧率 & 1%低帧 | 串流延迟/丢帧数/码率 | 连接时长）
// 实时串流数据单独放一个小仓库：每 0.5 秒刷新一次，只让订阅它的统计条重绘。
// 以前放在主机页 / 远控面板的 state 里，每次刷新整页重渲染 50～90 ms，期间解码好的画面出不来（延迟尖峰）。
const deskStatsMap = new Map<string, StreamStats>()
const deskStatsSubs = new Set<() => void>()
export function publishDeskStats(key: string, st: StreamStats | null) {
  if (st) deskStatsMap.set(key, st)
  else if (deskStatsMap.has(key)) deskStatsMap.delete(key)
  else return
  deskStatsSubs.forEach((f) => f())
}
const subscribeDeskStats = (f: () => void) => { deskStatsSubs.add(f); return () => { deskStatsSubs.delete(f) } }

export function LiveStreamStatsBar({ statsKey, darkSurface = false, compact = false }: { statsKey: string; darkSurface?: boolean; compact?: boolean }) {
  const st = useSyncExternalStore(subscribeDeskStats, () => deskStatsMap.get(statsKey) ?? null)
  return st ? <StreamStatsBar stats={st} darkSurface={darkSurface} compact={compact} /> : null
}

// 供顶栏 (i) 悬停浮窗复用的实时串流指标块：仅在鼠标悬停展开 Tooltip 时才挂载订阅，平时零重渲染
export function LiveStreamStatsTooltip({ statsKey }: { statsKey: string }) {
  const st = useSyncExternalStore(subscribeDeskStats, () => deskStatsMap.get(statsKey) ?? null)
  if (!st) return null
  const bitrateText = st.bitrateMbps >= 0.05
    ? `${st.bitrateMbps.toFixed(1)} Mbps`
    : st.bitrateMbps > 0
      ? `${Math.round(st.bitrateMbps * 1000)} Kbps`
      : '0.0 Mbps'
  return (
    <Box sx={{ mt: 0.7, pt: 0.7, borderTop: '1px solid rgba(255,255,255,0.16)', fontSize: 12, lineHeight: 1.7, fontVariantNumeric: 'tabular-nums' }}>
      <Box sx={{ whiteSpace: 'pre' }}>{`画面  ${st.res || '--'}${st.codec ? ` · ${st.codec}` : ''}`}</Box>
      <Box sx={{ whiteSpace: 'pre' }}>{`帧率  ${st.fps} fps${st.low1Fps !== null ? ` · 1% 低帧 ${st.low1Fps} fps` : ''}`}</Box>
      <Box sx={{ whiteSpace: 'pre' }}>{`延迟  ${st.latencyMs !== null ? `${st.latencyMs} ms` : '--'} · 丢帧 ${st.dropPct.toFixed(1)}% · 码率 ${bitrateText}`}</Box>
      <Box sx={{ whiteSpace: 'pre' }}>{`时长  ${formatDurationHms(st.elapsedSec)}`}</Box>
    </Box>
  )
}

export function StreamStatsBar({ stats, darkSurface = false, compact = false }: { stats: StreamStats; darkSurface?: boolean; compact?: boolean }) {
  const mono = {
    fontFamily: 'Consolas, "JetBrains Mono", ui-monospace, monospace',
    fontVariantNumeric: 'tabular-nums',
  } as const
  const labelColor = darkSurface ? 'rgba(226, 232, 240, 0.62)' : 'rgba(51, 65, 85, 0.65)'
  const valColor = darkSurface ? '#f8fafc' : '#0f172a'
  const unitColor = darkSurface ? 'rgba(226, 232, 240, 0.72)' : 'rgba(51, 65, 85, 0.72)'
  const divColor = darkSurface ? 'rgba(255, 255, 255, 0.16)' : 'rgba(15, 23, 42, 0.13)'
  const dropColor = stats.dropPct >= 1 ? (darkSurface ? '#fbbf24' : '#d97706') : valColor
  const latColor = stats.latencyMs !== null && stats.latencyMs >= 40 ? (darkSurface ? '#fbbf24' : '#d97706') : valColor
  const bitrateText = stats.bitrateMbps >= 0.05
    ? `${stats.bitrateMbps.toFixed(1)}`
    : stats.bitrateMbps > 0
      ? `${Math.round(stats.bitrateMbps * 1000)}`
      : '0.0'
  const bitrateUnit = stats.bitrateMbps > 0 && stats.bitrateMbps < 0.05 ? 'Kbps' : 'Mbps'
  const sep = <Box component="span" sx={{ width: '1px', height: 11, bgcolor: divColor, mx: compact ? 0.55 : 0.75, flexShrink: 0 }} />

  return (
    <Box
      sx={{
        display: 'inline-flex',
        alignItems: 'center',
        minWidth: 0,
        overflow: 'hidden',
        whiteSpace: 'nowrap',
        px: compact ? 0.9 : 1.15,
        py: compact ? 0.25 : 0.35,
        borderRadius: 999,
        bgcolor: darkSurface ? 'rgba(15, 23, 42, 0.72)' : 'rgba(15, 23, 42, 0.045)',
        border: '1px solid',
        borderColor: darkSurface ? 'rgba(255, 255, 255, 0.12)' : 'rgba(15, 23, 42, 0.08)',
        fontSize: compact ? 11 : 11.5,
        lineHeight: 1.2,
        userSelect: 'none',
        flexShrink: 1,
      }}
    >
      <Box component="span" sx={{ ...mono, fontWeight: 700, color: valColor }}>
        {stats.res || '--'}
      </Box>
      {stats.codec && (
        <Box component="span" sx={{ ...mono, fontWeight: 700, color: valColor, ml: 0.7 }}>
          {stats.codec}
        </Box>
      )}
      {sep}
      <Box component="span" sx={{ color: labelColor, mr: 0.45 }}>帧率</Box>
      <Box component="span" sx={{ ...mono, fontWeight: 700, color: valColor }}>{stats.fps}</Box>
      <Box component="span" sx={{ ...mono, fontSize: 10.5, color: unitColor, ml: 0.25 }}>fps</Box>
      <Box component="span" sx={{ color: labelColor, ml: 0.85, mr: 0.45 }}>1% 低帧</Box>
      <Box component="span" sx={{ ...mono, fontWeight: 700, color: valColor }}>{stats.low1Fps !== null ? stats.low1Fps : '--'}</Box>
      {stats.low1Fps !== null && <Box component="span" sx={{ ...mono, fontSize: 10.5, color: unitColor, ml: 0.25 }}>fps</Box>}
      {sep}
      <Box component="span" sx={{ color: labelColor, mr: 0.45 }}>串流延迟</Box>
      <Box component="span" sx={{ ...mono, fontWeight: 700, color: latColor }}>{stats.latencyMs !== null ? stats.latencyMs : '--'}</Box>
      {stats.latencyMs !== null && <Box component="span" sx={{ ...mono, fontSize: 10.5, color: unitColor, ml: 0.25 }}>ms</Box>}
      <Box component="span" sx={{ color: labelColor, ml: 0.85, mr: 0.45 }}>丢帧数</Box>
      <Box component="span" sx={{ ...mono, fontWeight: 700, color: dropColor }}>{stats.dropPct.toFixed(1)}%</Box>
      <Box component="span" sx={{ color: labelColor, ml: 0.85, mr: 0.45 }}>码率</Box>
      <Box component="span" sx={{ ...mono, fontWeight: 700, color: valColor }}>{bitrateText}</Box>
      <Box component="span" sx={{ ...mono, fontSize: 10.5, color: unitColor, ml: 0.25 }}>{bitrateUnit}</Box>
      {sep}
      <Box component="span" sx={{ ...mono, fontWeight: 600, color: valColor }}>
        {formatDurationHms(stats.elapsedSec)}
      </Box>
    </Box>
  )
}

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

const RECOVER_TIMEOUT_MS = 5 * 60 * 1000 // 被控掉线后持续尝试恢复 5 分钟，超时再断开
const RECOVER_BACKOFF_MS = [1500, 2500, 4000, 6000, 8000]

function formatCountdown(sec: number): string {
  const s = Math.max(0, Math.ceil(sec))
  const m = Math.floor(s / 60)
  const r = s % 60
  return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`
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

// Windows 虚拟键码 (VK) → RustDesk ControlKey（用于低级钩子拦截 Win+E/R/D/Tab、Alt+Tab 等系统快捷键）
const VK_TO_CONTROL_KEY: Record<number, number> = {
  0x08: 2, 0x09: 31, 0x0D: 27,
  0x10: 29, 0xA0: 29, 0xA1: 73,
  0x11: 4, 0xA2: 4, 0xA3: 74,
  0x12: 1, 0xA4: 1, 0xA5: 75,
  0x13: 46, 0x14: 3, 0x1B: 8, 0x20: 30,
  0x21: 26, 0x22: 25, 0x23: 7, 0x24: 21,
  0x25: 22, 0x26: 32, 0x27: 28, 0x28: 6,
  0x2C: 57, 0x2D: 58, 0x2E: 5,
  0x5B: 23, 0x5C: 64, 0x5D: 65,
  0x70: 9, 0x71: 13, 0x72: 14, 0x73: 15, 0x74: 16, 0x75: 17,
  0x76: 18, 0x77: 19, 0x78: 20, 0x79: 10, 0x7A: 11, 0x7B: 12,
}

const VK_OEM_CHR: Record<number, number> = {
  0xBA: 59, 0xBB: 61, 0xBC: 44, 0xBD: 45, 0xBE: 46, 0xBF: 47,
  0xC0: 96, 0xDB: 91, 0xDC: 92, 0xDD: 93, 0xDE: 39,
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
  Numpad0: 33, Numpad1: 34, Numpad2: 35, Numpad3: 36, Numpad4: 37,
  Numpad5: 38, Numpad6: 39, Numpad7: 40, Numpad8: 41, Numpad9: 42,
  NumpadMultiply: 66, NumpadAdd: 67, NumpadSubtract: 68, NumpadDecimal: 69, NumpadDivide: 70,
}

// 物理主键区字符键 → 未按 Shift 时的基础 ASCII 码：
// 走 RustDesk Legacy chr（服务端 enigo Key::Layout → SendInput 虚拟键码）而非 KEYEVENTF_UNICODE，
// 远端 Windows/macOS/Linux 输入法（微软拼音/搜狗/微信/Fcitx 等）才能正常接收按键组词；
// 同时即使用户本机误开中文输入法导致浏览器回报 e.key==='Process'，e.code 依然精准透传。
const CODE_TO_CHAR: Record<string, number> = {
  Minus: 45, Equal: 61, BracketLeft: 91, BracketRight: 93, Backslash: 92,
  Semicolon: 59, Quote: 39, Backquote: 96, Comma: 44, Period: 46, Slash: 47,
}
function codeToBaseChar(code: string): number {
  if (/^Key[A-Z]$/.test(code)) return code.charCodeAt(3) + 32
  if (/^Digit[0-9]$/.test(code)) return code.charCodeAt(5)
  return CODE_TO_CHAR[code] || 0
}

type CodecSpec = { name: string; codec: string; is444?: boolean }

// 静止兜底刷新：静止且无操作满这么久才补关键帧；两次之间的最短间隔
const SETTLE_QUIET_MS = 3000
// 解码积压上限：送进解码器还没出画面的帧超过这么多、或最老的一帧等了这么久，就丢到下一个关键帧，
// 否则解码慢于来帧时画面会越积越晚（实测出现过十几秒），而鼠标键盘照常，看起来“控制正常画面很慢”
// 轻度积压（在途 ≥6 帧 / 最老一帧等了 450ms / 页面落后核心 500ms）：只让被控端降帧率；
// 重度积压（在途 ≥15 帧 / 落后 1.5 秒）才丢帧等关键帧——关键帧本身很大（2K 画面在 1.2M 线路上要传约 1 秒），
// 老电脑上一积压就丢会反复要关键帧，反而更卡（2026-12-15 renbjb：i3 M330 软解 2560×1600 每帧 150ms+）
const BACKLOG_FRAMES = 6
const BACKLOG_MS = 450
const WS_LAG_MS = 500
const DROP_FRAMES = 15
const DROP_MS = 1500
const SETTLE_COOLDOWN_MS = 20000
// 公网下想用 H.265（同码率画质更好）前先确认本机能硬解
const H265_CODEC = 'hvc1.1.6.L153.B0'
// 本机（主控）实测解 H.264 跟不上时记下来，之后连接直接要 VP9
const VP9_PREF_KEY = 'rdesk.preferVp9'

/** 从 H.265 关键帧（Annex B）的 SPS 读出显示尺寸（已扣掉 conformance window）。
 * WebView2（Edge 159）的 H.265 硬解把 configure 里的尺寸当成可见区域，不给就用默认的 1280×720：
 * 4K 被控端只显示左上角 1280×720 并被拉满（2026-12-15 worker 4K 实测）。H.264 没有这个问题。 */
function hevcSpsSize(payload: Uint8Array): { w: number; h: number } | null {
  try {
    let sps: Uint8Array | null = null
    for (let i = 0; i + 4 < payload.length; i++) {
      if (payload[i] === 0 && payload[i + 1] === 0 && payload[i + 2] === 1) {
        if (((payload[i + 3] >> 1) & 0x3f) === 33) {
          let end = payload.length
          for (let j = i + 3; j + 2 < payload.length; j++) {
            if (payload[j] === 0 && payload[j + 1] === 0 && (payload[j + 2] === 1 || payload[j + 2] === 0)) { end = j; break }
          }
          sps = payload.subarray(i + 5, end)
          break
        }
        i += 2
      }
    }
    if (!sps) return null
    const rb: number[] = []
    let z = 0
    for (const x of sps) {
      if (z >= 2 && x === 3) { z = 0; continue }
      rb.push(x)
      z = x === 0 ? z + 1 : 0
    }
    let p = 0
    const u = (n: number) => {
      let v = 0
      for (let k = 0; k < n; k++) {
        if ((p >> 3) >= rb.length) throw new Error('eof')
        v = v * 2 + ((rb[p >> 3] >> (7 - (p & 7))) & 1)
        p++
      }
      return v
    }
    const ue = () => {
      let lz = 0
      while (u(1) === 0) { if (++lz > 31) throw new Error('bad ue') }
      return (2 ** lz) - 1 + u(lz)
    }
    u(4)
    const msl = u(3)
    u(1)
    u(2); u(1); u(5); u(32); u(48); u(8) // general profile_tier_level
    const sub: [number, number][] = []
    for (let k = 0; k < msl; k++) sub.push([u(1), u(1)])
    if (msl > 0) for (let k = msl; k < 8; k++) u(2)
    for (const [pp, lp] of sub) { if (pp) u(88); if (lp) u(8) }
    ue()
    const cf = ue()
    if (cf === 3) u(1)
    let w = ue()
    let h = ue()
    if (u(1)) {
      const sx = cf === 1 || cf === 2 ? 2 : 1
      const sy = cf === 1 ? 2 : 1
      const l = ue(), r = ue(), t = ue(), b = ue()
      w -= sx * (l + r)
      h -= sy * (t + b)
    }
    if (w < 16 || h < 16 || w > 16384 || h > 16384) return null
    return { w, h }
  } catch {
    return null
  }
}

function avcSpsCodec(payload: Uint8Array): string | null {
  try {
    for (let i = 0; i + 6 < payload.length; i++) {
      if (payload[i] === 0 && payload[i + 1] === 0 && payload[i + 2] === 1) {
        const nal = payload[i + 3] & 0x1f
        if (nal === 7 && i + 6 < payload.length) {
          const p = payload[i + 4].toString(16).padStart(2, '0')
          const c = payload[i + 5].toString(16).padStart(2, '0')
          const l = payload[i + 6].toString(16).padStart(2, '0')
          return `avc1.${p}${c}${l}`
        }
        i += 2
      }
    }
  } catch { /* */ }
  return null
}

function detectCodecSpec(codecId: number, payload: Uint8Array, isKey: boolean): CodecSpec | null {
  if (codecId === 1) {
    // VP9 uncompressed header byte 0: [frame_marker:2=0b10][profile_low:1][profile_high:1]...
    if (isKey && payload.length > 0 && (payload[0] & 0xC0) === 0x80) {
      const profile = ((payload[0] >> 5) & 1) | (((payload[0] >> 4) & 1) << 1)
      if (profile === 1) return { name: 'VP9 4:4:4', codec: 'vp09.01.41.08', is444: true }
      if (profile === 2) return { name: 'VP9 10bit', codec: 'vp09.02.41.10' }
      if (profile === 3) return { name: 'VP9 4:4:4 10bit', codec: 'vp09.03.41.10', is444: true }
    }
    return { name: 'VP9', codec: 'vp09.00.41.08' }
  }
  if (codecId === 2) return { name: 'VP8', codec: 'vp8' }
  if (codecId === 3) return { name: 'H.264', codec: (isKey ? avcSpsCodec(payload) : null) || 'avc1.640033' }
  if (codecId === 4) return { name: 'AV1', codec: 'av01.0.08M.08' }
  if (codecId === 5) return { name: 'H.265', codec: H265_CODEC }
  return null
}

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

  const [status, setStatus] = useState<'connecting' | 'connected' | 'reconnecting' | 'disconnected' | 'error'>('connecting')
  const [statusMsg, setStatusMsg] = useState('正在连接远程桌面…')
  /** 线路状态的一句话（网络卡住、正在传大图片）；空 = 正常 */
  const [netTip, setNetTip] = useState('')
  const [recoverAttempt, setRecoverAttempt] = useState(0)
  const [recoverRemainSec, setRecoverRemainSec] = useState(300)
  const [recoverLastErr, setRecoverLastErr] = useState('')
  const [focused, setFocused] = useState(false)
  const [fsBarOpen, setFsBarOpen] = useState(false)
  const fsHideTimerRef = useRef<number | null>(null)
  const fsActive = Boolean(active && fullscreen && !closing)

  const closingRef = useRef(closing)
  closingRef.current = closing
  const onRecoverRef = useRef(onRecover)
  onRecoverRef.current = onRecover
  const onRecoveryTimeoutRef = useRef(onRecoveryTimeout)
  onRecoveryTimeoutRef.current = onRecoveryTimeout
  const onReconnectingChangeRef = useRef(onReconnectingChange)
  onReconnectingChangeRef.current = onReconnectingChange
  const unmountedRef = useRef(false)
  const recoverDeadlineRef = useRef(0)
  // 这个窗格是否连上过；当前链路（lan/p2p/relay），用来识别“公网中转线路被占用”
  const everConnectedRef = useRef(false)
  const linkModeRef = useRef('')
  const recoverAttemptRef = useRef(0)
  const recoverInFlightRef = useRef(false)
  const recoverTimerRef = useRef<number | null>(null)
  const recoverTickRef = useRef<number | null>(null)
  const wsGuardTimerRef = useRef<number | null>(null)

  const clearRecoverTimers = () => {
    if (recoverTimerRef.current !== null) {
      window.clearTimeout(recoverTimerRef.current)
      recoverTimerRef.current = null
    }
    if (recoverTickRef.current !== null) {
      window.clearInterval(recoverTickRef.current)
      recoverTickRef.current = null
    }
    if (wsGuardTimerRef.current !== null) {
      window.clearTimeout(wsGuardTimerRef.current)
      wsGuardTimerRef.current = null
    }
  }

  const stopRecovery = () => {
    const wasActive = recoverDeadlineRef.current > 0
    recoverDeadlineRef.current = 0
    recoverAttemptRef.current = 0
    recoverInFlightRef.current = false
    clearRecoverTimers()
    setRecoverAttempt(0)
    setRecoverLastErr('')
    if (wasActive) {
      onReconnectingChangeRef.current?.({ active: false, remainingSec: 0, attempt: 0 })
    }
  }

  const runRecoveryAttemptRef = useRef<() => void>(() => {})

  const scheduleRecoveryAttempt = (delayMs: number) => {
    if (unmountedRef.current || closingRef.current || recoverDeadlineRef.current <= 0) return
    if (recoverTimerRef.current !== null) {
      window.clearTimeout(recoverTimerRef.current)
      recoverTimerRef.current = null
    }
    const left = recoverDeadlineRef.current - Date.now()
    if (left <= 0) {
      stopRecovery()
      onRecoveryTimeoutRef.current?.()
      return
    }
    recoverTimerRef.current = window.setTimeout(() => {
      recoverTimerRef.current = null
      runRecoveryAttemptRef.current()
    }, Math.min(delayMs, left))
  }

  const runRecoveryAttempt = async () => {
    if (unmountedRef.current || closingRef.current || recoverDeadlineRef.current <= 0) return
    if (Date.now() >= recoverDeadlineRef.current) {
      stopRecovery()
      onRecoveryTimeoutRef.current?.()
      return
    }
    if (recoverInFlightRef.current) return
    const fn = onRecoverRef.current
    if (!fn) return
    recoverInFlightRef.current = true
    const nextAttempt = recoverAttemptRef.current + 1
    recoverAttemptRef.current = nextAttempt
    setRecoverAttempt(nextAttempt)
    const remSec = Math.max(0, Math.ceil((recoverDeadlineRef.current - Date.now()) / 1000))
    setRecoverRemainSec(remSec)
    onReconnectingChangeRef.current?.({ active: true, remainingSec: remSec, attempt: nextAttempt })
    try {
      const r = await fn()
      recoverInFlightRef.current = false
      if (unmountedRef.current || closingRef.current || recoverDeadlineRef.current <= 0) return
      if (r?.ok) {
        setRecoverLastErr('')
        // 新 ws_url 已下发，若 12 秒内未能收到 peer_info 则继续下一轮重连（保留原始 5 分钟截止时间）
        if (wsGuardTimerRef.current !== null) window.clearTimeout(wsGuardTimerRef.current)
        wsGuardTimerRef.current = window.setTimeout(() => {
          wsGuardTimerRef.current = null
          if (!unmountedRef.current && !closingRef.current && recoverDeadlineRef.current > 0) {
            scheduleRecoveryAttempt(1500)
          }
        }, 12000)
        return
      }
      setRecoverLastErr(r?.error || '目标主机暂不可达')
    } catch (e: any) {
      recoverInFlightRef.current = false
      if (unmountedRef.current || closingRef.current || recoverDeadlineRef.current <= 0) return
      setRecoverLastErr(e?.message || '重连请求异常')
    }
    if (Date.now() >= recoverDeadlineRef.current) {
      stopRecovery()
      onRecoveryTimeoutRef.current?.()
      return
    }
    const idx = Math.min(recoverAttemptRef.current, RECOVER_BACKOFF_MS.length - 1)
    scheduleRecoveryAttempt(RECOVER_BACKOFF_MS[idx])
  }
  runRecoveryAttemptRef.current = () => { void runRecoveryAttempt() }

  const beginRecovery = (reason: string) => {
    if (unmountedRef.current || closingRef.current) return
    if (!onRecoverRef.current) {
      setStatus('disconnected')
      setStatusMsg(reason || '远程桌面已断开')
      return
    }
    const now = Date.now()
    if (recoverDeadlineRef.current <= 0) {
      recoverDeadlineRef.current = now + RECOVER_TIMEOUT_MS
      recoverAttemptRef.current = 0
      setRecoverAttempt(0)
      setRecoverLastErr('')
    }
    const remMs = recoverDeadlineRef.current - now
    if (remMs <= 0) {
      stopRecovery()
      onRecoveryTimeoutRef.current?.()
      return
    }
    const remSec = Math.ceil(remMs / 1000)
    setStatus('reconnecting')
    setStatusMsg(reason || '远端已掉线，正在尝试恢复连接…')
    setRecoverRemainSec(remSec)
    onReconnectingChangeRef.current?.({ active: true, remainingSec: remSec, attempt: recoverAttemptRef.current })

    if (recoverTickRef.current === null) {
      recoverTickRef.current = window.setInterval(() => {
        if (unmountedRef.current || closingRef.current || recoverDeadlineRef.current <= 0) {
          clearRecoverTimers()
          return
        }
        const leftSec = Math.max(0, Math.ceil((recoverDeadlineRef.current - Date.now()) / 1000))
        setRecoverRemainSec(leftSec)
        onReconnectingChangeRef.current?.({ active: true, remainingSec: leftSec, attempt: recoverAttemptRef.current })
        if (leftSec <= 0) {
          stopRecovery()
          onRecoveryTimeoutRef.current?.()
        }
      }, 1000)
    }

    if (!recoverInFlightRef.current) {
      const idx = Math.min(recoverAttemptRef.current, RECOVER_BACKOFF_MS.length - 1)
      scheduleRecoveryAttempt(RECOVER_BACKOFF_MS[idx])
    }
  }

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
          // 都不能（老电脑，如 renbjb 的 2010 年核显解不了 2560×1600）→ 要 VP9：Chromium 低延迟模式软解 H.264 基本单线程，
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
  const closeLabel = '关闭远控'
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
        <>
          <Box
            onMouseEnter={() => showFsBar(0)}
            sx={{ position: 'fixed', top: 0, left: 0, right: 0, height: 6, zIndex: 13004 }}
          />
          <Box
            onMouseEnter={() => { clearFsTimer(); setFsBarOpen(true) }}
            onMouseLeave={() => scheduleHideFsBar(360)}
            sx={{
              position: 'fixed',
              top: 0,
              left: '50%',
              transform: fsBarOpen ? 'translate(-50%, 10px)' : 'translate(-50%, -120%)',
              opacity: fsBarOpen ? 1 : 0,
              pointerEvents: fsBarOpen ? 'auto' : 'none',
              transition: 'transform 180ms ease, opacity 180ms ease',
              zIndex: 13005,
              display: 'flex',
              alignItems: 'center',
              gap: 0.9,
              px: 1.5,
              py: 0.55,
              borderRadius: 2.5,
              bgcolor: 'rgba(15, 23, 42, 0.88)',
              backdropFilter: 'blur(12px)',
              border: '1px solid rgba(255, 255, 255, 0.14)',
              boxShadow: '0 10px 30px rgba(0, 0, 0, 0.45)',
              color: '#f8fafc',
              maxWidth: 'calc(100vw - 32px)',
              userSelect: 'none',
            }}
          >
            <Typography sx={{ fontSize: 13, fontWeight: 700, color: '#fff', flexShrink: 0 }}>{alias}</Typography>
            <Tooltip title={connLabel}>
              <Box sx={{
                display: 'inline-flex', alignItems: 'center',
                color: isLan ? '#38bdf8' : isRelay ? '#fbbf24' : '#60a5fa',
              }}>
                {isRelay ? <ErrorOutline sx={{ fontSize: 16, flexShrink: 0 }} /> : <FastBoltIcon size={17} />}
              </Box>
            </Tooltip>
            {isLan && <LiveStreamStatsBar statsKey={paneStatsKey} darkSurface compact />}
            <Divider orientation="vertical" flexItem sx={{ borderColor: 'rgba(255,255,255,0.16)', my: 0.4 }} />
            <Button
              size="small"
              startIcon={<FullscreenExitRounded sx={{ fontSize: 16 }} />}
              onClick={() => onExitFullscreen?.()}
              sx={{ color: '#f8fafc', fontWeight: 600, fontSize: 12.5, px: 1, py: 0.25, borderRadius: 1.5, textTransform: 'none', flexShrink: 0, '&:hover': { bgcolor: 'rgba(255,255,255,0.12)' } }}
            >
              退出全屏
            </Button>
            <Button
              size="small"
              startIcon={<PowerSettingsNewRounded sx={{ fontSize: 15 }} />}
              onClick={() => { onExitFullscreen?.(); onClose(false) }}
              sx={{ color: '#fca5a5', fontWeight: 600, fontSize: 12.5, px: 1, py: 0.25, borderRadius: 1.5, textTransform: 'none', flexShrink: 0, '&:hover': { bgcolor: 'rgba(239,68,68,0.2)', color: '#fecaca' } }}
            >
              {closeLabel}
            </Button>
          </Box>
        </>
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
          <Box sx={{
            position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center',
            bgcolor: alpha(theme.palette.mode === 'dark' ? '#0b1120' : '#0f172a', 0.52),
            backdropFilter: 'blur(6px)',
            zIndex: 3, p: 2,
          }}>
            <Box sx={{
              width: '100%', maxWidth: 360,
              px: 3, py: 2.6, borderRadius: 3,
              bgcolor: alpha(theme.palette.background.paper, theme.palette.mode === 'dark' ? 0.92 : 0.96),
              border: 1, borderColor: 'divider',
              boxShadow: '0 18px 48px rgba(0, 0, 0, 0.28)',
              display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 1.4, textAlign: 'center',
            }}>
              <CircularProgress size={30} thickness={4} color="warning" />
              <Box>
                <Typography sx={{ fontSize: 15, fontWeight: 700, color: 'text.primary' }}>
                  与 {alias} 的连接已断开，正在恢复…
                </Typography>
                <Typography variant="caption" sx={{ display: 'block', mt: 0.45, color: 'text.secondary' }}>
                  {statusMsg}
                </Typography>
              </Box>
              <Box sx={{ width: '100%' }}>
                <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.5 }}>
                  <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                    {recoverAttempt > 0 ? `第 ${recoverAttempt} 次尝试重连` : '准备重新连接…'}
                  </Typography>
                  <Typography variant="caption" sx={{ fontFamily: 'Consolas, monospace', fontWeight: 700, color: 'warning.main' }}>
                    剩余 {formatCountdown(recoverRemainSec)}
                  </Typography>
                </Box>
                <LinearProgress
                  variant="determinate"
                  color="warning"
                  value={Math.max(0, Math.min(100, (recoverRemainSec / (RECOVER_TIMEOUT_MS / 1000)) * 100))}
                  sx={{ height: 5, borderRadius: 999 }}
                />
                {recoverLastErr && (
                  <Typography variant="caption" color="text.disabled" noWrap sx={{ display: 'block', mt: 0.55 }} title={recoverLastErr}>
                    {recoverLastErr}
                  </Typography>
                )}
              </Box>
              <Box sx={{ display: 'flex', gap: 1, pt: 0.4, flexWrap: 'wrap', justifyContent: 'center' }}>
                <Button
                  size="small"
                  variant="contained"
                  startIcon={<RefreshRounded sx={{ fontSize: 16 }} />}
                  onClick={() => {
                    if (recoverTimerRef.current !== null) {
                      window.clearTimeout(recoverTimerRef.current)
                      recoverTimerRef.current = null
                    }
                    runRecoveryAttemptRef.current()
                  }}
                  sx={{ textTransform: 'none', borderRadius: 1.5, fontWeight: 600 }}
                >
                  立即重试
                </Button>
                {!standalone && onBackToIde && (
                  <Button
                    size="small"
                    variant="outlined"
                    color="inherit"
                    onClick={onBackToIde}
                    sx={{ textTransform: 'none', borderRadius: 1.5 }}
                  >
                    返回文件
                  </Button>
                )}
                <Button
                  size="small"
                  variant="outlined"
                  color="error"
                  startIcon={<PowerSettingsNewRounded sx={{ fontSize: 15 }} />}
                  onClick={() => { onExitFullscreen?.(); onClose(false) }}
                  sx={{ textTransform: 'none', borderRadius: 1.5 }}
                >
                  {closeLabel}
                </Button>
              </Box>
            </Box>
          </Box>
        )}
        {!closing && status !== 'connected' && status !== 'reconnecting' && (
          <Box sx={{
            position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
            gap: 1.5, bgcolor: alpha(canvasBg, 0.92), color: 'text.primary', zIndex: 2, p: 2, textAlign: 'center',
          }}>
            {status === 'connecting' && <CircularProgress size={28} color="primary" />}
            <Typography sx={{ fontSize: 14, fontWeight: 600 }}>{statusMsg || '正在连接远程桌面…'}</Typography>
            {status !== 'connecting' && (
              <Box sx={{ display: 'flex', gap: 1 }}>
                <Button size="small" variant="contained" onClick={onReconnect} sx={{ textTransform: 'none', borderRadius: 1.5 }}>
                  重新连接
                </Button>
                {!standalone && onBackToIde && (
                  <Button size="small" variant="outlined" color="inherit" onClick={onBackToIde} sx={{ textTransform: 'none', borderRadius: 1.5 }}>
                    返回文件与终端
                  </Button>
                )}
                <Button size="small" variant="outlined" color="error" startIcon={<PowerSettingsNewRounded sx={{ fontSize: 15 }} />} onClick={() => { onExitFullscreen?.(); onClose(false) }} sx={{ textTransform: 'none', borderRadius: 1.5 }}>
                  {closeLabel}
                </Button>
              </Box>
            )}
          </Box>
        )}
      </Box>
    </Box>
  )
}
