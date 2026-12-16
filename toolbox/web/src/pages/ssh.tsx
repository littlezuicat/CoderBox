import AddRounded from '@mui/icons-material/AddRounded'
import BoltRounded from '@mui/icons-material/BoltRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import DragIndicatorRounded from '@mui/icons-material/DragIndicatorRounded'
import ArrowUpwardRounded from '@mui/icons-material/ArrowUpwardRounded'
import UndoRounded from '@mui/icons-material/UndoRounded'
import CheckCircleOutline from '@mui/icons-material/CheckCircleOutline'
import CheckRounded from '@mui/icons-material/CheckRounded'
import KeyboardArrowDownRounded from '@mui/icons-material/KeyboardArrowDownRounded'
import CreateNewFolderOutlined from '@mui/icons-material/CreateNewFolderOutlined'
import DownloadOutlined from '@mui/icons-material/DownloadOutlined'
import DriveFolderUploadOutlined from '@mui/icons-material/DriveFolderUploadOutlined'
import EditOutlined from '@mui/icons-material/EditOutlined'
import ErrorOutline from '@mui/icons-material/ErrorOutline'
import FolderRounded from '@mui/icons-material/FolderRounded'
import FolderZipOutlined from '@mui/icons-material/FolderZipOutlined'
import UnarchiveOutlined from '@mui/icons-material/UnarchiveOutlined'
import InsertDriveFileOutlined from '@mui/icons-material/InsertDriveFileOutlined'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import TerminalOutlined from '@mui/icons-material/TerminalOutlined'
import UploadFileOutlined from '@mui/icons-material/UploadFileOutlined'
import VpnKeyOutlined from '@mui/icons-material/VpnKeyOutlined'
import PersonRounded from '@mui/icons-material/PersonRounded'
import DnsOutlined from '@mui/icons-material/DnsOutlined'
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import VisibilityOffRounded from '@mui/icons-material/VisibilityOffRounded'
import ContentCopyOutlined from '@mui/icons-material/ContentCopyOutlined'
import ContentCutOutlined from '@mui/icons-material/ContentCutOutlined'
import ContentPasteOutlined from '@mui/icons-material/ContentPasteOutlined'
import DeleteOutline from '@mui/icons-material/DeleteOutline'
import DesktopWindowsOutlined from '@mui/icons-material/DesktopWindowsOutlined'
import DriveFileRenameOutline from '@mui/icons-material/DriveFileRenameOutline'
import FolderOpenOutlined from '@mui/icons-material/FolderOpenOutlined'
import FullscreenRounded from '@mui/icons-material/FullscreenRounded'
import PowerSettingsNewRounded from '@mui/icons-material/PowerSettingsNewRounded'
import ShareOutlined from '@mui/icons-material/ShareOutlined'
import ChecklistRounded from '@mui/icons-material/ChecklistRounded'
import VerticalAlignTopRounded from '@mui/icons-material/VerticalAlignTopRounded'
import PushPinRounded from '@mui/icons-material/PushPinRounded'
import { alpha, Alert, Badge, Box, Button, Checkbox, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, Divider, IconButton, InputAdornment, LinearProgress, ListItemIcon, ListItemText, Menu, MenuItem, Snackbar, Tab, Tabs, TextField, Tooltip, Typography, useTheme } from '@mui/material'
import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import '@xterm/xterm/css/xterm.css'
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

import { api } from '../bridge'
import { BasePage } from '../components/base-page'
import { Switch } from '../components/base-switch'
import { HostDialogLayout, InfoTip, rounded, Row, Segment } from '../components/common'
import { EnhancedCard } from '../components/enhanced-card'
import { GpuBars, GpuBoard, GpuMini, useGpu } from '../components/gpu-board'
import RemoteDesktopPane, { ActiveRdeskIcon, FastBoltIcon, LiveStreamStatsTooltip, publishDeskStats, type EmbeddedDesktopSession } from '../components/remote-desktop-pane'
import SysInfoBar, { SysInfoBadge, type SysInfo } from '../components/sysinfo-bar'
import { CUR_DIR } from '../ide/explorer'
import IdePane from '../ide/ide-pane'
import PanelToggleButton from '../ide/panel-toggle'
import { Splitter } from '../ide/splitter'
import VsCodeIcon from '../components/vscode-icon'
import { groupSessions } from '../components/share-people'
import { getSetting, human, putSetting, useEvent } from '../hooks'

type Addr = { host: string; port: number; internal?: boolean | null }
type Host = { jump?: string; common_key?: boolean; auto?: boolean; temp_share?: boolean; self_host?: boolean; same_account?: boolean; remark?: string; pinned?: boolean; pinned_at?: number; alias: string; host: string; user: string; port: number; identity: string; has_password: boolean; managed: boolean; addrs?: Addr[] }

// 顶部栏“共享设备/远控”图标：圆角显示器 + 居中指针箭头 + 底座
function RemoteControlIcon({ color = 'inherit', size = 19 }: { color?: 'inherit' | 'success'; size?: number }) {
  return (
    <Box
      component="svg"
      viewBox="0 0 24 24"
      aria-hidden="true"
      sx={{ width: size, height: size, display: 'block', color: color === 'success' ? 'success.main' : 'currentColor' }}
    >
      <rect x="3" y="4" width="18" height="12.5" rx="2.8" fill="none" stroke="currentColor" strokeWidth="2.1" />
      <path d="M10.1 7.4 L10.1 13.7 L11.9 12.1 L13.3 14.7 L14.7 13.9 L13.3 11.4 L15.6 11.1 Z" fill="currentColor" strokeLinejoin="round" />
      <path d="M12 16.5 L12 20 M8.5 20 L15.5 20" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" />
    </Box>
  )
}
const isPrivate = (h: string) => /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(h.trim())
const field = { size: 'small' as const, fullWidth: true, sx: { mb: 1.2, '& .MuiOutlinedInput-root': { borderRadius: 2 } } }
const fmtDate = (t: number) => (t ? new Date(t * 1000).toLocaleString('zh-CN', { hour12: false, year: '2-digit', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '')
const soft = (e?: string) => (e || '').replace(/^连接失败：/, '').replace(/^所有地址都连不上/, '所有地址都没连上')
// 连接类的提示用平和口吻：SSH 主机可能长期不在线，不是需要马上修的故障
const softMsg = (e: string) => (/^(连接失败|所有地址|连接 .*超时|.*拒绝了连接|找不到主机)/.test(e) ? '暂时没连上这台主机（可能不在线，或不在同一网络）。' + soft(e) : e)
const parentOf = (p: string) => { const s = p.replace(/\/+$/, ''); const i = s.lastIndexOf('/'); return i <= 0 ? '/' : s.slice(0, i) }
const joinPath = (a: string, b: string) => (a.endsWith('/') ? a + b : a + '/' + b)
const ARC_RE = /\.(zip|jar|tar|tgz|tbz2|txz|tar\.(gz|bz2|xz|zst|lz)|7z|rar|gz|bz2|xz)$/i
const arcStem = (n: string) => n.replace(ARC_RE, '') || n
const target = (h: Host) => `${h.user ? h.user + '@' : ''}${h.host}${h.port !== 22 ? ':' + h.port : ''}`

// ----------------------------------------------------------------------------------- 添加 / 编辑主机
// 解析一条 ssh 命令：ssh -p 2222 -i ~/.ssh/k user@host（也认 -l 用户、-o Port=/User=/HostName=/IdentityFile=、-p2222 连写；-J/-L 等其它选项忽略）。认不出主机就返回 null。
function parseSshCmd(text: string): { host: string; port: number; user: string; identity: string } | null {
  const toks = (text.trim().match(/"[^"]*"|'[^']*'|\S+/g) || []).map((t) => t.replace(/^["']|["']$/g, ''))
  if (!toks.length) return null
  let i = /^(.*[\/])?ssh(\.exe)?$/i.test(toks[0]) ? 1 : 0
  let host = '', port = 0, user = '', identity = ''
  const withArg = new Set(['-b', '-c', '-D', '-E', '-e', '-F', '-I', '-J', '-L', '-m', '-O', '-Q', '-R', '-S', '-W', '-w'])
  for (; i < toks.length; i++) {
    const t = toks[i]
    if (t.startsWith('-')) {
      const flag = t.slice(0, 2), rest = t.slice(2)
      const val = () => (rest || toks[++i] || '')
      if (flag === '-p') port = parseInt(val(), 10) || 0
      else if (flag === '-l') user = val()
      else if (flag === '-i') identity = val()
      else if (flag === '-o') {
        const m = /^(\w+)[= ]\s*(.*)$/.exec(val())
        if (m) { const k = m[1].toLowerCase(); if (k === 'port') port = parseInt(m[2], 10) || port; else if (k === 'user') user = m[2]; else if (k === 'hostname') host = host || m[2]; else if (k === 'identityfile') identity = m[2] }
      } else if (withArg.has(flag) && !rest) i++
      continue
    }
    if (!host) {
      const m = /^(?:([^@]+)@)?(\[[^\]]+\]|[^:@\s]+)(?::(\d+))?$/.exec(t)
      if (!m) return null
      if (m[1]) user = m[1]
      host = m[2].replace(/^\[|\]$/g, '')
      if (m[3] && !port) port = parseInt(m[3], 10)
    }
    break                                          // 主机后面是要在远端执行的命令，不管它
  }
  return host ? { host, port: port || 22, user, identity } : null
}

// 彩蛋：兼容粘贴 `coderland -ssh <用户ID或用户名>`（不写在输入框提示里），识别后自动切为填主机备注、等待对方点击允许并自动配密钥
function parseCoderlandShare(text: string): string | null {
  const m = /^\s*(?:coderland(?:\.exe)?)\s+(?:-ssh|--ssh|ssh)\s+([A-Za-z0-9][A-Za-z0-9._-]{0,31})\s*$/i.exec(text)
  return m ? m[1] : null
}
const isTypingCoderland = (text: string) => /^\s*coderland(?:\.exe)?(?:\s+(?:--?s(?:s(?:h)?)?)?\s*)?$/i.test(text)

function HostDialog({ open, host, hosts, onClose, onSaved }: { open: boolean; host: Host | null; hosts: Host[]; onClose: () => void; onSaved: (h: Host, note: string) => void }) {
  const edit = !!host
  const [f, setF] = useState({ alias: '', user: '', password: '', identity: '' })
  const [jump, setJump] = useState('')                       // 跳板主机的别名（空 = 直连）
  const jumpOpts = hosts.filter((h) => h.alias !== host?.alias)
  const jumpValid = !jump || jumpOpts.some((h) => h.alias === jump)       // ssh config 里手写的 ProxyJump 不是别名时（如 user@host:port），不在这里改它
  const [addrs, setAddrs] = useState<{ host: string; port: string }[]>([{ host: '', port: '22' }])
  const [adv, setAdv] = useState(false)
  const [over, setOver] = useState(-1)
  const overRef = useRef(-1)
  const rowRefs = useRef<(HTMLElement | null)[]>([])
  const [show, setShow] = useState(false)
  const [savedPw, setSavedPw] = useState('')                 // 已保存的密码（明文保存，打开编辑框时读出来，点小眼睛能看到）
  const [res, setRes] = useState<null | { ok: boolean; text: string; via?: string; rows?: any[] }>(null)
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [cmd, setCmd] = useState('')
  const [cmdHint, setCmdHint] = useState('')
  const [needLogin, setNeedLogin] = useState(false)
  const [loginBusy, setLoginBusy] = useState(false)
  const [shareStep, setShareStep] = useState('')
  const shareCode = !edit ? parseCoderlandShare(cmd) : null

  useEffect(() => {
    if (!open) return
    setCmd(''); setCmdHint(''); setNeedLogin(false); setLoginBusy(false); setShareStep('')
    setJump(host?.jump || '')
    setF(host ? { alias: host.alias, user: host.user, password: '', identity: host.identity } : { alias: '', user: '', password: '', identity: '' })
    const list = host ? (host.addrs?.length ? host.addrs : [{ host: host.host, port: host.port }]) : [{ host: '', port: 22 }]
    setAddrs(list.map((a) => ({ host: a.host, port: String(a.port) }))); setAdv(list.length > 1 || !!host?.jump)
    setRes(null); setErr(''); setShow(false); setSavedPw('')
    if (host?.has_password) {
      let live = true
      api.ssh_password(host.alias).then((r: any) => { if (!live || !r?.password) return; setSavedPw(r.password); setF((o) => (o.password ? o : { ...o, password: r.password })) })
      return () => { live = false }
    }
  }, [open, host])
  const set = (k: string) => (e: any) => { setF({ ...f, [k]: e.target.value }); setRes(null); setErr('') }
  const setAddr = (i: number, k: 'host' | 'port') => (e: any) => { setAddrs((l) => l.map((a, j) => (j === i ? { ...a, [k]: e.target.value } : a))); setRes(null) }
  // 使用命令添加：粘贴 ssh -p 端口 用户@主机，或彩蛋命令 coderland -ssh <设备码>
  const onCmd = (e: any) => {
    const v = e.target.value
    setCmd(v)
    setNeedLogin(false); setErr('')
    if (!v.trim()) { setCmdHint(''); return }
    const sc = parseCoderlandShare(v)
    if (sc) {
      setCmdHint(''); setRes(null)
      const old = hosts.find((h) => h.host === 'code.zuicat.cn' && h.port === 41764 && h.user.split('+')[0].toLowerCase() === sc.toLowerCase())
      if (old) setF((o) => ({ ...o, alias: o.alias || old.alias }))
      return
    }
    if (isTypingCoderland(v)) { setCmdHint(''); return }
    const r = parseSshCmd(v)
    if (!r) { setCmdHint('没认出主机，格式像：ssh -p 2222 用户名@主机'); return }
    setF((o) => ({ ...o, user: r.user || o.user, identity: r.identity || o.identity }))
    setAddrs((l) => [{ host: r.host, port: String(r.port) }, ...l.slice(1)])
    setRes(null)
    setCmdHint('')
  }
  const moveAddr = (from: number, to: number) => { if (from < 0 || from === to) return; setAddrs((l) => { const x = [...l]; const [it] = x.splice(from, 1); x.splice(to, 0, it); return x }); setRes(null) }
  const startDrag = (i: number) => (e: React.MouseEvent) => {
    e.preventDefault(); overRef.current = i; setOver(i)
    document.body.style.cursor = 'grabbing'; document.body.style.userSelect = 'none'
    const move = (ev: MouseEvent) => {
      const mids = rowRefs.current.map((r) => { if (!r) return Infinity; const b = r.getBoundingClientRect(); return b.top + b.height / 2 })
      let idx = mids.findIndex((m) => ev.clientY < m); if (idx < 0) idx = Math.max(0, rowRefs.current.length - 1)
      if (idx !== overRef.current) { overRef.current = idx; setOver(idx) }
    }
    const up = () => {
      document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up)
      document.body.style.cursor = ''; document.body.style.userSelect = ''
      moveAddr(i, overRef.current); setOver(-1)
    }
    document.addEventListener('mousemove', move); document.addEventListener('mouseup', up)
  }
  const filled = addrs.filter((a) => a.host.trim())
  const defAlias = () => { const h = filled[0]?.host.trim() || ''; const pt = Number(filled[0]?.port) || 22; return (pt === 22 ? h : `${h}-${pt}`).replace(/[^A-Za-z0-9._-]/g, '-').slice(0, 64) }      // 别名没填就用主机地址（非 22 端口加上端口号）
  const payload = () => ({ ...f, user: f.user.trim() || 'root', alias: f.alias.trim() || defAlias(), addrs: filled.map((a) => ({ host: a.host.trim(), port: Number(a.port) || 22 })), old_alias: host?.alias, clear_password: !!savedPw && !f.password, ...(jumpValid ? { jump } : { jump: host?.jump || '', keep_jump: true }) })

  useEvent('ssh:sharestep', (d: any) => { if (open && d?.step) setShareStep(d.step) })
  const connectShare = async () => {
    if (!shareCode) return
    setBusy('share'); setShareStep('approve'); setErr(''); setRes(null); setNeedLogin(false)
    const r = await api.ssh_connect_share(shareCode, f.alias.trim())
    setBusy(''); setShareStep('')
    if (!r?.ok) {
      if (r?.need_login) { setNeedLogin(true); setErr(r.error || '连接共享设备需要先登录码境账号。'); return }
      setErr(r?.error || '连接失败')
      return
    }
    onSaved(r.host, r.note || '')
    onClose()
  }
  const connectShareRef = useRef(connectShare); connectShareRef.current = connectShare
  const loginBusyRef = useRef(loginBusy); loginBusyRef.current = loginBusy
  useEvent('account:event', (r: any) => {
    if (!open || !loginBusyRef.current) return
    setLoginBusy(false)
    if (r?.state === 'ok') {
      setNeedLogin(false); setErr(''); setRes(null)
      if (shareCode) connectShareRef.current()
    } else if (r?.state && r.state !== 'pending') {
      setErr(r.error || '码境账号授权未完成，请重试。')
    }
  })
  const startLogin = async () => {
    setLoginBusy(true); setErr('')
    const r = await api.account_login()
    if (!r?.ok) { setLoginBusy(false); setErr(r?.error || '发起码境账号登录失败。') }
  }

  // 添加主机的主按钮：先连接，连上了才保存；连不上留在这里显示原因（想存个暂时不在线的主机，点“仍然保存”）
  const connectSave = async () => {
    if (shareCode) { await connectShare(); return }
    if (cmd.trim() && !parseSshCmd(cmd)) { setCmdHint('没认出主机，格式像：ssh -p 2222 用户名@主机'); return }
    setBusy('test'); setErr(''); setRes(null); setNeedLogin(false)
    const r = await api.ssh_test(payload())
    if (!r.ok) {
      setBusy('')
      if (r.need_login) { setNeedLogin(true); setErr(r.error || '连接共享设备需要先登录码境账号。'); return }
      const rows: any[] = r.rows || []
      setRes({ ok: false, rows, text: rows.length > 1 ? '所有地址都没连上，看每一行右边的原因。' : r.error })
      return
    }
    setBusy('save')
    const s = await api.ssh_save(payload(), undefined)
    setBusy('')
    if (!s.ok) return setErr(s.error)
    onSaved(s.host, s.note || '')
    onClose()
  }
  const save = async () => {
    setBusy('save'); setErr('')
    const r = await api.ssh_save(payload(), host?.alias)
    setBusy('')
    if (!r.ok) return setErr(r.error)
    onSaved(r.host, r.note || '')
    onClose()
  }
  const del = async () => { setDelAsk(false); await api.ssh_delete(host!.alias); onSaved({ ...host!, alias: '' }, '已删除。'); onClose() }
  const [delAsk, setDelAsk] = useState(false)
  const [delSync, setDelSync] = useState(true)                // 登录了码境账号 = 删除会经云同步传到所有同账号设备
  const askDel = () => { setDelSync(true); setDelAsk(true); api.account_status().then((s: any) => setDelSync(!!s?.bound)).catch(() => {}) }

  return (
    <HostDialogLayout open={open} onClose={() => !busy && onClose()} heading={edit ? '编辑主机' : '添加主机'}
      headingAction={!shareCode && (
          <Box component="label" sx={{ display: 'flex', alignItems: 'center', gap: 0.8, cursor: 'pointer', fontSize: 13, fontWeight: 500, color: 'text.secondary', userSelect: 'none' }}>
            高级模式<Switch size="small" checked={adv} onChange={(_, v) => setAdv(v)} />
          </Box>
      )}
      actions={<>
        {edit && <Button color="error" onClick={askDel} sx={{ ...rounded, mr: 'auto' }}>删除</Button>}
        <Box sx={{ flex: 1 }} />
        <Button onClick={onClose} sx={rounded} disabled={!!busy}>取消</Button>
        {!edit && !shareCode && res && !res.ok && <Button onClick={save} sx={rounded} disabled={!!busy || filled.length === 0}>仍然保存</Button>}
        <Button variant="contained" onClick={edit ? save : connectSave} sx={rounded} disabled={!!busy || loginBusy || (!shareCode && filled.length === 0)}>
          {busy ? (busy === 'share' ? (shareStep === 'key' ? '配置密钥中…' : shareStep === 'save' ? '保存备注…' : '等待对方授权…') : busy === 'test' ? '连接中…' : '保存中…')
            : edit ? '保存' : res && !res.ok ? '重新连接' : '连接'}
        </Button>
      </>}>
        <Box sx={{ pt: 1 }}>
          {!edit && (
            <>
              <TextField {...field} label="SSH 命令" placeholder="粘贴 ssh 命令，如 ssh -p 2222 用户名@主机" value={cmd} onChange={onCmd} autoFocus disabled={!!busy || loginBusy}
                onKeyDown={(e) => { if (e.key === 'Enter' && !busy && !loginBusy && (shareCode || filled.length)) { e.preventDefault(); connectSave() } }}
                inputProps={{ spellCheck: false, style: { fontFamily: 'Menlo, Monaco, Consolas, monospace', fontSize: 13 } }} sx={{ ...field.sx, mb: cmdHint ? 0.3 : 1.2 }} />
              {cmdHint && <Typography variant="caption" color="error" component="div" sx={{ mb: 1.2, ml: 0.5 }}>{cmdHint}</Typography>}
              {!shareCode && (
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, my: 1.6, color: 'text.disabled', fontSize: 12, userSelect: 'none' }}>
                  <Divider sx={{ flex: 1 }} />或者<Divider sx={{ flex: 1 }} />
                </Box>
              )}
            </>
          )}
          {shareCode ? (
            <>
              <TextField {...field} label="主机备注" placeholder={`如 bro2（用于 ssh bro2，留空用 ${shareCode}）`} value={f.alias} onChange={set('alias')} disabled={!!busy || loginBusy}
                onKeyDown={(e) => { if (e.key === 'Enter' && !busy && !loginBusy) { e.preventDefault(); connectShare() } }} />
              <Typography variant="caption" color="text.secondary" component="div" sx={{ mb: 1.2, ml: 0.5 }}>
                无需密码，对方在弹窗里点击「允许」后自动保存备注并配置免密密钥，之后可直接 <b>ssh {f.alias.trim() || shareCode}</b>
              </Typography>
              {busy === 'share' && shareStep === 'approve' && (
                <Alert severity="info" sx={{ borderRadius: 2, mb: 1 }}>正在等待对方在码境工具箱中点击「允许」确认授权…</Alert>
              )}
              {needLogin && (
                <Alert severity="warning" sx={{ borderRadius: 2, mb: 1 }} action={
                  <Button size="small" color="inherit" disabled={loginBusy} onClick={startLogin} sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>
                    {loginBusy ? '等待授权…' : '去登录'}
                  </Button>
                }>
                  {loginBusy ? '请在浏览器里完成码境账号授权，授权后会自动继续连接…' : (err || '连接共享设备需要先登录码境账号。')}
                </Alert>
              )}
              {!needLogin && err && <Alert severity="error" sx={{ borderRadius: 2, mb: 1 }}>{err}</Alert>}
            </>
          ) : (
          <>
          {edit && <TextField {...field} label="别名" placeholder="比如 nas、公司服务器" value={f.alias} onChange={set('alias')} />}
          {!(adv && edit) ? (
            <Box sx={{ display: 'flex', gap: 1.5 }}>
              <TextField {...field} label="IP / 域名" value={addrs[0].host} onChange={setAddr(0, 'host')} />
              <TextField {...field} label="端口" value={addrs[0].port} onChange={setAddr(0, 'port')} sx={{ ...field.sx, width: 110 }} />
            </Box>
          ) : (
            <Box sx={{ mb: 1.2 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', mb: 0.8 }}><Typography variant="body2" color="text.secondary">IP 池（优先内网，不通再公网）</Typography><InfoTip text="会自动先试内网地址，内网不通再走公网；同类的按这里从上到下的顺序。排第一的也会写进 ~/.ssh/config。" /></Box>
              {addrs.map((a, i) => (
                <Box key={i} ref={(el: HTMLElement | null) => { rowRefs.current[i] = el }}
                  sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 0.8, p: 0.4, borderRadius: 2, border: 1, borderColor: over === i ? 'primary.main' : 'transparent', bgcolor: over === i ? 'action.hover' : 'transparent' }}>
                  <Box title="按住拖动调整顺序" onMouseDown={startDrag(i)}
                    sx={{ cursor: 'grab', display: 'flex', color: 'text.disabled', '&:hover': { color: 'text.primary' } }}><DragIndicatorRounded fontSize="small" /></Box>
                  <TextField size="small" fullWidth placeholder="IP / 域名" value={a.host} onChange={setAddr(i, 'host')} sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 } }} />
                  <TextField size="small" value={a.port} onChange={setAddr(i, 'port')} sx={{ width: 84, flexShrink: 0, '& .MuiOutlinedInput-root': { borderRadius: 2 } }} />
                  <Box sx={{ width: 40, flexShrink: 0, textAlign: 'center' }}>{isPrivate(a.host) ? <Typography variant="caption" sx={{ fontWeight: 700, color: 'success.main' }}>内网</Typography> : i === 0 ? null : null}</Box>
                  <IconButton size="small" disabled={addrs.length <= 1} onClick={() => { setAddrs((l) => l.filter((_, j) => j !== i)); setRes(null) }}><CloseRounded fontSize="small" /></IconButton>
                </Box>
              ))}
              {res?.rows && res.rows.length > 1 && (
                <Box sx={{ mb: 0.8, display: 'flex', flexDirection: 'column', gap: 0.3 }}>
                  {res.rows.map((x: any, i: number) => (
                    <Typography key={i} variant="caption" color={x.ok ? 'success.main' : 'error.main'} sx={{ wordBreak: 'break-all' }}>
                      {x.ok ? '✓' : '✗'} {x.host}:{x.port} · {x.ok ? `${x.via === 'key' ? '密钥' : '密码'}登录 · ${x.ms} ms${x.internal ? ' · 内网' : ''}` : x.error}
                    </Typography>
                  ))}
                </Box>
              )}
              <Button size="small" startIcon={<AddRounded />} onClick={() => setAddrs((l) => [...l, { host: '', port: '22' }])}>添加地址</Button>
            </Box>
          )}
          <TextField {...field} label="用户名" placeholder="留空默认 root" value={f.user} onChange={set('user')}
            InputProps={{ endAdornment: <InputAdornment position="end"><InfoTip text="目标服务器的用户名（账号名），不是算力平台网站的登录名。留空默认用 root。" /></InputAdornment> }} />
          <TextField {...field} sx={{ ...field.sx, '& input::-ms-reveal': { display: 'none' } }} label="密码" type={show ? 'text' : 'password'} value={f.password} onChange={set('password')} autoComplete="new-password"
            InputProps={{ endAdornment: <InputAdornment position="end"><IconButton size="small" tabIndex={-1} title={show ? '隐藏密码' : '显示密码'} onClick={() => setShow(!show)}>{show ? <VisibilityRounded fontSize="small" /> : <VisibilityOffRounded fontSize="small" />}</IconButton></InputAdornment> }} />
          {adv && (
            <TextField {...field} select label="跳板主机（可选）" value={jumpValid ? jump : '__raw'} disabled={!jumpValid}
              onChange={(e) => { setJump(e.target.value); setRes(null) }}
              helperText={jumpValid ? '先连到这台主机，再由它转发到目标（相当于 ssh -J）。目标只允许跳板的 IP 访问时用；密码和私钥只留在本机。' : `ssh config 里写的是“${host?.jump}”，在配置文件里改。`}>
              {jumpValid ? [<MenuItem key="" value="">不用，直接连</MenuItem>, ...jumpOpts.map((h) => <MenuItem key={h.alias} value={h.alias}>{h.alias}</MenuItem>)] : [<MenuItem key="__raw" value="__raw">{host?.jump}</MenuItem>]}
            </TextField>
          )}
          {res && <Alert severity={res.ok ? 'success' : 'error'} sx={{ borderRadius: 2, mb: 1 }}>{res.text}</Alert>}
          {needLogin && (
            <Alert severity="warning" sx={{ borderRadius: 2, mb: 1 }} action={
              <Button size="small" color="inherit" disabled={loginBusy} onClick={startLogin} sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>
                {loginBusy ? '等待授权…' : '去登录'}
              </Button>
            }>
              {loginBusy ? '请在浏览器里完成码境账号授权…' : (err || '连接共享设备需要先登录码境账号。')}
            </Alert>
          )}
          {!needLogin && err && <Alert severity="error" sx={{ borderRadius: 2, mb: 1 }}>{err}</Alert>}
          </>
          )}
        </Box>
        <Dialog open={delAsk} onClose={() => setDelAsk(false)} PaperProps={{ sx: { borderRadius: 3, minWidth: 360 } }}>
          <DialogTitle sx={{ fontWeight: 700 }}>删除主机“{host?.alias}”？</DialogTitle>
          <DialogContent><Typography sx={{ lineHeight: 1.8 }}>{delSync ? '将在所有同账号设备上同步删除。' : '只删除本机的这条主机记录。'}</Typography></DialogContent>
          <DialogActions sx={{ px: 3, pb: 2 }}><Button onClick={() => setDelAsk(false)} sx={rounded}>取消</Button><Button color="error" variant="contained" sx={rounded} onClick={del}>删除</Button></DialogActions>
        </Dialog>
    </HostDialogLayout>
  )
}

// ----------------------------------------------------------------------------------- 文件
let CLIP: { alias: string; dir: string; names: string[]; cut: boolean } | null = null      // 复制/剪切板（应用内，同一台主机里粘贴）
// 撤销栈：每台主机一份（应用运行期间有效）。能撤销：重命名、移动（含剪切粘贴、拖进文件夹）、复制粘贴、新建文件夹。
// 删除：100MB 以内移进对方机器的垃圾目录，可撤销；超过 100MB 的确认后永久删除，不能撤销。
type Undo = { label: string; run: () => Promise<any> }
const UNDO: Record<string, Undo[]> = {}
type PaneResult = (alias: string, ok: boolean, conn: boolean, error?: string, addr?: any) => void

function FilesPane({ alias, active, onResult }: { alias: string; active: boolean; onResult?: PaneResult }) {
  const [path, setPath] = useState('')
  const [pathText, setPathText] = useState('')
  const [ents, setEnts] = useState<any[]>([])
  const [sel, setSel] = useState<Set<string>>(new Set())
  const [last, setLast] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [sftpProg, setSftpProg] = useState<null | { pct: number; text: string }>(null)
  const [err, setErr] = useState('')
  const [prog, setProg] = useState<any>(null)
  const [info, setInfo] = useState('')
  const [dest, setDest] = useState('')
  const [mk, setMk] = useState<null | string>(null)
  const [menu, setMenu] = useState<null | { x: number; y: number }>(null)
  const [renaming, setRenaming] = useState<null | { old: string; text: string }>(null)
  const [delAsk, setDelAsk] = useState<string[] | null>(null)
  const [opBusy, setOpBusy] = useState(false)
  const [, setClipVer] = useState(0)
  const [, setUndoVer] = useState(0)
  const [band, setBand] = useState<null | { x0: number; y0: number; x1: number; y1: number }>(null)
  const [drag, setDrag] = useState<null | { names: string[]; x: number; y: number; over: string | null }>(null)
  const box = useRef<HTMLDivElement>(null)
  const pathRef = useRef(''); pathRef.current = path
  const selRef = useRef(sel); selRef.current = sel
  const suppress = useRef(false)

  useEvent('sftp:progress', (d: any) => {
    if (d?.alias !== alias) return
    setSftpProg(d.done ? null : { pct: Number(d.pct) || 0, text: d.text || '正在配置 SFTP 文件服务…' })
  })
  const ls = async (p: string, retry = false) => {
    setLoading(true); setErr('')
    let r: any = null
    for (let i = 0; i < (retry ? 3 : 1); i++) {
      if (i > 0) {
        setSftpProg((cur) => cur || { pct: i === 1 ? 55 : 80, text: '正在准备文件服务并重试连接…' })
        await new Promise((res) => setTimeout(res, 1500))
      }
      r = await api.ssh_ls(alias, p)
      if (r?.ok || (!r?.nosftp && !r?.conn)) break
    }
    setLoading(false); setSftpProg(null)
    onResult?.(alias, !!r?.ok, !!r?.conn, r?.error, r?.addr ? { ...r.addr, internal: r.internal, via: r.via } : undefined)
    if (!r?.ok) return setErr(r?.error || '读取失败')
    setPath(r.path); setPathText(r.path); setEnts(r.entries); setSel(new Set()); setLast(null)
  }
  useEffect(() => { ls('', true) }, [alias])
  useEvent('ssh:progress', (d: any) => setProg(d))
  useEvent('ssh:done', (d: any) => {
    setProg(null)
    if (d.alias !== alias) return
    if (d.ok) { setInfo(`${d.kind === 'up' ? '已上传' : '已下载'} ${d.count} 个文件，用了 ${Math.max(1, Math.round(d.secs))} 秒。`); if (d.kind === 'up') ls(pathRef.current); else setDest(d.dest || '') }
    else setInfo(d.cancelled ? '已取消。' : d.error || '传输失败。')
  })
  const upload = async (paths: string[]) => {
    if (!paths?.length || !pathRef.current) return
    setInfo(''); const r = await api.ssh_upload(alias, paths, pathRef.current)
    if (!r.ok) setInfo(r.error)
  }
  useEvent('files:ssh', (paths: string[]) => { if (active) upload(paths) })
  const pickUp = async () => upload(await api.pick_files('any'))
  const pickUpDir = async () => { const d = await api.pick_folder(); if (d) upload([d]) }
  const selNames = () => ents.filter((e) => sel.has(e.name)).map((e) => e.name)
  const download = async () => {
    const items = ents.filter((e) => sel.has(e.name)).map((e) => ({ path: joinPath(path, e.name), name: e.name, dir: e.dir }))
    if (!items.length) return
    setInfo(''); setDest('')
    const r = await api.ssh_download(alias, items)
    if (!r.ok) setInfo(r.error)
  }
  const doMk = async () => {
    const name = (mk || '').trim(); setMk(null)
    if (!name) return
    const dir = path
    const r = await api.ssh_mkdir(alias, dir, name)
    if (!r.ok) setInfo(r.error); else { pushUndo({ label: `新建文件夹“${name}”`, run: () => api.ssh_rmdir(alias, joinPath(dir, name)) }); ls(path) }
  }

  // 重命名 / 删除 / 复制 / 剪切 / 粘贴 / 拖进文件夹：都是在对方机器上直接做
  const pushUndo = (u: Undo) => { const l = UNDO[alias] || (UNDO[alias] = []); l.push(u); if (l.length > 50) l.shift(); setUndoVer((v) => v + 1) }
  // undoOf(r)：根据操作结果生成撤销动作（没有就不记）
  const op = async (fn: () => Promise<any>, done: (r: any) => string, undoOf?: (r: any) => Undo | null, busyText?: string) => {
    setOpBusy(true); setInfo(busyText || ''); setDest('')
    const r = await fn()
    setOpBusy(false)
    if (!r.ok) { setInfo(r.error || '操作失败。'); if (r.conn) onResult?.(alias, false, true, r.error); else ls(pathRef.current); return }
    const u = undoOf?.(r); if (u) pushUndo(u)
    setInfo(done(r)); await ls(pathRef.current)
  }
  const doUndo = async () => {
    const l = UNDO[alias]; const u = l?.pop()
    if (!u || opBusy) return
    setUndoVer((v) => v + 1)
    setOpBusy(true); setInfo(''); setDest('')
    const r = await u.run()
    setOpBusy(false)
    setInfo(r.ok ? `已撤销：${u.label}` : `撤销没成功：${r.error || ''}`)
    await ls(pathRef.current)
  }
  const doCopy = (cut: boolean) => {
    const n = selNames(); if (!n.length) return
    CLIP = { alias, dir: path, names: n, cut }; setClipVer((v) => v + 1)
    setInfo(`已${cut ? '剪切' : '复制'} ${n.length} 项，到目标文件夹里右键“粘贴”。`)
  }
  const doPaste = () => {
    const c = CLIP; if (!c || !path) return
    if (c.alias !== alias) return setInfo('暂不支持跨主机粘贴，请先下载再上传。')
    const dir = path
    op(() => (c.cut ? api.ssh_mv(alias, c.dir, c.names, path) : api.ssh_cp(alias, c.dir, c.names, path)), (r) => { if (c.cut) { CLIP = null; setClipVer((v) => v + 1) } return `已${c.cut ? '移动' : '复制'} ${r.count ?? c.names.length} 项。` },
      (r) => c.cut
        ? (r.pairs?.length ? { label: `移动 ${r.pairs.length} 项`, run: () => api.ssh_mv_paths(alias, r.pairs.map(([a, b]: string[]) => [b, a])) } : null)
        : (r.created?.length ? { label: `复制 ${r.created.length} 项`, run: () => api.ssh_rm_paths(alias, r.created) } : null))
    void dir
  }
  // 删除：100MB 以内悄悄移进对方的垃圾目录（可撤销）；超过的弹窗确认后永久删除
  const doTrash = async (n: string[]) => {
    if (!n.length || opBusy) return
    setOpBusy(true); setInfo(''); setDest('')
    const r = await api.ssh_trash(alias, path, n)
    setOpBusy(false)
    if (!r.ok) { setInfo(r.error || '操作失败。'); if (r.conn) onResult?.(alias, false, true, r.error); else ls(pathRef.current); return }
    if (r.big) { setDelAsk(n); return }
    if (r.pairs?.length) pushUndo({ label: `删除 ${r.pairs.length} 项`, run: () => api.ssh_restore(alias, r.pairs) })
    setInfo(`已删除 ${r.count ?? n.length} 项。`); await ls(pathRef.current)
  }
  const doDelete = (n: string[]) => { setDelAsk(null); op(() => api.ssh_rm(alias, path, n), (r) => `已删除 ${r.count ?? n.length} 项。`) }
  const doRename = () => {
    const r = renaming; setRenaming(null)
    if (!r || !r.text.trim() || r.text.trim() === r.old) return
    const dir = path, from = r.old, to = r.text.trim()
    op(() => api.ssh_rename(alias, dir, from, to), () => '已重命名。', () => ({ label: `重命名“${from}”`, run: () => api.ssh_rename(alias, dir, to, from) }))
  }
  const moveInto = (n: string[], folder: string) => op(() => api.ssh_mv(alias, path, n, joinPath(path, folder)), (r) => `已把 ${r.count ?? n.length} 项移到“${folder}”里。`,
    (r) => (r.pairs?.length ? { label: `移动 ${r.pairs.length} 项`, run: () => api.ssh_mv_paths(alias, r.pairs.map(([a, b]: string[]) => [b, a])) } : null))
  const askRename = () => { const n = selNames(); if (n.length === 1) setRenaming({ old: n[0], text: n[0] }) }
  // 压缩 / 解压：都在对方机器上做（不经过本机）；解压默认进同名新文件夹，不覆盖任何东西
  const doExtract = (here: boolean) => {
    const n = selNames(); if (!n.length) return
    const dir = path
    op(() => api.ssh_extract(alias, dir, n, here), (r) => (here ? `已解压 ${n.length} 个压缩包到当前文件夹（同名文件已跳过）。` : r.created?.length === 1 ? `已解压到“${r.created[0].split('/').pop()}”。` : `已解压 ${n.length} 个压缩包，每个都在自己的同名文件夹里。`),
      (r) => (r.created?.length ? { label: `解压 ${n.length} 个压缩包`, run: () => api.ssh_rm_paths(alias, r.created) } : null), '正在解压…')
  }
  const doArchive = (kind: 'zip' | 'tgz') => {
    const n = selNames(); if (!n.length) return
    const dir = path
    op(() => api.ssh_archive(alias, dir, n, kind), (r) => `已压缩为“${r.created?.[0]?.split('/').pop()}”。`,
      (r) => (r.created?.length ? { label: '压缩', run: () => api.ssh_rm_paths(alias, r.created) } : null), '正在压缩…')
  }

  const rowClick = (ev: React.MouseEvent, n: string) => {
    if (suppress.current) return
    if (ev.ctrlKey || ev.metaKey) { const s = new Set(sel); s.has(n) ? s.delete(n) : s.add(n); setSel(s) }
    else if (ev.shiftKey && last) {
      const a = ents.findIndex((e) => e.name === last), b = ents.findIndex((e) => e.name === n)
      if (a >= 0 && b >= 0) setSel(new Set(ents.slice(Math.min(a, b), Math.max(a, b) + 1).map((e) => e.name)))
    } else setSel(new Set([n]))
    setLast(n)
  }
  const toggle = (n: string) => { const s = new Set(sel); s.has(n) ? s.delete(n) : s.add(n); setSel(s); setLast(n) }

  // 鼠标左键：在名字上按住拖 = 拖动所选（落在文件夹上就塞进去）；在别处（空白、大小、时间）按住拖 = 框选
  const onDown = (ev: React.MouseEvent) => {
    if (ev.button !== 0 || opBusy || !box.current) return
    const t = ev.target as HTMLElement
    if (t.closest('input,button,.MuiCheckbox-root,.MuiAlert-root')) return
    const cr0 = box.current.getBoundingClientRect()
    if (ev.clientX - cr0.left > box.current.clientWidth) return            // 点在滚动条上
    ev.preventDefault(); box.current.focus()
    const nmEl = t.closest('[data-nm]') as HTMLElement | null
    const x0 = ev.clientX, y0 = ev.clientY
    const additive = ev.ctrlKey || ev.metaKey || ev.shiftKey
    const base = new Set(selRef.current)
    const dragNames = nmEl ? (base.has(nmEl.dataset.nm!) ? [...base] : [nmEl.dataset.nm!]) : []
    let mode: 'none' | 'band' | 'drag' = 'none'
    let overNow: string | null = null
    const move = (e: MouseEvent) => {
      if (mode === 'none') {
        if (Math.abs(e.clientX - x0) + Math.abs(e.clientY - y0) < 5) return
        mode = nmEl ? 'drag' : 'band'
        if (nmEl && !base.has(nmEl.dataset.nm!)) setSel(new Set(dragNames))
      }
      const b = box.current; if (!b) return
      const r = b.getBoundingClientRect()
      if (e.clientY > r.bottom - 22) b.scrollTop += 14; else if (e.clientY < r.top + 22) b.scrollTop -= 14      // 靠边自动滚动
      if (mode === 'band') {
        setBand({ x0, y0, x1: e.clientX, y1: e.clientY })
        const lo = Math.min(y0, e.clientY), hi = Math.max(y0, e.clientY)
        const hit = new Set<string>(additive ? base : [])
        b.querySelectorAll<HTMLElement>('[data-row]').forEach((el) => { const q = el.getBoundingClientRect(); if (q.bottom >= lo && q.top <= hi) hit.add(el.dataset.row!) })
        setSel(hit)
      } else {
        const el = (document.elementFromPoint(e.clientX, e.clientY) as HTMLElement | null)?.closest('[data-row]') as HTMLElement | null
        overNow = el && el.dataset.dir === '1' && !dragNames.includes(el.dataset.row!) ? el.dataset.row! : null
        setDrag({ names: dragNames, x: e.clientX, y: e.clientY, over: overNow })
      }
    }
    const up = () => {
      window.removeEventListener('mousemove', move)
      setBand(null); setDrag(null)
      if (mode !== 'none') { suppress.current = true; setTimeout(() => { suppress.current = false }, 0) }
      if (mode === 'drag' && overNow) moveInto(dragNames, overNow)
      else if (mode === 'none' && !nmEl && !additive) { setSel(new Set()); setLast(null) }
    }
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup', up, { once: true })
  }
  const onCtx = (ev: React.MouseEvent) => {
    ev.preventDefault()
    if (opBusy) return
    const row = ((ev.target as HTMLElement).closest('[data-row]') as HTMLElement | null)?.dataset.row ?? null
    if (row && !sel.has(row)) { setSel(new Set([row])); setLast(row) }
    if (!row) setSel(new Set())
    setMenu({ x: ev.clientX, y: ev.clientY })
  }
  const onKey = (ev: React.KeyboardEvent) => {
    if (opBusy) return
    const c = ev.ctrlKey || ev.metaKey, k = ev.key.toLowerCase()
    if (c && k === 'a') { ev.preventDefault(); setSel(new Set(ents.map((e) => e.name))) }
    else if (c && k === 'c') { ev.preventDefault(); doCopy(false) }
    else if (c && k === 'x') { ev.preventDefault(); doCopy(true) }
    else if (c && k === 'v') { ev.preventDefault(); doPaste() }
    else if (c && k === 'z') { ev.preventDefault(); doUndo() }
    else if (ev.key === 'Delete' && sel.size) { ev.preventDefault(); doTrash(selNames()) }
    else if (ev.key === 'F2') { ev.preventDefault(); askRename() }
    else if (ev.key === 'Escape') setSel(new Set())
  }

  const busy = !!prog || opBusy
  const undoTop = (UNDO[alias] || [])[(UNDO[alias] || []).length - 1]
  const nSel = sel.size
  const one = nSel === 1 ? ents.find((e) => sel.has(e.name)) : null
  const allArc = nSel > 0 && ents.filter((e) => sel.has(e.name)).every((e) => !e.dir && ARC_RE.test(e.name))
  const act = (f: () => void) => () => { setMenu(null); f() }
  const cr = box.current?.getBoundingClientRect()
  const cb = band && cr ? { l: Math.max(cr.left, Math.min(band.x0, band.x1)), t: Math.max(cr.top, Math.min(band.y0, band.y1)), r: Math.min(cr.right, Math.max(band.x0, band.x1)), b: Math.min(cr.bottom, Math.max(band.y0, band.y1)) } : null
  const hint = { ml: 3 }

  return (
    <Box sx={{ display: active ? 'flex' : 'none', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 1 }}>
        <Tooltip title="上一级"><span><IconButton size="small" disabled={!path || path === '/'} onClick={() => ls(parentOf(path))}><ArrowUpwardRounded fontSize="small" /></IconButton></span></Tooltip>
        <Tooltip title="刷新"><IconButton size="small" onClick={() => ls(path)}><RefreshRounded fontSize="small" /></IconButton></Tooltip>
        <TextField size="small" fullWidth value={pathText} onChange={(e) => setPathText(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && ls(pathText)}
          sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2, fontFamily: 'Menlo, Monaco, Consolas, monospace', fontSize: 13 } }} />
        <Tooltip title="新建文件夹"><IconButton size="small" onClick={() => setMk('')}><CreateNewFolderOutlined fontSize="small" /></IconButton></Tooltip>
        <Tooltip title={undoTop ? `撤销：${undoTop.label}（Ctrl+Z）` : '撤销（Ctrl+Z）'}><span><IconButton size="small" disabled={!undoTop || busy} onClick={doUndo}><UndoRounded fontSize="small" /></IconButton></span></Tooltip>
      </Box>
      {mk !== null && (
        <Box sx={{ display: 'flex', gap: 1, mb: 1 }}>
          <TextField size="small" autoFocus placeholder="文件夹名" value={mk} onChange={(e) => setMk(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') doMk(); if (e.key === 'Escape') setMk(null) }} sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 } }} />
          <Button size="small" variant="contained" sx={rounded} onClick={doMk}>新建</Button><Button size="small" onClick={() => setMk(null)}>取消</Button>
        </Box>
      )}
      <Box ref={box} tabIndex={0} onMouseDown={onDown} onContextMenu={onCtx} onKeyDown={onKey}
        sx={{ flex: 1, minHeight: 0, overflow: 'auto', border: 1, borderColor: 'divider', borderRadius: 2, outline: 'none', userSelect: 'none', position: 'relative' }}>
        {err && !loading && <Alert severity="info" sx={{ m: 1, borderRadius: 2 }}>{softMsg(err)}</Alert>}
        {(loading || opBusy) && (
          sftpProg ? (
            <Box sx={{ px: 2, py: 2, display: 'flex', flexDirection: 'column', gap: 0.8 }}>
              <LinearProgress variant={sftpProg.pct ? 'determinate' : 'indeterminate'} value={sftpProg.pct} sx={{ borderRadius: 1, height: 5 }} />
              <Typography variant="caption" color="text.secondary" sx={{ textAlign: 'center' }}>{sftpProg.text}{sftpProg.pct ? ` ${sftpProg.pct}%` : ''}</Typography>
            </Box>
          ) : <LinearProgress />
        )}
        {!err && !loading && ents.length === 0 && <Typography variant="body2" color="text.secondary" sx={{ textAlign: 'center', py: 4 }}>空文件夹</Typography>}
        {ents.map((e) => {
          const over = drag?.over === e.name
          const cutting = !!CLIP?.cut && CLIP.alias === alias && CLIP.dir === path && CLIP.names.includes(e.name)
          return (
            <Box key={e.name} data-row={e.name} data-dir={e.dir ? '1' : '0'} onDoubleClick={() => e.dir && ls(joinPath(path, e.name))} onClick={(ev) => rowClick(ev, e.name)}
              sx={{ display: 'grid', gridTemplateColumns: '34px 26px minmax(0,1fr) 90px 120px', alignItems: 'center', px: 0.5, py: 0.2, cursor: 'default', bgcolor: over ? 'primary.main' : sel.has(e.name) ? 'action.selected' : 'transparent', color: over ? 'primary.contrastText' : 'inherit', opacity: cutting ? 0.5 : 1, '&:hover': { bgcolor: over ? 'primary.main' : sel.has(e.name) ? 'action.selected' : 'action.hover' } }}>
              <Checkbox size="small" checked={sel.has(e.name)} onClick={(ev) => ev.stopPropagation()} onChange={() => toggle(e.name)} sx={{ p: 0.5 }} />
              <Box data-nm={e.name} sx={{ display: 'flex', alignItems: 'center' }}>{e.dir ? <FolderRounded fontSize="small" color={over ? 'inherit' : 'primary'} /> : <InsertDriveFileOutlined fontSize="small" sx={{ color: over ? 'inherit' : 'text.secondary' }} />}</Box>
              <Box sx={{ minWidth: 0, display: 'flex' }}><Typography data-nm={e.name} noWrap sx={{ fontSize: 13.5, maxWidth: '100%' }}>{e.name}</Typography></Box>
              <Typography variant="caption" color={over ? 'inherit' : 'text.secondary'} sx={{ textAlign: 'right', pr: 1.5 }}>{e.dir ? '' : human(e.size)}</Typography>
              <Typography variant="caption" color={over ? 'inherit' : 'text.secondary'}>{fmtDate(e.mtime)}</Typography>
            </Box>
          )
        })}
      </Box>
      {cb && <Box sx={{ position: 'fixed', left: cb.l, top: cb.t, width: cb.r - cb.l, height: cb.b - cb.t, border: 1, borderColor: 'primary.main', bgcolor: 'rgba(25,118,210,0.14)', pointerEvents: 'none', zIndex: 1300 }} />}
      {drag && <Box sx={{ position: 'fixed', left: drag.x + 14, top: drag.y + 14, px: 1.2, py: 0.4, borderRadius: 1.5, bgcolor: 'primary.main', color: 'primary.contrastText', fontSize: 12.5, fontWeight: 700, pointerEvents: 'none', zIndex: 1400, boxShadow: 3 }}>{drag.names.length === 1 ? drag.names[0] : `${drag.names.length} 项`}{drag.over ? ` → ${drag.over}` : ''}</Box>}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 1.2, flexWrap: 'wrap' }}>
        <Button variant="contained" size="small" startIcon={<UploadFileOutlined />} sx={rounded} disabled={busy || !path} onClick={pickUp}>上传文件</Button>
        <Button variant="outlined" size="small" startIcon={<DriveFolderUploadOutlined />} sx={rounded} disabled={busy || !path} onClick={pickUpDir}>上传文件夹</Button>
        <Typography variant="caption" color="text.secondary" sx={{ ml: 'auto' }}>拖动框选 · 右键更多操作 · 把文件拖进窗口也能上传到这个目录</Typography>
      </Box>
      {prog && (
        <Box sx={{ mt: 1 }}>
          <LinearProgress variant="determinate" value={prog.total ? Math.min(100, (prog.sent / prog.total) * 100) : 0} sx={{ height: 6, borderRadius: 3 }} />
          <Box sx={{ display: 'flex', alignItems: 'center', mt: 0.5 }}>
            <Typography variant="caption" color="text.secondary" noWrap sx={{ flex: 1 }}>{prog.kind === 'up' ? '上传' : '下载'} {human(prog.sent)} / {human(prog.total)}{prog.speed ? ` · ${human(prog.speed)}/s` : ''}{prog.file ? ` · ${prog.file}` : ''}</Typography>
            <Button size="small" color="error" onClick={() => api.ssh_cancel()}>取消</Button>
          </Box>
        </Box>
      )}
      {info && !prog && <Typography variant="caption" color={info.startsWith('已') && !info.includes('取消') ? 'success.main' : 'text.secondary'} sx={{ mt: 1, userSelect: 'text' }}>{info}{dest && <Button size="small" sx={{ ml: 1, py: 0, minWidth: 0 }} onClick={() => api.open_path(dest)}>打开下载位置</Button>}</Typography>}

      <Menu open={!!menu} onClose={() => setMenu(null)} anchorReference="anchorPosition" anchorPosition={menu ? { top: menu.y, left: menu.x } : undefined}
        slotProps={{ paper: { sx: { borderRadius: 2, minWidth: 200 } } }} onContextMenu={(e) => { e.preventDefault(); setMenu(null) }}>
        {one?.dir && <MenuItem onClick={act(() => ls(joinPath(path, one.name)))}><ListItemIcon><FolderOpenOutlined fontSize="small" /></ListItemIcon><ListItemText>打开</ListItemText></MenuItem>}
        {nSel > 0 && <MenuItem disabled={busy} onClick={act(download)}><ListItemIcon><DownloadOutlined fontSize="small" /></ListItemIcon><ListItemText>下载{nSel > 1 ? `所选（${nSel}）` : ''}</ListItemText></MenuItem>}
        {allArc && <MenuItem disabled={busy} onClick={act(() => doExtract(false))}><ListItemIcon><UnarchiveOutlined fontSize="small" /></ListItemIcon><ListItemText>解压到{nSel === 1 ? `“${arcStem(selNames()[0])}”文件夹` : '各自的文件夹'}</ListItemText></MenuItem>}
        {allArc && <MenuItem disabled={busy} onClick={act(() => doExtract(true))}><ListItemIcon><UnarchiveOutlined fontSize="small" /></ListItemIcon><ListItemText>解压到当前文件夹</ListItemText></MenuItem>}
        {nSel > 0 && <MenuItem disabled={busy} onClick={act(() => doArchive('zip'))}><ListItemIcon><FolderZipOutlined fontSize="small" /></ListItemIcon><ListItemText>压缩为 ZIP</ListItemText></MenuItem>}
        {nSel > 0 && <MenuItem disabled={busy} onClick={act(() => doArchive('tgz'))}><ListItemIcon><FolderZipOutlined fontSize="small" /></ListItemIcon><ListItemText>压缩为 TAR.GZ</ListItemText></MenuItem>}
        {nSel > 0 && <Divider />}
        {nSel > 0 && <MenuItem disabled={busy} onClick={act(() => doCopy(false))}><ListItemIcon><ContentCopyOutlined fontSize="small" /></ListItemIcon><ListItemText>复制</ListItemText><Typography variant="caption" color="text.secondary" sx={hint}>Ctrl+C</Typography></MenuItem>}
        {nSel > 0 && <MenuItem disabled={busy} onClick={act(() => doCopy(true))}><ListItemIcon><ContentCutOutlined fontSize="small" /></ListItemIcon><ListItemText>剪切</ListItemText><Typography variant="caption" color="text.secondary" sx={hint}>Ctrl+X</Typography></MenuItem>}
        <MenuItem disabled={busy || !CLIP || !path} onClick={act(doPaste)}><ListItemIcon><ContentPasteOutlined fontSize="small" /></ListItemIcon><ListItemText>粘贴{CLIP ? `（${CLIP.names.length} 项）` : ''}</ListItemText><Typography variant="caption" color="text.secondary" sx={hint}>Ctrl+V</Typography></MenuItem>
        {nSel === 1 && <MenuItem disabled={busy} onClick={act(askRename)}><ListItemIcon><DriveFileRenameOutline fontSize="small" /></ListItemIcon><ListItemText>重命名</ListItemText><Typography variant="caption" color="text.secondary" sx={hint}>F2</Typography></MenuItem>}
        {nSel > 0 && <MenuItem disabled={busy} onClick={act(() => doTrash(selNames()))} sx={{ color: 'error.main' }}><ListItemIcon><DeleteOutline fontSize="small" color="error" /></ListItemIcon><ListItemText>删除{nSel > 1 ? `（${nSel}）` : ''}</ListItemText><Typography variant="caption" color="text.secondary" sx={hint}>Del</Typography></MenuItem>}
        <Divider />
        <MenuItem disabled={busy || !undoTop} onClick={act(doUndo)}><ListItemIcon><UndoRounded fontSize="small" /></ListItemIcon><ListItemText>撤销{undoTop ? `：${undoTop.label}` : ''}</ListItemText><Typography variant="caption" color="text.secondary" sx={hint}>Ctrl+Z</Typography></MenuItem>
        <MenuItem disabled={!path} onClick={act(() => setMk(''))}><ListItemIcon><CreateNewFolderOutlined fontSize="small" /></ListItemIcon><ListItemText>新建文件夹</ListItemText></MenuItem>
        {nSel === 0 && <MenuItem disabled={busy || !path} onClick={act(pickUp)}><ListItemIcon><UploadFileOutlined fontSize="small" /></ListItemIcon><ListItemText>上传文件</ListItemText></MenuItem>}
        {nSel === 0 && <MenuItem disabled={busy || !path} onClick={act(pickUpDir)}><ListItemIcon><DriveFolderUploadOutlined fontSize="small" /></ListItemIcon><ListItemText>上传文件夹</ListItemText></MenuItem>}
        <MenuItem onClick={act(() => ls(path))}><ListItemIcon><RefreshRounded fontSize="small" /></ListItemIcon><ListItemText>刷新</ListItemText></MenuItem>
      </Menu>
      <Dialog open={!!renaming} onClose={() => setRenaming(null)} PaperProps={{ sx: { borderRadius: 3, width: 400 } }}>
        <DialogTitle sx={{ fontWeight: 700 }}>重命名</DialogTitle>
        <DialogContent><TextField autoFocus fullWidth size="small" sx={{ mt: 0.5, '& .MuiOutlinedInput-root': { borderRadius: 2 } }} value={renaming?.text || ''} onChange={(e) => setRenaming((r) => r && { ...r, text: e.target.value })}
          onFocus={(e) => { const v = e.target.value, i = v.lastIndexOf('.'); e.target.setSelectionRange(0, i > 0 ? i : v.length) }} onKeyDown={(e) => { if (e.key === 'Enter') doRename() }} /></DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}><Button onClick={() => setRenaming(null)} sx={rounded}>取消</Button><Button variant="contained" sx={rounded} onClick={doRename}>确定</Button></DialogActions>
      </Dialog>
      <Dialog open={!!delAsk} onClose={() => setDelAsk(null)} PaperProps={{ sx: { borderRadius: 3, width: 420 } }}>
        <DialogTitle sx={{ fontWeight: 700 }}>删除大文件{delAsk && delAsk.length > 1 ? `（${delAsk.length} 项）` : ''}？</DialogTitle>
        <DialogContent><Typography sx={{ lineHeight: 1.8, wordBreak: 'break-all' }}>{delAsk && delAsk.length === 1 ? `“${delAsk[0]}”` : '所选内容'}超过 100MB，删除后<b>无法恢复</b>。</Typography></DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}><Button onClick={() => setDelAsk(null)} sx={rounded}>取消</Button><Button color="error" variant="contained" sx={rounded} onClick={() => delAsk && doDelete(delAsk)}>删除</Button></DialogActions>
      </Dialog>
    </Box>
  )
}

// ----------------------------------------------------------------------------------- 内嵌命令行（一台主机可以开多个会话）
// 终端配色：跟着界面主题走（亮色主题用白底，深色主题用深底）
const TERM_THEME = {
  // 深色：底色用界面面板色 #282A36（和编辑器一致，不再接近纯黑），16 色用 Dracula 的配色（它的底色就是 #282A36，彩色在这个底上最舒服）
  dark: {
    background: '#282A36', foreground: '#f2f2f0', cursor: '#9fc3ff', cursorAccent: '#282A36', selectionBackground: '#44475a',
    black: '#3b3e50', red: '#ff6e6e', green: '#5af78e', yellow: '#f4f99d', blue: '#8fb4ff', magenta: '#ff92d0', cyan: '#9aedfe', white: '#d8dae6',
    brightBlack: '#6c7189', brightRed: '#ff8a8a', brightGreen: '#80ffa8', brightYellow: '#fbfdb4', brightBlue: '#b3ccff', brightMagenta: '#ffb0de', brightCyan: '#b9f3ff', brightWhite: '#ffffff',
  },
  light: {
    background: '#ffffff', foreground: '#1f2328', cursor: '#0969da', cursorAccent: '#ffffff', selectionBackground: '#b6d4fe',
    black: '#24292f', red: '#cf222e', green: '#116329', yellow: '#7d4e00', blue: '#0969da', magenta: '#8250df', cyan: '#1b7c83', white: '#6e7781',
    brightBlack: '#57606a', brightRed: '#a40e26', brightGreen: '#1a7f37', brightYellow: '#9a6700', brightBlue: '#218bff', brightMagenta: '#a475f9', brightCyan: '#3192aa', brightWhite: '#8c959f',
  },
}

function TermSession({ alias, visible, onResult, initCd }: { alias: string; visible: boolean; onResult?: PaneResult; initCd?: string }) {
  const box = useRef<HTMLDivElement>(null)
  const S = useRef<{ term?: Terminal; fit?: FitAddon; id: string | null; buf: { id: string; data: string }[]; alive: boolean; started: boolean; lastCols: number; lastRows: number; retry?: { n: number; until: number; timer?: number } }>({ id: null, buf: [], alive: true, started: false, lastCols: 0, lastRows: 0 })
  const [status, setStatus] = useState<'connecting' | 'on' | 'closed' | 'retry'>('connecting')
  const [msg, setMsg] = useState('')
  const termDark = useTheme().palette.mode === 'dark'
  const darkRef = useRef(termDark)

  const stopRetry = () => { const s = S.current; if (s.retry?.timer) clearTimeout(s.retry.timer); s.retry = undefined }
  // 连接断了（对方重启、网络断）自动重连：间隔 1、2、3、5 秒…，最多试 5 分钟；shell 自己退出（敲 exit）不重连
  const autoRetry = () => {
    const s = S.current
    if (!s.alive) return
    const r = s.retry || (s.retry = { n: 0, until: Date.now() + 5 * 60_000 })
    if (Date.now() > r.until) { stopRetry(); setStatus('closed'); s.term?.write('\x1b[90m[重连超过 5 分钟没成功，已停止]\x1b[0m\r\n'); return }
    const wait = [1000, 2000, 3000][r.n] ?? 5000
    r.n++; setStatus('retry'); setMsg(`第 ${r.n} 次重连`)
    r.timer = window.setTimeout(() => { if (S.current.alive && S.current.retry === r) connect(true) }, wait)
  }
  const connect = async (auto = false) => {
    const s = S.current; const term = s.term!
    if (!term) return
    s.started = true
    if (!auto) stopRetry()
    setStatus(auto ? 'retry' : 'connecting'); if (!auto) setMsg('')
    if (box.current && box.current.offsetParent) { try { s.fit?.fit() } catch { /* */ } }
    s.lastCols = term.cols; s.lastRows = term.rows
    const r = await api.term_open(alias, term.cols, term.rows)
    if (!s.alive) { if (r.ok) api.term_close(r.id); return }
    onResult?.(alias, !!r.ok, !!r.conn, r.error)
    if (!r.ok) {
      if (auto && s.retry) { autoRetry(); return }
      setStatus('closed'); setMsg(r.error || '连接失败'); return
    }
    if (auto) term.write('\x1b[32m[已重新连接]\x1b[0m\r\n')
    stopRetry(); s.id = r.id; setStatus('on')
    s.buf.filter((x) => x.id === r.id).forEach((x) => term.write(x.data)); s.buf = []
    if (initCd && !/^\/[A-Za-z]:/.test(initCd)) { const dir = initCd; api.term_input(r.id, "cd '" + dir.replace(/'/g, "'\\''") + "' && clear\n") }      // 从文件树“在此打开终端”来的：进到那个目录（Windows 主机暂不处理）
    term.focus()
  }
  useEffect(() => {
    const term = new Terminal({
      fontFamily: 'Menlo, Monaco, "SF Mono", Consolas, "Cascadia Mono", "PingFang SC", "Microsoft YaHei UI", monospace', fontSize: 13.5, cursorBlink: true, scrollback: 5000, allowProposedApi: true,
      theme: TERM_THEME[darkRef.current ? 'dark' : 'light'],
    })
    const fit = new FitAddon(); term.loadAddon(fit); term.open(box.current!)
    S.current.term = term; S.current.fit = fit; S.current.started = false; S.current.lastCols = 0; S.current.lastRows = 0
    term.onData((d) => { if (S.current.id) api.term_input(S.current.id, d) })
    term.onResize(({ cols, rows }) => {
      const s = S.current
      if (!s.id || (cols === s.lastCols && rows === s.lastRows)) return
      s.lastCols = cols; s.lastRows = rows
      api.term_resize(s.id, cols, rows)
    })
    term.attachCustomKeyEventHandler((e) => {      // 选中文字时 Ctrl+C 是复制；Ctrl+Shift+C/V 也可用
      if (e.type === 'keydown' && e.ctrlKey && (e.key === 'c' || e.key === 'C') && (term.hasSelection() || e.shiftKey)) { navigator.clipboard?.writeText(term.getSelection()); return false }
      return true
    })
    const ro = new ResizeObserver(() => { if (box.current && box.current.offsetParent) { try { fit.fit() } catch { /* 隐藏时忽略 */ } } })
    ro.observe(box.current!)
    S.current.alive = true
    return () => { S.current.alive = false; S.current.started = false; stopRetry(); ro.disconnect(); if (S.current.id) api.term_close(S.current.id); S.current.id = null; term.dispose() }
  }, [alias])
  useEffect(() => { darkRef.current = termDark; if (S.current.term) S.current.term.options.theme = TERM_THEME[termDark ? 'dark' : 'light'] }, [termDark])      // 切换主题时终端跟着换
  useEffect(() => {
    if (!visible) return
    const t = window.setTimeout(() => {
      const s = S.current
      if (!s.alive) return
      if (box.current && box.current.offsetParent) { try { s.fit?.fit() } catch { /* */ } }
      if (!s.started) { void connect(); return }
      s.term?.focus()
    }, 30)
    return () => window.clearTimeout(t)
  }, [visible, alias])

  useEvent('term:data', (d: any) => { const s = S.current; if (s.id === d.id) s.term?.write(d.data); else if (!s.id) s.buf.push(d) })
  useEvent('term:close', (d: any) => {
    const s = S.current
    if (s.id !== d.id) return
    s.id = null
    if (!d.exited && s.alive) {          // 掉线：自动重连
      s.term?.write('\r\n\x1b[33m[连接断开，正在自动重连…]\x1b[0m\r\n')
      autoRetry(); return
    }
    setStatus('closed'); setMsg(d.reason || '')
    s.term?.write('\r\n\x1b[90m[连接已关闭]\x1b[0m\r\n')
  })

  return (
    <Box sx={{ position: 'absolute', inset: 0, display: visible ? 'flex' : 'none', flexDirection: 'column', minHeight: 0 }}>
      <Box sx={{ flex: 1, minHeight: 0, bgcolor: TERM_THEME[termDark ? 'dark' : 'light'].background, borderRadius: 2, p: 1, overflow: 'hidden', position: 'relative' }}>
        <div ref={box} style={{ width: '100%', height: '100%' }} />
        {status === 'connecting' && <Typography variant="caption" sx={{ position: 'absolute', top: 12, left: 16, color: termDark ? '#9aa0ad' : '#6e7781' }}>正在连接…</Typography>}
        {status === 'retry' && <Typography variant="caption" sx={{ position: 'absolute', top: 8, right: 14, px: 1, py: 0.25, borderRadius: 1, bgcolor: 'warning.main', color: 'warning.contrastText' }}>连接断开，自动重连中（{msg}）</Typography>}
      </Box>
      {status === 'closed' && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mt: 1 }}>
          <Button size="small" variant="contained" sx={rounded} onClick={() => connect()}>重新连接</Button>
          {msg && <Typography variant="caption" color="text.secondary" sx={{ userSelect: 'text' }}>{softMsg(msg)}</Typography>}
        </Box>
      )}
    </Box>
  )
}

const MAX_SESSIONS = 8
function TermPane({ alias, active, onResult, slot, onEmpty, tabsSlot, req }: { alias: string; active: boolean; onResult?: PaneResult; slot?: HTMLElement | null; onEmpty?: () => void; tabsSlot?: HTMLElement | null; req?: { dir: string; n: number } | null }) {
  const [list, setList] = useState<number[]>([1])
  const [cur, setCur] = useState(1)
  const next = useRef(2)
  const cds = useRef<Map<number, string>>(new Map())
  const lastReq = useRef(0)
  useEffect(() => {
    if (!req || req.n === lastReq.current) return
    lastReq.current = req.n
    if (list.length >= MAX_SESSIONS) return
    const k = next.current++; cds.current.set(k, req.dir); setList((l) => [...l, k]); setCur(k)
  }, [req])
  const add = () => { if (list.length >= MAX_SESSIONS) return; const k = next.current++; setList((l) => [...l, k]); setCur(k) }
  // 关掉最后一个会话 = 关掉终端并让上层把终端面板收起；再展开时自动开一个新会话
  const close = (k: number) => {
    const i = list.indexOf(k), n = list.filter((x) => x !== k)
    setList(n); if (cur === k && n.length) setCur(n[Math.max(0, i - 1)])
    if (!n.length) onEmpty?.()
  }
  useEffect(() => { if (active && !list.length) { const k = next.current++; setList([k]); setCur(k) } }, [active, list.length])
  const addBtn = <Tooltip title={list.length >= MAX_SESSIONS ? `最多 ${MAX_SESSIONS} 个会话` : '新建会话（再开一个命令行）'}><span><IconButton size="small" disabled={list.length >= MAX_SESSIONS} onClick={add}><AddRounded fontSize="small" /></IconButton></span></Tooltip>
  if (slot !== undefined) {
    // 新布局：“+”放在面板右上角，多个会话缩成右侧一列小图标（只有一个会话时不显示这一列）
    return (
      <Box sx={{ display: active ? 'flex' : 'none', height: '100%', minHeight: 0 }}>
        {slot && createPortal(<>
          {list.length > 1 && <Tooltip title="关闭当前会话"><IconButton size="small" onClick={() => close(cur)}><DeleteOutline fontSize="small" /></IconButton></Tooltip>}
          {addBtn}
        </>, slot)}
        <Box sx={{ flex: 1, minWidth: 0, minHeight: 0, position: 'relative' }}>
          {list.map((k) => <TermSession key={k} alias={alias} visible={active && k === cur} onResult={onResult} />)}
        </Box>
        {list.length > 1 && (
          <Box sx={{ flex: '0 0 32px', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 0.3, pt: 0.5, overflowY: 'auto' }}>
            {list.map((k) => (
              <Tooltip key={k} title={`会话 ${k}`} placement="left">
                <Box onClick={() => setCur(k)} onAuxClick={(e) => { if (e.button === 1) close(k) }}
                  sx={{ width: 26, height: 26, flexShrink: 0, borderRadius: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer', color: k === cur ? 'primary.main' : 'text.secondary',
                    bgcolor: k === cur ? 'action.selected' : 'transparent', '&:hover': { bgcolor: k === cur ? 'action.selected' : 'action.hover' } }}>
                  <TerminalOutlined sx={{ fontSize: 17 }} />
                </Box>
              </Tooltip>
            ))}
          </Box>
        )}
      </Box>
    )
  }
  // 新布局：“+”和“关闭当前会话”放在面板标题行右侧（portal），会话列表是终端右边的一列小图标（像 VS Code 的终端标签栏）
  const actions = (
    <>
      <Tooltip title="关闭当前会话"><IconButton size="small" onClick={() => close(cur)}><DeleteOutline fontSize="small" /></IconButton></Tooltip>
      {addBtn}
    </>
  )
  return (
    <Box sx={{ display: active ? 'flex' : 'none', height: '100%', minHeight: 0 }}>
      {tabsSlot && active && createPortal(actions, tabsSlot)}
      <Box sx={{ flex: 1, minWidth: 0, minHeight: 0, position: 'relative' }}>
        {list.map((k) => <TermSession key={k} alias={alias} visible={active && k === cur} onResult={onResult} initCd={cds.current.get(k)} />)}
      </Box>
      <Box sx={{ flex: '0 0 34px', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 0.3, pt: 0.6, overflowY: 'auto' }}>
        {!tabsSlot && actions}
        {list.map((k) => (
          <Tooltip key={k} title={`会话 ${k}`} placement="left">
            <Box onClick={() => setCur(k)} onAuxClick={(e) => { if (e.button === 1) close(k) }}
              sx={{ width: 28, height: 28, flexShrink: 0, borderRadius: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer', color: k === cur ? 'primary.main' : 'text.secondary',
                bgcolor: k === cur ? 'action.selected' : 'transparent', '&:hover': { bgcolor: k === cur ? 'action.selected' : 'action.hover' } }}>
              <TerminalOutlined sx={{ fontSize: 18 }} />
            </Box>
          </Tooltip>
        ))}
      </Box>
    </Box>
  )
}

// ----------------------------------------------------------------------------------- 共享设备
// 解析主控页输入：支持 `coderland -ssh 482910374`、`coderland -ssh 用户名`、纯用户 ID 或码境用户名
function parseShareTarget(text: string): string | null {
  const first = (text.split(/\r?\n/).map((s) => s.trim()).filter(Boolean)[0] || '').replace(/^(?:远控)?命令[:：\s]*/, '')
  if (!first) return null
  return parseCoderlandShare(first) || (/^[A-Za-z0-9][A-Za-z0-9._-]{1,31}$/.test(first) ? first : null)
}

// 共享图标右下角的人数角标：有人连着才显示
function PeopleBadge({ n, children }: { n: number; children: React.ReactNode }) {
  return <Badge badgeContent={n} color="success" invisible={!n} anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }} sx={{ '& .MuiBadge-badge': { minWidth: 15, height: 15, fontSize: 10, padding: '0 3px', right: -3, bottom: -3 } }}>{children}</Badge>
}

function ShareDialog({ open, st, hosts, onClose, onConnected }: { open: boolean; st: any; hosts: Host[]; onClose: () => void; onConnected: (h: Host, note: string, rdesk?: any) => void }) {
  const dark = useTheme().palette.mode === 'dark'
  // 上半区（本机被控）：设备 ID + 临时/长期密码下拉切换与独立设置弹窗
  const [pwView, setPwView] = useState<'temp' | 'perm'>('temp')
  const [pwAnchor, setPwAnchor] = useState<HTMLElement | null>(null)
  const [showHostPw, setShowHostPw] = useState(true)
  const [copiedKey, setCopiedKey] = useState<'' | 'id' | 'pw'>('')
  const copyTimerRef = useRef<number | null>(null)
  // 长期密码设置弹窗（类 ToDesk 设置安全密码）
  const [unDlgOpen, setUnDlgOpen] = useState(false)
  const [unPw1, setUnPw1] = useState('')
  const [unPw2, setUnPw2] = useState('')
  const [unShow1, setUnShow1] = useState(false)
  const [unShow2, setUnShow2] = useState(false)
  const [unBusy, setUnBusy] = useState(false)
  const [unErr, setUnErr] = useState('')
  const [macPerms, setMacPerms] = useState<{ supported: boolean; screen: boolean; accessibility: boolean } | null>(null)
  // 下半区（远程控制设备）：主控连接表单（不再区分 SSH 与桌面，连接后两者同时启动；密码放在等待授权弹窗里）
  const [inputId, setInputId] = useState('')
  const [waitTarget, setWaitTarget] = useState('')
  const [waitPhase, setWaitPhase] = useState<'idle' | 'waiting' | 'connecting'>('idle')
  const [waitEndedMsg, setWaitEndedMsg] = useState('')
  const [ctlPw, setCtlPw] = useState('')
  const [ctlPwShow, setCtlPwShow] = useState(false)
  const [pwBusy, setPwBusy] = useState(false)
  const [pwErr, setPwErr] = useState('')
  const [ctlProg, setCtlProg] = useState<{ pct: number; text: string } | null>(null)
  const [ctlErr, setCtlErr] = useState('')
  const [needLogin, setNeedLogin] = useState(false)
  const [loginBusy, setLoginBusy] = useState(false)
  const waitPhaseRef = useRef<'idle' | 'waiting' | 'connecting'>('idle'); waitPhaseRef.current = waitPhase
  const waitTargetRef = useRef(''); waitTargetRef.current = waitTarget
  const waitGenRef = useRef(0)
  const handledRef = useRef(false)
  const busy = waitPhase !== 'idle'

  const savedUnPw = String(st?.unattended_pw || '')
  const hasUnPw = !!st?.has_unattended_pw

  const copyText = (key: 'id' | 'pw', text: string) => {
    if (!text) return
    navigator.clipboard?.writeText(text).catch(() => {})
    setCopiedKey(key)
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current)
    copyTimerRef.current = window.setTimeout(() => { setCopiedKey(''); copyTimerRef.current = null }, 1500)
  }

  useEffect(() => {
    if (open) {
      api.rdesk_mac_perms?.().then((p: any) => { if (p && typeof p.supported === 'boolean') setMacPerms(p) }).catch(() => {})
    } else {
      if (waitPhaseRef.current === 'waiting' && waitTargetRef.current) {
        api.share_connect_cancel?.(waitTargetRef.current)?.catch?.(() => {})
      }
      waitGenRef.current += 1
      handledRef.current = false
      setPwAnchor(null); setUnDlgOpen(false); setUnPw1(''); setUnPw2(''); setUnShow1(false); setUnShow2(false); setUnErr('')
      setCopiedKey(''); setShowHostPw(true)
      setInputId(''); setWaitTarget(''); setWaitPhase('idle'); setWaitEndedMsg('')
      setCtlPw(''); setCtlPwShow(false); setPwBusy(false); setPwErr('')
      setCtlProg(null); setCtlErr(''); setNeedLogin(false); setLoginBusy(false)
    }
  }, [open])

  useEffect(() => {
    if (!hasUnPw && pwView === 'perm') setPwView('temp')
  }, [hasUnPw, pwView])

  useEffect(() => {
    if (!open || !ctlErr) return
    const m = ctlErr.match(/(\d+)\s*秒后再试/)
    if (!m) return
    const sec = parseInt(m[1], 10)
    if (!(sec > 0)) return
    const id = window.setTimeout(() => {
      if (sec <= 1) setCtlErr('')
      else setCtlErr(ctlErr.replace(/(\d+)(\s*秒后再试)/, `${sec - 1}$2`))
    }, 1000)
    return () => window.clearTimeout(id)
  }, [open, ctlErr])

  useEffect(() => {
    if (!open || !pwErr) return
    const m = pwErr.match(/(\d+)\s*秒后再试/)
    if (!m) return
    const sec = parseInt(m[1], 10)
    if (!(sec > 0)) return
    const id = window.setTimeout(() => {
      if (sec <= 1) setPwErr('')
      else setPwErr(pwErr.replace(/(\d+)(\s*秒后再试)/, `${sec - 1}$2`))
    }, 1000)
    return () => window.clearTimeout(id)
  }, [open, pwErr])

  const openUnDialog = () => {
    setPwAnchor(null)
    setUnPw1(savedUnPw || '')
    setUnPw2(savedUnPw || '')
    setUnShow1(false)
    setUnShow2(false)
    setUnErr('')
    setUnDlgOpen(true)
  }

  const submitUnattended = async () => {
    const p1 = unPw1.trim()
    const p2 = unPw2.trim()
    if (p1.length < 4) { setUnErr('长期密码至少需要 4 位字符。'); return }
    if (p1 !== p2) { setUnErr('两次输入的长期密码不一致。'); return }
    setUnBusy(true); setUnErr('')
    const r = await api.share_set_unattended_pw(p1)
    setUnBusy(false)
    if (r?.ok) {
      setUnDlgOpen(false)
      setPwView('perm')
      setShowHostPw(false)
    } else {
      setUnErr(r?.error || '保存长期密码失败')
    }
  }

  const clearUnattended = async () => {
    setPwAnchor(null)
    setUnBusy(true)
    const r = await api.share_set_unattended_pw('')
    setUnBusy(false)
    if (r?.ok) {
      setPwView('temp')
      setShowHostPw(true)
    }
  }

  const parsedTarget = parseShareTarget(inputId)
  const onIdChange = (e: any) => {
    const v = e.target.value
    setCtlErr(''); setNeedLogin(false)
    setInputId(v)
  }

  useEvent('ssh:sharestep', (d: any) => {
    if (!open || waitPhaseRef.current === 'idle' || !d?.step) return
    const s = String(d.step)
    if (s !== 'approve') setWaitPhase('connecting')
    const map: Record<string, { pct: number; text: string }> = {
      approve: { pct: 12, text: '正在等待对方点击「允许」…' },
      save: { pct: 28, text: '正在保存主机配置…' },
      key: { pct: 36, text: '正在配置 SSH 免密登录…' },
      key_login: { pct: 40, text: '正在登录对方并检测系统环境…' },
      key_write: { pct: 48, text: '正在写入免密公钥…' },
      key_verify: { pct: 54, text: '正在验证免密密钥…' },
      rdesk: { pct: 58, text: 'SSH 已就绪，正在启动远程桌面…' },
    }
    const next = map[s]
    if (next) setCtlProg(next)
  })
  useEvent('rdesk:progress', (d: any) => {
    if (!open || waitPhaseRef.current === 'idle') return
    if (d && !d.done && typeof d.pct === 'number') {
      const mapped = Math.min(99, 58 + Math.round(d.pct * 0.41))
      setCtlProg({ pct: mapped, text: d.text || '正在启动远程桌面…' })
    }
  })

  const finishConnected = (r: any) => {
    if (handledRef.current) return
    handledRef.current = true
    setWaitPhase('idle'); setWaitTarget(''); setWaitEndedMsg('')
    setPwBusy(false); setPwErr(''); setCtlPw(''); setCtlProg(null)
    let finalNote = r.note || ''
    const rd = r.rdesk ? { ...r.rdesk, temp_share: !!(r.rdesk.temp_share ?? r.temp_share), share_mode: r.rdesk.share_mode || r.share_mode } : undefined
    if (rd) {
      finalNote = rd.ok
        ? `已打开远程桌面（${rd.mode === 'lan' ? (rd.peer_ip ? `内网直连 · ${rd.peer_ip}` : '内网直连') : rd.mode === 'relay' ? '中转' : 'P2P 直连'}）`
        : `${finalNote ? finalNote + '；' : ''}远程桌面未打开：${rd.error || '未知错误'}`
    }
    onConnected(r.host, finalNote, rd)
    onClose()
  }

  const cancelWait = () => {
    if (waitPhaseRef.current === 'connecting') return
    const target = waitTargetRef.current
    waitGenRef.current += 1
    handledRef.current = false
    setWaitPhase('idle'); setWaitTarget(''); setWaitEndedMsg('')
    setPwBusy(false); setPwErr(''); setCtlPw(''); setCtlProg(null)
    if (target) api.share_connect_cancel?.(target)?.catch?.(() => {})
  }

  const startApprovalWait = async (targetCode: string, gen: number) => {
    const existingHost = hosts.find((h) => h.host === 'code.zuicat.cn' && h.port === 41764 && h.user.split('+')[0].toLowerCase() === targetCode.toLowerCase())
    const r = await api.rdesk_connect_share(targetCode, existingHost?.alias || '', '')
    if (gen !== waitGenRef.current || handledRef.current) return
    if (r?.cancelled) return
    if (!r?.ok) {
      if (r?.need_login) {
        setWaitPhase('idle'); setWaitTarget(''); setCtlProg(null)
        setNeedLogin(true); setCtlErr(r.error || '连接共享设备需要先登录码境账号。')
        return
      }
      const errMsg = String(r?.error || '对方未同意或暂未响应')
      if (errMsg.includes('限流') || errMsg.includes('秒后再试') || errMsg.includes('登录') || errMsg.includes('格式不对')) {
        setWaitPhase('idle'); setWaitTarget(''); setCtlProg(null)
        setCtlErr(errMsg)
        return
      }
      // 弹窗超时/被拒绝时保留等待弹窗，方便用户继续输入密码直连或重新发送申请
      setWaitEndedMsg(errMsg)
      return
    }
    finishConnected(r)
  }

  const doConnect = async () => {
    const targetCode = parseShareTarget(inputId)
    if (!targetCode) { setCtlErr('请输入对方的用户 ID 或码境用户名。'); return }
    const gen = ++waitGenRef.current
    handledRef.current = false
    setCtlErr(''); setNeedLogin(false); setPwErr(''); setWaitEndedMsg('')
    setCtlPw(''); setCtlPwShow(false); setPwBusy(false)
    setWaitTarget(targetCode)
    setWaitPhase('waiting')
    setCtlProg({ pct: 10, text: '正在等待对方点击「允许」…' })
    void startApprovalWait(targetCode, gen)
  }

  const retryApproval = () => {
    const targetCode = waitTargetRef.current
    if (!targetCode || waitPhaseRef.current !== 'waiting') return
    const gen = ++waitGenRef.current
    handledRef.current = false
    setWaitEndedMsg(''); setPwErr('')
    void startApprovalWait(targetCode, gen)
  }

  const submitConnectPassword = async () => {
    const targetCode = waitTargetRef.current
    const pw = ctlPw.trim()
    if (!targetCode || !pw || pwBusy || waitPhaseRef.current !== 'waiting') return
    const gen = waitGenRef.current
    setPwBusy(true); setPwErr('')
    const existingHost = hosts.find((h) => h.host === 'code.zuicat.cn' && h.port === 41764 && h.user.split('+')[0].toLowerCase() === targetCode.toLowerCase())
    const r = await api.rdesk_connect_share(targetCode, existingHost?.alias || '', pw)
    if (gen !== waitGenRef.current || handledRef.current) return
    setPwBusy(false)
    if (r?.cancelled) return
    if (!r?.ok) {
      if (r?.need_login) {
        setWaitPhase('idle'); setWaitTarget(''); setCtlProg(null)
        setNeedLogin(true); setCtlErr(r.error || '连接共享设备需要先登录码境账号。')
        return
      }
      setPwErr(r?.error || '密码不正确，请重试。')
      return
    }
    finishConnected(r)
  }
  const doConnectRef = useRef(doConnect); doConnectRef.current = doConnect
  const loginBusyRef = useRef(loginBusy); loginBusyRef.current = loginBusy
  useEvent('account:event', (r: any) => {
    if (!open || !loginBusyRef.current) return
    setLoginBusy(false)
    if (r?.state === 'ok') { setNeedLogin(false); setCtlErr(''); doConnectRef.current() }
    else if (r?.state && r.state !== 'pending') setCtlErr(r.error || '码境账号授权未完成，请重试。')
  })
  const startLogin = async () => {
    setLoginBusy(true); setCtlErr('')
    const r = await api.account_login()
    if (!r?.ok) { setLoginBusy(false); setCtlErr(r?.error || '发起码境账号登录失败。') }
  }

  const pub = st.public as { host: string; port: number; user: string; code?: string; username?: string } | undefined
  const uidCode = pub?.code || pub?.user || st.device_id || st.device_code || ''
  const tempPw: string = st.temp_pw || ''
  const activePw = pwView === 'perm' && hasUnPw ? savedUnPw : tempPw
  const displayPw = pwView === 'perm' && hasUnPw
    ? (showHostPw ? (savedUnPw || '已设置') : '••••••')
    : (showHostPw ? (tempPw || '------') : '••••••')

  return (
    <>
      <Dialog open={open} onClose={() => !busy && onClose()} PaperProps={{ sx: { borderRadius: 3, width: 520, maxWidth: 'calc(100vw - 32px)' } }}>
        <DialogTitle sx={{ fontWeight: 700, pb: 1, pt: 2, px: 2.5, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <span>共享设备</span>
            {st.on && <Box component="span" sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: 'success.main' }} />}
          </Box>
          <IconButton size="small" disabled={busy} onClick={onClose} sx={{ color: 'text.secondary' }}>
            <CloseRounded fontSize="small" />
          </IconButton>
        </DialogTitle>
        <DialogContent sx={{ pt: '4px !important', px: 2.5, pb: 2.6 }}>
          {/* 上半区：本机设备 ID 与临时/长期密码（类 ToDesk 合并双列卡片） */}
          <Box sx={(th) => ({
            display: 'grid',
            gridTemplateColumns: '1fr auto 1fr',
            alignItems: 'center',
            gap: 2,
            px: 2,
            py: 1.6,
            borderRadius: 2.5,
            bgcolor: alpha(th.palette.text.primary, dark ? 0.05 : 0.032),
            border: 1,
            borderColor: 'divider',
          })}>
            {/* 左列：本机设备 ID */}
            <Box sx={{ minWidth: 0 }}>
              <Typography sx={{ fontSize: 12, fontWeight: 600, color: 'text.secondary', mb: 0.6 }}>
                本机设备 ID
              </Typography>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.6 }}>
                <Typography sx={{
                  fontSize: 21, fontWeight: 800, letterSpacing: 0.8, lineHeight: 1.2,
                  fontFamily: 'Menlo, Monaco, Consolas, monospace', userSelect: 'all',
                  color: 'text.primary',
                }}>
                  {uidCode || '获取中…'}
                </Typography>
                {uidCode && (
                  <Tooltip title={copiedKey === 'id' ? '已复制' : '复制设备 ID'}>
                    <IconButton size="small" onClick={() => copyText('id', uidCode)} sx={{ color: copiedKey === 'id' ? 'success.main' : 'text.secondary' }}>
                      {copiedKey === 'id' ? <CheckRounded sx={{ fontSize: 17 }} /> : <ContentCopyOutlined sx={{ fontSize: 16 }} />}
                    </IconButton>
                  </Tooltip>
                )}
              </Box>
            </Box>

            <Divider orientation="vertical" flexItem sx={{ my: 0.3 }} />

            {/* 右列：密码模式下拉（临时密码 / 长期密码） */}
            <Box sx={{ minWidth: 0 }}>
              <Box
                onClick={(e) => setPwAnchor(e.currentTarget)}
                sx={{
                  display: 'inline-flex', alignItems: 'center', gap: 0.35, mb: 0.6,
                  cursor: 'pointer', userSelect: 'none', borderRadius: 1, px: 0.4, ml: -0.4,
                  color: 'text.secondary',
                  '&:hover': { bgcolor: 'action.hover', color: 'text.primary' },
                }}
              >
                <Typography sx={{ fontSize: 12, fontWeight: 600, color: 'inherit' }}>
                  {pwView === 'perm' && hasUnPw ? '长期密码' : '临时密码'}
                </Typography>
                {hasUnPw && (
                  <Box component="span" sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: 'success.main', ml: 0.2 }} />
                )}
                <KeyboardArrowDownRounded sx={{ fontSize: 16 }} />
              </Box>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.3 }}>
                <Typography noWrap sx={{
                  fontSize: 21, fontWeight: 800, letterSpacing: 0.8, lineHeight: 1.2,
                  fontFamily: 'Menlo, Monaco, Consolas, monospace',
                  userSelect: showHostPw && activePw ? 'all' : 'none',
                  color: 'text.primary', mr: 0.3, minWidth: 0,
                }}>
                  {displayPw}
                </Typography>
                <Tooltip title={showHostPw ? '隐藏密码' : '查看密码'}>
                  <IconButton size="small" onClick={() => setShowHostPw((v) => !v)} sx={{ color: 'text.secondary', p: 0.5 }}>
                    {showHostPw ? <VisibilityRounded sx={{ fontSize: 16 }} /> : <VisibilityOffRounded sx={{ fontSize: 16 }} />}
                  </IconButton>
                </Tooltip>
                {pwView === 'perm' && hasUnPw ? (
                  <Tooltip title="修改长期密码">
                    <IconButton size="small" onClick={openUnDialog} sx={{ color: 'text.secondary', p: 0.5 }}>
                      <EditOutlined sx={{ fontSize: 16 }} />
                    </IconButton>
                  </Tooltip>
                ) : (
                  <Tooltip title="刷新临时密码">
                    <IconButton size="small" onClick={() => api.share_reset_password()} sx={{ color: 'text.secondary', p: 0.5 }}>
                      <RefreshRounded sx={{ fontSize: 16 }} />
                    </IconButton>
                  </Tooltip>
                )}
                {activePw && (
                  <Tooltip title={copiedKey === 'pw' ? '已复制' : '复制密码'}>
                    <IconButton size="small" onClick={() => copyText('pw', activePw)} sx={{ color: copiedKey === 'pw' ? 'success.main' : 'text.secondary', p: 0.5 }}>
                      {copiedKey === 'pw' ? <CheckRounded sx={{ fontSize: 16 }} /> : <ContentCopyOutlined sx={{ fontSize: 15 }} />}
                    </IconButton>
                  </Tooltip>
                )}
              </Box>
            </Box>
          </Box>

          <Menu
            anchorEl={pwAnchor}
            open={!!pwAnchor}
            onClose={() => setPwAnchor(null)}
            PaperProps={{ sx: { borderRadius: 2, minWidth: 200 } }}
          >
            <MenuItem
              selected={pwView === 'temp'}
              onClick={() => { setPwView('temp'); setShowHostPw(true); setPwAnchor(null) }}
            >
              <ListItemIcon sx={{ minWidth: 28 }}>
                {pwView === 'temp' ? <CheckRounded fontSize="small" color="primary" /> : null}
              </ListItemIcon>
              <ListItemText
                primary="临时密码"
                secondary="每次连接结束自动更新"
                primaryTypographyProps={{ fontSize: 13.5, fontWeight: 600 }}
                secondaryTypographyProps={{ fontSize: 11.5 }}
              />
            </MenuItem>
            <MenuItem
              selected={pwView === 'perm' && hasUnPw}
              onClick={() => {
                if (hasUnPw) { setPwView('perm'); setShowHostPw(false); setPwAnchor(null) }
                else openUnDialog()
              }}
            >
              <ListItemIcon sx={{ minWidth: 28 }}>
                {pwView === 'perm' && hasUnPw ? <CheckRounded fontSize="small" color="primary" /> : <VpnKeyOutlined fontSize="small" />}
              </ListItemIcon>
              <ListItemText
                primary={hasUnPw ? '长期密码（已设置）' : '设置长期密码'}
                secondary="用于反复免确认直连"
                primaryTypographyProps={{ fontSize: 13.5, fontWeight: 600 }}
                secondaryTypographyProps={{ fontSize: 11.5 }}
              />
            </MenuItem>
            {hasUnPw && <Divider sx={{ my: 0.5 }} />}
            {hasUnPw && (
              <MenuItem onClick={openUnDialog}>
                <ListItemIcon sx={{ minWidth: 28 }}><EditOutlined fontSize="small" /></ListItemIcon>
                <ListItemText primary="修改长期密码" primaryTypographyProps={{ fontSize: 13 }} />
              </MenuItem>
            )}
            {hasUnPw && (
              <MenuItem onClick={clearUnattended} disabled={unBusy} sx={{ color: 'error.main' }}>
                <ListItemIcon sx={{ minWidth: 28, color: 'inherit' }}><DeleteOutline fontSize="small" /></ListItemIcon>
                <ListItemText primary="清除长期密码" primaryTypographyProps={{ fontSize: 13 }} />
              </MenuItem>
            )}
          </Menu>

          {!pub && st.tunnel_error && (
            <Typography variant="caption" color="warning.main" component="div" sx={{ mt: 0.7 }}>{st.tunnel_error}</Typography>
          )}
          {macPerms?.supported && (!macPerms.screen || !macPerms.accessibility) && (
            <Alert severity="warning" sx={{ borderRadius: 2, mt: 1, py: 0.4, '& .MuiAlert-message': { width: '100%' } }}>
              <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 0.6 }}>
                <Typography variant="caption" sx={{ flex: 1, minWidth: 160 }}>
                  macOS 远程桌面被控需授予{!macPerms.screen ? '「屏幕录制」' : ''}{!macPerms.screen && !macPerms.accessibility ? '和' : ''}{!macPerms.accessibility ? '「辅助功能」' : ''}权限
                </Typography>
                {!macPerms.screen && <Button size="small" color="inherit" sx={{ py: 0, fontWeight: 700 }} onClick={() => api.rdesk_open_mac_privacy('screen')}>屏幕录制</Button>}
                {!macPerms.accessibility && <Button size="small" color="inherit" sx={{ py: 0, fontWeight: 700 }} onClick={() => api.rdesk_open_mac_privacy('accessibility')}>辅助功能</Button>}
                <IconButton size="small" title="重新检测权限" onClick={() => api.rdesk_mac_perms().then((p: any) => p && setMacPerms(p))}><RefreshRounded sx={{ fontSize: 15 }} /></IconButton>
              </Box>
            </Alert>
          )}

          {/* 下半区：远程控制设备（单行输入 ID 点击连接，在等待授权弹窗中可输密码直连） */}
          <Box sx={{ mt: 2.2 }}>
            <Typography sx={{ fontSize: 14, fontWeight: 700, mb: 1 }}>远程控制设备</Typography>
            <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
              <TextField
                size="small"
                fullWidth
                placeholder="输入对方设备 ID 或码境用户名"
                value={inputId}
                onChange={onIdChange}
                disabled={busy || loginBusy}
                onKeyDown={(e) => { if (e.key === 'Enter' && !busy && !loginBusy && parsedTarget) doConnect() }}
                inputProps={{ spellCheck: false, style: { fontFamily: 'Menlo, Monaco, Consolas, monospace', fontSize: 13.5 } }}
                sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 } }}
              />
              <Button
                variant="contained"
                disabled={busy || loginBusy || !parsedTarget}
                onClick={doConnect}
                sx={{ ...rounded, height: 40, px: 2.8, whiteSpace: 'nowrap', flexShrink: 0, fontWeight: 700, textTransform: 'none' }}
              >
                连接
              </Button>
            </Box>
            {needLogin && (
              <Alert severity="warning" sx={{ borderRadius: 2, mt: 1.1 }} action={
                <Button size="small" color="inherit" disabled={loginBusy} onClick={startLogin} sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>
                  {loginBusy ? '等待授权…' : '去登录'}
                </Button>
              }>
                {loginBusy ? '请在浏览器完成码境账号授权…' : (ctlErr || '连接共享设备需要先登录码境账号。')}
              </Alert>
            )}
            {!needLogin && ctlErr && <Alert severity="error" sx={{ borderRadius: 2, mt: 1.1 }}>{ctlErr}</Alert>}
          </Box>
        </DialogContent>
      </Dialog>

      {/* 等待对方授权 / 输入密码直连弹窗 */}
      <Dialog
        open={waitPhase !== 'idle'}
        onClose={() => { if (waitPhase === 'waiting') cancelWait() }}
        PaperProps={{ sx: { borderRadius: 3, width: 410, maxWidth: 'calc(100vw - 32px)' } }}
      >
        <DialogTitle sx={{ fontWeight: 700, pb: 0.8, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <Typography noWrap sx={{ fontWeight: 700, fontSize: 17 }}>
            连接 {waitTarget}
          </Typography>
          <IconButton size="small" disabled={waitPhase === 'connecting'} onClick={cancelWait} sx={{ color: 'text.secondary' }}>
            <CloseRounded fontSize="small" />
          </IconButton>
        </DialogTitle>
        <DialogContent sx={{ pt: '6px !important', pb: 2.4 }}>
          {waitPhase === 'waiting' ? (
            <>
              <Box sx={(th) => ({
                display: 'flex', alignItems: 'center', gap: 1.3,
                px: 1.8, py: 1.5, borderRadius: 2,
                bgcolor: alpha(th.palette.primary.main, dark ? 0.1 : 0.06),
              })}>
                {!waitEndedMsg && <CircularProgress size={18} thickness={4.5} />}
                <Box sx={{ flex: 1, minWidth: 0 }}>
                  <Typography sx={{ fontSize: 13.5, fontWeight: 600, color: waitEndedMsg ? 'warning.main' : 'text.primary' }}>
                    {waitEndedMsg ? waitEndedMsg : '已发送连接申请，等待对方点击「允许」…'}
                  </Typography>
                </Box>
                {waitEndedMsg && (
                  <Button size="small" onClick={retryApproval} sx={{ ...rounded, flexShrink: 0, fontWeight: 600, textTransform: 'none' }}>
                    重新申请
                  </Button>
                )}
              </Box>

              <Divider sx={{ my: 2 }}>
                <Typography variant="caption" color="text.secondary">或输入密码直接连接</Typography>
              </Divider>

              <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
                <TextField
                  size="small"
                  fullWidth
                  autoFocus
                  placeholder="输入临时密码或长期密码"
                  type={ctlPwShow ? 'text' : 'password'}
                  autoComplete="new-password"
                  value={ctlPw}
                  onChange={(e) => { setCtlPw(e.target.value); setPwErr('') }}
                  disabled={pwBusy}
                  onKeyDown={(e) => { if (e.key === 'Enter' && !pwBusy && ctlPw.trim()) submitConnectPassword() }}
                  sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 }, '& input::-ms-reveal, & input::-ms-clear': { display: 'none' } }}
                  InputProps={{
                    endAdornment: (
                      <InputAdornment position="end">
                        <IconButton size="small" tabIndex={-1} title={ctlPwShow ? '隐藏密码' : '显示密码'} onClick={() => setCtlPwShow((s) => !s)} edge="end">
                          {ctlPwShow ? <VisibilityRounded sx={{ fontSize: 17 }} /> : <VisibilityOffRounded sx={{ fontSize: 17 }} />}
                        </IconButton>
                      </InputAdornment>
                    ),
                  }}
                />
                <Button
                  variant="contained"
                  disabled={pwBusy || !ctlPw.trim()}
                  onClick={submitConnectPassword}
                  sx={{ ...rounded, height: 40, px: 2, whiteSpace: 'nowrap', flexShrink: 0, fontWeight: 700, textTransform: 'none' }}
                >
                  {pwBusy ? '验证中…' : '密码直连'}
                </Button>
              </Box>
              {pwErr && <Alert severity="error" sx={{ borderRadius: 2, mt: 1.2, py: 0.25 }}>{pwErr}</Alert>}

              <Button
                fullWidth
                color="inherit"
                disabled={pwBusy}
                onClick={cancelWait}
                sx={{ borderRadius: 2, mt: 1.8, color: 'text.secondary', textTransform: 'none' }}
              >
                取消
              </Button>
            </>
          ) : (
            <Box sx={{ py: 1 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.8 }}>
                <Typography variant="body2" sx={{ fontWeight: 600, color: 'text.primary' }}>
                  {ctlProg?.text || '正在建立连接…'}
                </Typography>
                <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'Consolas, monospace', ml: 1, flexShrink: 0 }}>
                  {ctlProg?.pct ?? 20}%
                </Typography>
              </Box>
              <LinearProgress variant="determinate" value={ctlProg?.pct ?? 20} sx={{ borderRadius: 1, height: 6 }} />
            </Box>
          )}
        </DialogContent>
      </Dialog>

      {/* 独立设置长期密码弹窗（类 ToDesk 设置安全密码） */}
      <Dialog
        open={unDlgOpen}
        onClose={() => !unBusy && setUnDlgOpen(false)}
        PaperProps={{ sx: { borderRadius: 3, width: 390, maxWidth: 'calc(100vw - 32px)' } }}
      >
        <DialogTitle sx={{ fontWeight: 700, pb: 0.8, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <span>{hasUnPw ? '修改长期密码' : '设置长期密码'}</span>
          <IconButton size="small" disabled={unBusy} onClick={() => setUnDlgOpen(false)} sx={{ color: 'text.secondary' }}>
            <CloseRounded fontSize="small" />
          </IconButton>
        </DialogTitle>
        <DialogContent sx={{ pt: '4px !important', pb: 2.5 }}>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2, lineHeight: 1.6 }}>
            设置长期密码后，对方输入该密码即可反复免确认直连本设备。
          </Typography>
          <Typography sx={{ fontSize: 13, fontWeight: 600, mb: 0.6 }}>
            <Box component="span" sx={{ color: 'error.main', mr: 0.4 }}>*</Box>长期密码
          </Typography>
          <TextField
            size="small"
            fullWidth
            autoFocus
            type={unShow1 ? 'text' : 'password'}
            autoComplete="new-password"
            placeholder="请输入至少 4 位密码"
            value={unPw1}
            onChange={(e) => { setUnPw1(e.target.value); setUnErr('') }}
            onKeyDown={(e) => { if (e.key === 'Enter' && !unBusy) submitUnattended() }}
            sx={{ mb: 1.6, '& .MuiOutlinedInput-root': { borderRadius: 2 }, '& input::-ms-reveal, & input::-ms-clear': { display: 'none' } }}
            InputProps={{
              endAdornment: (
                <InputAdornment position="end">
                  <IconButton size="small" tabIndex={-1} title={unShow1 ? '隐藏密码' : '显示密码'} onClick={() => setUnShow1((s) => !s)} edge="end">
                    {unShow1 ? <VisibilityRounded fontSize="small" /> : <VisibilityOffRounded fontSize="small" />}
                  </IconButton>
                </InputAdornment>
              ),
            }}
          />
          <Typography sx={{ fontSize: 13, fontWeight: 600, mb: 0.6 }}>
            <Box component="span" sx={{ color: 'error.main', mr: 0.4 }}>*</Box>确认长期密码
          </Typography>
          <TextField
            size="small"
            fullWidth
            type={unShow2 ? 'text' : 'password'}
            autoComplete="new-password"
            placeholder="请再次输入长期密码"
            value={unPw2}
            onChange={(e) => { setUnPw2(e.target.value); setUnErr('') }}
            onKeyDown={(e) => { if (e.key === 'Enter' && !unBusy) submitUnattended() }}
            sx={{ mb: 1.5, '& .MuiOutlinedInput-root': { borderRadius: 2 }, '& input::-ms-reveal, & input::-ms-clear': { display: 'none' } }}
            InputProps={{
              endAdornment: (
                <InputAdornment position="end">
                  <IconButton size="small" tabIndex={-1} title={unShow2 ? '隐藏密码' : '显示密码'} onClick={() => setUnShow2((s) => !s)} edge="end">
                    {unShow2 ? <VisibilityRounded fontSize="small" /> : <VisibilityOffRounded fontSize="small" />}
                  </IconButton>
                </InputAdornment>
              ),
            }}
          />
          {unErr && <Alert severity="error" sx={{ borderRadius: 2, mb: 1.5, py: 0.25 }}>{unErr}</Alert>}
          <Button
            variant="contained"
            fullWidth
            disabled={unBusy || unPw1.trim().length < 4 || !unPw2.trim()}
            onClick={submitUnattended}
            sx={{ borderRadius: 2, py: 1, fontWeight: 700, textTransform: 'none', mt: 0.5 }}
          >
            {unBusy ? '保存中…' : '完成设置'}
          </Button>
        </DialogContent>
      </Dialog>
    </>
  )
}

// ----------------------------------------------------------------------------------- 页面
// 远程桌面用独立窗口打开（false = 内嵌在主窗口右侧，2026-12-15 用户要求改回内嵌）
const RD_POPUP_WINDOW = false

export default function SshPage({ active, ide, initialHost = '', initialFile }: { active?: boolean; ide?: boolean; initialHost?: string; initialFile?: string }) {
  const dark = useTheme().palette.mode === 'dark'
  const preview = Boolean(initialFile)
  const [ideHosts, setIdeHosts] = useState<string[]>([])         // 新布局：打开过的主机（各自保留文件树、编辑器、终端）
  const [hosts, setHosts] = useState<Host[]>([])
  const [cfg, setCfg] = useState('')
  const [err, setErr] = useState('')
  const [sel, setSel] = useState(initialHost)
  const [tab, setTab] = useState(0)             // 0 文件 · 1 命令行 · 2 GPU 总览
  const { samples: gpuSamples } = useGpu(!!active && (ide || tab === 2))
  const [sysInfo, setSysInfo] = useState<SysInfo | null>(null)     // 当前主机的系统信息（头部名称 + 下面一行的 CPU/内存/硬盘）
  const [termHosts, setTermHosts] = useState<string[]>([])
  const [fileHosts, setFileHosts] = useState<string[]>([])
  const [dlg, setDlg] = useState<null | { host: Host | null }>(null)
  const [vscNote, setVscNote] = useState<Record<string, string>>({})      // 后台自动装 VS Code Server 的进度小字（按主机）
  const [vscProg, setVscProg] = useState<Record<string, { pct: number; text: string }>>({})      // 点“在 VSCode 打开”后的进度（含需要时安装 VSCode Server）
  const [vscBusy, setVscBusy] = useState<Record<string, boolean>>({})      // 正在“准备环境并用 VS Code 打开”的主机
  const [rdBusy, setRdBusy] = useState<Record<string, boolean>>({})        // 正在拉起内置远程桌面的主机
  const [rdProg, setRdProg] = useState<Record<string, { pct: number; text: string }>>({})   // 拉起远程桌面的实时进度
  const [deskSessions, setDeskSessions] = useState<Record<string, EmbeddedDesktopSession>>({})   // 内嵌远程桌面会话（仅非独立窗口兜底）
  const [deskPopWins, setDeskPopWins] = useState<Record<string, boolean>>({})                      // 已在独立原生窗口打开远程桌面的主机
  const [deskView, setDeskView] = useState<Record<string, boolean>>({})                          // 当前主机右侧红框是否显示远程桌面
  const [deskClosing, setDeskClosing] = useState<Record<string, boolean>>({})                    // 主动关闭远控时的过渡退场动画态
  const [deskReconn, setDeskReconn] = useState<Record<string, { active: boolean; remainingSec: number; attempt: number }>>({})
  const [deskFs, setDeskFs] = useState<string>('')                                               // 当前处于全屏远控的主机别名
  const [rdToast, setRdToast] = useState('')                                                     // 右上角轻提示（如未检测到远程桌面）
  const closeTimersRef = useRef<Record<string, number>>({})
  const deskClosingRef = useRef(deskClosing); deskClosingRef.current = deskClosing
  const deskViewRef = useRef(deskView); deskViewRef.current = deskView
  const selRef = useRef(sel); selRef.current = sel
  const [rdSetup, setRdSetup] = useState<{ alias: string; installed: boolean; installed_ver: string; running: boolean; platform?: string; setup_kind?: string; has_rd_cache?: boolean; has_old_toolbox?: boolean } | null>(null)
  const [rdSetupBusy, setRdSetupBusy] = useState(false)
  const [rdSetupProg, setRdSetupProg] = useState<{ pct: number; text: string }>({ pct: 0, text: '' })
  const [rdSetupErr, setRdSetupErr] = useState('')
  useEvent('rdesk:progress', (e: any) => {
    if (!e?.alias) return
    if (e.done) setRdProg((m) => { const n = { ...m }; delete n[e.alias]; return n })
    else if (typeof e.pct === 'number') setRdProg((m) => ({ ...m, [e.alias]: { pct: e.pct, text: e.text || '' } }))
  })
  useEvent('rdesk:win-closed', (e: any) => {
    const al = e?.alias
    if (!al) return
    setDeskPopWins((m) => { if (!m[al]) return m; const n = { ...m }; delete n[al]; return n })
    setDeskReconn((m) => { if (!m[al]) return m; const n = { ...m }; delete n[al]; return n })
  })
  useEvent('rdesk:setup', (e: any) => {
    if (e && typeof e.pct === 'number') setRdSetupProg({ pct: e.pct, text: e.text || '' })
  })
  useEvent('vsc:progress', (e: any) => {
    if (e.auto) { setVscNote((m) => ({ ...m, [e.alias]: `正在后台给服务器装 VS Code Server ${e.pct ? e.pct + '%' : ''}` })); return }
    // 点“在 VSCode 打开”之后的进度条：各步骤折成一条 0~100%（检查 → 下载 → 上传 → 解压 → 确认 → 打开），只增不减；装服务端的几步统一写成“正在安装 VSCode Server”
    const R: Record<string, [number, number]> = { check: [0, 8], wait: [8, 8], download: [8, 55], upload: [55, 88], extract: [88, 94], verify: [94, 98], done: [98, 98], launch: [100, 100] }
    const [lo, hi] = R[e.step] || [0, 0]
    const installing = e.step === 'download' || e.step === 'upload' || e.step === 'extract'
    setVscProg((m) => ({ ...m, [e.alias]: { pct: Math.max(m[e.alias]?.pct || 0, Math.round(lo + (hi - lo) * Math.min(100, Math.max(0, e.pct || 0)) / 100)), text: installing ? `正在安装 VSCode Server：${e.text}` : String(e.text || '') } }))
  })
  useEvent('vsc:done', (e: any) => { if (e.auto) setVscNote((m) => { const n = { ...m }; delete n[e.alias]; return n }) })
  useEvent('vsc:open', (e: any) => {
    setVscBusy((m) => ({ ...m, [e.alias]: false })); setVscNote((m) => { const n = { ...m }; delete n[e.alias]; return n }); setVscProg((m) => { const n = { ...m }; delete n[e.alias]; return n })
    setNote(e.ok ? `已用 VS Code 打开 ${e.alias}（环境已确认没问题）` : `${e.alias}：${e.error || '没能打开 VS Code'}`)
  })
  const [note, setNote] = useState('')
  const [share, setShare] = useState<any>({ on: false })
  const [shareOpen, setShareOpen] = useState(false)
  const [hostListOpen, setHostListOpen] = useState(() => getSetting('ide.hostlist_open', true) !== false)      // 左边主机列表收起/展开（记住）
  const toggleHostList = () => setHostListOpen((o) => { putSetting('ide.hostlist_open', !o); return !o })
  // 主机列表左右拖着改宽度（和文件栏一样：太窄先卡住，再往左拽过阈值才收起；收起后按住往右拽能一路拉出来）
  const HOST_MIN = 180                                            // 左边拽到最窄的宽度，也是默认宽度（再宽用户自己往右拉，记在 ide.hostlist_w2）
  const [hostW, setHostW] = useState(() => Number(getSetting('ide.hostlist_w2', 0)) || HOST_MIN)
  const [hostDragging, setHostDragging] = useState(false)             // 拖的时候宽度要紧跟鼠标，不能有过渡动画
  const hostRoot = useRef<HTMLDivElement>(null)
  const hostOpenRef = useRef(hostListOpen); hostOpenRef.current = hostListOpen
  const hostWSave = useRef(0)
  const hostDrag = (abs: number) => {
    const MIN = HOST_MIN, MAX = 460, PULL = 70
    const w = abs - (hostRoot.current?.getBoundingClientRect().left ?? 0)
    const open = (v: boolean) => { if (hostOpenRef.current !== v) { hostOpenRef.current = v; setHostListOpen(v); putSetting('ide.hostlist_open', v) } }
    if (w >= MIN) { open(true); const v = Math.min(w, MAX); setHostW(v); window.clearTimeout(hostWSave.current); hostWSave.current = window.setTimeout(() => putSetting('ide.hostlist_w2', v), 400) }
    else if (w > MIN - PULL) { open(true); setHostW(MIN) }
    else open(false)
  }
  const [ctxMenu, setCtxMenu] = useState<{ host: Host; left: number; top: number } | null>(null)
  const [multiMode, setMultiMode] = useState(false)
  const [multiSel, setMultiSel] = useState<string[]>([])
  const [remarkDlg, setRemarkDlg] = useState<{ host: Host; value: string; busy: boolean; err: string } | null>(null)
  const [shareHostDlg, setShareHostDlg] = useState<{ aliases: string[]; target: string; busy: boolean; err: string; needLogin: boolean } | null>(null)
  const [delBatchDlg, setDelBatchDlg] = useState<{ aliases: string[]; busy: boolean; sync: boolean } | null>(null)
  const [okToast, setOkToast] = useState('')
  const people = groupSessions(share.sessions || []).length          // 现在连着的人数（不是连接数）
  type Chk = { st: 'checking' | 'ok' | 'bad'; via?: string; ms?: number; error?: string; internal?: boolean; addr?: { host: string; port: number }; t?: number }
  const [chk, setChk] = useState<Record<string, Chk>>({})
  const running = useRef(false)
  const runId = useRef(0)
  const frozen = useRef<string[] | null>(null)
  const sortedRef = useRef<Host[]>([])
  const [refreshing, setRefreshing] = useState(false)

  // 全量测一遍连通性（并发 4 个）；进入页面、增删改主机、点刷新时都会跑
  const checkAll = async (list: Host[], silent = false) => {
    if (silent && running.current) return           // 后台复测不重叠；手动点刷新则直接接管（旧的那一轮发现被顶替就自己退出）
    const id = ++runId.current
    running.current = true
    if (!silent) { setRefreshing(true); frozen.current = sortedRef.current.map((h) => h.alias) }      // 手动刷新：全部转圈，但列表顺序先冻住，别乱跳
    setChk((cur) => Object.fromEntries(list.map((h) => [h.alias, silent && cur[h.alias] && cur[h.alias].st !== 'checking' ? cur[h.alias] : ({ st: 'checking' } as Chk)])))      // 静默复测保留上次结果，只有手动刷新才全部转圈
    const queue = [...list]
    const worker = async () => {
      for (let h = queue.shift(); h && id === runId.current; h = queue.shift()) {
        const r = await api.ssh_check(h.alias)
        setChk((c) => ({ ...c, [h.alias]: r.ok ? { st: 'ok', via: r.via, ms: r.ms, internal: r.internal, addr: r.addr, t: Date.now() / 1000 } : { st: 'bad', error: r.error, t: Date.now() / 1000 } }))
      }
    }
    await Promise.all([worker(), worker(), worker(), worker()])
    if (id !== runId.current) return                 // 被新的一轮顶替了，收尾交给新的那轮
    running.current = false; setRefreshing(false); frozen.current = null
  }

  // 单台主机配置变了（新增/修改）：马上自动测一次
  const checkOne = async (alias: string) => {
    setChk((c) => ({ ...c, [alias]: { st: 'checking' } }))
    const r = await api.ssh_check(alias)
    setChk((c) => ({ ...c, [alias]: r.ok ? { st: 'ok', via: r.via, ms: r.ms, internal: r.internal, addr: r.addr, t: Date.now() / 1000 } : { st: 'bad', error: r.error, t: Date.now() / 1000 } }))
  }

  const load = async (keep?: string) => {
    const r = await api.ssh_hosts()
    if (!r.ok) return setErr(r.error)
    setErr(''); setHosts((r.hosts as Host[]).filter((h) => !h.self_host)); setCfg(r.config)      // 本机自己（如 622 上同步下来的“622”）不显示
    // 上次测试的结果是存在文件里的：打开就显示，不用再测；正在测的保持“测试中”
    setChk((cur) => {
      const x: Record<string, Chk> = {}
      for (const h of r.hosts as Host[]) {
        if (cur[h.alias]?.st === 'checking') x[h.alias] = cur[h.alias]
        else if (cur[h.alias]) x[h.alias] = cur[h.alias]
        else { const o = r.status?.[h.alias]; if (o) x[h.alias] = o.ok ? { st: 'ok', via: o.via, ms: o.ms, internal: o.internal, addr: o.addr, t: o.t } : { st: 'bad', error: o.error, t: o.t } }
      }
      return x
    })
    setSel((cur) => { const c = keep ?? cur; return r.hosts.some((h: Host) => h.alias === c) ? c : '' })       // 不再默认选中任何主机；原来选的还在就保留
    return r.hosts as Host[]
  }
  // 文件/命令行连接的结果直接同步到主机状态点：连不上→马上变红；连上了而之前是红的→重测这一台，恢复成绿
  const chkRef = useRef(chk); chkRef.current = chk
  const paneResult: PaneResult = (alias, ok, conn, error, addr) => {
    if (!ok) { if (conn) setChk((c) => ({ ...c, [alias]: { st: 'bad', error, t: Date.now() / 1000 } })); return }
    const cur = chkRef.current[alias]
    if (addr) setChk((c) => ({ ...c, [alias]: { st: 'ok', via: addr.via ?? c[alias]?.via, ms: c[alias]?.ms, internal: !!addr.internal, addr: { host: addr.host, port: addr.port }, t: Date.now() / 1000 } }))      // 文件页连上了就直接标绿，并显示实际在用的地址（内网超时自动走了公网）
    else if (cur?.st !== 'ok' && cur?.st !== 'checking') checkOne(alias)
  }
  const refresh = async () => {
    if (refreshing) return
    setRefreshing(true)
    try { await api.host_sync_now() } catch { /* 未登录或离线时照常刷新本地列表 */ }
    const l = await load()
    if (l) checkAll(l)
    else setRefreshing(false)
  }          // 点刷新按钮：主动触发一次云同步，再全量测试连通性
  const hostsRef = useRef(hosts); hostsRef.current = hosts
  // 进入页面就测一遍；停留期间每 45 秒静默复测一次，状态变了点会自己变色
  useEffect(() => {
    if (!active) return
    load().then((l) => { if (l) checkAll(l, true) })
    const t = setInterval(() => { if (hostsRef.current.length) checkAll(hostsRef.current, true) }, 45000)
    return () => clearInterval(t)
  }, [active])
  useEvent('share:state', (d: any) => setShare(d))
  // 多端云同步拉到远端变更后自动无感刷新主机列表
  useEvent('hosts:synced', () => { load().then((l) => { if (l && active) checkAll(l, true) }) })
  // 后台自动配好通用密钥后静默刷新主机与密钥徽标
  useEvent('ssh:keyauto', (e: any) => { if (e?.ok && e?.alias) { load().then(() => checkOne(e.alias)) } })
  // 先走公网连上了、内网随后也通了：自动换成内网，状态点和地址跟着刷新
  useEvent('ssh:route', (d: any) => setChk((c) => (c[d.alias]?.st === 'ok' ? { ...c, [d.alias]: { ...c[d.alias], internal: !!d.internal, addr: d.addr, via: d.via ?? c[d.alias].via } } : c)))
  useEffect(() => { api.share_info().then(setShare) }, [])

  const picked = useRef(false)      // 用户自己点过主机之后，就不再自动换选中项
  const openFiles = (a: string) => { if (ide) { picked.current = true; setSel(a); return } picked.current = true; setSel(a); setTab(0); setFileHosts((l) => (l.includes(a) ? l : [...l, a])) }
  const openTerm = (a: string) => { if (ide) { picked.current = true; setSel(a); return } picked.current = true; setSel(a); setTab(1); setTermHosts((l) => (l.includes(a) ? l : [...l, a])) }
  // 用本机的 VS Code（Remote-SSH）打开这台主机；连接和密钥用的就是 ~/.ssh/config 里这台的配置
  const openVscode = async (alias: string) => {
    setVscBusy((m) => ({ ...m, [alias]: true })); setVscProg((m) => ({ ...m, [alias]: { pct: 0, text: `正在检查 ${alias} 的环境…` } })); setNote('')
    const r = await api.open_vscode(alias, CUR_DIR[alias] || '')       // 先在后台修复/确认服务器环境，没问题才启动 VS Code；结束时收到 vsc:open
    if (!r?.ok) { setVscBusy((m) => ({ ...m, [alias]: false })); setVscProg((m) => { const n = { ...m }; delete n[alias]; return n }); setNote(`${alias}：${r?.error || '没能打开 VS Code'}`) }
  }
  const activateEmbeddedDesktop = (alias: string, r: any): boolean => {
    if (!r?.ok || !r.embed || !r.ws_url) return false
    if (closeTimersRef.current[alias]) {
      window.clearTimeout(closeTimersRef.current[alias])
      delete closeTimersRef.current[alias]
    }
    const hostObj = hostsRef.current.find((h) => h.alias === alias)
    const displayName = hostObj?.remark || alias
    // 桌面端在独立新窗口中弹出远程桌面（带码境图标），主窗口保留主机列表/文件/终端；
    // 若新窗口因环境异常创建失败，给出精确报错并自动回退到主窗口内嵌远控，绝不阻断使用
    const openEmbeddedFallback = () => {
      setDeskClosing((m) => (m[alias] ? { ...m, [alias]: false } : m))
      setDeskSessions((m) => ({
        ...m,
        [alias]: {
          alias,
          proto: 'rustdesk',
          kind: r.kind,
          mode: r.mode,
          ws_url: r.ws_url,
          peer_ip: r.peer_ip || '',
          tempShare: false,
        },
      }))
      setDeskView((m) => ({ ...m, [alias]: true }))
    }
    if (RD_POPUP_WINDOW && (window as any).pywebview?.api) {
      setDeskPopWins((m) => ({ ...m, [alias]: true }))
      api.rdesk_open_window(alias, {
        alias,
        display_name: displayName,
        proto: 'rustdesk',
        kind: r.kind,
        mode: r.mode,
        ws_url: r.ws_url,
        peer_ip: r.peer_ip || '',
      }).then((wr: any) => {
        if (wr && wr.ok === false) {
          setDeskPopWins((m) => { const n = { ...m }; delete n[alias]; return n })
          setRdToast(`${wr.error || '弹出远程桌面窗口失败'}（已自动回退内嵌显示）`)
          api.log_js('error', `[rdesk] rdesk_open_window failed: ${JSON.stringify(wr)}`).catch(() => {})
          openEmbeddedFallback()
        }
      }).catch((e: any) => {
        setDeskPopWins((m) => { const n = { ...m }; delete n[alias]; return n })
        setRdToast(`${e?.message || '弹出远程桌面窗口失败'}（已自动回退内嵌显示）`)
        api.log_js('error', `[rdesk] rdesk_open_window threw: ${String(e)}`).catch(() => {})
        openEmbeddedFallback()
      })
      return true
    }
    openEmbeddedFallback()
    return true
  }
  // 一键打开/聚焦这台主机的独立远程桌面窗口（也可双击左侧主机卡片触发）
  const openDesktop = async (alias: string, forceReconnect = false) => {
    if (!forceReconnect && deskPopWins[alias]) {
      api.rdesk_open_window(alias).catch(() => {})
      return
    }
    if (!forceReconnect && deskSessions[alias]) {
      setDeskView((m) => ({ ...m, [alias]: !m[alias] }))
      return
    }
    if (rdBusy[alias]) return
    setRdBusy((m) => ({ ...m, [alias]: true })); setNote('')
    setRdProg((m) => ({ ...m, [alias]: { pct: 5, text: '正在准备远程桌面…' } }))
    try {
      const r = await api.rdesk_open(alias)
      if (r?.ok) {
        if (activateEmbeddedDesktop(alias, r)) {
          setNote('')
        } else {
          const modeLabel = r.mode === 'lan' ? (r.peer_ip ? `内网直连 · ${r.peer_ip}` : '内网直连') : r.mode === 'relay' ? '中转' : (r.tun_active && r.tun_bypassed ? 'P2P 直连 · 已绕过 TUN' : 'P2P 直连')
          setNote(`已打开 ${alias} 远程桌面（${modeLabel}）`)
        }
      } else if (r?.need_setup) {
        setRdSetupErr('')
        setRdSetupProg({ pct: 0, text: '' })
        setRdSetup({
          alias,
          installed: !!r.installed,
          installed_ver: r.installed_ver || '',
          running: !!r.running,
          platform: r.platform,
          setup_kind: r.setup_kind || '',
          has_rd_cache: !!r.has_rd_cache,
          has_old_toolbox: !!r.has_old_toolbox,
        })
      } else if (r?.no_desktop || String(r?.error || '').includes('未检测到')) {
        setRdToast('未检测到远程桌面')
      } else {
        setRdToast(r?.error || '没能打开远程桌面')
      }
    } finally {
      setRdBusy((m) => ({ ...m, [alias]: false }))
      setRdProg((m) => { const n = { ...m }; delete n[alias]; return n })
    }
  }
  const recoverDesktop = async (alias: string): Promise<{ ok: boolean; error?: string }> => {
    try {
      const r = await api.rdesk_open(alias, false, true)
      if (r?.ok && r.embed && r.ws_url) {
        if (deskClosingRef.current[alias]) {
          api.rdesk_close(alias, false).catch(() => {})
          return { ok: false, error: '已取消' }
        }
        setDeskSessions((m) => (m[alias] ? {
          ...m,
          [alias]: {
            ...m[alias],
            kind: r.kind || m[alias].kind,
            mode: r.mode || m[alias].mode,
            ws_url: r.ws_url,
            peer_ip: r.peer_ip || m[alias].peer_ip || '',
          },
        } : m))
        return { ok: true }
      }
      return { ok: false, error: r?.error || '目标主机暂不可达' }
    } catch (e: any) {
      return { ok: false, error: e?.message || '重连失败' }
    }
  }
  const closeDesktop = (alias: string, stopRemote = false, toastMsg?: string) => {
    if (deskClosingRef.current[alias]) return
    setDeskFs((f) => (f === alias ? '' : f))
    setDeskReconn((m) => { if (!m[alias]) return m; const n = { ...m }; delete n[alias]; return n })
    setDeskPopWins((m) => { if (!m[alias]) return m; const n = { ...m }; delete n[alias]; return n })
    publishDeskStats(`host:${alias}`, null)
    if (toastMsg) setRdToast(toastMsg)
    // 仅关闭远控窗口与会话，保留主机在左侧列表与 SSH 连接
    api.rdesk_close(alias, stopRemote, false).catch(() => {})
    const finalize = () => {
      delete closeTimersRef.current[alias]
      setDeskView((m) => { const n = { ...m }; delete n[alias]; return n })
      setDeskSessions((m) => { const n = { ...m }; delete n[alias]; return n })
      setDeskClosing((m) => { if (!m[alias]) return m; const n = { ...m }; delete n[alias]; return n })
    }
    if (deskViewRef.current[alias] && selRef.current === alias) {
      setDeskClosing((m) => ({ ...m, [alias]: true }))
      closeTimersRef.current[alias] = window.setTimeout(finalize, 340)
    } else {
      finalize()
    }
  }
  const runRemoteSetup = async () => {
    if (!rdSetup || rdSetupBusy) return
    const targetAlias = rdSetup.alias
    setRdSetupBusy(true); setRdSetupErr(''); setRdSetupProg({ pct: 2, text: '正在准备…' })
    try {
      const r = await api.rdesk_setup(targetAlias)
      if (r?.ok) {
        if (activateEmbeddedDesktop(targetAlias, r)) {
          setNote('')
        } else {
          const modeLabel = r.mode === 'lan' ? (r.peer_ip ? `内网直连 · ${r.peer_ip}` : '内网直连') : r.mode === 'relay' ? '中转' : (r.tun_active && r.tun_bypassed ? 'P2P 直连 · 已绕过 TUN' : 'P2P 直连')
          setNote(`已打开 ${targetAlias} 远程桌面（${modeLabel}）`)
        }
        setRdSetup(null)
      } else {
        setRdSetupErr(r?.error || '自动安装或启动失败')
      }
    } finally {
      setRdSetupBusy(false)
    }
  }
  const choose = (a: string) => { if (a === sel) return; picked.current = true; setSel(a); if (ide) return; if (tab === 1) openTerm(a); else if (tab === 0) openFiles(a) }
  const openGpu = () => { picked.current = true; setTab(2) }
  useEffect(() => { if (ide && sel) setIdeHosts((l) => (l.includes(sel) ? l : [...l, sel])) }, [sel, ide])
  useEffect(() => { if (sel && tab === 0) setFileHosts((l) => (l.includes(sel) ? l : [...l, sel])) }, [sel, tab])
  useEffect(() => { if (sel && tab === 1) setTermHosts((l) => (l.includes(sel) ? l : [...l, sel])) }, [sel, tab])

  const onSaved = (h: Host, n: string) => {
    setNote(n)
    setChk((c) => { const x = { ...c }; delete x[dlg?.host?.alias || '']; delete x[h.alias]; return x })       // 改过的主机状态先作废，保存后马上自动重测这一台
    if (h.alias) { load(h.alias).then(() => { openFiles(h.alias); checkOne(h.alias) }) } else { setFileHosts((l) => l.filter((x) => x !== dlg?.host?.alias)); setTermHosts((l) => l.filter((x) => x !== dlg?.host?.alias)); load() }
  }
  // 置顶主机排最前（按置顶时间倒序），其次同账号设备，其次测通的，再按总显存与字母
  const vram = (al: string) => { const s = gpuSamples[al]; return s?.state === 'ok' ? s.gpus.reduce((t, g) => t + g.mem_total, 0) : 0 }
  const sorted = [...hosts].sort((a, b) => frozen.current
    ? frozen.current.indexOf(a.alias) - frozen.current.indexOf(b.alias)
    : ((b.pinned ? 1 : 0) - (a.pinned ? 1 : 0))
      || ((b.pinned_at || 0) - (a.pinned_at || 0))
      || ((b.same_account ? 1 : 0) - (a.same_account ? 1 : 0))
      || ((chk[a.alias]?.st === 'ok' ? 0 : 1) - (chk[b.alias]?.st === 'ok' ? 0 : 1))
      || (ide ? vram(b.alias) - vram(a.alias) : 0)
      || a.alias.localeCompare(b.alias, undefined, { sensitivity: 'base' }))
  sortedRef.current = sorted
  const cur = hosts.find((h) => h.alias === sel)

  const toggleMulti = (alias: string) => setMultiSel((prev) => (prev.includes(alias) ? prev.filter((x) => x !== alias) : [...prev, alias]))
  const exitMulti = () => { setMultiMode(false); setMultiSel([]) }
  const openDeleteAsk = (aliases: string[]) => {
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
      setFileHosts((l) => l.filter((x) => !gone.has(x)))
      setTermHosts((l) => l.filter((x) => !gone.has(x)))
      setIdeHosts((l) => l.filter((x) => !gone.has(x)))
      setChk((c) => { const n = { ...c }; for (const al of list) delete n[al]; return n })
      if (gone.has(sel)) setSel('')
      setDelBatchDlg(null)
      exitMulti()
      await load()
      setOkToast(list.length > 1 ? `已删除 ${list.length} 台主机` : `已删除 ${list[0]}`)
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
      setOkToast(!h.pinned ? `已置顶 ${h.remark || h.alias}` : `已取消置顶 ${h.remark || h.alias}`)
    }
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
      setOkToast(
        r.online_devices > 0
          ? `已向 ${who} 的 ${r.online_devices} 台在线设备发送 ${r.count} 台主机分享请求`
          : `已向 ${who} 发送 ${r.count} 台主机分享请求，对方上线后将弹出确认`
      )
    } catch (e: any) {
      setShareHostDlg((d) => (d ? { ...d, busy: false, err: e?.message || '发送分享失败' } : null))
    }
  }

  const hostActions = <Box sx={{ display: 'flex' }}>{ide && <><Tooltip title="远程控制 / 共享设备"><IconButton size="small" onClick={() => setShareOpen(true)}><PeopleBadge n={people}><RemoteControlIcon size={19} /></PeopleBadge></IconButton></Tooltip><Tooltip title="添加主机"><IconButton size="small" onClick={() => setDlg({ host: null })}><AddRounded fontSize="small" /></IconButton></Tooltip></>}<Tooltip title="同步并测试连接"><span><IconButton size="small" disabled={refreshing} onClick={refresh}><RefreshRounded fontSize="small" sx={refreshing ? { animation: 'mj-spin 0.9s linear infinite', '@keyframes mj-spin': { from: { transform: 'rotate(0deg)' }, to: { transform: 'rotate(360deg)' } } } : undefined} /></IconButton></span></Tooltip></Box>
  const allSelectableAliases = sorted.map((h) => h.alias)
  const allChecked = allSelectableAliases.length > 0 && allSelectableAliases.every((a) => multiSel.includes(a))
  const hostBody = (
          <>
            {multiMode && (
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.4, px: 0.6, py: 0.55, mb: 0.8, borderRadius: 2, bgcolor: 'action.hover', border: 1, borderColor: 'divider' }}>
                <Checkbox
                  size="small"
                  checked={allChecked}
                  indeterminate={multiSel.length > 0 && !allChecked}
                  onChange={() => setMultiSel(allChecked ? [] : allSelectableAliases)}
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
                      onClick={() => setShareHostDlg({ aliases: [...multiSel], target: '', busy: false, err: '', needLogin: false })}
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
                      onClick={() => openDeleteAsk([...multiSel])}
                    >
                      <DeleteOutline sx={{ fontSize: 17 }} />
                    </IconButton>
                  </span>
                </Tooltip>
                <Tooltip title="退出多选">
                  <IconButton size="small" onClick={exitMulti}>
                    <CloseRounded sx={{ fontSize: 16 }} />
                  </IconButton>
                </Tooltip>
              </Box>
            )}
            {hosts.length === 0 && <Typography variant="body2" color="text.secondary" sx={{ textAlign: 'center', py: 2 }}>还没有主机</Typography>}
            <Box sx={{ flex: 1, minHeight: 60, overflow: 'auto', mx: -0.25 }}>
              {sorted.map((h) => {
                const c = chk[h.alias]
                const checked = multiSel.includes(h.alias)
                const titleText = h.remark || h.alias
                return (
                  <Box
                    key={h.alias}
                    onClick={() => (multiMode ? toggleMulti(h.alias) : choose(h.alias))}
                    onDoubleClick={() => { if (!multiMode) { choose(h.alias); void openDesktop(h.alias) } }}
                    onContextMenu={(e) => {
                      e.preventDefault()
                      e.stopPropagation()
                      setCtxMenu({ host: h, left: e.clientX, top: e.clientY })
                    }}
                    sx={ide
                      ? {      // Clash Verge 节点卡片：白底圆角、没有描边；选中=淡蓝底 + 左边 3px 蓝条；悬停变灰
                          py: 1, pl: 0.9, pr: 0.5, mb: 0.8, mx: 0.25, borderRadius: 2, cursor: 'pointer', borderLeftWidth: 3, borderLeftStyle: 'solid', borderLeftColor: (multiMode ? checked : sel === h.alias) ? 'primary.main' : 'transparent',
                          bgcolor: (th: any) => { const d = th.palette.mode === 'dark'; const on = multiMode ? checked : sel === h.alias; return on ? alpha(th.palette.primary.main, d ? 0.16 : 0.12) : d ? '#282a36' : '#ffffff' },
                          transition: 'background-color .15s',
                          '&:hover': { bgcolor: (th: any) => { const d = th.palette.mode === 'dark'; const on = multiMode ? checked : sel === h.alias; return on ? alpha(th.palette.primary.main, d ? 0.2 : 0.16) : d ? '#33364a' : '#eeeeee' } },
                        }
                      : { py: 0.9, px: 0.8, borderRadius: 1.5, cursor: 'pointer', bgcolor: (multiMode ? checked : sel === h.alias) ? 'action.selected' : 'transparent', '&:hover': { bgcolor: (multiMode ? checked : sel === h.alias) ? 'action.selected' : 'action.hover' } }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5,
                      ...(preview && { '& .MuiIconButton-root': { p: 0.375 } }) }}>
                    {multiMode && (
                      <Checkbox
                        size="small"
                        checked={checked}
                        onClick={(e) => { e.stopPropagation(); toggleMulti(h.alias) }}
                        sx={{ p: 0.2, mr: 0.25, ml: -0.35, flexShrink: 0 }}
                      />
                    )}
                    {(deskPopWins[h.alias] || deskSessions[h.alias]) ? (
                      <Tooltip title={deskReconn[h.alias]?.active ? '远程桌面重连中…' : '正在远程桌面控制（双击聚焦窗口）'}>
                        <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center' }}>
                          <ActiveRdeskIcon reconnecting={!!deskReconn[h.alias]?.active} />
                        </Box>
                      </Tooltip>
                    ) : (
                      <Tooltip title={!c ? '还没测试，点右上角刷新' : c.st === 'checking' ? '正在测试连通性…' : `${c.st === 'ok' ? `已连接 · ${h.jump ? '经 ' + h.jump + ' 中转' : c.internal ? '内网' : '公网'} ${c.addr?.host || ''} · ${c.via === 'key' ? '密钥登录' : c.via === 'share' ? '授权登录' : '密码登录'}` : `当前未连接（可能不在线或不在同一网络，不影响使用）。${soft(c.error)}`}${c.t ? `（上次测试 ${new Date(c.t * 1000).toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })}）` : ''}`}>
                        <Box sx={{ width: 9, height: 9, borderRadius: '50%', flexShrink: 0, mr: 0.8, bgcolor: c?.st === 'ok' ? 'success.main' : 'text.disabled', opacity: c?.st === 'bad' ? 0.55 : 1, animation: c?.st === 'checking' ? 'pulse 1s ease-in-out infinite' : 'none', '@keyframes pulse': { '0%,100%': { opacity: 0.35 }, '50%': { opacity: 1 } } }} />
                      </Tooltip>
                    )}
                    <Box sx={{ flex: 1, minWidth: 0 }}>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.6 }}>
                        <Tooltip title={h.remark ? `${h.remark}（${h.alias}）` : ''} disableHoverListener={!h.remark}>
                          <Typography noWrap sx={{ fontWeight: 700, fontSize: ide ? 15 : 14 }}>{titleText}</Typography>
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
                        {c?.st === 'ok' && !c.internal && h.auto && (
                          <Tooltip title="当前连接质量差，请让设备保持在同一局域网（公网中转已限速 1 Mbps）">
                            <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', px: 0.7, borderRadius: 1, color: 'warning.main', bgcolor: 'action.hover', lineHeight: 1.6, flexShrink: 0, cursor: 'default' }}>
                              <ErrorOutline sx={{ fontSize: 13 }} />
                            </Box>
                          </Tooltip>
                        )}
                      </Box>
                      {ide
                        ? null
                        : tab === 2
                          ? <GpuMini sample={gpuSamples[h.alias]} watchAlias={active ? h.alias : undefined} fallback={c?.st === 'ok' ? '等待采样…' : '未连接'} />
                          : <Typography noWrap variant="caption" color="text.secondary">{c?.st === 'bad' ? '未连接' : target(c?.st === 'ok' && c.addr ? { ...h, host: c.addr.host, port: c.addr.port } : h)}</Typography>}
                    </Box>
                    {!ide && <Tooltip title="打开命令行"><IconButton size="small" onClick={(e) => { e.stopPropagation(); openTerm(h.alias) }}><TerminalOutlined fontSize="small" /></IconButton></Tooltip>}
                    <Tooltip title="编辑"><IconButton size="small" onClick={(e) => { e.stopPropagation(); setDlg({ host: h }) }}><EditOutlined fontSize="small" /></IconButton></Tooltip>
                    </Box>
                    {ide && c?.st === 'ok' && <Box sx={{ pl: 1.9, pr: 0.4, mt: preview ? 0.7 : 0 }}><GpuBars sample={gpuSamples[h.alias]} watchAlias={active ? h.alias : undefined} fallback="等待采样…" compact={preview} /></Box>}
                  </Box>
                )
              })}
            </Box>
          </>
  )
  const hostCard = ide ? (
    // 新布局：不套卡片，标题行 + 列表直接放在左栏里（标题行和右边的主机头同高）
    <Box sx={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', px: 1, height: 50, flex: '0 0 auto' }}>
        <Typography sx={{ fontWeight: 700, fontSize: 14.5, flex: 1 }}>主机</Typography>
        {hostActions}
        <PanelToggleButton open onClick={toggleHostList} label="主机列表" />
      </Box>
      {hostBody}
    </Box>
  ) : (
    <Box sx={{ flex: 1, minHeight: 0 }}><EnhancedCard title="主机" icon={<DnsOutlined />} minHeight={120} action={hostActions}>{hostBody}</EnhancedCard></Box>
  )
  const dialogs = (
    <>
      <HostDialog open={!!dlg} host={dlg?.host || null} hosts={hosts} onClose={() => setDlg(null)} onSaved={onSaved} />
      <ShareDialog open={shareOpen} st={share} hosts={hosts} onClose={() => setShareOpen(false)} onConnected={(h, n, rd) => { onSaved(h, n); if (h?.alias && rd) activateEmbeddedDesktop(h.alias, rd) }} />
      <Dialog open={!!rdSetup} onClose={() => !rdSetupBusy && setRdSetup(null)} PaperProps={{ sx: { borderRadius: 3, width: 440 } }}>
        <DialogTitle sx={{ fontWeight: 700, pb: 1 }}>
          {rdSetup?.setup_kind === 'agent'
            ? '部署码境轻量远控组件'
            : rdSetup?.installed
              ? (rdSetup.platform === 'darwin' ? '启动码境工具箱' : '更新并启动码境工具箱')
              : '安装码境工具箱'}
        </DialogTitle>
        <DialogContent>
          <Typography variant="body2" sx={{ mb: rdSetupBusy || rdSetupErr ? 1.5 : 0, lineHeight: 1.7 }}>
            {rdSetup?.setup_kind === 'agent'
              ? `主机“${rdSetup.alias}”尚未部署码境轻量远控组件。是否直接推送轻量远控后台与右下角控制浮窗并连接？（无需安装完整工具箱，${rdSetup.has_rd_cache ? '可复用已有内核缓存，约 5 MB 秒装' : '局域网离线直传，用完自动休眠'}）`
              : rdSetup?.installed
                ? rdSetup.platform === 'darwin'
                  ? '将在远端 Mac 已登录的桌面会话启动工具箱，首次连接需要在系统设置允许屏幕录制和辅助功能。'
                  : `主机“${rdSetup.alias}”已安装码境工具箱${rdSetup.installed_ver ? `（v${rdSetup.installed_ver}）` : ''}，但未运行或版本过旧。是否自动更新到最新版并打开远程桌面？`
                : `主机“${rdSetup?.alias || ''}”尚未安装码境工具箱，是否自动安装最新版并打开远程桌面？`}
          </Typography>
          {rdSetupBusy && (
            <Box sx={{ mt: 1 }}>
              <LinearProgress variant={rdSetupProg.pct > 0 ? 'determinate' : 'indeterminate'} value={rdSetupProg.pct} sx={{ borderRadius: 1, height: 6, mb: 0.8 }} />
              <Typography variant="caption" color="text.secondary">{rdSetupProg.text || '正在处理…'}</Typography>
            </Box>
          )}
          {rdSetupErr && <Alert severity="error" sx={{ borderRadius: 2, mt: 1 }}>{rdSetupErr}</Alert>}
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setRdSetup(null)} sx={rounded} disabled={rdSetupBusy}>取消</Button>
          <Button variant="contained" onClick={runRemoteSetup} sx={rounded} disabled={rdSetupBusy}>
            {rdSetupBusy
              ? '处理中…'
              : rdSetup?.setup_kind === 'agent'
                ? '部署并连接'
                : (rdSetup?.installed ? (rdSetup.platform === 'darwin' ? '启动并连接' : '更新并连接') : '安装并连接')}
          </Button>
        </DialogActions>
      </Dialog>
      <Snackbar
        open={!!rdToast}
        autoHideDuration={3600}
        onClose={() => setRdToast('')}
        anchorOrigin={{ vertical: 'top', horizontal: 'right' }}
        sx={{ top: { xs: 140, sm: 140 }, right: { xs: 20, sm: 20 } }}
      >
        <Alert onClose={() => setRdToast('')} severity="warning" variant="filled" sx={{ borderRadius: 2, fontWeight: 600 }}>
          {rdToast}
        </Alert>
      </Snackbar>
      <Snackbar
        open={!!okToast}
        autoHideDuration={3800}
        onClose={() => setOkToast('')}
        anchorOrigin={{ vertical: 'top', horizontal: 'right' }}
        sx={{ top: { xs: 80, sm: 80 }, right: { xs: 20, sm: 20 } }}
      >
        <Alert onClose={() => setOkToast('')} severity="success" variant="filled" sx={{ borderRadius: 2, fontWeight: 600 }}>
          {okToast}
        </Alert>
      </Snackbar>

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
        <MenuItem onClick={() => { const h = ctxMenu!.host; setCtxMenu(null); setDlg({ host: h }) }}>
          <ListItemIcon><EditOutlined fontSize="small" /></ListItemIcon>
          <ListItemText>编辑</ListItemText>
        </MenuItem>
        <Divider sx={{ my: 0.5, mx: 1.2 }} />
        <MenuItem onClick={() => { const h = ctxMenu!.host; setCtxMenu(null); setShareHostDlg({ aliases: [h.alias], target: '', busy: false, err: '', needLogin: false }) }}>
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
        <MenuItem onClick={() => { const h = ctxMenu!.host; setCtxMenu(null); openDeleteAsk([h.alias]) }} sx={{ color: 'error.main', '& .MuiListItemIcon-root': { color: 'error.main' } }}>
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
        <DialogTitle sx={{ fontWeight: 700, pb: 1 }}>分享主机配置</DialogTitle>
        <DialogContent sx={{ pt: '8px !important' }}>
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 0.8 }}>
            将分享以下 {shareHostDlg?.aliases.length || 0} 台主机的完整连接配置（对方接受后可直接连接并同步到其所有设备）：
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
  if (ide) {
    const previewToolbar = preview ? {
      '@media (max-width: 880px)': {
        minWidth: 32,
        px: 0.6,
        '& .MuiButton-startIcon': { m: 0 },
        '& .host-action-label': { display: 'none' },
      },
    } : {}
    const addrOf = (h: Host) => target(chk[h.alias]?.st === 'ok' && chk[h.alias].addr ? { ...h, host: chk[h.alias].addr!.host, port: chk[h.alias].addr!.port } : h)
    // 开启远控后隐藏左侧主机列表和下方 50px 二级工具栏，把远控信息与操作按钮移入顶部标题栏右侧，最大化远程桌面可视区域
    const hideHostSidebar = Boolean(cur && deskView[cur.alias] && deskSessions[cur.alias] && !deskClosing[cur.alias])
    const titleSlot = typeof document !== 'undefined' ? document.getElementById('mj-titlebar-rdesk-slot') : null
    const titleRdeskBar = (() => {
      if (!active || !hideHostSidebar || !cur || !titleSlot) return null
      const ds = deskSessions[cur.alias]
      if (!ds) return null
      const rc = deskReconn[cur.alias]
      const isLan = ds.mode === 'lan'
      const isRelay = ds.mode === 'relay'
      const isTempCur = Boolean(cur.temp_share || ds.tempShare)
      const connTitle = (() => {
        if (rc?.active) {
          const mm = String(Math.floor(Math.max(0, rc.remainingSec) / 60)).padStart(2, '0')
          const ss = String(Math.max(0, rc.remainingSec) % 60).padStart(2, '0')
          return `正在恢复连接 · ${mm}:${ss}（被控端已掉线，5 分钟内未恢复将自动断开）`
        }
        const modeLabel = isLan
          ? '内网直连'
          : isRelay
            ? '公网直连（速度慢，请将两台设备处于同一局域网下可以显著提升速度）'
            : '公网 P2P 直连'
        const detail = [
          isLan ? '源头高清（Best 码率 · 物理像素渲染）' : isRelay ? '公网中转 · AMD FSR 1.0 实时超分锐化' : '公网 P2P · AMD FSR 1.0 实时超分锐化',
          ds.peer_ip,
          ds.codec,
          ds.res,
        ].filter(Boolean).join(' · ')
        return isRelay
          ? `${modeLabel}${detail ? `（${detail}）` : ''}`
          : detail ? `${modeLabel} · ${detail}` : modeLabel
      })()
      const btnSx = {
        ...rounded,
        flexShrink: 0,
        whiteSpace: 'nowrap',
        minWidth: 'max-content',
        fontWeight: 600,
        fontSize: 12.5,
        height: 28,
        px: 1.05,
        py: 0,
        textTransform: 'none',
        ...previewToolbar,
      }
      return createPortal(
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, height: 32 }}>
          <Typography noWrap sx={{ fontWeight: 700, fontSize: 13.5, maxWidth: 160, color: 'text.primary' }}>
            {cur.remark || cur.alias}
          </Typography>
          <SysInfoBadge
            info={sysInfo}
            addr={addrOf(cur)}
            placement="bottom"
            extra={isLan ? <LiveStreamStatsTooltip statsKey={`host:${cur.alias}`} /> : undefined}
          />
          <Tooltip title={connTitle} placement="bottom">
            <Box sx={(th) => {
              const warn = Boolean(rc?.active || isRelay)
              const col = warn ? th.palette.warning.main : th.palette.primary.main
              return {
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                width: 24,
                height: 24,
                borderRadius: 999,
                flexShrink: 0,
                cursor: 'default',
                color: col,
                bgcolor: alpha(col, dark ? 0.18 : 0.1),
              }
            }}>
              {rc?.active
                ? <CircularProgress size={12} thickness={5} color="warning" />
                : isRelay
                  ? <ErrorOutline sx={{ fontSize: 15, flexShrink: 0 }} />
                  : <FastBoltIcon size={15} />}
            </Box>
          </Tooltip>
          <Divider orientation="vertical" flexItem sx={{ my: 0.75, mx: 0.15 }} />
          <Tooltip title="切回文件管理器与终端（保持桌面在线）"><span>
            <Button size="small" variant="contained" color="primary" aria-label="返回文件" startIcon={<FolderOpenOutlined sx={{ fontSize: 15 }} />} sx={btnSx} disabled={!!deskClosing[cur.alias]} onClick={() => openDesktop(cur.alias)}>
              <span className="host-action-label">返回文件</span>
            </Button>
          </span></Tooltip>
          <Tooltip title="全屏显示远程桌面（鼠标滑到屏幕顶部可调出退出工具栏）"><span>
            <Button size="small" color="inherit" disabled={!!deskClosing[cur.alias]} startIcon={<FullscreenRounded sx={{ fontSize: 16 }} />} sx={btnSx} onClick={() => setDeskFs(cur.alias)}>
              <span className="host-action-label">全屏</span>
            </Button>
          </span></Tooltip>
          <Tooltip title={isTempCur ? '断开临时连接（关闭桌面与 SSH，移除主机与临时密钥）' : '关闭并断开当前远程桌面连接'}><span>
            <Button size="small" color="error" disabled={!!deskClosing[cur.alias]} startIcon={<PowerSettingsNewRounded sx={{ fontSize: 15 }} />} sx={btnSx} onClick={() => closeDesktop(cur.alias, false)}>
              <span className="host-action-label">{isTempCur ? '断开连接' : '关闭远控'}</span>
            </Button>
          </span></Tooltip>
          <Divider orientation="vertical" flexItem sx={{ my: 0.75, ml: 0.25 }} />
        </Box>,
        titleSlot,
      )
    })()
    return (
      <Box ref={hostRoot} sx={{ display: 'flex', height: '100%', minHeight: 0 }}>
        {titleRdeskBar}
        <Box sx={{ width: hostListOpen ? hostW : 44, boxSizing: 'border-box', flexShrink: 0, minHeight: 0, p: hostListOpen ? 0.5 : 0, pt: hostListOpen ? 0.5 : 1, display: hideHostSidebar ? 'none' : 'flex', flexDirection: 'column', alignItems: hostListOpen ? 'stretch' : 'center', bgcolor: 'background.default', transition: hostDragging ? 'none' : 'width .16s ease' }}>
          {hostListOpen ? hostCard : <PanelToggleButton open={false} onClick={toggleHostList} label="主机列表" placement="right" />}
        </Box>
        {!hideHostSidebar && <Splitter dir="v" onDragStart={() => setHostDragging(true)} onDragEnd={() => setHostDragging(false)} onDragTotal={(_t, _stop, abs) => hostDrag(abs)} />}
        <Box sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
          {err && <Alert severity="error" sx={{ mb: 1, borderRadius: 2 }}>{err}</Alert>}
          {!cur ? <Typography color="text.secondary" sx={{ textAlign: 'center', pt: 10 }}>{hosts.length ? '从左边选一台主机开始' : '添加一个主机开始'}</Typography> : (
            <>
              <SysInfoBar alias={cur.alias} connected={chk[cur.alias]?.st === 'ok'} info={sysInfo} setInfo={setSysInfo} hidden />
              {!hideHostSidebar && (
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 1.5, height: 50, flex: '0 0 auto', borderBottom: 1, borderColor: 'divider' }}>
                  <Typography sx={{ fontWeight: 700, fontSize: 14.5 }}>{cur.remark || cur.alias}</Typography>
                  <SysInfoBadge info={sysInfo} addr={addrOf(cur)} />
                  <Box sx={{ flex: 1, minWidth: 8 }} />
                  <Tooltip title={(deskPopWins[cur.alias] || deskSessions[cur.alias]) ? '切回已打开的远程桌面' : '在右侧打开远程桌面（也可双击左侧主机卡片）'}><span>
                    <Button size="small" variant="text" color={deskReconn[cur.alias]?.active ? 'warning' : 'inherit'} aria-label="远程桌面" startIcon={rdBusy[cur.alias] || deskReconn[cur.alias]?.active ? <CircularProgress size={14} color={deskReconn[cur.alias]?.active ? 'warning' : 'inherit'} /> : <DesktopWindowsOutlined sx={{ fontSize: 16 }} />} sx={{ ...rounded, flexShrink: 0, whiteSpace: 'nowrap', minWidth: 'max-content', fontWeight: 600, px: 1.2, textTransform: 'none', ...previewToolbar }} disabled={chk[cur.alias]?.st === 'checking' || !!rdBusy[cur.alias] || !!deskClosing[cur.alias]} onClick={() => openDesktop(cur.alias)}><span className="host-action-label">{rdBusy[cur.alias] ? '准备桌面…' : deskReconn[cur.alias]?.active ? '重连中…' : (deskPopWins[cur.alias] || deskSessions[cur.alias]) ? '切回桌面' : '远程桌面'}</span></Button>
                  </span></Tooltip>
                  {deskPopWins[cur.alias] && (
                    <Tooltip title="关闭该主机的远程桌面窗口"><span>
                      <Button size="small" color="error" disabled={!!deskClosing[cur.alias]} startIcon={<PowerSettingsNewRounded sx={{ fontSize: 16 }} />} sx={{ ...rounded, flexShrink: 0, whiteSpace: 'nowrap', minWidth: 'max-content', fontWeight: 600, px: 1.2, textTransform: 'none', ...previewToolbar }} onClick={() => closeDesktop(cur.alias, false)}><span className="host-action-label">关闭远控</span></Button>
                    </span></Tooltip>
                  )}
                  <Tooltip title="用本机的 VS Code（Remote-SSH）打开这台主机"><span>
                    <Button size="small" color="inherit" aria-label="在 VSCode 打开" startIcon={<VsCodeIcon />} sx={{ ...rounded, flexShrink: 0, whiteSpace: 'nowrap', minWidth: 'max-content', fontWeight: 600, px: 1.2, textTransform: 'none', ...previewToolbar }} disabled={chk[cur.alias]?.st === 'checking' || !!vscBusy[cur.alias]} onClick={() => openVscode(cur.alias)}><span className="host-action-label">{vscBusy[cur.alias] ? '正在准备环境…' : '在 VSCode 打开'}</span></Button>
                  </span></Tooltip>
                </Box>
              )}
              {vscBusy[cur.alias] && (
                <Box sx={{ px: 1.5, py: 0.75, borderBottom: 1, borderColor: 'divider', bgcolor: 'action.hover', flex: '0 0 auto' }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.45 }}>
                    <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.primary' }} noWrap>{vscProg[cur.alias]?.text || '正在准备 VS Code…'}</Typography>
                    <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'Consolas, monospace', ml: 1, flexShrink: 0 }}>{vscProg[cur.alias]?.pct ?? 0}%</Typography>
                  </Box>
                  <LinearProgress variant="determinate" value={vscProg[cur.alias]?.pct ?? 0} sx={{ borderRadius: 1, height: 5 }} />
                </Box>
              )}
              {rdBusy[cur.alias] && (
                <Box sx={{ px: 1.5, py: 0.75, borderBottom: 1, borderColor: 'divider', bgcolor: 'action.hover', flex: '0 0 auto' }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.45 }}>
                    <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.primary' }} noWrap>
                      {rdProg[cur.alias]?.text || '正在准备远程桌面…'}
                    </Typography>
                    <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'Consolas, monospace', ml: 1, flexShrink: 0 }}>
                      {rdProg[cur.alias]?.pct ?? 5}%
                    </Typography>
                  </Box>
                  <LinearProgress variant="determinate" value={rdProg[cur.alias]?.pct ?? 5} sx={{ borderRadius: 1, height: 5 }} />
                </Box>
              )}
              <Box sx={{ flex: 1, minHeight: 0, position: 'relative', overflow: 'hidden' }}>
                {ideHosts.filter((a) => hosts.some((h) => h.alias === a)).map((a) => (
                  <IdePane key={a} alias={a} active={!!active && a === sel && (!deskView[a] || !!deskClosing[a])} dark={dark} info={a === sel ? sysInfo : null}
                    preview={preview} initialFile={a === initialHost ? initialFile : undefined}
                    renderTerm={(v, collapse, tabsSlot, req) => <TermPane alias={a} active={v} onResult={paneResult} onEmpty={collapse} tabsSlot={tabsSlot} req={req} />}
                    onResult={(al, ok, conn, e) => paneResult(al, ok, conn, e)} />
                ))}
                {Object.entries(deskSessions).filter(([a]) => hosts.some((h) => h.alias === a)).map(([a, sess]) => (
                  <RemoteDesktopPane
                    key={a}
                    alias={a}
                    session={sess}
                    active={!!active && a === sel && !!deskView[a]}
                    fullscreen={deskFs === a}
                    closing={!!deskClosing[a]}
                    onExitFullscreen={() => setDeskFs((f) => (f === a ? '' : f))}
                    onBackToIde={() => { setDeskFs((f) => (f === a ? '' : f)); setDeskView((m) => ({ ...m, [a]: false })) }}
                    onReconnect={() => openDesktop(a, true)}
                    onRecover={() => recoverDesktop(a)}
                    onRecoveryTimeout={() => closeDesktop(a, false, `与 ${a} 的远程连接已断开（重连超过 5 分钟未恢复）`)}
                    onReconnectingChange={(info) => setDeskReconn((m) => (info.active ? { ...m, [a]: info } : (() => { if (!m[a]) return m; const n = { ...m }; delete n[a]; return n })()))}
                    onClose={(stopRemote) => closeDesktop(a, stopRemote)}
                    onMeta={(meta) => setDeskSessions((m) => (m[a] ? { ...m, [a]: { ...m[a], ...meta } } : m))}
                    onStats={(st) => publishDeskStats(`host:${a}`, st)}
                  />
                ))}
              </Box>
            </>
          )}
        </Box>
        {dialogs}
      </Box>
    )
  }
  const title = <Box sx={{ display: 'flex', alignItems: 'center' }}>SSH管理</Box>
  return (
    <BasePage contentStyle={{ height: '100%' }} title={title} info="主机列表和 ~/.ssh/config 同步；传文件、开命令行都是两端直连，不经过中转。"
      header={<Box sx={{ display: 'flex', gap: 1 }}>
        <Button variant="outlined" size="small" startIcon={<PeopleBadge n={people}><RemoteControlIcon size={18} /></PeopleBadge>} sx={rounded} onClick={() => setShareOpen(true)}>
          共享设备{share.on && <Box component="span" sx={{ ml: 0.8, width: 8, height: 8, borderRadius: '50%', bgcolor: 'success.main', display: 'inline-block' }} />}
        </Button>
        <Button variant="contained" size="small" startIcon={<AddRounded />} sx={rounded} onClick={() => setDlg({ host: null })}>添加主机</Button>
      </Box>}>
      {err && <Alert severity="error" sx={{ mb: 1.5, borderRadius: 2 }}>{err}</Alert>}
      <Box sx={{ display: 'grid', gridTemplateColumns: '300px 1fr', gap: 1.5, alignItems: 'start', height: '100%', minHeight: 460 }}>
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5, minHeight: 0, height: '100%' }}>
          {hostCard}
        </Box>
        <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
          {!cur ? (
            <Typography color="text.secondary" sx={{ textAlign: 'center', pt: 10 }}>{hosts.length ? '从左边选一台主机开始' : '添加一个主机开始'}</Typography>
          ) : (
            <>
              <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
                <Tabs value={tab} onChange={(_, v) => (v === 2 ? openGpu() : v === 1 ? openTerm(cur.alias) : openFiles(cur.alias))} sx={{ minHeight: 36, '& .MuiTab-root': { minHeight: 36, fontWeight: 700, py: 0 } }}>
                  <Tab label="文件" /><Tab label="命令行" /><Tab label="GPU 总览" />
                </Tabs>
                {tab !== 2 && <>
                  <Tooltip title={`全部地址（优先内网，内网不通再走公网）：${(cur.addrs?.length ? cur.addrs : [{ host: cur.host, port: cur.port }]).map((a) => a.host + (a.port !== 22 ? ':' + a.port : '')).join('  →  ')}`}><Typography variant="caption" color="text.secondary" sx={{ ml: 'auto', mr: 1 }}>{cur.alias} · {target(chk[cur.alias]?.st === 'ok' && chk[cur.alias].addr ? { ...cur, host: chk[cur.alias].addr!.host, port: chk[cur.alias].addr!.port } : cur)}</Typography></Tooltip>
                  <Tooltip title="打开内置远程桌面"><span><IconButton size="small" disabled={!!rdBusy[cur.alias]} onClick={() => openDesktop(cur.alias)}>{rdBusy[cur.alias] ? <CircularProgress size={16} /> : <DesktopWindowsOutlined fontSize="small" />}</IconButton></span></Tooltip>
                </>}
              </Box>
              {rdBusy[cur.alias] && (
                <Box sx={{ mb: 1, px: 1.5, py: 0.75, borderRadius: 2, bgcolor: 'action.hover', flex: '0 0 auto' }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.45 }}>
                    <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.primary' }} noWrap>
                      {rdProg[cur.alias]?.text || '正在准备远程桌面…'}
                    </Typography>
                    <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'Consolas, monospace', ml: 1, flexShrink: 0 }}>
                      {rdProg[cur.alias]?.pct ?? 5}%
                    </Typography>
                  </Box>
                  <LinearProgress variant="determinate" value={rdProg[cur.alias]?.pct ?? 5} sx={{ borderRadius: 1, height: 5 }} />
                </Box>
              )}
              <Box sx={{ flex: 1, minHeight: 0, position: 'relative' }}>
                <Box sx={{ display: tab === 2 ? 'block' : 'none', position: 'absolute', inset: 0 }}>
                  <GpuBoard aliases={sorted.map((h) => h.alias)} connected={Object.fromEntries(hosts.map((h) => [h.alias, chk[h.alias]?.st === 'ok']))} samples={gpuSamples}
                    sel={sel} onPick={(a) => { picked.current = true; setSel(a) }} active={!!active && tab === 2} />
                </Box>
                {fileHosts.filter((a) => hosts.some((h) => h.alias === a)).map((a) => <Box key={a} sx={{ display: a === sel && tab === 0 ? 'block' : 'none', height: '100%' }}><FilesPane alias={a} active={a === sel && tab === 0} onResult={paneResult} /></Box>)}
                {termHosts.filter((a) => hosts.some((h) => h.alias === a)).map((a) => <Box key={a} sx={{ display: a === sel && tab === 1 ? 'block' : 'none', position: 'absolute', inset: 0 }}><TermPane alias={a} active={a === sel && tab === 1} onResult={paneResult} /></Box>)}
              </Box>
            </>
          )}
          {note && <Typography variant="caption" color="text.secondary" sx={{ mt: 1 }}>{note}</Typography>}
          {cur && vscNote[cur.alias] && <Typography variant="caption" color="text.disabled" sx={{ mt: 0.5, display: 'block' }}>{vscNote[cur.alias]}</Typography>}
        </Box>
      </Box>
      {dialogs}
    </BasePage>
  )
}
