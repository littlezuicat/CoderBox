// 主机的管理操作：右键菜单、备注、置顶、分享配置、删除、多选
import EditOutlined from '@mui/icons-material/EditOutlined'
import DeleteOutline from '@mui/icons-material/DeleteOutline'
import DriveFileRenameOutline from '@mui/icons-material/DriveFileRenameOutline'
import ShareOutlined from '@mui/icons-material/ShareOutlined'
import ChecklistRounded from '@mui/icons-material/ChecklistRounded'
import VerticalAlignTopRounded from '@mui/icons-material/VerticalAlignTopRounded'
import { Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Divider, ListItemIcon, ListItemText, Menu, MenuItem, TextField, Typography } from '@mui/material'
import { useState } from 'react'
import { api } from '../../bridge'
import { rounded } from '../../components/common'
import { type Host, target } from './shared'
import { notify } from '../../components/notice'

export function useHostManage(load: () => Promise<any>, onGone: (gone: Set<string>) => void) {
  const [ctxMenu, setCtxMenu] = useState<{ host: Host; left: number; top: number } | null>(null)
  const [multiMode, setMultiMode] = useState(false)
  const [multiSel, setMultiSel] = useState<string[]>([])
  const [remarkDlg, setRemarkDlg] = useState<{ host: Host; value: string; busy: boolean; err: string } | null>(null)
  const [shareHostDlg, setShareHostDlg] = useState<{ aliases: string[]; target: string; busy: boolean; err: string; needLogin: boolean } | null>(null)
  const [delBatchDlg, setDelBatchDlg] = useState<{ aliases: string[]; busy: boolean; sync: boolean } | null>(null)
  const askShare = (aliases: string[]) => setShareHostDlg({ aliases: [...aliases], target: '', busy: false, err: '', needLogin: false })
  const openMenu = (host: Host, left: number, top: number) => setCtxMenu({ host, left, top })
  const toggleMulti = (alias: string) => setMultiSel((prev) => (prev.includes(alias) ? prev.filter((x) => x !== alias) : [...prev, alias]))
  const exitMulti = () => { setMultiMode(false); setMultiSel([]) }
  const askDelete = (aliases: string[]) => {
    if (!aliases.length) return
    setDelBatchDlg({ aliases, busy: false, sync: true })
    api.account_status().then((s: any) => setDelBatchDlg((d) => (d ? { ...d, sync: !!s?.bound } : null))).catch(() => {})
  }
  const confirmDeleteBatch = async () => {
    if (!delBatchDlg || delBatchDlg.busy) return
    const list = delBatchDlg.aliases
    setDelBatchDlg((d) => (d ? { ...d, busy: true } : null))
    try {
      await api.ssh_delete_batch(list)
      const gone = new Set(list)
      onGone(gone)
      setDelBatchDlg(null)
      exitMulti()
      await load()
      notify(list.length > 1 ? `已删除 ${list.length} 台主机` : `已删除 ${list[0]}`, 'success')
    } finally {
      setDelBatchDlg((d) => (d ? { ...d, busy: false } : null))
    }
  }
  const submitRemark = async () => {
    if (!remarkDlg || remarkDlg.busy) return
    setRemarkDlg((d) => (d ? { ...d, busy: true, err: '' } : null))
    try {
      const r: any = await api.ssh_set_remark(remarkDlg.host.alias, remarkDlg.value.trim())
      if (!r?.ok) {
        setRemarkDlg((d) => (d ? { ...d, busy: false, err: r?.error || '保存备注失败' } : null))
        return
      }
      setRemarkDlg(null)
      await load()
    } catch (e: any) {
      setRemarkDlg((d) => (d ? { ...d, busy: false, err: e?.message || '保存备注失败' } : null))
    }
  }
  const togglePinHost = async (h: Host) => {
    const r: any = await api.ssh_set_pinned(h.alias, !h.pinned)
    if (r?.ok) {
      await load()
      notify(!h.pinned ? `已置顶 ${h.remark || h.alias}` : `已取消置顶 ${h.remark || h.alias}`, 'success')
    } else notify(r?.error || '置顶失败')
  }
  const submitShareHosts = async () => {
    if (!shareHostDlg || shareHostDlg.busy) return
    const target = shareHostDlg.target.trim()
    if (!target) {
      setShareHostDlg((d) => (d ? { ...d, err: '请输入对方的 ID 或用户名' } : null))
      return
    }
    setShareHostDlg((d) => (d ? { ...d, busy: true, err: '', needLogin: false } : null))
    try {
      const r: any = await api.ssh_share_send(shareHostDlg.aliases, target)
      if (!r?.ok) {
        setShareHostDlg((d) => (d ? { ...d, busy: false, err: r?.error || '发送分享失败', needLogin: !!r?.need_login } : null))
        return
      }
      setShareHostDlg(null)
      exitMulti()
      const who = r.to_name || r.to_user || target
      notify(
        r.online_devices > 0
          ? `已把 ${r.count} 台主机发给 ${who}`
          : `已把 ${r.count} 台主机发给 ${who}，对方上线后自动收到`,
        'success',
      )
    } catch (e: any) {
      setShareHostDlg((d) => (d ? { ...d, busy: false, err: e?.message || '发送分享失败' } : null))
    }
  }

  return { ctxMenu, setCtxMenu, multiMode, setMultiMode, multiSel, setMultiSel, remarkDlg, setRemarkDlg, shareHostDlg, setShareHostDlg, delBatchDlg, setDelBatchDlg, askShare, openMenu, toggleMulti, exitMulti, askDelete, confirmDeleteBatch, submitRemark, togglePinHost, submitShareHosts }
}
export type HostManage = ReturnType<typeof useHostManage>

export function HostManageDialogs({ m, hosts, dark, onEdit }: { m: HostManage; hosts: Host[]; dark: boolean; onEdit: (h: Host) => void }) {
  // 分享只发密码：要分享的主机和它们的跳板里，哪些没存密码（对方会登不上）
  const noPw = new Set<string>()
  for (const al of m.shareHostDlg?.aliases || []) {
    const seen = new Set<string>()
    for (let h = hosts.find((x) => x.alias === al); h && !seen.has(h.alias); h = hosts.find((x) => x.alias === h!.jump)) {
      seen.add(h.alias)
      if (!h.has_password) noPw.add(h.remark || h.alias)
    }
  }
  const { ctxMenu, setCtxMenu, setMultiMode, setMultiSel, remarkDlg, setRemarkDlg, shareHostDlg, setShareHostDlg, delBatchDlg, setDelBatchDlg, askShare, askDelete, confirmDeleteBatch, submitRemark, togglePinHost, submitShareHosts } = m
  return (
    <>
      {/* 主机列表右键菜单 */}
      <Menu
        open={!!ctxMenu}
        onClose={() => setCtxMenu(null)}
        anchorReference="anchorPosition"
        anchorPosition={ctxMenu ? { top: ctxMenu.top, left: ctxMenu.left } : undefined}
        PaperProps={{
          sx: {
            borderRadius: 2.5,
            minWidth: 164,
            py: 0.5,
            boxShadow: dark ? '0 10px 30px rgba(0,0,0,0.45)' : '0 8px 26px rgba(15,23,42,0.14)',
            '& .MuiMenuItem-root': { fontSize: 13.5, py: 0.85, px: 1.6, mx: 0.5, borderRadius: 1.5 },
            '& .MuiListItemIcon-root': { minWidth: 30, color: 'text.secondary' },
          },
        }}
      >
        <MenuItem onClick={() => { const h = ctxMenu!.host; setCtxMenu(null); setRemarkDlg({ host: h, value: h.remark || '', busy: false, err: '' }) }}>
          <ListItemIcon><DriveFileRenameOutline fontSize="small" /></ListItemIcon>
          <ListItemText>设置备注</ListItemText>
        </MenuItem>
        <MenuItem onClick={() => { const h = ctxMenu!.host; setCtxMenu(null); onEdit(h) }}>
          <ListItemIcon><EditOutlined fontSize="small" /></ListItemIcon>
          <ListItemText>编辑</ListItemText>
        </MenuItem>
        <Divider sx={{ my: 0.5, mx: 1.2 }} />
        <MenuItem onClick={() => { const h = ctxMenu!.host; setCtxMenu(null); askShare([h.alias]) }}>
          <ListItemIcon><ShareOutlined fontSize="small" /></ListItemIcon>
          <ListItemText>分享</ListItemText>
        </MenuItem>
        <MenuItem onClick={() => { const h = ctxMenu!.host; setCtxMenu(null); setMultiMode(true); setMultiSel((prev) => (prev.includes(h.alias) ? prev : [...prev, h.alias])) }}>
          <ListItemIcon><ChecklistRounded fontSize="small" /></ListItemIcon>
          <ListItemText>多选</ListItemText>
        </MenuItem>
        <MenuItem onClick={() => { const h = ctxMenu!.host; setCtxMenu(null); void togglePinHost(h) }}>
          <ListItemIcon><VerticalAlignTopRounded fontSize="small" color={ctxMenu?.host.pinned ? 'primary' : undefined} /></ListItemIcon>
          <ListItemText>{ctxMenu?.host.pinned ? '取消置顶' : '置顶'}</ListItemText>
        </MenuItem>
        <Divider sx={{ my: 0.5, mx: 1.2 }} />
        <MenuItem onClick={() => { const h = ctxMenu!.host; setCtxMenu(null); askDelete([h.alias]) }} sx={{ color: 'error.main', '& .MuiListItemIcon-root': { color: 'error.main' } }}>
          <ListItemIcon><DeleteOutline fontSize="small" /></ListItemIcon>
          <ListItemText>删除</ListItemText>
        </MenuItem>
      </Menu>

      {/* 设置备注弹窗 */}
      <Dialog open={!!remarkDlg} onClose={() => !remarkDlg?.busy && setRemarkDlg(null)} maxWidth="xs" fullWidth PaperProps={{ sx: { borderRadius: 3 } }}>
        <DialogTitle sx={{ fontWeight: 700, pb: 1 }}>设置备注</DialogTitle>
        <DialogContent sx={{ pt: '8px !important' }}>
          <TextField
            autoFocus
            size="small"
            fullWidth
            label="显示备注"
            placeholder={`留空则显示原别名（${remarkDlg?.host.alias || ''}）`}
            value={remarkDlg?.value || ''}
            onChange={(e) => setRemarkDlg((d) => (d ? { ...d, value: e.target.value, err: '' } : null))}
            onKeyDown={(e) => { if (e.key === 'Enter' && !remarkDlg?.busy) void submitRemark() }}
            inputProps={{ maxLength: 80 }}
            sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 } }}
          />
          {remarkDlg?.err && <Alert severity="error" sx={{ mt: 1.2, borderRadius: 2, py: 0.25 }}>{remarkDlg.err}</Alert>}
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setRemarkDlg(null)} disabled={!!remarkDlg?.busy} sx={rounded}>取消</Button>
          <Button variant="contained" onClick={() => void submitRemark()} disabled={!!remarkDlg?.busy} sx={rounded}>
            {remarkDlg?.busy ? '保存中…' : '保存'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* 分享主机配置弹窗 */}
      <Dialog open={!!shareHostDlg} onClose={() => !shareHostDlg?.busy && setShareHostDlg(null)} maxWidth="xs" fullWidth PaperProps={{ sx: { borderRadius: 3 } }}>
        <DialogTitle sx={{ fontWeight: 700, pb: 1 }}>分享主机</DialogTitle>
        <DialogContent sx={{ pt: '8px !important' }}>
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 0.8 }}>
            把下面 {shareHostDlg?.aliases.length || 0} 台主机的地址和密码发给对方，直接出现在他的列表里，密钥由他的电脑自己配：
          </Typography>
          <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.6, mb: 1.6, maxHeight: 96, overflowY: 'auto' }}>
            {(shareHostDlg?.aliases || []).map((al) => {
              const hh = hosts.find((x) => x.alias === al)
              return (
                <Chip
                  key={al}
                  size="small"
                  label={hh?.remark ? `${hh.remark} (${al})` : al}
                  sx={{ borderRadius: 1.5, fontWeight: 600 }}
                />
              )
            })}
          </Box>
          <TextField
            autoFocus
            size="small"
            fullWidth
            label="对方 ID 或用户名"
            placeholder="输入对方的码境用户名或 9 位设备 ID"
            value={shareHostDlg?.target || ''}
            onChange={(e) => setShareHostDlg((d) => (d ? { ...d, target: e.target.value, err: '', needLogin: false } : null))}
            onKeyDown={(e) => { if (e.key === 'Enter' && !shareHostDlg?.busy) void submitShareHosts() }}
            sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 } }}
          />
          {noPw.size > 0 && (
            <Alert severity="warning" sx={{ mt: 1.2, borderRadius: 2, py: 0.25 }}>{[...noPw].join('、')} 没存密码，对方会登不上。先在「编辑」里补上再分享。</Alert>
          )}
          {shareHostDlg?.err && (
            <Alert
              severity="error"
              sx={{ mt: 1.2, borderRadius: 2, py: 0.25 }}
              action={shareHostDlg.needLogin ? <Button size="small" color="inherit" onClick={() => { void api.account_login() }}>去登录</Button> : undefined}
            >
              {shareHostDlg.err}
            </Alert>
          )}
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setShareHostDlg(null)} disabled={!!shareHostDlg?.busy} sx={rounded}>取消</Button>
          <Button
            variant="contained"
            onClick={() => void submitShareHosts()}
            disabled={!!shareHostDlg?.busy || !shareHostDlg?.target.trim()}
            sx={rounded}
          >
            {shareHostDlg?.busy ? '发送中…' : '确认分享'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* 单选/多选删除确认弹窗 */}
      <Dialog open={!!delBatchDlg} onClose={() => !delBatchDlg?.busy && setDelBatchDlg(null)} maxWidth="xs" fullWidth PaperProps={{ sx: { borderRadius: 3 } }}>
        <DialogTitle sx={{ fontWeight: 700, pb: 1 }}>
          {(delBatchDlg?.aliases.length || 0) > 1 ? `删除选中的 ${delBatchDlg?.aliases.length} 台主机？` : `删除主机“${delBatchDlg?.aliases[0] || ''}”？`}
        </DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary" sx={{ lineHeight: 1.7 }}>
            {delBatchDlg?.sync
              ? '这会从本机及同账号已同步的其他设备中移除这些主机配置（不会删除服务器上的任何文件）。'
              : '这会从本机 SSH 配置中移除这些主机（不会删除服务器上的任何文件）。'}
          </Typography>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setDelBatchDlg(null)} disabled={!!delBatchDlg?.busy} sx={rounded}>取消</Button>
          <Button variant="contained" color="error" onClick={() => void confirmDeleteBatch()} disabled={!!delBatchDlg?.busy} sx={rounded}>
            {delBatchDlg?.busy ? '删除中…' : '确认删除'}
          </Button>
        </DialogActions>
      </Dialog>
    </>
  )
}
