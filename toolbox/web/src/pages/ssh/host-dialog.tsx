// 添加 / 编辑主机的对话框
import AddRounded from '@mui/icons-material/AddRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import DragIndicatorRounded from '@mui/icons-material/DragIndicatorRounded'
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import VisibilityOffRounded from '@mui/icons-material/VisibilityOffRounded'
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Divider, IconButton, InputAdornment, MenuItem, Tab, Tabs, TextField, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'
import { api } from '../../bridge'
import { Switch } from '../../components/base-switch'
import { HostDialogLayout, InfoTip, rounded } from '../../components/common'
import { useEvent } from '../../hooks'
import { type Host, isPrivate, field } from './shared'
import { parseSshCmd, parseCoderlandShare, isTypingCoderland } from './parse'
import { useConnectDevice } from './connect-device'

export function HostDialog({ open, host, hosts, onClose, onSaved, onDevice }: { open: boolean; host: Host | null; hosts: Host[]; onClose: () => void; onSaved: (h: Host, note: string) => void; onDevice: (h: Host, rdesk?: any) => void }) {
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

  const [way, setWay] = useState<'ssh' | 'device'>('ssh')           // 添加方式：SSH 地址，或对方的设备 ID / 码境用户名
  const byId = !edit && way === 'device'
  const dev = useConnectDevice({ open: open && byId, hosts, onConnected: (h, rd) => { onDevice(h, rd); onClose() } })

  useEffect(() => {
    if (!open) return
    setWay('ssh')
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
    if (/^\s*\d{9}\s*$/.test(v)) { setCmd(''); setCmdHint(''); setWay('device'); dev.fill(v.trim()); return }      // 贴进来的是 9 位设备 ID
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
      if (r?.need_login) { setNeedLogin(true); setErr(r.error || '连别人的电脑要先登录码境账号。'); return }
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
      if (r.need_login) { setNeedLogin(true); setErr(r.error || '连别人的电脑要先登录码境账号。'); return }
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
    <HostDialogLayout open={open} onClose={() => !busy && !dev.busy && onClose()} heading={edit ? '编辑主机' : '添加主机'}
      headingAction={!shareCode && !byId && (
          <Box component="label" sx={{ display: 'flex', alignItems: 'center', gap: 0.8, cursor: 'pointer', fontSize: 13, fontWeight: 500, color: 'text.secondary', userSelect: 'none' }}>
            高级模式<Switch size="small" checked={adv} onChange={(_, v) => setAdv(v)} />
          </Box>
      )}
      actions={byId ? <>
        <Button onClick={onClose} sx={rounded} disabled={dev.busy}>取消</Button>
        <Button variant="contained" onClick={dev.connect} sx={rounded} disabled={!dev.canConnect}>连接</Button>
      </> : <>
        {edit && <Button color="error" onClick={askDel} sx={{ ...rounded, mr: 'auto' }}>删除</Button>}
        <Box sx={{ flex: 1 }} />
        <Button onClick={onClose} sx={rounded} disabled={!!busy}>取消</Button>
        {!edit && !shareCode && res && !res.ok && <Button onClick={save} sx={rounded} disabled={!!busy || filled.length === 0}>仍然保存</Button>}
        <Button variant="contained" onClick={edit ? save : connectSave} sx={rounded} disabled={!!busy || loginBusy || (!shareCode && filled.length === 0)}>
          {busy ? (busy === 'share' ? (shareStep === 'key' ? '配置密钥中…' : shareStep === 'save' ? '保存备注…' : '等待对方授权…') : busy === 'test' ? '连接中…' : '保存中…')
            : edit ? '保存' : res && !res.ok ? '重新连接' : '连接'}
        </Button>
      </>}>
        {!edit && !shareCode && (
          <Tabs value={way} onChange={(_, v) => setWay(v)} variant="fullWidth" sx={{ minHeight: 36, mb: 1.2, '& .MuiTab-root': { minHeight: 36, py: 0.5, fontWeight: 600, textTransform: 'none' } }}>
            <Tab value="ssh" label="SSH 地址" disabled={!!busy} />
            <Tab value="device" label="设备 ID" disabled={!!busy} />
          </Tabs>
        )}
        {byId && dev.form}
        {dev.dialog}
        <Box sx={{ pt: 1, display: byId ? 'none' : 'block' }}>
          {!edit && !byId && (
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
                  {loginBusy ? '请在浏览器里完成码境账号授权，授权后会自动继续连接…' : (err || '连别人的电脑要先登录码境账号。')}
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
              {loginBusy ? '请在浏览器里完成码境账号授权…' : (err || '连别人的电脑要先登录码境账号。')}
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
