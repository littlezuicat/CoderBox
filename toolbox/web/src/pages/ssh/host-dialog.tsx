// 添加 / 编辑主机的对话框
import MoveToInboxOutlined from '@mui/icons-material/MoveToInboxOutlined'
import FolderOpenOutlined from '@mui/icons-material/FolderOpenOutlined'
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import VisibilityOffRounded from '@mui/icons-material/VisibilityOffRounded'
import ComputerRounded from '@mui/icons-material/ComputerRounded'
import DnsRounded from '@mui/icons-material/DnsRounded'
import { alpha, Alert, Box, Button, ButtonBase, Divider, Fade, IconButton, InputAdornment, MenuItem, TextField, Typography } from '@mui/material'
import { useEffect, useState } from 'react'
import { api } from '../../bridge'
import { Switch } from '../../components/base-switch'
import { AskDialog, HostDialogLayout, InfoTip } from '../../components/common'
import { useMorph } from '../../components/morph'
import { Reveal } from '../../components/reveal'
import { DELETE_EFFECT, type Host, isShared, field, OsIcon } from './shared'
import { parseSshCmd, parseShareTarget, isTypingCoderland } from './parse'
import { isPastedCode } from './host-share'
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
            const Icon = DnsRounded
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
export function FirstHost({ onPick, onImport }: { onImport: () => void; onPick: (w: 'ssh' | 'device') => void }) {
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
      <Button startIcon={<MoveToInboxOutlined />} onClick={onImport}>用分享码导入</Button>
    </Box>
  )
}

const groupId = (v: string) => (/^[\d\s]+$/.test(v) ? v.replace(/\s/g, '').replace(/(\d{3})(?=\d)/g, '$1 ') : v)

export function HostDialog({ open, host, disconnected = false, noDesktop = false, startWay = 'device', startCode = '', hosts, onClose, onSaved, onDevice, onImport }: { onImport: (code?: string) => void; open: boolean; host: Host | null; disconnected?: boolean; noDesktop?: boolean; startWay?: 'ssh' | 'device'; startCode?: string; hosts: Host[]; onClose: () => void; onSaved: (h: Host, note: string) => void; onDevice: (h: Host, rdesk?: any) => void }) {
  const edit = !!host
  const isToolbox = edit && isShared(host!)
  const [f, setF] = useState({ alias: '', host: '', port: '22', user: '', password: '', identity: '' })
  const [jump, setJump] = useState('')                       // 跳板主机的别名（空 = 直连）
  const jumpOpts = hosts.filter((h) => h.alias !== host?.alias)
  const known = (a: string) => !a || jumpOpts.some((h) => h.alias === a)
  const rawJump = known(host?.jump || '') ? '' : host!.jump!              // ssh config 里写的跳板不在列表里（那台删了，或手写的 user@host:port）：多给一个选项，不选别的就原样留着
  const [adv, setAdv] = useState(false)
  const [show, setShow] = useState(false)
  const [savedPw, setSavedPw] = useState('')                 // 已保存的密码（打开编辑框时读出来，点小眼睛能看到）
  const [res, setRes] = useState<null | { ok: boolean; text: string; via?: string }>(null)
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [cmd, setCmd] = useState('')
  const [cmdHint, setCmdHint] = useState('')

  const [way, setWay] = useState<'ssh' | 'device'>('device')        // 添加方式：对方的码境设备 ID，或 SSH 地址；贴错地方会自动换过去
  const byId = !edit && way === 'device'
  const dev = useConnectDevice({ open: open && byId, hosts, noDesktop, onSsh: (t) => { setWay('ssh'); onCmd(t) }, onConnected: (h, rd) => { onDevice(h, rd); onClose() } })

  useEffect(() => {
    if (!open) return
    setWay(startWay)
    if (startCode) dev.fill(startCode)
    setCmd(''); setCmdHint('')
    const tb = !!host && isShared(host)
    const first = host ? (host.addrs?.[0] || { host: host.host, port: host.port }) : { host: '', port: 22 }
    setJump(tb ? '' : (host?.jump || ''))
    setF(host
      ? { alias: host.alias, host: first.host, port: String(first.port || 22), user: tb ? groupId(host.user) : host.user, password: '', identity: host.identity || '' }
      : { alias: '', host: '', port: '22', user: '', password: '', identity: '' })
    setAdv(!tb && (!!host?.jump || (!!host?.identity && !host?.common_key)))
    setRes(null); setErr(''); setShow(false); setSavedPw('')
    if (!tb && host?.has_password) {
      let live = true
      api.ssh_password(host.alias).then((r: any) => { if (!live || !r?.password) return; setSavedPw(r.password); setF((o) => (o.password ? o : { ...o, password: r.password })) })
      return () => { live = false }
    }
  }, [open, host])
  const set = (k: keyof typeof f) => (e: any) => { setF({ ...f, [k]: e.target.value }); setRes(null); setErr('') }
  const pickKey = async () => {
    const p = await api.pick_ssh_file('key', f.identity)
    if (p) { setF((o) => ({ ...o, identity: p })); setRes(null); setErr('') }
  }
  // 使用命令添加：粘贴 ssh -p 端口 用户@主机；贴进来的是码境设备 ID 就换到「用工具箱连」
  const onCmd = (v: string) => {
    const id = parseShareTarget(v)
    if (id) { setCmd(''); setCmdHint(''); setErr(''); setWay('device'); dev.fill(id); return }
    setCmd(v)
    setErr('')
    if (!v.trim()) { setCmdHint(''); return }
    if (isTypingCoderland(v)) { setCmdHint(''); return }
    const r = parseSshCmd(v)
    if (!r) { setCmdHint('没认出主机，格式像：ssh -p 2222 用户名@主机'); return }
    setF((o) => ({ ...o, host: r.host, port: String(r.port), user: r.user || o.user, identity: r.identity || o.identity }))
    if (r.identity) setAdv(true)
    setRes(null)
    setCmdHint('')
  }
  const devCode = isToolbox ? (host?.user || '').replace(/\s/g, '') : ''
  const canSubmit = isToolbox ? /^\d{9}$/.test(devCode) : !!f.host.trim()
  const defAlias = () => { const h = f.host.trim(); const pt = Number(f.port) || 22; return (pt === 22 ? h : `${h}-${pt}`).replace(/[^A-Za-z0-9._-]/g, '-').slice(0, 64) }      // 别名没填就用主机地址（非 22 端口加上端口号）
  const payload = () => {
    if (isToolbox) {
      return { alias: f.alias.trim() || devCode, user: devCode, identity: f.identity, addrs: [{ host: host!.host, port: host!.port }], old_alias: host?.alias, clear_password: true }
    }
    return {
      alias: f.alias.trim() || defAlias(),
      user: f.user.trim() || 'root',
      password: f.password,
      identity: f.identity.trim(),
      addrs: [{ host: f.host.trim(), port: Number(f.port) || 22 }],
      old_alias: host?.alias,
      clear_password: !!savedPw && !f.password,
      jump, ...(rawJump && jump === rawJump && { keep_jump: true }),
    }
  }

  // 添加主机的主按钮：先连接，连上了才保存；连不上留在这里显示原因（想存个暂时不在线的主机，点“仍然保存”）
  const connectSave = async () => {
    if (cmd.trim() && !parseSshCmd(cmd)) { setCmdHint('没认出主机，格式像：ssh -p 2222 用户名@主机'); return }
    setBusy('test'); setErr(''); setRes(null)
    const r = await api.ssh_test(payload())
    if (!r.ok) {
      setBusy('')
      setRes({ ok: false, text: r.error })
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
    if (isToolbox) {
      if (!/^\d{9}$/.test(devCode)) { setErr('码境设备 ID 是 9 位数字，请核对。'); return }
      const tempPw = disconnected ? f.password.replace(/\s/g, '') : ''
      if (tempPw) {
        setBusy('test'); setErr(''); setRes(null)
        const r = await api.ssh_connect_share(devCode, f.alias.trim() || devCode, tempPw, host?.alias || '')
        setBusy('')
        if (!r?.ok) return setErr(r?.error || '连接失败，请核对对方临时密码。')
        onSaved(r.host, '')
        onClose()
        return
      }
    }
    setBusy('save'); setErr('')
    const r = await api.ssh_save(payload(), host?.alias)
    setBusy('')
    if (!r.ok) return setErr(r.error)
    onSaved(r.host, r.note || '')
    onClose()
  }
  const del = async () => { setDelAsk(false); await api.ssh_delete(host!.alias); onSaved({ ...host!, alias: '' }, '已删除。'); onClose() }
  const [delAsk, setDelAsk] = useState(false)

  const paperRef = useMorph(`${way}-${isToolbox}-${disconnected}`)
  const advSwitch = (
    <Box component="label" sx={{ display: 'flex', alignItems: 'center', gap: 0.8, cursor: 'pointer', fontSize: 13, fontWeight: 500, color: 'text.secondary', userSelect: 'none' }}>
      高级模式<Switch size="small" checked={adv} onChange={(_, v) => setAdv(v)} />
    </Box>
  )

  return (
    <HostDialogLayout open={open} paperRef={paperRef} onClose={() => { if (!busy && !dev.busy) onClose() }} closeDisabled={!!busy || dev.busy} heading={edit ? '编辑主机' : startCode ? '重新连接' : '添加主机'}
      headingAction={<>
        {!edit && !startCode && <Button size="small" disabled={!!busy || dev.busy} onClick={() => onImport()} startIcon={<MoveToInboxOutlined />}>用分享码导入</Button>}
        {!byId && !isToolbox && <Fade in timeout={180}>{advSwitch}</Fade>}
      </>}
      actions={byId ? <>
        <Button variant="contained" onClick={dev.connect} disabled={!dev.canConnect}>连接</Button>
      </> : <>
        {edit && <Button variant="outlined" color="error" onClick={() => setDelAsk(true)}>删除</Button>}
        {!edit && res && !res.ok && <Button className="mj-fade" variant="outlined" onClick={save} disabled={!!busy || !canSubmit}>仍然保存</Button>}
        <Button variant="contained" onClick={edit ? save : connectSave} disabled={!!busy || !canSubmit}>
          {busy ? (busy === 'test' ? '连接中…' : '保存中…')
            : edit ? '保存' : res && !res.ok ? '重新连接' : '连接'}
        </Button>
      </>}>
        <Reveal show={!edit}><WayPicker way={way} disabled={!!busy || dev.busy} onPick={setWay} /></Reveal>
        {byId && <Box data-morph-in onPasteCapture={(e) => {
          const code = e.clipboardData.getData('text').trim()
          if (e.target instanceof HTMLInputElement && e.target.inputMode === 'numeric' && isPastedCode(code)) {
            e.preventDefault(); e.stopPropagation(); onImport(code)
          }
        }}>{dev.form}</Box>}
        {dev.dialog}
        <Box data-morph-in sx={{ pt: edit ? 1 : 0, display: byId ? 'none' : 'block' }}>
          {!edit && !byId && (
            <>
              <TextField {...field} label="SSH 命令" placeholder="粘贴 ssh 命令，如 ssh -p 2222 用户名@主机" value={cmd} onChange={(e) => onCmd(e.target.value)} autoFocus disabled={!!busy}
                onPaste={e => { const code = e.clipboardData.getData('text').trim(); if (isPastedCode(code)) { e.preventDefault(); onImport(code) } }}
                onKeyDown={(e) => { if (e.key === 'Enter' && !busy && canSubmit) { e.preventDefault(); connectSave() } }}
                inputProps={{ spellCheck: false, style: { fontFamily: 'Menlo, Monaco, Consolas, monospace', fontSize: 13 } }} />
              <Reveal show={!!cmdHint}><Typography variant="caption" color="error" component="div" sx={{ mt: -0.7, mb: 1.2, ml: 0.5 }}>{cmdHint}</Typography></Reveal>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, my: 1.6, color: 'text.disabled', fontSize: 12, userSelect: 'none' }}>
                <Divider sx={{ flex: 1 }} />或者<Divider sx={{ flex: 1 }} />
              </Box>
            </>
          )}
          {edit && <TextField {...field} label="别名" placeholder={isToolbox ? '比如 我的电脑' : '比如 nas、公司服务器'} value={f.alias} onChange={set('alias')} />}
          {!isToolbox && (
            <Box sx={{ display: 'flex', gap: 1.5 }}>
              <TextField {...field} label="IP / 域名" value={f.host} onChange={set('host')} />
              <TextField {...field} label="端口" value={f.port} onChange={set('port')} sx={{ ...field.sx, width: 110 }} />
            </Box>
          )}
          {isToolbox ? (
            <>
              <TextField {...field} label="码境设备 ID" value={f.user} disabled
                inputProps={{ readOnly: true, spellCheck: false, autoComplete: 'off' }} />
              {disconnected && (
                <TextField {...field} sx={{ ...field.sx, '& input::-ms-reveal': { display: 'none' } }} label="临时密码" placeholder="对方被控端的临时密码，可不填" type={show ? 'text' : 'password'} value={f.password} onChange={set('password')} autoComplete="new-password"
                  InputProps={{ endAdornment: <InputAdornment position="end"><IconButton size="small" tabIndex={-1} title={show ? '隐藏密码' : '显示密码'} onClick={() => setShow(!show)}>{show ? <VisibilityRounded fontSize="small" /> : <VisibilityOffRounded fontSize="small" />}</IconButton></InputAdornment> }} />
              )}
            </>
          ) : (
            <>
              <TextField {...field} label="用户名" placeholder="留空默认 root" value={f.user} onChange={set('user')} />
              <TextField {...field} sx={{ ...field.sx, '& input::-ms-reveal': { display: 'none' } }} label="密码" type={show ? 'text' : 'password'} value={f.password} onChange={set('password')} autoComplete="new-password"
                InputProps={{ endAdornment: <InputAdornment position="end"><IconButton size="small" tabIndex={-1} title={show ? '隐藏密码' : '显示密码'} onClick={() => setShow(!show)}>{show ? <VisibilityRounded fontSize="small" /> : <VisibilityOffRounded fontSize="small" />}</IconButton></InputAdornment> }} />
              <Reveal show={adv}>
                <Box sx={{ display: 'flex', alignItems: 'flex-start', mb: 1.2 }}>
                  <TextField {...field} sx={{ ...field.sx, mb: 0 }} label="私钥地址（可选）" placeholder="如 ~/.ssh/id_ed25519" value={f.identity} onChange={set('identity')}
                    inputProps={{ spellCheck: false }}
                    InputProps={{
                      endAdornment: (
                        <InputAdornment position="end">
                          <IconButton size="small" tabIndex={-1} title="选择私钥文件" onClick={() => void pickKey()}><FolderOpenOutlined fontSize="small" /></IconButton>
                        </InputAdornment>
                      ),
                    }} />
                  <Box sx={{ height: 40, display: 'flex', alignItems: 'center', flexShrink: 0, ml: 0.3 }}>
                    <InfoTip text="免密登录用的本地私钥，不填则用密码连上后自动配置。" />
                  </Box>
                </Box>
                <Box sx={{ display: 'flex', alignItems: 'flex-start', mb: 1.2 }}>
                  <TextField {...field} sx={{ ...field.sx, mb: 0 }} select label="跳板主机（可选）" value={jump}
                    onChange={(e) => { setJump(e.target.value); setRes(null) }}>
                    <MenuItem value="">不用，直接连</MenuItem>
                    {!!rawJump && <MenuItem value={rawJump}>{rawJump}（不在列表里）</MenuItem>}
                    {jumpOpts.map((h) => <MenuItem key={h.alias} value={h.alias}>{h.alias}</MenuItem>)}
                  </TextField>
                  <Box sx={{ height: 40, display: 'flex', alignItems: 'center', flexShrink: 0, ml: 0.3 }}>
                    <InfoTip text="无法直连目标主机时，先经这台主机转发连接。" />
                  </Box>
                </Box>
              </Reveal>
            </>
          )}
          <Reveal show={!!res}><Alert severity={res?.ok ? 'success' : 'error'} sx={{ borderRadius: 2, mb: 1 }}>{res?.text}</Alert></Reveal>
          <Reveal show={!!err}><Alert severity="error" sx={{ borderRadius: 2, mb: 1 }}>{err}</Alert></Reveal>
        </Box>
        <AskDialog open={delAsk} onClose={() => setDelAsk(false)} title={`删除 ${host?.alias || ''}？`} text={DELETE_EFFECT} ok="删除" okColor="error" onOk={del} />
    </HostDialogLayout>
  )
}
