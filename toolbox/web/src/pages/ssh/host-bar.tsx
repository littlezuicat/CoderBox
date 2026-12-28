// 顶栏归当前主机：左边是名字和显卡型号，右边是一排图标。通过 Portal 挂进 App.tsx 顶栏的两个空位（#mj-bar-host、#mj-bar-tools）
import AutoAwesomeOutlined from '@mui/icons-material/AutoAwesomeOutlined'
import DesktopWindowsOutlined from '@mui/icons-material/DesktopWindowsOutlined'
import ErrorOutline from '@mui/icons-material/ErrorOutline'
import FullscreenRounded from '@mui/icons-material/FullscreenRounded'
import MoreHorizRounded from '@mui/icons-material/MoreHorizRounded'
import PowerSettingsNewRounded from '@mui/icons-material/PowerSettingsNewRounded'
import ShowChartRounded from '@mui/icons-material/ShowChartRounded'
import { alpha, Box, ButtonBase, CircularProgress, ListItemIcon, ListItemText, Menu, MenuItem, Tooltip, Typography } from '@mui/material'
import { useEffect, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

import { emitLocal } from '../../bridge'
import { Bubble } from '../../components/bubble'
import { AskDialog } from '../../components/common'
import { modelSummary, trainRuns, type Sample } from '../../components/gpu-board'
import { PopOut } from '../../components/motion'
import { FastBoltIcon } from '../../components/rdesk-icons'
import { LiveStreamStatsTooltip } from '../../components/rdesk-stats'
import { useEvent } from '../../hooks'
import { SysInfoBadge, type SysInfo } from '../../components/sysinfo-bar'
import VsCodeIcon from '../../components/vscode-icon'
import { diskAlert, StatusPop } from './status-pop'
import type { Host } from './shared'
import { leading, TrainIcon, TrainingPop } from './training-pop'
import type { Desktop } from './use-desktop'

function Tool({ tip, on, open, disabled, danger, prominent, macGlass, onClick, children }: { tip: string; on?: boolean; open?: boolean; disabled?: boolean; danger?: boolean; prominent?: boolean; macGlass?: boolean; onClick: (el: HTMLElement) => void; children: ReactNode }) {
  return (
    <Tooltip title={open ? '' : tip} placement="bottom" disableFocusListener><span>
      <ButtonBase className={macGlass ? 'lg-pill-btn' : undefined} data-active={on || open ? '1' : undefined} data-prominent={prominent ? '1' : undefined} aria-label={tip} aria-pressed={on} aria-expanded={open} disabled={disabled} onClick={(e) => onClick(e.currentTarget)}
        sx={(th) => (macGlass ? {
          position: 'relative', width: 36, height: 32, borderRadius: 999, flexShrink: 0,
          color: prominent ? '#fff' : on || open ? 'primary.main' : 'text.primary',
          opacity: prominent || on || open ? 1 : 0.86,
          '& svg': { fontSize: 20 },
          '&:hover': { opacity: 1, color: prominent ? '#fff' : danger ? 'error.main' : on || open ? 'primary.main' : 'text.primary' },
          '&.Mui-disabled': { opacity: 0.35 },
        } : {
          position: 'relative', width: 32, height: 32, borderRadius: 2, flexShrink: 0, color: on || open ? 'primary.main' : 'text.secondary', bgcolor: on || open ? alpha(th.palette.primary.main, th.palette.mode === 'dark' ? 0.24 : 0.12) : 'transparent',
          '& svg': { fontSize: 19 }, '&:hover': { bgcolor: on || open ? undefined : 'action.hover', color: danger ? 'error.main' : on || open ? 'primary.main' : 'text.primary' }, '&.Mui-disabled': { opacity: 0.45 },
        })}>
        {children}
      </ButtonBase>
    </span></Tooltip>
  )
}
// 服务器状态（CPU、内存、硬盘）：仪表盘
const StatusIcon = ({ size = 19 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={size > 19 ? 1.9 : 2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M5.12 18.24a8.3 8.3 0 1 1 13.76 0" />
    <path d="M12 13.6l3.6-3.6" />
    <circle cx="12" cy="13.6" r="1.45" fill="currentColor" stroke="none" />
  </svg>
)
const Dot = ({ color }: { color: string }) => <Box component="span" sx={{ position: 'absolute', right: 3, bottom: 3, width: 7, height: 7, borderRadius: '50%', bgcolor: color, border: '1.5px solid', borderColor: 'background.paper', boxSizing: 'content-box' }} />

/** 正在看桌面时名字旁边的小圆：直连还是中转、断线重连还剩多久。 */
function LinkState({ desk, alias, dark }: { desk: Desktop; alias: string; dark: boolean }) {
  const ds = desk.deskSessions[alias], rc = desk.deskReconn[alias]
  if (!ds) return null
  const lan = ds.mode === 'lan', relay = ds.mode === 'relay'
  const two = (n: number) => String(n).padStart(2, '0'), sec = Math.max(0, rc?.remainingSec || 0)
  const detail = [ds.peer_ip, ds.codec, ds.res].filter(Boolean).join(' · ')
  const tip = rc?.active ? `对方掉线，正在重连 · ${two(Math.floor(sec / 60))}:${two(sec % 60)} 后自动断开`
    : `${lan ? '内网直连' : relay ? '公网中转，速度慢，两台设备在同一局域网会快很多' : '公网直连'}${detail ? ` · ${detail}` : ''}`
  return (
    <Tooltip title={tip} placement="bottom">
      <Box sx={(th) => { const c = rc?.active || relay ? th.palette.warning.main : th.palette.primary.main; return { display: 'inline-flex', alignItems: 'center', justifyContent: 'center', width: 24, height: 24, borderRadius: 99, flexShrink: 0, color: c, bgcolor: alpha(c, dark ? 0.18 : 0.1) } }}>
        {rc?.active ? <CircularProgress size={12} thickness={5} color="warning" /> : relay ? <ErrorOutline sx={{ fontSize: 15 }} /> : <FastBoltIcon size={15} />}
      </Box>
    </Tooltip>
  )
}

export function HostBar({ macGlass = false, desk, cur, addr, sysInfo, sample, dark, checking, vscBusy, onVscode }: {
  macGlass?: boolean; desk: Desktop; cur: Host; addr: string; sysInfo: SysInfo | null; sample?: Sample; dark: boolean; checking: boolean; vscBusy: boolean; onVscode: () => void; onMore?: (x: number, y: number) => void
}) {
  const [slots, setSlots] = useState<{ name: HTMLElement; tools: HTMLElement } | null>(null)
  const [pop, setPop] = useState<{ k: 'train' | 'status'; el: HTMLElement } | null>(null)
  const [moreEl, setMoreEl] = useState<HTMLElement | null>(null)
  const [soonOpen, setSoonOpen] = useState(false)
  const a = cur.alias
  const [curves, setCurves] = useState<Record<string, boolean>>({})      // 哪几台正开着曲线
  useEvent('ide:curves:state', (d: any) => setCurves((m) => ({ ...m, [d.alias]: d.on })))
  useEffect(() => { const name = document.getElementById('mj-bar-host'), tools = document.getElementById('mj-bar-tools'); if (name && tools) setSlots({ name, tools }) }, [])
  useEffect(() => { if (sample?.state === 'nogpu') setPop((p) => (p?.k === 'train' ? null : p)) }, [sample?.state])
  if (!slots) return null

  const live = !!desk.deskSessions[a] || !!desk.deskPopWins[a], closing = !!desk.deskClosing[a], again = !!desk.deskReconn[a]?.active
  const onDesk = !!desk.deskSessions[a] && !!desk.deskView[a] && !closing
  // 没有图形桌面的服务器（探测过才算数）：不显示「远控」
  const noDesk = !!cur.local || !live && !desk.rdBusy[a] && (!!desk.noDesk[a] || !!sysInfo?.ok && sysInfo.alias === a && sysInfo.hasDesktop === false)
  const runs = trainRuns(sample), f = leading(runs)
  const full = sysInfo?.alias === a ? diskAlert(sysInfo) : ''
  const toggle = (k: 'train' | 'status') => (el: HTMLElement) => { if (k === 'status') emitLocal('sysinfo:refresh', a); setPop({ k, el }) }
  const offDesk = () => { if (onDesk) desk.setDeskView((m) => ({ ...m, [a]: false })) }
  const showCurves = (path?: string) => { if (path) setPop(null); offDesk(); emitLocal('ide:curves', { alias: a, path: path || runs.find((r) => r.curve)?.curve, on: path || onDesk ? true : !curves[a] }) }
  return (
    <>
      {createPortal(
        <Box sx={{ display: 'flex', alignItems: 'center', gap: macGlass ? 1 : 0.9, minWidth: 0 }}>
          <Typography noWrap title={cur.remark ? `${cur.remark}（${a}）` : undefined} sx={{ fontWeight: 700, fontSize: macGlass ? 15.5 : 15, letterSpacing: macGlass ? '-0.015em' : undefined, minWidth: 28 }}>{cur.remark || a}</Typography>
          <SysInfoBadge info={sysInfo} addr={addr} placement="bottom" extra={onDesk && desk.deskSessions[a]?.mode === 'lan' ? <LiveStreamStatsTooltip statsKey={`host:${a}`} /> : undefined} />
          {onDesk ? <LinkState desk={desk} alias={a} dark={dark} />
            : sample?.state === 'ok' && !!sample.gpus.length && (
              // Apple HIG：非交互展示信息不套胶囊底框（避免 false affordance）
              <Typography noWrap sx={{ fontSize: 12, color: 'text.secondary', minWidth: 0, flexShrink: 3 }}>{modelSummary(sample.gpus)}</Typography>
            )}
        </Box>, slots.name)}
      {createPortal(
        macGlass ? (
          <Box role="toolbar" aria-label={`${cur.remark || a} 的工具`} sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <Box className="lg-pill-group">
              {sample?.state !== 'nogpu' && <Tool macGlass tip={runs.length ? `训练${f !== null ? ` · ${Math.floor(f * 100)}%` : ''}` : '训练'} open={pop?.k === 'train'} onClick={toggle('train')}><TrainIcon runs={runs} macGlass /></Tool>}
              {sample?.state !== 'nogpu' && <Tool macGlass tip="曲线" on={!!curves[a] && !onDesk} disabled={checking} onClick={() => showCurves()}><ShowChartRounded sx={{ fontSize: '21px !important' }} /></Tool>}
              <Tool macGlass tip="CPU、内存、硬盘" open={pop?.k === 'status'} onClick={toggle('status')}><StatusIcon size={20} />{full && <Dot color={full} />}</Tool>
            </Box>
            <Box className="lg-pill-group">
              <Tool macGlass tip={vscBusy ? '正在准备环境…' : '用 VS Code 打开'} disabled={checking || vscBusy} onClick={onVscode}>{vscBusy ? <CircularProgress size={17} color="inherit" /> : <VsCodeIcon sx={{ fontSize: '19px !important' }} />}</Tool>
              {!noDesk && <Tool macGlass tip={again ? '远控 · 正在重连' : onDesk ? '回到文件' : live ? '远控 · 还连着' : '远控'} on={onDesk} prominent={onDesk} disabled={!onDesk && (checking || !!desk.rdBusy[a] || closing)} onClick={() => void desk.openDesktop(a)}>
                {desk.rdBusy[a] || again ? <CircularProgress size={17} color={again ? 'warning' : 'inherit'} /> : <DesktopWindowsOutlined sx={{ fontSize: '20px !important' }} />}
                {live && !onDesk && !again && <Dot color="success.main" />}
              </Tool>}
              {onDesk && <Tool macGlass tip="全屏" onClick={() => desk.setDeskFs(a)}><FullscreenRounded sx={{ fontSize: '22px !important' }} /></Tool>}
              {live && <Tool macGlass tip={cur.temp_share || desk.deskSessions[a]?.tempShare ? '断开连接' : '关闭远控'} danger disabled={closing} onClick={() => desk.closeDesktop(a, false)}><PowerSettingsNewRounded sx={{ fontSize: '20px !important' }} /></Tool>}
              <Tool macGlass tip="更多" open={!!moreEl} onClick={(el) => setMoreEl(el)}><MoreHorizRounded sx={{ fontSize: '21px !important' }} /></Tool>
            </Box>
          </Box>
        ) : (
          <Box role="toolbar" aria-label={`${cur.remark || a} 的工具`} sx={{ display: 'flex', alignItems: 'center', gap: 0.35 }}>
            {sample?.state !== 'nogpu' && <Tool tip={runs.length ? `训练${f !== null ? ` · ${Math.floor(f * 100)}%` : ''}` : '训练'} open={pop?.k === 'train'} onClick={toggle('train')}><TrainIcon runs={runs} /></Tool>}
            {sample?.state !== 'nogpu' && <Tool tip="曲线" on={!!curves[a] && !onDesk} disabled={checking} onClick={() => showCurves()}><ShowChartRounded sx={{ fontSize: '21px !important' }} /></Tool>}
            <Tool tip="CPU、内存、硬盘" open={pop?.k === 'status'} onClick={toggle('status')}><StatusIcon />{full && <Dot color={full} />}</Tool>
            <Box sx={{ width: '1px', height: 18, bgcolor: 'divider', mx: 0.6 }} />
            <Tool tip={vscBusy ? '正在准备环境…' : '用 VS Code 打开'} disabled={checking || vscBusy} onClick={onVscode}>{vscBusy ? <CircularProgress size={16} color="inherit" /> : <VsCodeIcon />}</Tool>
            {!noDesk && <Tool tip={again ? '远控 · 正在重连' : onDesk ? '回到文件' : live ? '远控 · 还连着' : '远控'} on={onDesk} disabled={!onDesk && (checking || !!desk.rdBusy[a] || closing)} onClick={() => void desk.openDesktop(a)}>
              {desk.rdBusy[a] || again ? <CircularProgress size={16} color={again ? 'warning' : 'inherit'} /> : <DesktopWindowsOutlined sx={{ fontSize: '18px !important' }} />}
              {live && !onDesk && !again && <Dot color="success.main" />}
            </Tool>}
            {onDesk && <Tool tip="全屏" onClick={() => desk.setDeskFs(a)}><FullscreenRounded sx={{ fontSize: '22px !important' }} /></Tool>}
            {live && <Tool tip={cur.temp_share || desk.deskSessions[a]?.tempShare ? '断开连接' : '关闭远控'} danger disabled={closing} onClick={() => desk.closeDesktop(a, false)}><PowerSettingsNewRounded /></Tool>}
            <Tool tip="更多" open={!!moreEl} onClick={(el) => setMoreEl(el)}><MoreHorizRounded /></Tool>
          </Box>
        ), slots.tools)}
      <Bubble anchor={pop?.k === 'train' ? pop.el : null} onClose={() => setPop(null)} width={290} label="训练">
        <TrainingPop alias={a} sample={sample} onCurve={(r) => showCurves(r.curve)} onLog={(r) => { setPop(null); offDesk(); emitLocal('ide:log', { alias: a, path: r.log, name: r.name }) }} />
      </Bubble>
      <Bubble anchor={pop?.k === 'status' ? pop.el : null} onClose={() => setPop(null)} width={270} label="服务器状态"><StatusPop alias={a} info={sysInfo?.alias === a || (sysInfo && !sysInfo.ok) ? sysInfo : null} /></Bubble>
      <Menu
        open={!!moreEl}
        anchorEl={moreEl}
        onClose={() => setMoreEl(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
        transformOrigin={{ vertical: 'top', horizontal: 'right' }}
        slots={{ transition: PopOut as any }}
        PaperProps={{
          className: 'mj-drop mj-mid',
          sx: {
            mt: 0.75,
            borderRadius: 2.5,
            minWidth: 148,
            py: 0.5,
            boxShadow: dark ? '0 10px 30px rgba(0,0,0,0.45)' : '0 8px 26px rgba(15,23,42,0.14)',
            '& .MuiMenuItem-root': { fontSize: 13.5, py: 0.85, px: 1.6, mx: 0.5, borderRadius: 1.5 },
            '& .MuiListItemIcon-root': { minWidth: 28, color: 'primary.main' },
          },
        }}
      >
        <MenuItem onClick={() => { setMoreEl(null); setSoonOpen(true) }}>
          <ListItemIcon><AutoAwesomeOutlined fontSize="small" /></ListItemIcon>
          <ListItemText>敬请期待</ListItemText>
        </MenuItem>
      </Menu>
      <AskDialog
        open={soonOpen}
        onClose={() => setSoonOpen(false)}
        width={380}
        center
        top={
          <Box sx={({ palette }) => ({ width: 56, height: 56, borderRadius: '50%', mx: 'auto', mb: 1.5, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'primary.main', bgcolor: alpha(palette.primary.main, 0.12) })}>
            <AutoAwesomeOutlined sx={{ fontSize: 27 }} />
          </Box>
        }
        title="都说了敬请期待，你还真点开啦哈哈！"
        ok="继续炼丹"
        onOk={() => setSoonOpen(false)}
      >
        <Typography variant="body2" sx={{ lineHeight: 1.85, color: 'text.secondary', textAlign: 'left' }}>
          好吧，既然你都点进来了，那就悄悄剧透一下：这里专门留给之后更多顺手的主机实验小工具。
        </Typography>
        <Typography variant="body2" sx={{ mt: 1, lineHeight: 1.85, color: 'text.secondary', textAlign: 'left' }}>
          这个项目我们会一直认真做下去，初衷很简单——给深度学习研究者和开发者，打造更省心、更好用的实验工具。祝你的显卡永不 OOM，Loss 一路丝滑下降！
        </Typography>
      </AskDialog>
    </>
  )
}
