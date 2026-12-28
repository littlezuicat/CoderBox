// 盖在远程桌面画面上的几块：全屏时顶部滑出的工具栏、正在恢复、没连上
import ErrorOutline from '@mui/icons-material/ErrorOutline'
import FullscreenExitRounded from '@mui/icons-material/FullscreenExitRounded'
import PowerSettingsNewRounded from '@mui/icons-material/PowerSettingsNewRounded'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import { alpha, Box, Button, CircularProgress, Divider, LinearProgress, Tooltip, Typography, useTheme } from '@mui/material'

import { FastBoltIcon } from './rdesk-icons'
import { RECOVER_TIMEOUT_MS } from './rdesk-recovery'
import { LiveStreamStatsBar } from './rdesk-stats'

const CLOSE_LABEL = '关闭远控'

function formatCountdown(sec: number): string {
  const s = Math.max(0, Math.ceil(sec))
  const m = Math.floor(s / 60)
  const r = s % 60
  return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`
}

export function FullscreenBar({ alias, isLan, isRelay, connLabel, statsKey, open, onShow, onEnter, onLeave, onExitFullscreen, onClose }: {
  alias: string; isLan: boolean; isRelay: boolean; connLabel: string; statsKey: string; open: boolean
  onShow: () => void; onEnter: () => void; onLeave: () => void; onExitFullscreen: () => void; onClose: () => void
}) {
  return (
    <>
      <Box
        onMouseEnter={onShow}
        sx={{ position: 'fixed', top: 0, left: 0, right: 0, height: 6, zIndex: 13004 }}
      />
      <Box
        onMouseEnter={onEnter}
        onMouseLeave={onLeave}
        sx={{
          position: 'fixed',
          top: 0,
          left: '50%',
          transform: open ? 'translate(-50%, 10px)' : 'translate(-50%, -120%)',
          opacity: open ? 1 : 0,
          pointerEvents: open ? 'auto' : 'none',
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
        {isLan && <LiveStreamStatsBar statsKey={statsKey} darkSurface compact />}
        <Divider orientation="vertical" flexItem sx={{ borderColor: 'rgba(255,255,255,0.16)', my: 0.4 }} />
        <Button
          size="small"
          startIcon={<FullscreenExitRounded sx={{ fontSize: 16 }} />}
          onClick={onExitFullscreen}
          sx={{ color: '#f8fafc', fontWeight: 600, fontSize: 12.5, px: 1, py: 0.25, borderRadius: 1.5, textTransform: 'none', flexShrink: 0, '&:hover': { bgcolor: 'rgba(255,255,255,0.12)' } }}
        >
          退出全屏
        </Button>
        <Button
          size="small"
          startIcon={<PowerSettingsNewRounded sx={{ fontSize: 15 }} />}
          onClick={onClose}
          sx={{ color: '#fca5a5', fontWeight: 600, fontSize: 12.5, px: 1, py: 0.25, borderRadius: 1.5, textTransform: 'none', flexShrink: 0, '&:hover': { bgcolor: 'rgba(239,68,68,0.2)', color: '#fecaca' } }}
        >
          {CLOSE_LABEL}
        </Button>
      </Box>
    </>
  )
}

export function ReconnectingCard({ alias, statusMsg, attempt, remainSec, lastErr, onRetry, onBack, onClose }: {
  alias: string; statusMsg: string; attempt: number; remainSec: number; lastErr: string
  onRetry: () => void; onBack?: () => void; onClose: () => void
}) {
  const theme = useTheme()
  return (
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
              {attempt > 0 ? `第 ${attempt} 次尝试重连` : '准备重新连接…'}
            </Typography>
            <Typography variant="caption" sx={{ fontFamily: 'Consolas, monospace', fontWeight: 700, color: 'warning.main' }}>
              剩余 {formatCountdown(remainSec)}
            </Typography>
          </Box>
          <LinearProgress
            variant="determinate"
            color="warning"
            value={Math.max(0, Math.min(100, (remainSec / (RECOVER_TIMEOUT_MS / 1000)) * 100))}
            sx={{ height: 5, borderRadius: 999 }}
          />
          {lastErr && (
            <Typography variant="caption" color="text.disabled" noWrap sx={{ display: 'block', mt: 0.55 }} title={lastErr}>
              {lastErr}
            </Typography>
          )}
        </Box>
        <Box sx={{ display: 'flex', gap: 1, pt: 0.4, flexWrap: 'wrap', justifyContent: 'center' }}>
          <Button
            size="small"
            variant="contained"
            startIcon={<RefreshRounded sx={{ fontSize: 16 }} />}
            onClick={onRetry}
            sx={{ textTransform: 'none', borderRadius: 1.5, fontWeight: 600 }}
          >
            立即重试
          </Button>
          {onBack && (
            <Button
              size="small"
              variant="outlined"
              color="inherit"
              onClick={onBack}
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
            onClick={onClose}
            sx={{ textTransform: 'none', borderRadius: 1.5 }}
          >
            {CLOSE_LABEL}
          </Button>
        </Box>
      </Box>
    </Box>
  )
}

export function NotConnectedCard({ connecting, statusMsg, onReconnect, onBack, onClose }: {
  connecting: boolean; statusMsg: string; onReconnect: () => void; onBack?: () => void; onClose: () => void
}) {
  const theme = useTheme()
  return (
    <Box sx={{
      position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
      gap: 1.5, bgcolor: alpha(theme.palette.background.paper, 0.92), color: 'text.primary', zIndex: 2, p: 2, textAlign: 'center',
    }}>
      {connecting && <CircularProgress size={28} color="primary" />}
      <Typography sx={{ fontSize: 14, fontWeight: 600 }}>{statusMsg || '正在连接远程桌面…'}</Typography>
      {!connecting && (
        <Box sx={{ display: 'flex', gap: 1 }}>
          <Button size="small" variant="contained" onClick={onReconnect} sx={{ textTransform: 'none', borderRadius: 1.5 }}>
            重新连接
          </Button>
          {onBack && (
            <Button size="small" variant="outlined" color="inherit" onClick={onBack} sx={{ textTransform: 'none', borderRadius: 1.5 }}>
              返回文件与终端
            </Button>
          )}
          <Button size="small" variant="outlined" color="error" startIcon={<PowerSettingsNewRounded sx={{ fontSize: 15 }} />} onClick={onClose} sx={{ textTransform: 'none', borderRadius: 1.5 }}>
            {CLOSE_LABEL}
          </Button>
        </Box>
      )}
    </Box>
  )
}
