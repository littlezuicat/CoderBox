import BoltRounded from '@mui/icons-material/BoltRounded'
import ErrorOutline from '@mui/icons-material/ErrorOutline'
import FullscreenRounded from '@mui/icons-material/FullscreenRounded'
import InfoOutlined from '@mui/icons-material/InfoOutlined'
import PowerSettingsNewRounded from '@mui/icons-material/PowerSettingsNewRounded'
import PublicRounded from '@mui/icons-material/PublicRounded'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import { alpha, Box, Button, CircularProgress, IconButton, Tooltip, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { useEvent } from '../hooks'
import Logo from './logo'
import { LiveStreamStatsTooltip, publishDeskStats } from './rdesk-stats'
import RemoteDesktopPane, { type EmbeddedDesktopSession } from './remote-desktop-pane'

type Props = {
  alias: string
  dark: boolean
}

export default function RemoteDesktopWindow({ alias, dark }: Props) {
  const [session, setSession] = useState<EmbeddedDesktopSession | null>(null)
  const [displayName, setDisplayName] = useState(alias)
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState('')
  const [fs, setFs] = useState(false)
  const [reconn, setReconn] = useState<{ active: boolean; remainingSec: number; attempt: number } | null>(null)
  const statsKey = useRef(`win:${alias}`).current
  const closingRef = useRef(false)

  useEffect(() => {
    let alive = true
    api.rdesk_get_win_session(alias).then((r: any) => {
      if (!alive) return
      if (r?.ok && r.session?.ws_url) {
        const s = r.session
        setDisplayName(String(s.display_name || alias))
        setSession({
          alias,
          proto: 'rustdesk',
          kind: s.kind,
          mode: s.mode,
          ws_url: s.ws_url,
          peer_ip: s.peer_ip || '',
          codec: s.codec,
          res: s.res,
          tempShare: false,
        })
        setLoading(false)
      } else {
        setErr('未找到远程桌面会话，请点击重新连接')
        setLoading(false)
      }
    }).catch((e: any) => {
      if (!alive) return
      setErr(e?.message || '读取远程桌面会话失败')
      setLoading(false)
    })
    return () => {
      alive = false
      publishDeskStats(statsKey, null)
    }
  }, [alias, statsKey])

  useEvent('rdesk:win-update', (s: any) => {
    if (!s || (s.alias && s.alias !== alias)) return
    if (s.display_name) setDisplayName(String(s.display_name))
    if (s.ws_url) {
      setErr('')
      setLoading(false)
      setSession((prev) => ({
        alias,
        proto: 'rustdesk',
        kind: s.kind || prev?.kind,
        mode: s.mode || prev?.mode,
        ws_url: s.ws_url,
        peer_ip: s.peer_ip || prev?.peer_ip || '',
        codec: s.codec || prev?.codec,
        res: s.res || prev?.res,
        tempShare: false,
      }))
    }
  })

  const enterFullscreen = async () => {
    const ok = await api.rdesk_win_fullscreen(alias, true).catch(() => false)
    if (ok) setFs(true)
  }

  const exitFullscreen = async () => {
    setFs(false)
    await api.rdesk_win_fullscreen(alias, false).catch(() => {})
  }

  const reconnect = async () => {
    setLoading(true)
    setErr('')
    try {
      const r: any = await api.rdesk_open(alias)
      if (r?.ok && r.ws_url) {
        setSession({
          alias,
          proto: 'rustdesk',
          kind: r.kind,
          mode: r.mode,
          ws_url: r.ws_url,
          peer_ip: r.peer_ip || '',
          tempShare: false,
        })
      } else {
        setErr(r?.error || '重新连接失败')
      }
    } catch (e: any) {
      setErr(e?.message || '重新连接失败')
    } finally {
      setLoading(false)
    }
  }

  const recover = async (): Promise<{ ok: boolean; error?: string }> => {
    try {
      const r: any = await api.rdesk_open(alias, false, true)
      if (r?.ok && r.ws_url) {
        if (closingRef.current) {
          api.rdesk_close_window(alias).catch(() => {})
          return { ok: false, error: '已取消' }
        }
        setSession((prev) => (prev ? {
          ...prev,
          kind: r.kind || prev.kind,
          mode: r.mode || prev.mode,
          ws_url: r.ws_url,
          peer_ip: r.peer_ip || prev.peer_ip || '',
        } : {
          alias,
          proto: 'rustdesk',
          kind: r.kind,
          mode: r.mode,
          ws_url: r.ws_url,
          peer_ip: r.peer_ip || '',
          tempShare: false,
        }))
        return { ok: true }
      }
      return { ok: false, error: r?.error || '目标主机暂不可达' }
    } catch (e: any) {
      return { ok: false, error: e?.message || '重连失败' }
    }
  }

  const closeWindow = () => {
    if (closingRef.current) return
    closingRef.current = true
    publishDeskStats(statsKey, null)
    api.rdesk_close_window(alias).catch(() => {})
  }

  const isLan = session?.mode === 'lan'
  const isRelay = session?.mode === 'relay'
  const modeTip = reconn?.active
    ? `连接已断开，正在自动重连（剩余 ${String(Math.floor(reconn.remainingSec / 60)).padStart(2, '0')}:${String(reconn.remainingSec % 60).padStart(2, '0')}）`
    : isLan
      ? `局域网高速直连${session?.peer_ip ? ` · ${session.peer_ip}` : ''}`
      : isRelay
        ? '公网中转连接（速度慢，将两台设备置于同一局域网可显著提速）'
        : '公网 P2P 直连'

  return (
    <Box sx={{ width: '100vw', height: '100vh', display: 'flex', flexDirection: 'column', overflow: 'hidden', bgcolor: 'background.paper' }}>
      {!fs && (
        <Box
          sx={{
            flex: '0 0 40px',
            display: 'flex',
            alignItems: 'center',
            gap: 1,
            px: 1.5,
            borderBottom: 1,
            borderColor: 'divider',
            userSelect: 'none',
            bgcolor: dark ? '#282a36' : '#f5f5f5',
          }}
        >
          <Logo dark={dark} height={15} style={{ display: 'block', flexShrink: 0 }} />
          <Typography noWrap sx={{ fontWeight: 700, fontSize: 13.5, color: 'text.primary', maxWidth: 260 }}>
            {displayName}
          </Typography>
          {session && (
            <Tooltip title={modeTip}>
              <Box
                component="span"
                sx={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  width: 24,
                  height: 24,
                  borderRadius: 1.5,
                  color: reconn?.active ? 'warning.main' : isLan ? 'primary.main' : isRelay ? 'warning.main' : 'success.main',
                  bgcolor: alpha(
                    reconn?.active ? '#f59e0b' : isLan ? '#3b82f6' : isRelay ? '#f59e0b' : '#22c55e',
                    dark ? 0.18 : 0.12,
                  ),
                }}
              >
                {isLan ? <BoltRounded sx={{ fontSize: 16 }} /> : isRelay ? <ErrorOutline sx={{ fontSize: 15 }} /> : <PublicRounded sx={{ fontSize: 15 }} />}
              </Box>
            </Tooltip>
          )}
          {session && (
            <Tooltip
              arrow
              placement="bottom-start"
              title={(
                <Box sx={{ p: 0.25 }}>
                  <Box sx={{ fontWeight: 700, fontSize: 12.5 }}>{displayName}{displayName !== alias ? ` (${alias})` : ''}</Box>
                  <Box sx={{ fontSize: 12, opacity: 0.9, mt: 0.2 }}>{modeTip}</Box>
                  {!isLan && (session.res || session.codec) && (
                    <Box sx={{ fontSize: 12, opacity: 0.85, mt: 0.2 }}>
                      {[session.res, session.codec].filter(Boolean).join(' · ')}
                    </Box>
                  )}
                  <LiveStreamStatsTooltip statsKey={statsKey} />
                </Box>
              )}
            >
              <IconButton size="small" sx={{ p: 0.4, color: 'text.secondary' }}>
                <InfoOutlined sx={{ fontSize: 16 }} />
              </IconButton>
            </Tooltip>
          )}
          <Box sx={{ flex: 1 }} />
          <Tooltip title="全屏远程桌面">
            <Button
              size="small"
              startIcon={<FullscreenRounded sx={{ fontSize: 16 }} />}
              onClick={enterFullscreen}
              disabled={!session}
              sx={{ borderRadius: 1.5, textTransform: 'none', fontWeight: 600, px: 1.1, minWidth: 'max-content', color: 'text.primary' }}
            >
              全屏
            </Button>
          </Tooltip>
          <Tooltip title="重新连接">
            <IconButton size="small" onClick={reconnect} disabled={loading} sx={{ color: 'text.secondary' }}>
              <RefreshRounded sx={{ fontSize: 17 }} />
            </IconButton>
          </Tooltip>
          <Tooltip title="关闭远控窗口">
            <Button
              size="small"
              color="error"
              startIcon={<PowerSettingsNewRounded sx={{ fontSize: 15 }} />}
              onClick={closeWindow}
              sx={{ borderRadius: 1.5, textTransform: 'none', fontWeight: 600, px: 1.1, minWidth: 'max-content' }}
            >
              关闭远控
            </Button>
          </Tooltip>
        </Box>
      )}
      <Box sx={{ flex: 1, minHeight: 0, position: 'relative' }}>
        {session ? (
          <RemoteDesktopPane
            alias={displayName}
            session={session}
            active
            standalone
            fullscreen={fs}
            onExitFullscreen={exitFullscreen}
            onReconnect={reconnect}
            onRecover={recover}
            onRecoveryTimeout={closeWindow}
            onReconnectingChange={(info) => setReconn(info.active ? info : null)}
            onClose={() => closeWindow()}
            onMeta={(meta) => {
              setSession((prev) => (prev ? { ...prev, ...meta } : prev))
              api.rdesk_update_win_session(alias, meta).catch(() => {})
            }}
            onStats={(st) => publishDeskStats(statsKey, st)}
          />
        ) : (
          <Box sx={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 1.5, p: 2 }}>
            {loading ? (
              <>
                <CircularProgress size={28} />
                <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>正在连接 {displayName}…</Typography>
              </>
            ) : (
              <>
                <Typography sx={{ fontSize: 14, fontWeight: 600, color: 'text.primary' }}>{err || '远程桌面未连接'}</Typography>
                <Box sx={{ display: 'flex', gap: 1 }}>
                  <Button size="small" variant="contained" onClick={reconnect} sx={{ borderRadius: 1.5, textTransform: 'none' }}>
                    重新连接
                  </Button>
                  <Button size="small" variant="outlined" color="error" onClick={closeWindow} sx={{ borderRadius: 1.5, textTransform: 'none' }}>
                    关闭窗口
                  </Button>
                </Box>
              </>
            )}
          </Box>
        )}
      </Box>
    </Box>
  )
}
