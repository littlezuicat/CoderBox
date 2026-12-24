// 左栏的主机列表：多选条、主机卡片，账号里的和只在本机的都有时分「已同步」「仅本机」两组；添加、收起按钮挂在顶栏 LOGO 右边。收起后是 host-rail.tsx 的窄边
import AddRounded from '@mui/icons-material/AddRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import EditOutlined from '@mui/icons-material/EditOutlined'
import DeleteOutline from '@mui/icons-material/DeleteOutline'
import CloudOutlined from '@mui/icons-material/CloudOutlined'
import ComputerRounded from '@mui/icons-material/ComputerRounded'
import ShareOutlined from '@mui/icons-material/ShareOutlined'
import { alpha, Box, Checkbox, IconButton, Tooltip, Typography } from '@mui/material'
import { Fragment, memo, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { useFlip } from '../../components/glide'
import { Reveal } from '../../components/reveal'
import { GpuLine, type Sample, type useGpu } from '../../components/gpu-board'
import { ActiveRdeskIcon } from '../../components/remote-desktop-pane'
import PanelToggleButton from '../../ide/panel-toggle'
import { MateBadge, OsIcon, RELAY, soft, type Host } from './shared'
import { ShareLeft } from './share-left'
import type { HostManage } from './host-manage'
import type { Chk } from './use-host-check'
import type { Desktop } from './use-desktop'

// 与 macOS 原生 sidebar.left 图标等线宽、等体量的简约加号图标
const MacPlusIcon = () => (
  <svg width="19" height="19" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
    <line x1="10" y1="3.75" x2="10" y2="16.25" />
    <line x1="3.75" y1="10" x2="16.25" y2="10" />
  </svg>
)

export function HostList({ macGlass = false, hosts, sel, chk, gpuSamples, active, preview, desk, manage: m, onChoose, onEdit, onAdd, onCollapse, onCheck }: {
  macGlass?: boolean; hosts: Host[]; sel: string; chk: Record<string, Chk>; gpuSamples: ReturnType<typeof useGpu>['samples']; active: boolean; preview: boolean; desk: Desktop; manage: HostManage
  onChoose: (alias: string) => void; onEdit: (h: Host) => void; onAdd: () => void; onCollapse: () => void; onCheck: (alias: string) => void
}) {
  const { deskPopWins, deskSessions, deskReconn } = desk
  const { multiMode, multiSel } = m
  const act = useRef<Act>(null!)
  act.current = { m, onChoose, onEdit, onCheck, onOpen: (a) => { onChoose(a); if (!(deskSessions[a] && desk.deskView[a])) desk.openDesktop(a) } }
  const list = useFlip(hosts.map((h) => h.alias).join('\n'))      // 置顶、删除后其余的平滑移过去
  const [slot, setSlot] = useState<HTMLElement | null>(null)
  useLayoutEffect(() => setSlot(document.getElementById('mj-bar-list')), [])
  const split = hosts.some((h) => h.synced) && hosts.some((h) => !h.synced)      // 只有一种时不用标
  const allSelectableAliases = hosts.map((h) => h.alias)
  const allChecked = allSelectableAliases.length > 0 && allSelectableAliases.every((a) => multiSel.includes(a))
  const body = (
          <>
            <Reveal show={multiMode}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.4, px: 0.6, py: 0.55, mb: 0.8, borderRadius: 2, bgcolor: 'action.hover', border: 1, borderColor: 'divider' }}>
                <Checkbox
                  size="small"
                  checked={allChecked}
                  indeterminate={multiSel.length > 0 && !allChecked}
                  onChange={() => m.setMultiSel(allChecked ? [] : allSelectableAliases)}
                  sx={{ p: 0.25 }}
                />
                <Typography variant="caption" sx={{ fontWeight: 700, flex: 1, minWidth: 0 }} noWrap>
                  已选 {multiSel.length}
                </Typography>
                <Tooltip title="分享选中主机">
                  <span>
                    <IconButton
                      size="small"
                      color="primary"
                      disabled={multiSel.length === 0}
                      onClick={() => m.askShare(multiSel)}
                    >
                      <ShareOutlined sx={{ fontSize: 16 }} />
                    </IconButton>
                  </span>
                </Tooltip>
                <Tooltip title="删除选中主机">
                  <span>
                    <IconButton
                      size="small"
                      color="error"
                      disabled={multiSel.length === 0}
                      onClick={() => m.askDelete([...multiSel])}
                    >
                      <DeleteOutline sx={{ fontSize: 17 }} />
                    </IconButton>
                  </span>
                </Tooltip>
                <Tooltip title="退出多选">
                  <IconButton size="small" onClick={m.exitMulti}>
                    <CloseRounded sx={{ fontSize: 16 }} />
                  </IconButton>
                </Tooltip>
              </Box>
            </Reveal>
            <Box ref={list} className={macGlass ? 'lg-sidebar-scroll' : undefined} sx={{ flex: 1, minHeight: 60, overflow: 'hidden auto', ml: macGlass ? 0 : -0.25, mr: macGlass ? 0 : -0.5, pr: 0, scrollbarGutter: macGlass ? 'auto' : 'stable',      // Windows 用 stable 预留滚动条防卡片抖动；macOS 原生侧栏不预留右侧空白沟槽，让主机项左右对称撑满侧栏
              '&::-webkit-scrollbar': { width: macGlass ? 5 : 6 }, '&::-webkit-scrollbar-thumb': { borderWidth: '0 1px' } }}>
              {hosts.map((h, i) => {
                return (
                  <Fragment key={h.alias}>
                  {split && (i === 0 || !!hosts[i - 1].synced !== !!h.synced) && (
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, px: 1, pt: i ? 0.9 : 0, pb: 0.6, color: 'text.secondary', '& svg': { fontSize: 14 } }}>
                      {h.synced ? <CloudOutlined /> : <ComputerRounded />}<Typography noWrap sx={{ fontSize: macGlass ? 11.5 : 12, fontWeight: 600, lineHeight: '16px', letterSpacing: macGlass ? '0.02em' : undefined }}>{h.synced ? '已同步' : '仅本机'}</Typography>
                    </Box>
                  )}
                  <HostCard macGlass={macGlass} h={h} c={chk[h.alias]} sample={gpuSamples[h.alias]} on={multiMode ? multiSel.includes(h.alias) : sel === h.alias} multi={multiMode} active={active} preview={preview} act={act}
                    live={!!(deskPopWins[h.alias] || deskSessions[h.alias])} again={!!deskReconn[h.alias]?.active} still={!!(deskSessions[sel] && desk.deskView[sel])} />
                  </Fragment>
                )
              })}
            </Box>
          </>
  )
  return (
    <Box sx={{ flex: 1, minHeight: 0, pt: macGlass ? 0.4 : 0.9, display: 'flex', flexDirection: 'column' }}>
      {slot && createPortal(
        macGlass ? (
          // 与收起态 100% 保持相同尺寸（38px）与相同顺序：左=侧栏切换，右=+ 添加主机
          <Box className="lg-pill-group">
            <PanelToggleButton className="lg-pill-btn" macStyle open onClick={onCollapse} label="主机列表" />
            <Tooltip title="添加主机"><IconButton className="lg-pill-btn" size="small" aria-label="添加主机" onClick={onAdd}><MacPlusIcon /></IconButton></Tooltip>
          </Box>
        ) : <>
          <Tooltip title="添加主机"><IconButton size="small" aria-label="添加主机" onClick={onAdd}><AddRounded fontSize="small" /></IconButton></Tooltip>
          <PanelToggleButton open onClick={onCollapse} label="主机列表" />
        </>, slot)}
      {body}
    </Box>
  )
}

type Act = { m: HostManage; onChoose: (alias: string) => void; onEdit: (h: Host) => void; onOpen: (alias: string) => void; onCheck: (alias: string) => void }
// 一张主机卡片。单独 memo：来一台的显卡数据只重画那一张，不然每次都要重算十几张，正在放的动画会顿（act 是 ref，引用不变）
const HostCard = memo(function HostCard({ macGlass, h, c, sample, on, multi, active, preview, live, again, still, act }: {
  macGlass?: boolean; h: Host; c?: Chk; sample?: Sample; on: boolean; multi: boolean; active: boolean; preview: boolean; live: boolean; again: boolean; still: boolean; act: RefObject<Act>
}) {
  const titleText = h.remark || h.alias
  const mate = h.same_account ? '同账号设备 · ' : ''
  const back = macGlass ? (th: any) => (th.palette.mode === 'dark' ? '#24262e' : '#eff1f5') : (th: any) => (th.palette.mode === 'dark' ? '#282a36' : '#ffffff')
  // 同账号设备连上的是公网中转才算慢；借内网里的主机转的不算
  const slow = c?.st === 'ok' && c.addr?.host === RELAY && !!h.auto
  return (
    <Box
      className={macGlass ? 'lg-host-card' : undefined}
      data-selected={on ? '1' : '0'}
      data-flip={h.alias}
      onClick={() => (multi ? act.current.m.toggleMulti(h.alias) : act.current.onChoose(h.alias))}
      onDoubleClick={() => { if (!multi) act.current.onOpen(h.alias) }}
      onContextMenu={(e) => {
        e.preventDefault()
        e.stopPropagation()
        act.current.m.openMenu(h, e.clientX, e.clientY)
      }}
      sx={{      // Windows Clash Verge 节点卡片：白底圆角、左 3px 蓝条；macOS Liquid Glass 由 .lg-host-card 接管为无卡片原生侧栏列表项
            position: 'relative', py: macGlass ? 0.85 : 1, pl: macGlass ? 1.15 : 0.9, pr: macGlass ? 0.65 : 0.8, mb: macGlass ? 0.25 : 0.8, ml: macGlass ? 0 : 0.25, borderRadius: 2, cursor: 'pointer', borderLeftWidth: 3, borderLeftStyle: 'solid', borderLeftColor: on ? 'primary.main' : 'transparent',
            bgcolor: (th: any) => { const d = th.palette.mode === 'dark'; return on ? alpha(th.palette.primary.main, d ? 0.16 : 0.12) : d ? '#282a36' : '#ffffff' },
            transition: 'background-color .15s',
            '&:hover': { bgcolor: (th: any) => { const d = th.palette.mode === 'dark'; return on ? alpha(th.palette.primary.main, d ? 0.2 : 0.16) : d ? '#33364a' : '#eeeeee' } },
          }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5,
        ...(preview && { '& .MuiIconButton-root': { p: 0.375 } }) }}>
      {multi && (
        <Checkbox
          size="small"
          checked={on}
          onClick={(e) => { e.stopPropagation(); act.current.m.toggleMulti(h.alias) }}
          sx={{ p: 0.2, mr: 0.25, ml: -0.35, flexShrink: 0 }}
        />
      )}
      {live ? (
        <Tooltip title={mate + (again ? '远程桌面重连中…' : '桌面连着（双击切过去）')}>
          <Box component="span" sx={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
            <ActiveRdeskIcon reconnecting={again} still={still} />{h.same_account && <MateBadge bg={back} />}
          </Box>
        </Tooltip>
      ) : (
        <Tooltip title={`${mate}${h.os ? h.os.name + ' · ' : ''}${!c ? '还没测试' : c.st === 'checking' ? '正在测试连通性…' : `${c.st === 'ok' ? `已连接 · ${c.addr?.host === RELAY ? (slow ? '公网中转，限速 1 Mbps' : '公网中转') : h.jump ? '经 ' + h.jump + ' 中转' : c.internal ? '内网' : '公网'} ${c.addr?.host || ''} · ${c.via === 'key' ? '密钥登录' : c.via === 'share' ? '授权登录' : '密码登录'}` : `当前未连接（可能不在线或不在同一网络，不影响使用）。${soft(c.error)}`}${c.t ? `（上次测试 ${new Date(c.t * 1000).toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })}）` : ''}`}`}>
          <Box aria-label={h.os?.name} sx={{ position: 'relative', flexShrink: 0, mr: macGlass ? 1.05 : 0.7, color: 'text.secondary', opacity: c?.st === 'bad' ? 0.55 : 1 }}>
            {h.os ? <OsIcon os={h.os} size={macGlass ? 24 : 18} /> : h.same_account && <ComputerRounded sx={{ display: 'block', fontSize: macGlass ? 24 : 18 }} />}
            {h.same_account && <MateBadge bg={back} />}
            <Box sx={{ width: 9, height: 9, borderRadius: '50%', bgcolor: slow ? 'warning.main' : c?.st === 'ok' ? 'success.main' : 'text.disabled', animation: c?.st === 'checking' ? 'pulse 1s ease-in-out infinite' : 'none', '@keyframes pulse': { '0%,100%': { opacity: 0.35 }, '50%': { opacity: 1 } },
              ...((h.os || h.same_account) && (macGlass
                ? { position: 'absolute', right: -2, bottom: -2, width: 8.5, height: 8.5, border: '2px solid', borderColor: (th: any) => (th.palette.mode === 'dark' ? '#24262e' : '#eff1f5'), boxSizing: 'content-box' }
                : { position: 'absolute', right: -3, bottom: -2, width: 8, height: 8, border: '1.5px solid', borderColor: 'background.paper', boxSizing: 'content-box' })) }} />
          </Box>
        </Tooltip>
      )}
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Tooltip title={h.remark ? `${h.remark}（${h.alias}）` : ''} disableHoverListener={!h.remark}>
          <Typography noWrap sx={{ fontWeight: 700, fontSize: 15 }}>{titleText}</Typography>
        </Tooltip>
      </Box>
      <Tooltip title="编辑"><IconButton size="small" onClick={(e) => { e.stopPropagation(); act.current.onEdit(h) }}><EditOutlined fontSize="small" /></IconButton></Tooltip>
      </Box>
      <Reveal show={c?.st === 'ok' || (c?.st === 'checking' && !!sample)}><Box sx={{ pl: 0.2, pt: 0.6 }}><GpuLine sample={sample} watchAlias={active ? h.alias : undefined} plain={h.os?.name || ''} />{c?.until && <ShareLeft until={c.until} onEnd={() => act.current.onCheck(h.alias)} />}</Box></Reveal>
    </Box>
  )
})
