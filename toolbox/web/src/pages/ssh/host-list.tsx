// 左栏的主机列表：多选条、大屏模式的入口、主机卡片；添加、收起按钮挂在顶栏 LOGO 右边。收起后是 host-rail.tsx 的窄边
import SpaceDashboardRounded from '@mui/icons-material/SpaceDashboardRounded'
import AddRounded from '@mui/icons-material/AddRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import ShareOutlined from '@mui/icons-material/ShareOutlined'
import EditOutlined from '@mui/icons-material/EditOutlined'
import DeleteOutline from '@mui/icons-material/DeleteOutline'
import { alpha, Box, ButtonBase, Checkbox, IconButton, Tooltip, Typography } from '@mui/material'
import { memo, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { useFlip } from '../../components/glide'
import { Reveal } from '../../components/reveal'
import { emitLocal } from '../../bridge'
import { GpuLine, type Sample, type useGpu } from '../../components/gpu-board'
import { ActiveRdeskIcon } from '../../components/rdesk-icons'
import PanelToggleButton from '../../ide/panel-toggle'
import { OsIcon, RELAY, soft, type Host } from './shared'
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
  const list = useFlip(hosts.map((h) => h.alias).join('\n'), { cur: multiMode || macGlass ? '' : sel })      // 置顶、删除后其余的平滑移过去；切主机时蓝底滑过去
  const [slot, setSlot] = useState<HTMLElement | null>(null)
  useLayoutEffect(() => setSlot(document.getElementById('mj-bar-list')), [])
  const allSelectableAliases = hosts.filter((h) => !h.local).map((h) => h.alias)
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
                    <IconButton size="small" color="primary" aria-label="分享选中主机" disabled={!multiSel.length} onClick={() => m.setShareAliases([...multiSel])}>
                      <ShareOutlined sx={{ fontSize: 17 }} />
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
            <Box ref={list} className={macGlass ? 'lg-sidebar-scroll' : undefined} sx={{ flex: 1, minHeight: 60, position: 'relative', isolation: 'isolate', overflow: 'hidden auto', ml: macGlass ? 0 : -0.25, mr: macGlass ? 0 : -0.5, pr: 0, scrollbarGutter: macGlass ? 'auto' : 'stable',      // Windows 用 stable 预留滚动条防卡片抖动；macOS 原生侧栏不预留右侧空白沟槽，让主机项左右对称撑满侧栏
              '&::-webkit-scrollbar': { width: macGlass ? 5 : 6 }, '&::-webkit-scrollbar-thumb': { borderWidth: '0 1px' } }}>
              {hosts.map((h) => (
                <HostCard key={h.alias} macGlass={macGlass} h={h} c={chk[h.alias]} sample={gpuSamples[h.alias]} on={multiMode ? multiSel.includes(h.alias) : sel === h.alias} multi={multiMode} active={active} preview={preview} act={act}
                  live={!!(deskPopWins[h.alias] || deskSessions[h.alias])} again={!!deskReconn[h.alias]?.active} still={!!(deskSessions[sel] && desk.deskView[sel])} />
              ))}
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
      {/* 大屏模式是一个要进去的页面，和主机卡片同样式排在最上面，不跟着列表滚走 */}
      <ButtonBase className={macGlass ? 'lg-host-card' : undefined} data-selected="0" onClick={() => emitLocal('ui:open', 'wall')}
        sx={{ flexShrink: 0, justifyContent: 'flex-start', gap: 1, height: 40, pl: macGlass ? 1.25 : 1.5, pr: 1, mr: macGlass ? 0 : 0.25, borderRadius: 2, fontFamily: 'inherit', fontSize: 14, fontWeight: 700,
          ...(!macGlass && { bgcolor: (th: any) => (th.palette.mode === 'dark' ? '#282a36' : '#ffffff'), transition: 'background-color .15s', '&:hover, &:focus-visible': { bgcolor: (th: any) => (th.palette.mode === 'dark' ? '#33364a' : '#eeeeee') } }) }}>
        <SpaceDashboardRounded sx={{ fontSize: 19, color: 'primary.main' }} />大屏模式
      </ButtonBase>
      <Box sx={{ flexShrink: 0, height: '1px', bgcolor: 'divider', mx: 1.25, my: 0.9 }} />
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
  return (
    <Box
      className={macGlass ? 'lg-host-card' : undefined}
      data-selected={on ? '1' : '0'}
      data-flip={h.alias}
      onClick={() => { if (!multi) act.current.onChoose(h.alias); else if (!h.local) act.current.m.toggleMulti(h.alias) }}
      onDoubleClick={() => { if (!multi && !h.local) act.current.onOpen(h.alias) }}
      onContextMenu={(e) => {
        e.preventDefault()
        e.stopPropagation()
        act.current.m.openMenu(h, e.clientX, e.clientY)
      }}
      sx={{      // Windows Clash Verge 节点卡片：白底圆角、左 3px 蓝条；macOS Liquid Glass 由 .lg-host-card 接管为无卡片原生侧栏列表项
            position: 'relative', py: macGlass ? 0.85 : 1, pl: macGlass ? 1.15 : 0.9, pr: macGlass ? 0.65 : 0.8, mb: macGlass ? 0.25 : 0.8, ml: macGlass ? 0 : 0.25, borderRadius: 2, cursor: 'pointer', borderLeft: '3px solid transparent',
            bgcolor: (th: any) => (on ? 'transparent' : th.palette.mode === 'dark' ? '#282a36' : '#ffffff'),
            transition: 'background-color .15s',
            '&:hover': { bgcolor: (th: any) => (on ? 'transparent' : th.palette.mode === 'dark' ? '#33364a' : '#eeeeee') },
            // 三层：各卡片的白底 → 滑动的蓝底 → 各卡片的内容。所以蓝底滑过别的卡片时压在白底上、垫在字下面
            '& > *': { position: 'relative', zIndex: 2 },
            '&:hover > [data-mark]': { bgcolor: (th: any) => alpha(th.palette.primary.main, th.palette.mode === 'dark' ? 0.2 : 0.16) },
          }}>
      {on && !macGlass && <Box data-mark aria-hidden sx={{ '&&': { position: 'absolute', zIndex: 1 }, top: 0, right: 0, bottom: 0, left: -3, boxSizing: 'border-box', borderRadius: 2, borderLeft: '3px solid', borderLeftColor: 'primary.main', pointerEvents: 'none', transition: 'background-color .15s',
        bgcolor: (th: any) => alpha(th.palette.primary.main, th.palette.mode === 'dark' ? 0.16 : 0.12) }} />}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5,
        ...(preview && { '& .MuiIconButton-root': { p: 0.375 } }) }}>
      {multi && !h.local && (
        <Checkbox
          size="small"
          checked={on}
          onClick={(e) => { e.stopPropagation(); act.current.m.toggleMulti(h.alias) }}
          sx={{ p: 0.2, mr: 0.25, ml: -0.35, flexShrink: 0 }}
        />
      )}
      {live ? (
        <Tooltip title={again ? '远程桌面重连中…' : '桌面连着（双击切过去）'}>
          <Box component="span" sx={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
            <ActiveRdeskIcon reconnecting={again} still={still} />
          </Box>
        </Tooltip>
      ) : (
        <Tooltip title={h.local ? h.os?.name || '' : `${h.os ? h.os.name + ' · ' : ''}${!c ? '还没测试' : c.st === 'checking' ? '正在测试连通性…' : `${c.st === 'ok' ? `已连接 · ${c.addr?.host === RELAY ? '公网中转' : h.jump ? '经 ' + h.jump + ' 中转' : c.internal ? '内网' : '公网'} ${c.addr?.host || ''} · ${c.via === 'key' ? '密钥登录' : c.via === 'share' ? '授权登录' : '密码登录'}` : `当前未连接（可能不在线或不在同一网络，不影响使用）。${soft(c.error)}`}${c.t ? `（上次测试 ${new Date(c.t * 1000).toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })}）` : ''}`}`}>
          <Box aria-label={h.os?.name} sx={{ position: 'relative', flexShrink: 0, mr: macGlass ? 1.05 : 0.7, color: 'text.secondary', opacity: c?.st === 'bad' ? 0.55 : 1 }}>
            {h.os ? <OsIcon os={h.os} size={macGlass ? 24 : 18} /> : null}
            <Box sx={{ width: 9, height: 9, borderRadius: '50%', bgcolor: c?.st === 'ok' ? 'success.main' : 'text.disabled', animation: c?.st === 'checking' ? 'pulse 1s ease-in-out infinite' : 'none', '@keyframes pulse': { '0%,100%': { opacity: 0.35 }, '50%': { opacity: 1 } },
              ...(h.os && (macGlass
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
      {!h.local && <Tooltip title="编辑"><IconButton size="small" onClick={(e) => { e.stopPropagation(); act.current.onEdit(h) }}><EditOutlined fontSize="small" /></IconButton></Tooltip>}
      </Box>
      <Reveal show={c?.st === 'ok' || (c?.st === 'checking' && !!sample)}><Box sx={{ pl: 0.2, pt: 0.6 }}><GpuLine sample={sample} watchAlias={active ? h.alias : undefined} plain={h.os?.name || ''} />{c?.until && <ShareLeft until={c.until} onEnd={() => act.current.onCheck(h.alias)} />}</Box></Reveal>
    </Box>
  )
})
