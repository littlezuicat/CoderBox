import AddRounded from '@mui/icons-material/AddRounded'
import BugReportOutlined from '@mui/icons-material/BugReportOutlined'
import CheckRounded from '@mui/icons-material/CheckRounded'
import ContrastRounded from '@mui/icons-material/ContrastRounded'
import ContentCopyOutlined from '@mui/icons-material/ContentCopyOutlined'
import EditOutlined from '@mui/icons-material/EditOutlined'
import FolderOutlined from '@mui/icons-material/FolderOutlined'
import PowerSettingsNewRounded from '@mui/icons-material/PowerSettingsNewRounded'
import RemoveRounded from '@mui/icons-material/RemoveRounded'
import SaveOutlined from '@mui/icons-material/SaveOutlined'
import TextFieldsRounded from '@mui/icons-material/TextFieldsRounded'
import { alpha, Avatar, Box, Button, ButtonBase, IconButton, MenuItem, Select, TextField, Tooltip, Typography } from '@mui/material'
import { useTheme } from '@mui/material/styles'
import { useEffect, useState, type ReactNode } from 'react'

import { api } from '../bridge'
import { BasePage } from '../components/base-page'
import { Switch } from '../components/base-switch'
import { rounded, Segment } from '../components/common'
import Logo from '../components/logo'
import { useEvent } from '../hooks'
import { useMyName } from '../components/my-name'
import { codeFonts, type EditorPrefs, getPrefs, setPref } from '../ide/editor-prefs'

const GITHUB_URL = 'https://github.com/littlezuicat/CoderBox'
const SITE_URL = 'https://www.zuicat.cn/'
const GitHubIcon = () => (
  <svg width="17" height="17" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
    <path d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.53 1.032 1.53 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0 1 12 6.844a9.59 9.59 0 0 1 2.504.337c1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.02 10.02 0 0 0 22 12.017C22 6.484 17.522 2 12 2z" />
  </svg>
)

const MONO = 'Consolas, Menlo, Monaco, monospace'
const card = { borderRadius: 3, bgcolor: (th: any) => (th.palette.mode === 'dark' ? '#282a36' : '#ffffff') }
const soft = { ...rounded, px: 1.6, minWidth: 0, whiteSpace: 'nowrap', bgcolor: 'action.hover', '&:hover': { bgcolor: 'action.selected' } }
// 一组选项：一张卡，行之间细线隔开
const group = { ...card, px: 1.2, py: 0.4, '& > * + *': { borderTop: '1px solid', borderColor: 'divider' } }

// 左边一栏：这台电脑的名字和设备 ID。名字一开始是随机起的，点名字或铅笔都能改
function Me() {
  const isDark = useTheme().palette.mode === 'dark'
  const [name, setName] = useMyName()
  const [edit, setEdit] = useState<string | null>(null)
  const keep = () => { const v = (edit || '').trim(); setEdit(null); if (v && v !== name) setName(v) }
  return (
    <Box sx={{ ...card, display: 'flex', flexDirection: 'column', alignItems: 'center', textAlign: 'center', px: 2, pt: 3.2, pb: 1.6, minWidth: 0 }}>
      <Avatar sx={{ width: 84, height: 84, fontWeight: 700, fontSize: 32, bgcolor: 'primary.main', color: '#fff' }}>{name[0]?.toUpperCase()}</Avatar>
      <Box sx={{ mt: 1.4, width: '100%', minWidth: 0 }}>
        {edit !== null ? (
          <TextField autoFocus fullWidth size="small" variant="standard" value={edit} onChange={(e) => setEdit(e.target.value)} onBlur={keep}
            onFocus={(e) => { const n = e.target.value.length; e.target.setSelectionRange(n, n) }}
            onKeyDown={(e) => { if (e.key === 'Enter') keep(); if (e.key === 'Escape') { e.stopPropagation(); setEdit(null) } }} inputProps={{ maxLength: 24, spellCheck: false, 'aria-label': '名字', style: { textAlign: 'center', fontSize: 16, fontWeight: 700 } }} />
        ) : (
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 0.2, ml: 3.4 }}>
            <ButtonBase onClick={() => setEdit(name)} tabIndex={-1} sx={{ minWidth: 0, borderRadius: 1.5, px: 0.6, fontFamily: 'inherit', '&:hover, &:focus-visible': { bgcolor: 'action.hover' } }}><Typography noWrap sx={{ fontSize: 16, fontWeight: 700, lineHeight: 1.75 }}>{name}</Typography></ButtonBase>
            <IconButton size="small" title="修改" aria-label="修改名字" onClick={() => setEdit(name)} sx={{ color: 'text.secondary' }}><EditOutlined sx={{ fontSize: 17 }} /></IconButton>
          </Box>
        )}
      </Box>
      <DeviceId />
      <Box sx={{ mt: 'auto', pt: 1.6, display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 0.8 }}>
        <Tooltip title="GitHub">
          <IconButton size="small" aria-label="GitHub 仓库" onClick={() => void api.open_url(GITHUB_URL)}
            sx={{ width: 32, height: 32, color: 'text.secondary', '&:hover': { color: 'text.primary', bgcolor: 'action.hover' } }}>
            <GitHubIcon />
          </IconButton>
        </Tooltip>
        <Tooltip title="码境官网">
          <IconButton size="small" aria-label="码境官网" onClick={() => void api.open_url(SITE_URL)}
            sx={{ width: 32, height: 32, opacity: 0.78, '&:hover': { opacity: 1, bgcolor: 'action.hover' } }}>
            <Logo mark dark={isDark} height={14} style={{ display: 'block' }} />
          </IconButton>
        </Tooltip>
      </Box>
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
  const [saving, setSaving] = useState(false)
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
  const save = async () => {
    setSaving(true); setMsg(null)
    try {
      const r = await api.log_save()
      setMsg(r?.ok ? { ok: true, t: '已导出，密码已抹掉' } : { ok: false, t: r?.error || '导出失败' })
    } catch { setMsg({ ok: false, t: '导出失败' }) } finally { setSaving(false) }
  }
  return (
    <Item icon={<BugReportOutlined />} label="日志" sub={msg?.t} bad={msg ? !msg.ok : false}>
      <Button size="small" color="inherit" sx={soft} onClick={() => api.log_open()}>打开位置</Button>
      <Button size="small" color="inherit" sx={soft} disabled={saving || !d?.size} onClick={save}>{saving ? '导出中…' : '导出'}</Button>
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
        <Me />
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
