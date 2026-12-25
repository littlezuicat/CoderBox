import CheckRounded from '@mui/icons-material/CheckRounded'
import ContentCopyRounded from '@mui/icons-material/ContentCopyRounded'
import LockOutlined from '@mui/icons-material/LockOutlined'
import { Alert, Box, TextField, Typography } from '@mui/material'
import { useEffect, useState } from 'react'
import { api, isReal } from '../../bridge'
import { AskDialog } from '../../components/common'
import { isShared, type Host } from './shared'

export const isHostCode = (v: string) => /^(?=.*[A-Z])(?=.*[2-9])[A-HJ-NP-Z2-9]{8}$/i.test(v.trim())

// 与 hosttransfer._targets 一致，多选整条链时只显示和提交末端目标。
function shareTargets(hosts: Host[], aliases: string[]) {
  const index = new Map(hosts.map(h => [h.alias.toLowerCase(), h]))
  const jumps = new Set<string>()
  const pending = aliases.map(n => n.toLowerCase())
  const seen = new Set<string>()
  while (pending.length) {
    const name = pending.pop()!
    const h = index.get(name)
    if (!h || seen.has(name)) continue
    seen.add(name)
    for (const via of [h.jump, ...(h.addrs || []).map(a => a.via)]) {
      for (const part of (via || '').split(',')) {
        const hop = part.trim().replace(/^.*@/, '').split(':')[0].toLowerCase()
        if (hop) { jumps.add(hop); pending.push(hop) }
      }
    }
  }
  return hosts.filter(h => aliases.includes(h.alias) && !jumps.has(h.alias.toLowerCase()))
}

type Row = Pick<Host, 'alias' | 'user' | 'remark' | 'has_password' | 'addrs'> & { source?: string }
type Offer = { id: string; code: string }
type Preview = { id: string; hosts: Row[] }

function HostRows({ rows, preview = false }: { rows: Row[]; preview?: boolean }) {
  return (
    <Box sx={{ maxHeight: '35vh', overflow: 'auto', border: 1, borderColor: 'divider', borderRadius: 2 }}>
      {rows.map((h) => (
        <Box key={h.alias} sx={{ px: 1.5, py: 1.15, '& + &': { borderTop: 1, borderColor: 'divider' }, overflowWrap: 'anywhere' }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <Typography sx={{ flex: 1, minWidth: 0, fontSize: 14, fontWeight: 600 }}>
              {h.source && h.source !== h.alias ? h.source + ' → ' : ''}{h.alias}{h.remark && ' · ' + h.remark}
            </Typography>
            <Typography sx={{ fontSize: 12, color: h.has_password ? 'text.secondary' : 'warning.main' }}>
              {h.has_password ? '含密码' : '未存密码'}
            </Typography>
          </Box>
          {preview && <Typography component="div" sx={{ fontSize: 12.5, color: 'text.secondary', mt: 0.35 }}>
            {h.addrs?.map((a) => <div key={a.host + ':' + a.port}>{h.user && h.user + '@'}{a.host}:{a.port}</div>)}
          </Typography>}
        </Box>
      ))}
    </Box>
  )
}

function ErrorText({ text }: { text: string }) {
  return text ? <Alert severity="error" sx={{ mt: 1.5, borderRadius: 2 }}>{text}</Alert> : null
}

export function SendHosts({ hosts, aliases, onClose }: { hosts: Host[]; aliases: string[]; onClose: () => void }) {
  const [offer, setOffer] = useState<Offer | null>(null)
  const [status, setStatus] = useState('active')
  const [copied, setCopied] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const rows = shareTargets(hosts, aliases)
  const invalid = rows.some(h => h.temp_share || isShared(h)) ? '通过设备 ID 连接的电脑不能转分享。'
    : !rows.length || aliases.some(a => !hosts.some(h => h.alias === a)) ? '所选主机已变动，请重新选择。' : ''
  const active = offer && status === 'active'

  useEffect(() => {
    if (!offer || status !== 'active') return
    let live = true
    const timer = window.setInterval(async () => {
      try {
        const state = await api.host_share_status(offer.id)
        if (live && state !== 'active') setStatus(state)
      } catch { if (live) setError('无法获取分享状态。') }
    }, 2000)
    return () => { live = false; clearInterval(timer) }
  }, [offer, status])

  const close = async () => {
    if (busy) return
    if (offer) {
      setBusy(true)
      try { await api.host_share_discard(offer.id) }
      catch { setError('未能撤销分享码，请重试。'); return }
      finally { setBusy(false) }
    }
    onClose()
  }
  const submit = async () => {
    if (busy) return
    if (offer && !active) return close()
    setError(''); setBusy(true)
    try {
      if (offer) {
        await navigator.clipboard.writeText(offer.code)
        setCopied(true)
        window.setTimeout(() => setCopied(false), 1800)
      } else {
        const r = await api.host_share_create(rows.map(h => h.alias))
        if (r?.ok) setOffer(r)
        else setError(r?.error || '生成分享码失败。')
      }
    } catch { setError(offer ? '复制失败，可选中分享码手动复制。' : '生成分享码失败。') }
    finally { setBusy(false) }
  }

  return <AskDialog open width={448} title={!offer ? '分享 ' + rows.length + ' 台主机？' : active ? '一次性分享码' : status === 'claimed' ? '分享码已领取' : '分享码已失效'}
    text={!offer ? '包含已保存的密码，不含私钥和跳板机。领取后无法撤回。'
      : active ? '3 分钟内可领取一次，输错 3 次或关闭窗口即失效。' : undefined}
    onClose={() => void close()} cancelDisabled={busy} okDisabled={busy || (!offer && !!invalid)} onOk={() => void submit()}
    ok={!offer ? '生成分享码' : !active ? '完成' : <>{copied ? <CheckRounded fontSize="small" /> : <ContentCopyRounded fontSize="small" />}&nbsp;{copied ? '已复制' : '复制分享码'}</>}>
    {!offer && <HostRows rows={rows} />}
    {active && <>
      <Typography sx={{ py: 1.6, bgcolor: 'action.hover', borderRadius: 2, userSelect: 'all', textAlign: 'center',
        fontFamily: 'monospace', fontWeight: 700, fontSize: 'clamp(20px, 6vw, 32px)', letterSpacing: '0.13em', color: 'primary.main' }}>
        {offer.code}
      </Typography>
      <Box sx={{ display: 'flex', gap: 0.6, alignItems: 'center', mt: 1.2, color: 'text.secondary', fontSize: 12.5 }}>
        <LockOutlined sx={{ fontSize: 15 }} />{isReal() ? '端到端加密 · ' + (rows.some(h => h.has_password) ? '含已保存的密码' : '不含密码') : '演示数据 · 分享码仅供预览'}
      </Box>
    </>}
    <ErrorText text={error || (!offer ? invalid : '')} />
  </AskDialog>
}

export function ReceiveHosts({ initialCode, onClose, onImported }: { initialCode: string; onClose: () => void; onImported: () => void }) {
  const [code, setCode] = useState(initialCode.trim().toUpperCase())
  const valid = isHostCode(code)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const close = () => {
    if (busy) return
    if (preview) void api.host_share_discard(preview.id).catch(() => {})
    onClose()
  }
  const submit = async () => {
    if (busy || (!preview && !valid)) return
    setError(''); setBusy(true)
    try {
      if (!preview) {
        const r = await api.host_share_preview(code)
        if (r?.ok) { setCode(''); setPreview(r) }
        else setError(r?.error || '领取失败。')
      } else {
        const r = await api.host_share_import(preview.id)
        if (r?.ok || r?.saved?.length) onImported()
        if (r?.ok) onClose()
        else { setError(r?.error || '导入失败。'); setPreview(null); void api.host_share_discard(preview.id) }
      }
    } catch { setError('无法完成操作，请重试。') }
    finally { setBusy(false) }
  }
  return <AskDialog open width={448} title={preview ? '导入 ' + preview.hosts.length + ' 台主机？' : '用分享码导入'}
    text={preview ? '只导入可信来源。密码会明文保存在本机，不覆盖已有主机。' : '领取后分享码立即失效，输错 3 次也会失效。'}
    onClose={close} cancelDisabled={busy} okDisabled={busy || (!preview && !valid)} onOk={() => void submit()}
    ok={preview ? busy ? '导入中…' : '导入主机' : busy ? '领取中…' : '领取并预览'}>
    {preview ? <HostRows preview rows={preview.hosts} /> :
      <TextField fullWidth autoFocus name="shareCode" autoComplete="off" value={code} disabled={busy} placeholder="8 位字母数字分享码"
        inputProps={{ 'aria-label': '分享码', maxLength: 8, spellCheck: false, autoCapitalize: 'characters' }}
        sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 }, '& input': { fontFamily: 'monospace', textAlign: 'center', fontSize: 22, letterSpacing: '0.12em' },
          '& input::placeholder': { fontFamily: 'inherit', fontSize: 15, letterSpacing: 0 } }}
        onPaste={e => {
          const v = e.clipboardData.getData('text').trim()
          e.preventDefault()
          if (isHostCode(v)) { setCode(v.toUpperCase()); setError('') }
          else { setCode(''); setError('请输入 8 位字母数字分享码。') }
        }}
        onChange={e => {
          const v = e.target.value.toUpperCase()
          setCode(v)
          setError(/[^A-HJ-NP-Z2-9]/.test(v) || (v.length === 8 && !isHostCode(v)) ? '分享码格式不对。' : '')
        }}
        onKeyDown={e => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) void submit() }} />}
    <ErrorText text={error} />
  </AskDialog>
}
