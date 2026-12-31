// 主机列表收起后的窄边：每台一个系统图标，下面两条小条是负载和显存，悬停看名字
import SpaceDashboardRounded from '@mui/icons-material/SpaceDashboardRounded'
import AddRounded from '@mui/icons-material/AddRounded'
import DnsOutlined from '@mui/icons-material/DnsOutlined'
import { alpha, Box, ButtonBase, IconButton, Tooltip } from '@mui/material'
import { memo, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { createPortal } from 'react-dom'

import { emitLocal } from '../../bridge'
import { barColor, gpuLoad, modelSummary, type Sample } from '../../components/gpu-board'
import { useFlip } from '../../components/glide'
import PanelToggleButton from '../../ide/panel-toggle'
import { OsIcon, type Host } from './shared'
import { leftText } from './share-left'
import type { Desktop } from './use-desktop'
import type { HostManage } from './host-manage'
import type { Chk } from './use-host-check'

const MacPlusIcon = () => (
  <svg width="19" height="19" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
    <line x1="10" y1="3.75" x2="10" y2="16.25" />
    <line x1="3.75" y1="10" x2="16.25" y2="10" />
  </svg>
)

export function HostRail({ macGlass = false, hosts, sel, chk, gpuSamples, desk, manage, onChoose, onAdd, onExpand }: { macGlass?: boolean; hosts: Host[]; sel: string; chk: Record<string, Chk>; gpuSamples: Record<string, Sample>; desk: Desktop; manage: HostManage; onChoose: (alias: string) => void; onAdd: () => void; onExpand: () => void }) {
  const act = useRef<Act>(null!)
  act.current = { onChoose, onOpen: (a) => { onChoose(a); if (!(desk.deskSessions[a] && desk.deskView[a])) void desk.openDesktop(a) }, onMenu: manage.openMenu }
  const list = useFlip(hosts.map((h) => h.alias).join('\n'), { cur: macGlass ? '' : sel })
  const [railSlot, setRailSlot] = useState<HTMLElement | null>(null)
  useLayoutEffect(() => { setRailSlot(macGlass ? document.getElementById('mj-bar-rail-tools') : null) }, [macGlass])
  return (
    <Box sx={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
      {macGlass && railSlot && createPortal(
        // 与展开态 100% 保持相同尺寸（38px）与相同顺序：左=侧栏切换，右=+ 添加主机
        <Box className="lg-pill-group" sx={{ mr: 0.75 }}>
          <PanelToggleButton className="lg-pill-btn" macStyle open={false} onClick={onExpand} label="主机列表" placement="bottom" />
          <Tooltip title="添加主机" placement="bottom"><IconButton className="lg-pill-btn" size="small" aria-label="添加主机" onClick={onAdd}><MacPlusIcon /></IconButton></Tooltip>
        </Box>, railSlot)}
      {!macGlass && (
        <Box sx={{ flex: '0 0 auto', display: 'flex', flexDirection: 'column', alignItems: 'center', pt: 0.8, pb: 0.8 }}>
          <PanelToggleButton open={false} onClick={onExpand} label="主机列表" placement="right" />
          <Tooltip title="添加主机" placement="right"><IconButton size="small" aria-label="添加主机" onClick={onAdd}><AddRounded fontSize="small" /></IconButton></Tooltip>
        </Box>
      )}
      <Tooltip title="大屏模式" placement="right">
        <ButtonBase aria-label="大屏模式" onClick={() => emitLocal('ui:open', 'wall')} sx={{ flexShrink: 0, width: 44, height: 40, borderRadius: macGlass ? '9px' : 2, color: 'primary.main', '&:hover, &:focus-visible': { bgcolor: macGlass ? 'var(--lg-item-hover-bg)' : 'action.hover' } }}><SpaceDashboardRounded sx={{ fontSize: 21 }} /></ButtonBase>
      </Tooltip>
      <Box sx={{ flexShrink: 0, width: 28, height: '1px', bgcolor: 'divider', my: 0.6 }} />
      <Box ref={list} className={macGlass ? 'lg-sidebar-scroll' : undefined} sx={{ position: 'relative', flex: 1, minHeight: 0, width: '100%', overflow: 'hidden auto', '&::-webkit-scrollbar': { width: 0 } }}>
        {hosts.map((h) => <RailItem key={h.alias} macGlass={macGlass} h={h} c={chk[h.alias]} sample={gpuSamples[h.alias]} on={sel === h.alias} act={act} />)}
      </Box>
    </Box>
  )
}

type Act = { onChoose: (alias: string) => void; onOpen: (alias: string) => void; onMenu: HostManage['openMenu'] }
const bar = (v: number) => (
  <Box sx={{ width: 26, height: 3, borderRadius: 2, bgcolor: 'action.selected', overflow: 'hidden' }}><Box style={{ transform: `translateX(${v - 100}%)` }} sx={{ height: '100%', bgcolor: barColor(v), transition: 'transform .5s ease' }} /></Box>
)
const RailItem = memo(function RailItem({ macGlass, h, c, sample, on, act }: { macGlass?: boolean; h: Host; c?: Chk; sample?: Sample; on: boolean; act: RefObject<Act> }) {
  const load = c?.st === 'bad' ? null : gpuLoad(sample), g = sample?.gpus
  return (
    <Tooltip placement="right" disableInteractive title={<Box sx={{ lineHeight: 1.6 }}><b>{h.remark || h.alias}</b>{c?.st === 'bad' ? <div>没连上</div> : load && <><div>{modelSummary(g!)}</div><div>负载 {load.util}% · 显存 {load.mem}%</div></>}{c?.st === 'ok' && !!c.until && c.until > Date.now() / 1000 && <div>{leftText(c.until)}</div>}</Box>}>
      <ButtonBase data-flip={h.alias} aria-label={h.remark || h.alias} aria-current={on || undefined} onClick={() => act.current.onChoose(h.alias)} onDoubleClick={() => { if (!h.local) act.current.onOpen(h.alias) }}
        onContextMenu={(e) => { e.preventDefault(); act.current.onMenu(h, e.clientX, e.clientY) }}
        sx={(th) => ({ display: 'flex', flexDirection: 'column', gap: '4px', width: 44, minHeight: 44, py: '7px', mx: 'auto', mb: macGlass ? 0.4 : 0.6, borderRadius: macGlass ? '9px' : 2, color: on ? 'primary.main' : 'text.secondary',
          background: macGlass && on ? 'var(--lg-item-active-bg)' : undefined,
          bgcolor: 'transparent', position: 'relative', isolation: 'isolate',
          '&:hover': { bgcolor: on ? (macGlass ? 'var(--lg-item-active-hover-bg)' : 'transparent') : macGlass ? 'var(--lg-item-hover-bg)' : 'action.hover' },
          '&:hover > [data-mark]': { bgcolor: alpha(th.palette.primary.main, th.palette.mode === 'dark' ? 0.26 : 0.2) } })}>
        {on && !macGlass && <Box data-mark aria-hidden sx={{ position: 'absolute', inset: 0, zIndex: -1, borderRadius: 2, pointerEvents: 'none', bgcolor: (th) => alpha(th.palette.primary.main, th.palette.mode === 'dark' ? 0.2 : 0.14) }} />}
        <Box sx={{ position: 'relative', mb: load ? '1px' : 0, opacity: c?.st === 'bad' ? 0.5 : 1 }}>
          {h.os ? <OsIcon os={h.os} size={macGlass ? 24 : 20} /> : <DnsOutlined sx={{ fontSize: macGlass ? 24 : 20, display: 'block' }} />}
          <Box sx={{ position: 'absolute', ...(macGlass ? { right: -3, bottom: -2, width: 8.5, height: 8.5 } : { right: -4, bottom: -3, width: 8, height: 8 }), borderRadius: '50%', border: '1.5px solid', borderColor: 'background.default', boxSizing: 'content-box', bgcolor: c?.st === 'ok' ? 'success.main' : 'text.disabled' }} />
        </Box>
        {load && <>{bar(load.util)}{bar(load.mem)}</>}
      </ButtonBase>
    </Tooltip>
  )
})
