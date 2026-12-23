import AddRounded from '@mui/icons-material/AddRounded'
import BugReportOutlined from '@mui/icons-material/BugReportOutlined'
import CasinoOutlined from '@mui/icons-material/CasinoOutlined'
import CheckRounded from '@mui/icons-material/CheckRounded'
import ContrastRounded from '@mui/icons-material/ContrastRounded'
import ContentCopyOutlined from '@mui/icons-material/ContentCopyOutlined'
import FolderOutlined from '@mui/icons-material/FolderOutlined'
import PaletteOutlined from '@mui/icons-material/PaletteOutlined'
import PowerSettingsNewRounded from '@mui/icons-material/PowerSettingsNewRounded'
import RemoveRounded from '@mui/icons-material/RemoveRounded'
import SaveOutlined from '@mui/icons-material/SaveOutlined'
import TextFieldsRounded from '@mui/icons-material/TextFieldsRounded'
import { alpha, Avatar, Box, Button, ButtonBase, IconButton, MenuItem, Select, TextField, Tooltip, Typography } from '@mui/material'
import { useEffect, useState, type ReactNode } from 'react'

import { api, emitLocal } from '../bridge'
import { AccountDialog } from '../components/account-dialog'
import { BasePage } from '../components/base-page'
import { Switch } from '../components/base-switch'
import { AskDialog, rounded, Segment } from '../components/common'
import { useEvent } from '../hooks'
import { codeFonts, type EditorPrefs, getPrefs, setPref } from '../ide/editor-prefs'

const MONO = 'Consolas, Menlo, Monaco, monospace'
const card = { borderRadius: 3, bgcolor: (th: any) => (th.palette.mode === 'dark' ? '#282a36' : '#ffffff') }
const soft = { ...rounded, px: 1.6, minWidth: 0, whiteSpace: 'nowrap', bgcolor: 'action.hover', '&:hover': { bgcolor: 'action.selected' } }
// 一组选项：一张卡，行之间细线隔开
const group = { ...card, px: 1.2, py: 0.4, '& > * + *': { borderTop: '1px solid', borderColor: 'divider' } }

// 左边一栏：头像和名字、设备 ID、登录。没登录时是随机起的名字，点名字能改、骰子换一个
function Account() {
  const [st, setSt] = useState<any>(null)
  const [mine, setMine] = useState(false)
  const [askOut, setAskOut] = useState(false)
  const [edit, setEdit] = useState<string | null>(null)
  useEffect(() => { api.account_status().then(setSt) }, [])
  useEvent('account:event', (r: any) => { if (r?.state === 'ok') setSt(r.status) })
  const inn = !!st?.bound, name = st?.offline ? '账号暂离线' : st?.name || ''
  const keep = () => { const v = (edit || '').trim(); setEdit(null); if (v && v !== st.name) void api.account_nickname(v) }
  const signOut = () => { setAskOut(false); void api.account_unbind() }
  const sub = st?.expired ? '登录已过期' : inn && st.username && st.username !== st.name ? `@${st.username}` : ''
  return (
    <Box sx={{ ...card, display: 'flex', flexDirection: 'column', alignItems: 'center', textAlign: 'center', px: 2, pt: 3.2, pb: 2, minWidth: 0 }}>
      <Avatar src={(inn && st.avatar) || undefined} sx={{ width: 84, height: 84, fontWeight: 700, fontSize: 32, ...(inn ? { bgcolor: 'primary.main', color: '#fff' } : { bgcolor: (th) => alpha(th.palette.primary.main, 0.12), color: 'primary.main' }) }}>{name[0]?.toUpperCase()}</Avatar>
      <Box sx={{ mt: 1.4, width: '100%', minWidth: 0 }}>
        {edit !== null ? (
          <TextField autoFocus fullWidth size="small" variant="standard" value={edit} onChange={(e) => setEdit(e.target.value)} onBlur={keep} onFocus={(e) => e.target.select()}
            onKeyDown={(e) => { if (e.key === 'Enter') keep(); if (e.key === 'Escape') { e.stopPropagation(); setEdit(null) } }} inputProps={{ maxLength: 24, spellCheck: false, 'aria-label': '名字', style: { textAlign: 'center', fontSize: 18, fontWeight: 700 } }} />
        ) : inn || !st ? (
          <Typography noWrap title={name} sx={{ fontSize: 20, fontWeight: 700, lineHeight: 1.4, minHeight: 28 }}>{name}</Typography>
        ) : (
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 0.2, ml: 3.4 }}>
            <ButtonBase onClick={() => setEdit(st.name)} title="改名" sx={{ minWidth: 0, borderRadius: 1.5, px: 0.6, fontFamily: 'inherit', '&:hover, &:focus-visible': { bgcolor: 'action.hover' } }}><Typography noWrap sx={{ fontSize: 18, fontWeight: 700, lineHeight: 1.55 }}>{name}</Typography></ButtonBase>
            <IconButton size="small" title="换一个" aria-label="换一个名字" onClick={() => void api.account_nickname()} sx={{ color: 'text.secondary' }}><CasinoOutlined sx={{ fontSize: 18 }} /></IconButton>
          </Box>
        )}
        {sub && <Typography noWrap title={sub} sx={{ fontSize: 12.5, color: st?.expired ? 'warning.main' : 'text.secondary', userSelect: 'text' }}>{sub}</Typography>}
      </Box>
      <DeviceId />
      <Box sx={{ flex: 1, minHeight: 16 }} />
      <Box sx={{ display: 'flex', gap: 1, width: '100%', '& > *': { flex: 1 } }}>
        {inn && !st.offline && <Button color="inherit" sx={soft} onClick={() => setMine(true)}>账号</Button>}
        {inn && <Button color="inherit" sx={{ ...soft, color: 'text.secondary' }} onClick={() => setAskOut(true)}>退出登录</Button>}
        {st && !inn && <Button variant="contained" disableElevation sx={{ ...rounded, py: 0.8 }} onClick={() => emitLocal('ui:open', 'login')}>登录 / 注册</Button>}
      </Box>
      <AccountDialog open={mine} onClose={() => setMine(false)} />
      <AskDialog open={askOut} onClose={() => setAskOut(false)} title="退出登录？" text="这台电脑不再同步主机和密码，已有的主机会留着。" ok="退出登录" okColor="error" onOk={signOut} />
    </Box>
  )
}

function DeviceId() {
  const [id, setId] = useState('')
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    api.share_device_id().then((r: any) => { if (r?.id) setId(r.id) }).catch(() => { /* */ })
  }, [])
  const copy = () => { navigator.clipboard?.writeText(id); setCopied(true); setTimeout(() => setCopied(false), 1500) }
  const groups = /^\d{9}$/.test(id) ? id.match(/\d{3}/g)! : [id || '—']
  return (
    <Tooltip title={copied ? '已复制' : '复制'}>
      <ButtonBase disabled={!id} onClick={copy} aria-label="复制码境设备 ID"
        sx={(th) => ({ display: 'block', width: '100%', mt: 2.2, py: 1.1, borderRadius: 2.5, fontFamily: 'inherit', bgcolor: alpha(th.palette.text.primary, th.palette.mode === 'dark' ? 0.06 : 0.04), '&:hover': { bgcolor: alpha(th.palette.text.primary, th.palette.mode === 'dark' ? 0.1 : 0.07) } })}>
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 0.6, fontSize: 12, fontWeight: 600, color: copied ? 'success.main' : 'text.secondary' }}>
          码境设备 ID{copied ? <CheckRounded sx={{ fontSize: 14 }} /> : <ContentCopyOutlined sx={{ fontSize: 13 }} />}
        </Box>
        <Typography sx={{ mt: 0.2, whiteSpace: 'nowrap', fontFamily: MONO, fontWeight: 700, fontSize: 20 }}>{groups.map((g, i) => <Box key={i} component="span" sx={{ ml: i ? '.38em' : 0 }}>{g}</Box>)}</Typography>
      </ButtonBase>
    </Tooltip>
  )
}

/** 一行一项：图标、名称（下面可以有一行当前值或报错）、右边是控件。 */
function Item({ icon, label, sub, bad, children }: { icon: ReactNode; label: string; sub?: ReactNode; bad?: boolean; children?: ReactNode }) {
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.4, px: 1, minHeight: 50, boxSizing: 'border-box' }}>
      <Box sx={{ display: 'flex', color: 'text.secondary', '& svg': { fontSize: 20 } }}>{icon}</Box>
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Typography noWrap sx={{ fontSize: 14, fontWeight: 600 }}>{label}</Typography>
        {sub && <Typography noWrap title={typeof sub === 'string' ? sub : undefined} sx={{ fontSize: 12, lineHeight: 1.35, color: bad ? 'error.main' : 'text.secondary', userSelect: 'text' }}>{sub}</Typography>}
      </Box>
      {children}
    </Box>
  )
}

function Stepper({ value, min, max, onChange }: { value: number; min: number; max: number; onChange: (v: number) => void }) {
  return (
    <Box sx={{ display: 'inline-flex', alignItems: 'center', border: 1, borderColor: 'divider', borderRadius: 2 }}>
      <IconButton size="small" aria-label="减小" disabled={value <= min} onClick={() => onChange(value - 1)}><RemoveRounded fontSize="small" /></IconButton>
      <Typography sx={{ minWidth: 34, textAlign: 'center', fontWeight: 600, fontSize: 13.5, fontVariantNumeric: 'tabular-nums' }}>{value}</Typography>
      <IconButton size="small" aria-label="增大" disabled={value >= max} onClick={() => onChange(value + 1)}><AddRounded fontSize="small" /></IconButton>
    </Box>
  )
}

/** 编辑器：改一项，开着的文件马上跟着变 */
function EditorItems() {
  const [p, setP] = useState<EditorPrefs>(getPrefs())
  const [fonts] = useState(codeFonts)
  useEvent('editor:prefs', () => setP(getPrefs()))
  const list = p.fontFamily && !fonts.includes(p.fontFamily) ? [p.fontFamily, ...fonts] : fonts
  return (
    <Box sx={group}>
      <Item icon={<PaletteOutlined />} label="代码配色"><Segment value={['light', 'dark', 'auto'].indexOf(p.theme)} options={['浅色', '深色', '跟随']} onChange={(i) => setPref('theme', (['light', 'dark', 'auto'] as const)[i])} /></Item>
      <Item icon={<TextFieldsRounded />} label="字体">
        <Select size="small" value={p.fontFamily} displayEmpty onChange={(e) => setPref('fontFamily', e.target.value)} inputProps={{ 'aria-label': '字体' }}
          sx={{ width: 150, height: 33, borderRadius: 2, fontSize: 13, textAlign: 'left', '& fieldset': { borderColor: 'divider' } }}>
          <MenuItem value="" dense>默认</MenuItem>
          {list.map((f) => <MenuItem key={f} value={f} dense sx={{ fontFamily: `"${f}"` }}>{f}</MenuItem>)}
        </Select>
        <Stepper value={p.fontSize} min={10} max={30} onChange={(v) => setPref('fontSize', v)} />
      </Item>
      <Item icon={<SaveOutlined />} label="自动保存"><Switch checked={p.autoSave} slotProps={{ input: { 'aria-label': '自动保存' } }} onChange={(e) => setPref('autoSave', e.target.checked)} /></Item>
    </Box>
  )
}

function DownloadItem() {
  const [d, setD] = useState<{ path: string; custom: boolean } | null>(null)
  useEffect(() => { api.download_dir_info().then(setD) }, [])
  return (
    <Item icon={<FolderOutlined />} label="文件保存位置" sub={d?.path}>
      {d?.custom && <Button size="small" color="inherit" sx={{ ...soft, color: 'text.secondary' }} onClick={async () => setD(await api.download_dir_reset())}>恢复默认</Button>}
      <Button size="small" color="inherit" sx={soft} onClick={() => d && api.open_path(d.path)}>打开</Button>
      <Button size="small" color="inherit" sx={soft} onClick={async () => setD(await api.download_dir_pick())}>更改</Button>
    </Item>
  )
}

function LogItem() {
  const [d, setD] = useState<{ level: string; size: number } | null>(null)
  const [changing, setChanging] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null)
  useEffect(() => { api.log_info().then(setD) }, [])

  const setEnabled = async (enabled: boolean) => {
    setChanging(true); setMsg(null)
    try {
      const r = await api.log_set_level(enabled ? 'debug' : 'off')
      if (r?.ok) setD(r)
      else setMsg({ ok: false, t: r?.error || '设置日志失败' })
    } catch { setMsg({ ok: false, t: '设置日志失败' }) } finally { setChanging(false) }
  }
  const upload = async () => {
    setUploading(true); setMsg(null)
    try {
      const r = await api.log_upload()
      setMsg(r?.ok ? { ok: true, t: `已上传（编号 ${r.id}）` } : { ok: false, t: r?.error || '上传失败' })
    } catch { setMsg({ ok: false, t: '上传失败' }) } finally { setUploading(false) }
  }
  return (
    <Item icon={<BugReportOutlined />} label="日志" sub={msg?.t} bad={msg ? !msg.ok : false}>
      <Button size="small" color="inherit" sx={soft} onClick={() => api.log_open()}>打开位置</Button>
      <Button size="small" color="inherit" sx={soft} disabled={uploading || !d?.size} onClick={upload}>{uploading ? '上传中…' : '上传'}</Button>
      <Switch checked={!!d && d.level !== 'off'} disabled={!d || changing} slotProps={{ input: { 'aria-label': '开启调试日志' } }} onChange={(_, enabled) => setEnabled(enabled)} />
    </Item>
  )
}

export default function SettingsPage({ pref, setPref }: { pref: 'light' | 'dark' | 'system'; setPref: (m: 'light' | 'dark' | 'system') => void; version: string }) {
  const [autoSt, setAutoSt] = useState<{ enabled: boolean; supported: boolean }>({ enabled: false, supported: true })
  const [autoBusy, setAutoBusy] = useState(false)
  const [autoErr, setAutoErr] = useState('')
  useEffect(() => {
    api.autostart_get().then((r: any) => { if (r) setAutoSt({ enabled: !!r.enabled, supported: !!r.supported }) }).catch(() => { /* */ })
  }, [])
  const toggleAutostart = async (_: any, v: boolean) => {
    setAutoBusy(true); setAutoErr('')
    const r = await api.autostart_set(v)
    setAutoBusy(false)
    if (r?.ok) setAutoSt({ enabled: !!r.enabled, supported: !!r.supported })
    else setAutoErr(r?.error || '设置开机自启失败')
  }
  return (
    <BasePage title="设置">
      <Box sx={{ display: 'grid', gridTemplateColumns: '208px minmax(0, 1fr)', gap: 1.5 }}>
        <Account />
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5, minWidth: 0 }}>
          <Box sx={group}>
            <Item icon={<ContrastRounded />} label="界面主题"><Segment value={pref === 'dark' ? 1 : pref === 'system' ? 2 : 0} options={['浅色', '深色', '系统']} onChange={(i) => setPref(i === 1 ? 'dark' : i === 2 ? 'system' : 'light')} /></Item>
            <Item icon={<PowerSettingsNewRounded />} label="开机自启" sub={autoErr} bad>
              <Switch checked={autoSt.enabled} disabled={autoBusy || !autoSt.supported} slotProps={{ input: { 'aria-label': '开机自启' } }} onChange={toggleAutostart} />
            </Item>
          </Box>
          <EditorItems />
          <Box sx={group}>
            <DownloadItem />
            <LogItem />
          </Box>
        </Box>
      </Box>
    </BasePage>
  )
}
