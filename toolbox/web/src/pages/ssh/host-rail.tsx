// 主机列表收起后的窄边：每台一个系统图标，下面两条小条是负载和显存，悬停看名字
import AddRounded from '@mui/icons-material/AddRounded'
import DnsOutlined from '@mui/icons-material/DnsOutlined'
import PersonRounded from '@mui/icons-material/PersonRounded'
import { alpha, Box, ButtonBase, IconButton, Tooltip } from '@mui/material'
import { Fragment, memo, useRef, type RefObject } from 'react'

import { barColor, gpuLoad, modelSummary, type Sample } from '../../components/gpu-board'
import PanelToggleButton from '../../ide/panel-toggle'
import { OsIcon, type Host } from './shared'
import type { Desktop } from './use-desktop'
import type { HostManage } from './host-manage'
import type { Chk } from './use-host-check'

export function HostRail({ hosts, sel, chk, gpuSamples, desk, manage, onChoose, onAdd, onExpand }: { hosts: Host[]; sel: string; chk: Record<string, Chk>; gpuSamples: Record<string, Sample>; desk: Desktop; manage: HostManage; onChoose: (alias: string) => void; onAdd: () => void; onExpand: () => void }) {
  const act = useRef<Act>(null!)
  act.current = { onChoose, onOpen: (a) => { onChoose(a); if (!(desk.deskSessions[a] && desk.deskView[a])) void desk.openDesktop(a) }, onMenu: manage.openMenu }
  return (
    <Box sx={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
      <Box sx={{ flex: '0 0 auto', display: 'flex', flexDirection: 'column', alignItems: 'center', pt: 0.8, pb: 0.8 }}>
        <PanelToggleButton open={false} onClick={onExpand} label="主机列表" placement="right" />
        <Tooltip title="添加主机" placement="right"><IconButton size="small" aria-label="添加主机" onClick={onAdd}><AddRounded fontSize="small" /></IconButton></Tooltip>
      </Box>
      <Box sx={{ flex: 1, minHeight: 0, width: '100%', overflow: 'hidden auto', '&::-webkit-scrollbar': { width: 0 } }}>
        {hosts.map((h, i) => (
            <Fragment key={h.alias}>
              {i === 0 && h.same_account && <Tooltip placement="right" title="同账号设备"><PersonRounded aria-label="同账号设备" sx={{ display: 'block', fontSize: 14, mx: 'auto', mb: 0.3, color: 'text.secondary' }} /></Tooltip>}
              {i > 0 && hosts[i - 1].same_account && !h.same_account && <Tooltip placement="right" title="添加的主机"><DnsOutlined aria-label="添加的主机" sx={{ display: 'block', fontSize: 14, mx: 'auto', mt: 0.8, mb: 0.4, color: 'text.secondary' }} /></Tooltip>}
              <RailItem h={h} c={chk[h.alias]} sample={gpuSamples[h.alias]} on={sel === h.alias} act={act} />
            </Fragment>
        ))}
      </Box>
    </Box>
  )
}

type Act = { onChoose: (alias: string) => void; onOpen: (alias: string) => void; onMenu: HostManage['openMenu'] }
const bar = (v: number) => (
  <Box sx={{ width: 26, height: 3, borderRadius: 2, bgcolor: 'action.selected', overflow: 'hidden' }}><Box sx={{ width: `${v}%`, height: '100%', bgcolor: barColor(v), transition: 'width .5s ease' }} /></Box>
)
const RailItem = memo(function RailItem({ h, c, sample, on, act }: { h: Host; c?: Chk; sample?: Sample; on: boolean; act: RefObject<Act> }) {
  const load = c?.st === 'bad' ? null : gpuLoad(sample), g = sample?.gpus
  return (
    <Tooltip placement="right" title={<Box sx={{ lineHeight: 1.6 }}><b>{h.remark || h.alias}</b>{c?.st === 'bad' ? <div>没连上</div> : load && <><div>{modelSummary(g!)}</div><div>负载 {load.util}% · 显存 {load.mem}%</div></>}</Box>}>
      <ButtonBase aria-label={h.remark || h.alias} aria-current={on || undefined} onClick={() => act.current.onChoose(h.alias)} onDoubleClick={() => act.current.onOpen(h.alias)}
        onContextMenu={(e) => { e.preventDefault(); act.current.onMenu(h, e.clientX, e.clientY) }}
        sx={(th) => ({ display: 'flex', flexDirection: 'column', gap: '4px', width: 44, minHeight: 44, py: '7px', mx: 'auto', mb: 0.6, borderRadius: 2, color: on ? 'primary.main' : 'text.secondary',
          bgcolor: on ? alpha(th.palette.primary.main, th.palette.mode === 'dark' ? 0.2 : 0.14) : 'transparent', '&:hover': { bgcolor: on ? alpha(th.palette.primary.main, th.palette.mode === 'dark' ? 0.26 : 0.2) : 'action.hover' } })}>
        <Box sx={{ position: 'relative', mb: load ? '1px' : 0, opacity: c?.st === 'bad' ? 0.5 : 1 }}>
          {h.os ? <OsIcon os={h.os} size={20} /> : <DnsOutlined sx={{ fontSize: 20, display: 'block' }} />}
          <Box sx={{ position: 'absolute', right: -4, bottom: -3, width: 8, height: 8, borderRadius: '50%', border: '1.5px solid', borderColor: 'background.default', boxSizing: 'content-box', bgcolor: c?.st === 'ok' ? 'success.main' : 'text.disabled' }} />
        </Box>
        {load && <>{bar(load.util)}{bar(load.mem)}</>}
      </ButtonBase>
    </Tooltip>
  )
})
