// 添加 / 编辑主机的对话框
import AddRounded from '@mui/icons-material/AddRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import DragIndicatorRounded from '@mui/icons-material/DragIndicatorRounded'
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import VisibilityOffRounded from '@mui/icons-material/VisibilityOffRounded'
import ComputerRounded from '@mui/icons-material/ComputerRounded'
import DnsRounded from '@mui/icons-material/DnsRounded'
import { alpha, Alert, Box, Button, ButtonBase, Divider, Fade, IconButton, InputAdornment, MenuItem, TextField, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'
import { api } from '../../bridge'
import { Switch } from '../../components/base-switch'
import { AskDialog, HostDialogLayout, InfoTip, rounded } from '../../components/common'
import { useFlip } from '../../components/glide'
import { useMorph } from '../../components/morph'
import { Reveal } from '../../components/reveal'
import { useEvent } from '../../hooks'
import { deleteEffect, type Host, isPrivate, field, OsIcon } from './shared'
import { parseSshCmd, parseCoderlandShare, isTypingCoderland } from './parse'
import { useConnectDevice } from './connect-device'

const WAYS = [
  { way: 'device', icon: ComputerRounded, title: '用工具箱连', sub: '对方也装了码境工具箱' },
  { way: 'ssh', icon: DnsRounded, title: '用 SSH 连', sub: '服务器，需要地址和密码' },
] as const

function WayPicker({ way, disabled, onPick }: { way: 'ssh' | 'device'; disabled: boolean; onPick: (w: 'ssh' | 'device') => void }) {
  return (
    <Box role="radiogroup" sx={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 1.2, mb: 2.2 }}>
      {WAYS.map(({ way: w, icon: Icon, title, sub }) => {
        const on = w === way
        return (
          <ButtonBase key={w} role="radio" aria-checked={on} disabled={disabled} onClick={() => onPick(w)} sx={(th) => ({
            display: 'block', textAlign: 'left', px: 1.6, py: 1.4, borderRadius: 2, border: '1.5px solid', borderColor: on ? 'primary.main' : 'divider',
            bgcolor: on ? alpha(th.palette.primary.main, th.palette.mode === 'dark' ? 0.14 : 0.07) : 'transparent', '&:hover': on ? {} : { bgcolor: 'action.hover' },
          })}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.9 }}>
              <Icon sx={{ fontSize: 20, color: on ? 'primary.main' : 'text.secondary' }} />
              <Typography sx={{ fontSize: 14.5, fontWeight: 700 }}>{title}</Typography>
            </Box>
            <Typography noWrap sx={{ fontSize: 12, color: 'text.secondary', mt: 0.5 }}>{sub}</Typography>
          </ButtonBase>
        )
      })}
    </Box>
  )
}

/** 有主机但一台都没选中时（上次那台连不上、刚删掉当前这台）：右边直接列出能打开的几台。 */
const macGlass = () => document.documentElement.dataset.macGlass === '1'

export function PickHost({ hosts, live, onPick }: { hosts: Host[]; live: (alias: string) => boolean; onPick: (alias: string) => void }) {
  const shown = hosts.filter((h) => live(h.alias)).slice(0, 6)
  return (
    <Box sx={{ flex: 1, minHeight: 0, zoom: 'var(--mj-zoom, 1)', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 3, p: 3, overflow: 'auto' }}>
      <Typography sx={{ fontSize: 22, fontWeight: 700 }}>{shown.length ? '打开哪台主机' : '没有连得上的主机'}</Typography>
      {shown.length > 0 && (
        <Box sx={{ display: 'grid', gridTemplateColumns: `repeat(${shown.length === 4 ? 2 : Math.min(3, shown.length)}, minmax(0, 168px))`, gap: 1.6 }}>
          {shown.map((h) => {
            const Icon = h.same_account ? ComputerRounded : DnsRounded
            return (
              <ButtonBase key={h.alias} onClick={() => onPick(h.alias)} sx={(th) => ({
                display: 'flex', flexDirection: 'column', px: 1.6, pt: 2.4, pb: 2, borderRadius: macGlass() ? 3.5 : 3, border: macGlass() ? '1px solid' : '1.5px solid', borderColor: 'divider', bgcolor: th.palette.mode === 'dark' ? '#282a36' : '#ffffff', transition: 'border-color .15s, background-color .15s, transform .15s',
                '&:hover, &:focus-visible': { borderColor: 'primary.main', bgcolor: alpha(th.palette.primary.main, th.palette.mode === 'dark' ? 0.14 : 0.05), ...(macGlass() && { transform: 'translateY(-1px)' }) },
              })}>
                <Box sx={(th) => ({ width: 48, height: 48, borderRadius: '50%', mb: 1.2, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'primary.main', bgcolor: alpha(th.palette.primary.main, 0.12) })}>{h.os ? <OsIcon os={h.os} size={24} /> : <Icon sx={{ fontSize: 24 }} />}</Box>
                <Typography noWrap sx={{ fontSize: 14.5, fontWeight: 700, maxWidth: '100%' }}>{h.remark || h.alias}</Typography>
              </ButtonBase>
            )
          })}
        </Box>
      )}
    </Box>
  )
}

/** 还没有主机时，右边整块就是这两张卡，点了直接打开对应的填写框。 */
export function FirstHost({ onPick }: { onPick: (w: 'ssh' | 'device') => void }) {
  return (
    <Box sx={{ flex: 1, minHeight: 0, zoom: 'var(--mj-zoom, 1)', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 3, p: 3, overflow: 'auto' }}>
      <Typography sx={{ fontSize: 22, fontWeight: 700 }}>添加第一台主机</Typography>
      <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 240px))', gap: 2 }}>
        {WAYS.map(({ way, icon: Icon, title, sub }) => (
          <ButtonBase key={way} onClick={() => onPick(way)} sx={(th) => ({
            display: 'flex', flexDirection: 'column', px: 2, pt: 3.4, pb: 3, borderRadius: macGlass() ? 3.5 : 3, border: macGlass() ? '1px solid' : '1.5px solid', borderColor: 'divider', bgcolor: th.palette.mode === 'dark' ? '#282a36' : '#ffffff', transition: 'border-color .15s, background-color .15s, transform .15s',
            '&:hover, &:focus-visible': { borderColor: 'primary.main', bgcolor: alpha(th.palette.primary.main, th.palette.mode === 'dark' ? 0.14 : 0.05), ...(macGlass() && { transform: 'translateY(-1px)' }) },
          })}>
            <Box sx={(th) => ({ width: 64, height: 64, borderRadius: '50%', mb: 1.8, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'primary.main', bgcolor: alpha(th.palette.primary.main, 0.12) })}><Icon sx={{ fontSize: 30 }} /></Box>
            <Typography sx={{ fontSize: 16.5, fontWeight: 700 }}>{title}</Typography>
            <Typography sx={{ fontSize: 12.5, color: 'text.secondary', mt: 0.6 }}>{sub}</Typography>
          </ButtonBase>
        ))}
      </Box>
    </Box>
  )
}

// IP 池里的一行；id 只在界面上用，删行、拖动时动画要认得是哪一行
let addrSeq = 0
const newAddr = (host: string, port: string) => ({ id: `a${++addrSeq}`, host, port })

export function HostDialog({ open, host, startWay = 'device', hosts, onClose, onSaved, onDevice }: { open: boolean; host: Host | null; startWay?: 'ssh' | 'device'; hosts: Host[]; onClose: () => void; onSaved: (h: Host, note: string) => void; onDevice: (h: Host, rdesk?: any) => void }) {
  const edit = !!host
  const [f, setF] = useState({ alias: '', user: '', password: '', identity: '' })
  const [jump, setJump] = useState('')                       // 跳板主机的别名（空 = 直连）
  const jumpOpts = hosts.filter((h) => h.alias !== host?.alias)
  const jumpValid = !jump || jumpOpts.some((h) => h.alias === jump)       // ssh config 里手写的 ProxyJump 不是别名时（如 user@host:port），不在这里改它
  const [addrs, setAddrs] = useState(() => [newAddr('', '22')])
  const [leaving, setLeaving] = useState<string[]>([])       // 正在收起、马上删掉的行
  const fresh = useRef('')                                   // 刚点「添加地址」加的那一行：展开着进来
  const addrList = useFlip(addrs.map((a) => a.id).join())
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

  const [way, setWay] = useState<'ssh' | 'device'>('device')        // 添加方式：对方的码境设备 ID / 用户名，或 SSH 地址；贴错地方会自动换过去
  const byId = !edit && way === 'device'
  const dev = useConnectDevice({ open: open && byId, hosts, onSsh: (t) => { setWay('ssh'); onCmd(t) }, onConnected: (h, rd) => { onDevice(h, rd); onClose() } })

  useEffect(() => {
    if (!open) return
    setWay(startWay)
    setCmd(''); setCmdHint(''); setNeedLogin(false); setLoginBusy(false); setShareStep('')
    setJump(host?.jump || '')
    setF(host ? { alias: host.alias, user: host.user, password: '', identity: host.identity } : { alias: '', user: '', password: '', identity: '' })
    const list = host ? (host.addrs?.length ? host.addrs : [{ host: host.host, port: host.port }]) : [{ host: '', port: 22 }]
    setLeaving([]); setAddrs(list.map((a) => newAddr(a.host, String(a.port)))); setAdv(list.length > 1 || !!host?.jump)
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
  const onCmd = (v: string) => {
    if (/^\s*\d{9}\s*$/.test(v)) { setCmd(''); setCmdHint(''); setWay('device'); dev.fill(v.trim()); return }      // 贴进来的是 9 位码境设备 ID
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
    setAddrs((l) => [{ ...l[0], host: r.host, port: String(r.port) }, ...l.slice(1)])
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
  const filled = addrs.filter((a) => a.host.trim() && !leaving.includes(a.id))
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

  const paperRef = useMorph(way)
  const advSwitch = (
    <Box component="label" sx={{ display: 'flex', alignItems: 'center', gap: 0.8, cursor: 'pointer', fontSize: 13, fontWeight: 500, color: 'text.secondary', userSelect: 'none' }}>
      高级模式<Switch size="small" checked={adv} onChange={(_, v) => setAdv(v)} />
    </Box>
  )

  return (
    <HostDialogLayout open={open} paperRef={paperRef} onClose={() => { if (!busy && !dev.busy) onClose() }} closeDisabled={!!busy || dev.busy} heading={edit ? '编辑主机' : '添加主机'}
      headingAction={<Fade in={!byId && !shareCode} timeout={180}>{advSwitch}</Fade>}
      actions={byId ? <>
        <Button variant="contained" onClick={dev.connect} disabled={!dev.canConnect}>连接</Button>
      </> : <>
        {edit && <Button variant="outlined" color="error" onClick={askDel}>删除</Button>}
        {!edit && !shareCode && res && !res.ok && <Button className="mj-fade" variant="outlined" onClick={save} disabled={!!busy || filled.length === 0}>仍然保存</Button>}
        <Button variant="contained" onClick={edit ? save : connectSave} disabled={!!busy || loginBusy || (!shareCode && filled.length === 0)}>
          {busy ? (busy === 'share' ? (shareStep === 'key' ? '配置密钥中…' : shareStep === 'save' ? '保存备注…' : '等待对方授权…') : busy === 'test' ? '连接中…' : '保存中…')
            : edit ? '保存' : res && !res.ok ? '重新连接' : '连接'}
        </Button>
      </>}>
        <Reveal show={!edit && !shareCode}><WayPicker way={way} disabled={!!busy || dev.busy} onPick={setWay} /></Reveal>
        {byId && <Box data-morph-in>{dev.form}</Box>}
        {dev.dialog}
        <Box data-morph-in sx={{ pt: edit || shareCode ? 1 : 0, display: byId ? 'none' : 'block' }}>
          {!edit && !byId && (
            <>
              <TextField {...field} label="SSH 命令" placeholder="粘贴 ssh 命令，如 ssh -p 2222 用户名@主机" value={cmd} onChange={(e) => onCmd(e.target.value)} autoFocus disabled={!!busy || loginBusy}
                onKeyDown={(e) => { if (e.key === 'Enter' && !busy && !loginBusy && (shareCode || filled.length)) { e.preventDefault(); connectSave() } }}
                inputProps={{ spellCheck: false, style: { fontFamily: 'Menlo, Monaco, Consolas, monospace', fontSize: 13 } }} />
              <Reveal show={!!cmdHint}><Typography variant="caption" color="error" component="div" sx={{ mt: -0.7, mb: 1.2, ml: 0.5 }}>{cmdHint}</Typography></Reveal>
              <Reveal show={!shareCode}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, my: 1.6, color: 'text.disabled', fontSize: 12, userSelect: 'none' }}>
                  <Divider sx={{ flex: 1 }} />或者<Divider sx={{ flex: 1 }} />
                </Box>
              </Reveal>
            </>
          )}
          <Reveal show={!!shareCode}>
            <TextField {...field} label="主机备注" placeholder={`如 bro2（用于 ssh bro2，留空用 ${shareCode}）`} value={f.alias} onChange={set('alias')} disabled={!!busy || loginBusy}
              onKeyDown={(e) => { if (e.key === 'Enter' && !busy && !loginBusy) { e.preventDefault(); connectShare() } }} />
            <Reveal show={busy === 'share' && shareStep === 'approve'}>
              <Alert severity="info" sx={{ borderRadius: 2, mb: 1 }}>正在等待对方在码境工具箱中点击「允许」确认授权…</Alert>
            </Reveal>
          </Reveal>
          <Reveal show={!shareCode}>
          {edit && <TextField {...field} label="别名" placeholder="比如 nas、公司服务器" value={f.alias} onChange={set('alias')} />}
          <Reveal show={!(adv && edit)}>
            <Box sx={{ display: 'flex', gap: 1.5 }}>
              <TextField {...field} label="IP / 域名" value={addrs[0].host} onChange={setAddr(0, 'host')} />
              <TextField {...field} label="端口" value={addrs[0].port} onChange={setAddr(0, 'port')} sx={{ ...field.sx, width: 110 }} />
            </Box>
          </Reveal>
          <Reveal show={adv && edit}>
            <Box sx={{ mb: 1.2 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', mb: 0.8 }}><Typography variant="body2" color="text.secondary">IP 池</Typography><InfoTip text="先试内网，不通再走公网；同类的从上到下试。" /></Box>
              <Box ref={addrList} sx={{ position: 'relative' }}>
                {addrs.map((a, i) => (
                  <Box key={a.id} data-flip={a.id}>
                    <Reveal show={!leaving.includes(a.id)} appear={a.id === fresh.current} onGone={() => { setAddrs((l) => l.filter((x) => x.id !== a.id)); setLeaving((l) => l.filter((x) => x !== a.id)) }}>
                      <Box ref={(el: HTMLElement | null) => { rowRefs.current[i] = el }}
                        sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 0.8, p: 0.4, borderRadius: 2, border: 1, borderColor: over === i ? 'primary.main' : 'transparent', bgcolor: over === i ? 'action.hover' : 'transparent', transition: 'background-color .15s, border-color .15s' }}>
                        <Box title="按住拖动调整顺序" onMouseDown={startDrag(i)}
                          sx={{ cursor: 'grab', display: 'flex', color: 'text.disabled', '&:hover': { color: 'text.primary' } }}><DragIndicatorRounded fontSize="small" /></Box>
                        <TextField size="small" fullWidth placeholder="IP / 域名" value={a.host} onChange={setAddr(i, 'host')} sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 } }} />
                        <TextField size="small" value={a.port} onChange={setAddr(i, 'port')} sx={{ width: 84, flexShrink: 0, '& .MuiOutlinedInput-root': { borderRadius: 2 } }} />
                        <Box sx={{ width: 40, flexShrink: 0, textAlign: 'center' }}>{isPrivate(a.host) && <Typography variant="caption" sx={{ fontWeight: 700, color: 'success.main' }}>内网</Typography>}</Box>
                        <IconButton size="small" disabled={addrs.length - leaving.length <= 1} onClick={() => { setLeaving((l) => [...l, a.id]); setRes(null) }}><CloseRounded fontSize="small" /></IconButton>
                      </Box>
                    </Reveal>
                  </Box>
                ))}
              </Box>
              <Reveal show={(res?.rows?.length || 0) > 1}>
                <Box sx={{ mb: 0.8, display: 'flex', flexDirection: 'column', gap: 0.3 }}>
                  {(res?.rows || []).map((x: any, i: number) => (
                    <Typography key={i} variant="caption" color={x.ok ? 'success.main' : 'error.main'} sx={{ wordBreak: 'break-all' }}>
                      {x.ok ? '✓' : '✗'} {x.host}:{x.port} · {x.ok ? `${x.via === 'key' ? '密钥' : '密码'}登录 · ${x.ms} ms${x.internal ? ' · 内网' : ''}` : x.error}
                    </Typography>
                  ))}
                </Box>
              </Reveal>
              <Button size="small" startIcon={<AddRounded />} onClick={() => { const a = newAddr('', '22'); fresh.current = a.id; setAddrs((l) => [...l, a]) }}>添加地址</Button>
            </Box>
          </Reveal>
          <TextField {...field} label="用户名" placeholder="留空默认 root" value={f.user} onChange={set('user')} />
          <TextField {...field} sx={{ ...field.sx, '& input::-ms-reveal': { display: 'none' } }} label="密码" type={show ? 'text' : 'password'} value={f.password} onChange={set('password')} autoComplete="new-password"
            InputProps={{ endAdornment: <InputAdornment position="end"><IconButton size="small" tabIndex={-1} title={show ? '隐藏密码' : '显示密码'} onClick={() => setShow(!show)}>{show ? <VisibilityRounded fontSize="small" /> : <VisibilityOffRounded fontSize="small" />}</IconButton></InputAdornment> }} />
          <Reveal show={adv}>
            <TextField {...field} select label="跳板主机（可选）" value={jumpValid ? jump : '__raw'} disabled={!jumpValid}
              onChange={(e) => { setJump(e.target.value); setRes(null) }}
              helperText={jumpValid ? undefined : `ssh config 里写的是“${host?.jump}”，在配置文件里改。`}>
              {jumpValid ? [<MenuItem key="" value="">不用，直接连</MenuItem>, ...jumpOpts.map((h) => <MenuItem key={h.alias} value={h.alias}>{h.alias}</MenuItem>)] : [<MenuItem key="__raw" value="__raw">{host?.jump}</MenuItem>]}
            </TextField>
          </Reveal>
          <Reveal show={!!res}><Alert severity={res?.ok ? 'success' : 'error'} sx={{ borderRadius: 2, mb: 1 }}>{res?.text}</Alert></Reveal>
          </Reveal>
          <Reveal show={needLogin}>
            <Alert severity="warning" sx={{ borderRadius: 2, mb: 1 }} action={
              <Button size="small" color="inherit" disabled={loginBusy} onClick={startLogin} sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>
                {loginBusy ? '等待授权…' : '去登录'}
              </Button>
            }>
              {loginBusy ? '请在浏览器里完成码境账号授权…' : (err || '连别人的电脑要先登录码境账号。')}
            </Alert>
          </Reveal>
          <Reveal show={!needLogin && !!err}><Alert severity="error" sx={{ borderRadius: 2, mb: 1 }}>{err}</Alert></Reveal>
        </Box>
        <AskDialog open={delAsk} onClose={() => setDelAsk(false)} title={`删除 ${host?.alias || ''}？`} text={deleteEffect(delSync)} ok="删除" okColor="error" onOk={del} />
    </HostDialogLayout>
  )
}
