// 正在看远程桌面时，主机信息和“返回文件 / 全屏 / 关闭远控”放到应用顶栏右侧
import FolderOpenOutlined from '@mui/icons-material/FolderOpenOutlined'
import FullscreenRounded from '@mui/icons-material/FullscreenRounded'
import PowerSettingsNewRounded from '@mui/icons-material/PowerSettingsNewRounded'
import ErrorOutline from '@mui/icons-material/ErrorOutline'
import { alpha, Box, Button, CircularProgress, Divider, Tooltip, Typography } from '@mui/material'
import { createPortal } from 'react-dom'

import { rounded } from '../../components/common'
import { FastBoltIcon, LiveStreamStatsTooltip } from '../../components/remote-desktop-pane'
import { SysInfoBadge, type SysInfo } from '../../components/sysinfo-bar'
import type { Host } from './shared'
import type { Desktop } from './use-desktop'

export function DeskTitlebar({ desk, cur, addr, sysInfo, dark, toolbarSx }: { desk: Desktop; cur: Host; addr: string; sysInfo: SysInfo | null; dark: boolean; toolbarSx: object }) {
  const { deskSessions, deskReconn, deskClosing, setDeskFs, openDesktop, closeDesktop } = desk
  const titleSlot = typeof document !== 'undefined' ? document.getElementById('mj-titlebar-rdesk-slot') : null
  if (!titleSlot) return null
  const ds = deskSessions[cur.alias]
  if (!ds) return null
  const rc = deskReconn[cur.alias]
  const isLan = ds.mode === 'lan'
  const isRelay = ds.mode === 'relay'
  const isTempCur = Boolean(cur.temp_share || ds.tempShare)
  const connTitle = (() => {
    if (rc?.active) {
      const mm = String(Math.floor(Math.max(0, rc.remainingSec) / 60)).padStart(2, '0')
      const ss = String(Math.max(0, rc.remainingSec) % 60).padStart(2, '0')
      return `正在恢复连接 · ${mm}:${ss}（被控端已掉线，5 分钟内未恢复将自动断开）`
    }
    const modeLabel = isLan
      ? '内网直连'
      : isRelay
        ? '公网直连（速度慢，请将两台设备处于同一局域网下可以显著提升速度）'
        : '公网 P2P 直连'
    const detail = [
      isLan ? '源头高清（Best 码率 · 物理像素渲染）' : isRelay ? '公网中转 · AMD FSR 1.0 实时超分锐化' : '公网 P2P · AMD FSR 1.0 实时超分锐化',
      ds.peer_ip,
      ds.codec,
      ds.res,
    ].filter(Boolean).join(' · ')
    return isRelay
      ? `${modeLabel}${detail ? `（${detail}）` : ''}`
      : detail ? `${modeLabel} · ${detail}` : modeLabel
  })()
  const btnSx = {
    ...rounded,
    flexShrink: 0,
    whiteSpace: 'nowrap',
    minWidth: 'max-content',
    fontWeight: 600,
    fontSize: 12.5,
    height: 28,
    px: 1.05,
    py: 0,
    textTransform: 'none',
    ...toolbarSx,
  }
  return createPortal(
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, height: 32 }}>
      <Typography noWrap sx={{ fontWeight: 700, fontSize: 13.5, maxWidth: 160, color: 'text.primary' }}>
        {cur.remark || cur.alias}
      </Typography>
      <SysInfoBadge
        info={sysInfo}
        addr={addr}
        placement="bottom"
        extra={isLan ? <LiveStreamStatsTooltip statsKey={`host:${cur.alias}`} /> : undefined}
      />
      <Tooltip title={connTitle} placement="bottom">
        <Box sx={(th) => {
          const warn = Boolean(rc?.active || isRelay)
          const col = warn ? th.palette.warning.main : th.palette.primary.main
          return {
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            width: 24,
            height: 24,
            borderRadius: 999,
            flexShrink: 0,
            cursor: 'default',
            color: col,
            bgcolor: alpha(col, dark ? 0.18 : 0.1),
          }
        }}>
          {rc?.active
            ? <CircularProgress size={12} thickness={5} color="warning" />
            : isRelay
              ? <ErrorOutline sx={{ fontSize: 15, flexShrink: 0 }} />
              : <FastBoltIcon size={15} />}
        </Box>
      </Tooltip>
      <Divider orientation="vertical" flexItem sx={{ my: 0.75, mx: 0.15 }} />
      <Tooltip title="切回文件管理器与终端（保持桌面在线）"><span>
        <Button size="small" variant="contained" color="primary" aria-label="返回文件" startIcon={<FolderOpenOutlined sx={{ fontSize: 15 }} />} sx={btnSx} disabled={!!deskClosing[cur.alias]} onClick={() => openDesktop(cur.alias)}>
          <span className="host-action-label">返回文件</span>
        </Button>
      </span></Tooltip>
      <Tooltip title="全屏显示远程桌面（鼠标滑到屏幕顶部可调出退出工具栏）"><span>
        <Button size="small" color="inherit" disabled={!!deskClosing[cur.alias]} startIcon={<FullscreenRounded sx={{ fontSize: 16 }} />} sx={btnSx} onClick={() => setDeskFs(cur.alias)}>
          <span className="host-action-label">全屏</span>
        </Button>
      </span></Tooltip>
      <Tooltip title={isTempCur ? '断开临时连接（关闭桌面与 SSH，移除主机与临时密钥）' : '关闭并断开当前远程桌面连接'}><span>
        <Button size="small" color="error" disabled={!!deskClosing[cur.alias]} startIcon={<PowerSettingsNewRounded sx={{ fontSize: 15 }} />} sx={btnSx} onClick={() => closeDesktop(cur.alias, false)}>
          <span className="host-action-label">{isTempCur ? '断开连接' : '关闭远控'}</span>
        </Button>
      </span></Tooltip>
      <Divider orientation="vertical" flexItem sx={{ my: 0.75, ml: 0.25 }} />
    </Box>,
    titleSlot,
  )
}
