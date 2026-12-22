// 左栏的主机列表：标题行（共享、添加、刷新、收起）、多选条、主机卡片
import AddRounded from '@mui/icons-material/AddRounded'
import BoltRounded from '@mui/icons-material/BoltRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import EditOutlined from '@mui/icons-material/EditOutlined'
import ErrorOutline from '@mui/icons-material/ErrorOutline'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import VpnKeyOutlined from '@mui/icons-material/VpnKeyOutlined'
import PersonRounded from '@mui/icons-material/PersonRounded'
import DeleteOutline from '@mui/icons-material/DeleteOutline'
import ShareOutlined from '@mui/icons-material/ShareOutlined'
import PushPinRounded from '@mui/icons-material/PushPinRounded'
import { alpha, Box, Checkbox, IconButton, Tooltip, Typography } from '@mui/material'
import { useFlip } from '../../components/glide'
import { GpuLine, type useGpu } from '../../components/gpu-board'
import { ActiveRdeskIcon } from '../../components/remote-desktop-pane'
import PanelToggleButton from '../../ide/panel-toggle'
import { OsIcon, RemoteControlIcon, soft, type Host } from './shared'
import { PeopleBadge } from './share-dialog'
import type { HostManage } from './host-manage'
import type { Chk } from './use-host-check'
import type { Desktop } from './use-desktop'

const RELAY = 'code.zuicat.cn'          // 码境公网中转。同账号设备连上的是它才算慢；借内网里的主机转的不算

export function HostList({ hosts, sel, chk, gpuSamples, active, preview, people, sharing, refreshing, desk, manage: m, onChoose, onEdit, onAdd, onShare, onRefresh, onCollapse }: {
  hosts: Host[]; sel: string; chk: Record<string, Chk>; gpuSamples: ReturnType<typeof useGpu>['samples']; active: boolean; preview: boolean; people: number; sharing: boolean; refreshing: boolean; desk: Desktop; manage: HostManage
  onChoose: (alias: string) => void; onEdit: (h: Host) => void; onAdd: () => void; onShare: () => void; onRefresh: () => void; onCollapse: () => void
}) {
  const { deskPopWins, deskSessions, deskReconn } = desk
  const { multiMode, multiSel } = m
  const list = useFlip(hosts.map((h) => h.alias).join('\n'))      // 置顶、删除后其余的平滑移过去
  const actions = <Box sx={{ display: 'flex' }}><Tooltip title={sharing ? '正在共享这台电脑' : '让别人连这台电脑'}><IconButton size="small" color={sharing ? 'success' : 'default'} onClick={() => onShare()}><PeopleBadge n={people}><RemoteControlIcon size={19} /></PeopleBadge></IconButton></Tooltip><Tooltip title="添加主机"><IconButton size="small" onClick={() => onAdd()}><AddRounded fontSize="small" /></IconButton></Tooltip><Tooltip title="同步并测试连接"><span><IconButton size="small" disabled={refreshing} onClick={onRefresh}><RefreshRounded fontSize="small" sx={refreshing ? { animation: 'mj-spin 0.9s linear infinite', '@keyframes mj-spin': { from: { transform: 'rotate(0deg)' }, to: { transform: 'rotate(360deg)' } } } : undefined} /></IconButton></span></Tooltip></Box>
  const allSelectableAliases = hosts.map((h) => h.alias)
  const allChecked = allSelectableAliases.length > 0 && allSelectableAliases.every((a) => multiSel.includes(a))
  const body = (
          <>
            {multiMode && (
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
            )}
            <Box ref={list} sx={{ flex: 1, minHeight: 60, overflow: 'auto', mx: -0.25 }}>
              {hosts.map((h) => {
                const c = chk[h.alias]
                const checked = multiSel.includes(h.alias)
                const titleText = h.remark || h.alias
                return (
                  <Box
                    key={h.alias}
                    data-flip={h.alias}
                    onClick={() => (multiMode ? m.toggleMulti(h.alias) : onChoose(h.alias))}
                    onDoubleClick={() => { if (multiMode) return; onChoose(h.alias); if (!(deskSessions[h.alias] && desk.deskView[h.alias])) desk.openDesktop(h.alias) }}
                    onContextMenu={(e) => {
                      e.preventDefault()
                      e.stopPropagation()
                      m.openMenu(h, e.clientX, e.clientY)
                    }}
                    sx={{      // Clash Verge 节点卡片：白底圆角、没有描边；选中=淡蓝底 + 左边 3px 蓝条；悬停变灰
                          position: 'relative', py: 1, pl: 0.9, pr: 0.8, mb: 0.8, mx: 0.25, borderRadius: 2, cursor: 'pointer', borderLeftWidth: 3, borderLeftStyle: 'solid', borderLeftColor: (multiMode ? checked : sel === h.alias) ? 'primary.main' : 'transparent',
                          bgcolor: (th: any) => { const d = th.palette.mode === 'dark'; const on = multiMode ? checked : sel === h.alias; return on ? alpha(th.palette.primary.main, d ? 0.16 : 0.12) : d ? '#282a36' : '#ffffff' },
                          transition: 'background-color .15s',
                          '&:hover': { bgcolor: (th: any) => { const d = th.palette.mode === 'dark'; const on = multiMode ? checked : sel === h.alias; return on ? alpha(th.palette.primary.main, d ? 0.2 : 0.16) : d ? '#33364a' : '#eeeeee' } },
                        }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5,
                      ...(preview && { '& .MuiIconButton-root': { p: 0.375 } }) }}>
                    {multiMode && (
                      <Checkbox
                        size="small"
                        checked={checked}
                        onClick={(e) => { e.stopPropagation(); m.toggleMulti(h.alias) }}
                        sx={{ p: 0.2, mr: 0.25, ml: -0.35, flexShrink: 0 }}
                      />
                    )}
                    {(deskPopWins[h.alias] || deskSessions[h.alias]) ? (
                      <Tooltip title={deskReconn[h.alias]?.active ? '远程桌面重连中…' : '桌面连着（双击切过去）'}>
                        <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center' }}>
                          <ActiveRdeskIcon reconnecting={!!deskReconn[h.alias]?.active} still={!!(deskSessions[sel] && desk.deskView[sel])} />
                        </Box>
                      </Tooltip>
                    ) : (
                      <Tooltip title={`${h.os ? h.os.name + ' · ' : ''}${!c ? '还没测试，点右上角刷新' : c.st === 'checking' ? '正在测试连通性…' : `${c.st === 'ok' ? `已连接 · ${c.addr?.host === RELAY ? '公网中转' : h.jump ? '经 ' + h.jump + ' 中转' : c.internal ? '内网' : '公网'} ${c.addr?.host || ''} · ${c.via === 'key' ? '密钥登录' : c.via === 'share' ? '授权登录' : '密码登录'}` : `当前未连接（可能不在线或不在同一网络，不影响使用）。${soft(c.error)}`}${c.t ? `（上次测试 ${new Date(c.t * 1000).toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })}）` : ''}`}`}>
                        <Box aria-label={h.os?.name} sx={{ position: 'relative', flexShrink: 0, mr: 0.7, color: 'text.secondary', opacity: c?.st === 'bad' ? 0.55 : 1 }}>
                          {h.os && <OsIcon os={h.os} />}
                          <Box sx={{ width: 9, height: 9, borderRadius: '50%', bgcolor: c?.st === 'ok' ? 'success.main' : 'text.disabled', animation: c?.st === 'checking' ? 'pulse 1s ease-in-out infinite' : 'none', '@keyframes pulse': { '0%,100%': { opacity: 0.35 }, '50%': { opacity: 1 } },
                            ...(h.os && { position: 'absolute', right: -3, bottom: -2, width: 8, height: 8, border: '1.5px solid', borderColor: 'background.paper', boxSizing: 'content-box' }) }} />
                        </Box>
                      </Tooltip>
                    )}
                    <Box sx={{ flex: 1, minWidth: 0 }}>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.6 }}>
                        <Tooltip title={h.remark ? `${h.remark}（${h.alias}）` : ''} disableHoverListener={!h.remark}>
                          <Typography noWrap sx={{ fontWeight: 700, fontSize: 15 }}>{titleText}</Typography>
                        </Tooltip>
                        {h.pinned && (
                          <Tooltip title="已置顶">
                            <PushPinRounded sx={{ fontSize: 13, color: 'primary.main', transform: 'rotate(45deg)', flexShrink: 0 }} />
                          </Tooltip>
                        )}
                        {h.same_account && (
                          <Tooltip title="同账号登录">
                            <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', px: 0.5, borderRadius: 1, color: 'primary.main', bgcolor: 'action.hover', lineHeight: 1.6, flexShrink: 0, cursor: 'default' }}>
                              <PersonRounded sx={{ fontSize: 13 }} />
                            </Box>
                          </Tooltip>
                        )}
                        {c?.st === 'ok' && c.via === 'key' && h.common_key && (
                          <Tooltip title="已配置密钥免密登录">
                            <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', px: 0.7, borderRadius: 1, color: 'success.main', bgcolor: 'action.hover', lineHeight: 1.6, flexShrink: 0, cursor: 'default' }}>
                              <VpnKeyOutlined titleAccess="密钥登录" sx={{ fontSize: 13 }} />
                            </Box>
                          </Tooltip>
                        )}
                        {c?.st === 'ok' && c.internal && (
                          <Tooltip title="内网直连，速度更快">
                            <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.2, px: 0.7, borderRadius: 1, fontSize: 11, fontWeight: 700, color: 'primary.main', bgcolor: 'action.hover', lineHeight: 1.6, flexShrink: 0, cursor: 'default' }}>
                              <BoltRounded sx={{ fontSize: 13 }} />
                            </Box>
                          </Tooltip>
                        )}
                        {c?.st === 'ok' && c.addr?.host === RELAY && h.auto && (
                          <Tooltip title="正在走公网中转，限速 1 Mbps">
                            <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', px: 0.7, borderRadius: 1, color: 'warning.main', bgcolor: 'action.hover', lineHeight: 1.6, flexShrink: 0, cursor: 'default' }}>
                              <ErrorOutline sx={{ fontSize: 13 }} />
                            </Box>
                          </Tooltip>
                        )}
                      </Box>
                    </Box>
                    <Tooltip title="编辑"><IconButton size="small" onClick={(e) => { e.stopPropagation(); onEdit(h) }}><EditOutlined fontSize="small" /></IconButton></Tooltip>
                    </Box>
                    {c?.st === 'ok' && <Box sx={{ pl: 0.2, mt: 0.6 }}><GpuLine sample={gpuSamples[h.alias]} watchAlias={active ? h.alias : undefined} plain={h.os?.name || ''} /></Box>}
                  </Box>
                )
              })}
            </Box>
          </>
  )
  return (
    <Box sx={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', px: 1, height: 50, flex: '0 0 auto' }}>
        <Typography sx={{ fontWeight: 700, fontSize: 14.5, flex: 1 }}>主机</Typography>
        {actions}
        <PanelToggleButton open onClick={onCollapse} label="主机列表" />
      </Box>
      {body}
    </Box>
  )
}
