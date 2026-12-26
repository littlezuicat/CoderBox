// 主机的管理操作：右键菜单、备注、置顶、删除、多选
import ShareOutlined from '@mui/icons-material/ShareOutlined'
import EditOutlined from '@mui/icons-material/EditOutlined'
import DeleteOutline from '@mui/icons-material/DeleteOutline'
import DriveFileRenameOutline from '@mui/icons-material/DriveFileRenameOutline'
import ChecklistRounded from '@mui/icons-material/ChecklistRounded'
import VerticalAlignTopRounded from '@mui/icons-material/VerticalAlignTopRounded'
import { Alert, Divider, ListItemIcon, ListItemText, Menu, MenuItem, TextField } from '@mui/material'
import { useState } from 'react'
import { api } from '../../bridge'
import { AskDialog } from '../../components/common'
import { PopOut } from '../../components/motion'
import { Reveal } from '../../components/reveal'
import { DELETE_EFFECT, type Host } from './shared'
import { notify } from '../../components/notice'

export function useHostManage(load: () => Promise<any>, onGone: (gone: Set<string>) => void) {
  const [ctxMenu, setCtxMenu] = useState<{ host: Host; left: number; top: number } | null>(null)
  const [shareAliases, setShareAliases] = useState<string[]>([])
  const [multiMode, setMultiMode] = useState(false)
  const [multiSel, setMultiSel] = useState<string[]>([])
  const [remarkDlg, setRemarkDlg] = useState<{ host: Host; value: string; busy: boolean; err: string } | null>(null)
  const [delBatchDlg, setDelBatchDlg] = useState<{ aliases: string[]; busy: boolean } | null>(null)
  const openMenu = (host: Host, left: number, top: number) => { if (!host.local) setCtxMenu({ host, left, top }) }
  const toggleMulti = (alias: string) => setMultiSel((prev) => (prev.includes(alias) ? prev.filter((x) => x !== alias) : [...prev, alias]))
  const exitMulti = () => { setMultiMode(false); setMultiSel([]) }
  const askDelete = (aliases: string[]) => {
    if (!aliases.length) return
    setDelBatchDlg({ aliases, busy: false })
  }
  const confirmDeleteBatch = async () => {
    if (!delBatchDlg || delBatchDlg.busy) return
    const list = delBatchDlg.aliases
    setDelBatchDlg((d) => (d ? { ...d, busy: true } : null))
    try {
      const r: any = await api.ssh_delete_batch(list)
      const failed: string[] = r?.failed || []
      onGone(new Set(list.filter((a) => !failed.includes(a))))
      setDelBatchDlg(null)
      if (failed.length && multiMode) setMultiSel(failed)       // 没删掉的留着勾选，可以直接再删一次
      else exitMulti()
      await load()
      if (failed.length) notify(`${failed.length > 1 ? `${failed.length} 台` : failed[0]} 没删掉：${r.error || '未知错误'}`)
      else notify(list.length > 1 ? `已删除 ${list.length} 台主机` : `已删除 ${list[0]}`, 'success')
    } catch (e: any) {
      setDelBatchDlg(null)
      notify(`没删成功：${e?.message || e}`)
      await load()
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
  return { shareAliases, setShareAliases, ctxMenu, setCtxMenu, multiMode, setMultiMode, multiSel, setMultiSel, remarkDlg, setRemarkDlg, delBatchDlg, setDelBatchDlg, openMenu, toggleMulti, exitMulti, askDelete, confirmDeleteBatch, submitRemark, togglePinHost }
}
export type HostManage = ReturnType<typeof useHostManage>

export function HostManageDialogs({ m, dark, onEdit }: { m: HostManage; dark: boolean; onEdit: (h: Host) => void }) {
  const { ctxMenu, setCtxMenu, setMultiMode, setMultiSel, remarkDlg, setRemarkDlg, delBatchDlg, setDelBatchDlg, askDelete, confirmDeleteBatch, submitRemark, togglePinHost } = m
  return (
    <>
      {/* 主机列表右键菜单 */}
      <Menu
        open={!!ctxMenu}
        onClose={() => setCtxMenu(null)}
        disableRestoreFocus          // 菜单项打开的弹窗里有输入框，菜单收起时别把焦点抢回去
        anchorReference="anchorPosition"
        anchorPosition={ctxMenu ? { top: ctxMenu.top, left: ctxMenu.left } : undefined}
        slots={{ transition: PopOut as any }}
        PaperProps={{
          className: 'mj-drop mj-mid',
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
        <MenuItem onClick={() => {
          const alias = ctxMenu!.host.alias
          setCtxMenu(null)
          m.setShareAliases(m.multiMode && m.multiSel.includes(alias) ? [...m.multiSel] : [alias])
        }}>
          <ListItemIcon><ShareOutlined fontSize="small" /></ListItemIcon>
          <ListItemText>{m.multiMode && ctxMenu && m.multiSel.includes(ctxMenu.host.alias) ? '分享选中主机' : '分享主机'}</ListItemText>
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

      <AskDialog open={!!remarkDlg} onClose={() => !remarkDlg?.busy && setRemarkDlg(null)} title={`${remarkDlg?.host.alias || ''} 的备注`}
        cancelDisabled={!!remarkDlg?.busy} ok={remarkDlg?.busy ? '保存中…' : '保存'} okDisabled={!!remarkDlg?.busy} onOk={() => void submitRemark()}>
        <TextField
          autoFocus
          fullWidth
          placeholder={remarkDlg?.host.alias}
          value={remarkDlg?.value || ''}
          onChange={(e) => setRemarkDlg((d) => (d ? { ...d, value: e.target.value, err: '' } : null))}
          onKeyDown={(e) => { if (e.key === 'Enter' && !remarkDlg?.busy) void submitRemark() }}
          inputProps={{ maxLength: 80, 'aria-label': '备注' }}
          sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 } }}
        />
        <Reveal show={!!remarkDlg?.err}><Alert severity="error" sx={{ mt: 1.2, borderRadius: 2, py: 0.25 }}>{remarkDlg?.err}</Alert></Reveal>
      </AskDialog>

      <AskDialog open={!!delBatchDlg} onClose={() => !delBatchDlg?.busy && setDelBatchDlg(null)}
        title={(delBatchDlg?.aliases.length || 0) > 1 ? `删除选中的 ${delBatchDlg?.aliases.length} 台主机？` : `删除 ${delBatchDlg?.aliases[0] || ''}？`} text={DELETE_EFFECT}
        cancelDisabled={!!delBatchDlg?.busy} ok={delBatchDlg?.busy ? '删除中…' : '删除'} okColor="error" okDisabled={!!delBatchDlg?.busy} onOk={() => void confirmDeleteBatch()} />
    </>
  )
}
