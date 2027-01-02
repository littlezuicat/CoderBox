import CheckRounded from '@mui/icons-material/CheckRounded'
import ComputerRounded from '@mui/icons-material/ComputerRounded'
import ContentCopyRounded from '@mui/icons-material/ContentCopyRounded'
import { Alert, alpha, Box, ButtonBase, Checkbox, CircularProgress, keyframes, TextField, Tooltip, Typography } from '@mui/material'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { api, emitLocal } from '../../bridge'
import { AskDialog } from '../../components/common'
import { EASE, MOVE } from '../../components/motion'
import { Reveal } from '../../components/reveal'
import { isShared, type Host } from './shared'
import { findHostCode, isHostCode, pickShare, pushResult } from './host-share'

type Row = Pick<Host, 'alias' | 'user' | 'remark' | 'has_password' | 'addrs'> & { source?: string; same?: string }
type Offer = { id: string; code: string; seconds: number }
type Preview = { id: string; hosts: Row[] }
type LanPeer = { id: string; name: string }
const groupId = (v: string) => v.replace(/(\d{3})(?=\d)/g, '$1 ')

// 码要等接口回来才有，macOS 的 WebKit 只认点击当下发起的复制，所以先把“稍后给内容”交给剪贴板
async function copyWhenReady(text: Promise<string>) {
  try {
    await navigator.clipboard.write([new ClipboardItem({ 'text/plain': text.then(t => new Blob([t], { type: 'text/plain' })) })])
    return true
  } catch {
    try { await navigator.clipboard.writeText(await text); return true } catch { return false }
  }
}

const ENDED: Record<string, [string, string?]> = {
  claimed: ['对方已领取'],
  expired: ['分享码已过期'],
  locked: ['分享码已失效', '输错了 3 次。'],
  lost: ['分享码已失效', '和中转的连接断了。'],
}

const ListBox = ({ children }: { children: ReactNode }) => (
  <Box sx={{ maxHeight: '35vh', overflow: 'auto', border: 1, borderColor: 'divider', borderRadius: 2, '& > * + *': { borderTop: 1, borderColor: 'divider' } }}>{children}</Box>
)
const title = (h: Pick<Host, 'alias' | 'remark'>) => h.remark || h.alias
const chipSx = { px: 1.1, py: 0.35, borderRadius: 1.5, bgcolor: 'action.hover', fontSize: 13, fontWeight: 600, lineHeight: 1.6, overflowWrap: 'anywhere' } as const
// 分享码从中间弹出来：只放大底板，字只淡入（跟着放大会发糊）
const popPlate = keyframes({ from: { transform: 'scale(.35, .3)', opacity: 0 }, '40%': { opacity: 1 }, '72%': { transform: 'scale(1.02, 1.05)' }, to: { transform: 'none', opacity: 1 } })
const popText = keyframes({ from: { opacity: 0 }, '45%': { opacity: 0 }, to: { opacity: 1 } })
const calm = { '@media (prefers-reduced-motion: reduce)': { animation: 'none', transition: 'none' } } as const
const nameSx = { flex: 1, minWidth: 0, fontSize: 14, fontWeight: 600, overflowWrap: 'anywhere' } as const

function ErrorText({ text }: { text: string }) {
  return text ? <Alert severity="error" sx={{ mt: 1.5, borderRadius: 2 }}>{text}</Alert> : null
}

export function SendHosts({ hosts, aliases, onClose }: { hosts: Host[]; aliases: string[]; onClose: () => void }) {
  const [offer, setOffer] = useState<Offer | null>(null)
  const [status, setStatus] = useState('active')
  const [until, setUntil] = useState(0)
  const [left, setLeft] = useState(0)
  const [copied, setCopied] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [lanPeers, setLanPeers] = useState<LanPeer[]>([])
  const scanning = useRef(false)
  const [lanBusy, setLanBusy] = useState('')
  const [clash, setClash] = useState<{ peer: LanPeer; items: { alias: string; name: string; to: string }[] } | null>(null)
  const [lanSent, setLanSent] = useState<Record<string, { text: string; part: boolean }>>({})
  const { send, skip } = pickShare(hosts, aliases, isShared)
  const invalid = aliases.some(a => !hosts.some(h => h.alias === a)) ? '所选主机已变动，请重新选择。' : !send.length ? '选中的主机都不能分享。' : ''
  const active = !!offer && status === 'active'
  const again = !!offer && !active && status !== 'claimed'

  // 窗口开着就一直找，找到了才显示：对方可能是看到你要发，才去打开工具箱的。生成了分享码也照样找、照样能发
  const look = !invalid && !lanBusy
  useEffect(() => {
    if (!look) return
    const scan = async () => {
      if (scanning.current) return
      scanning.current = true
      try {
        const r: any = await api.host_share_lan_peers()
        if (r?.ok) setLanPeers(r.peers || [])
      } catch { /* 下一轮再找 */ }
      finally { scanning.current = false }
    }
    void scan()
    const t = window.setInterval(() => void scan(), 4000)
    return () => clearInterval(t)
  }, [look])

  const pushToLan = async (peer: LanPeer, rename?: Record<string, string>) => {
    if (busy || lanBusy || invalid) return
    setError(''); setLanBusy(peer.id)
    try {
      const r: any = await api.host_share_lan_push(peer.id, send.map(h => h.alias), rename)
      if (r?.ok) { setLanSent(m => ({ ...m, [peer.id]: { text: pushResult(r), part: r.failed > 0 } })); if (rename) emitLocal('hosts:synced') }
      else if (r?.clash?.length) setClash({ peer, items: r.clash })
      else setError(r?.error || `发送给 ${peer.name} 失败。`)
    } catch { setError(`发送给 ${peer.name} 失败，请重试。`) }
    finally { setLanBusy('') }
  }

  useEffect(() => {
    if (!offer || status !== 'active') return
    let live = true
    const tick = window.setInterval(() => setLeft(Math.max(0, Math.ceil((until - Date.now()) / 1000))), 500)
    const poll = window.setInterval(async () => {
      try {
        const state = await api.host_share_status(offer.id)
        if (!live) return
        setError(e => e === '无法获取分享状态。' ? '' : e)
        if (state !== 'active') setStatus(state)
      } catch { if (live) setError('无法获取分享状态。') }
    }, 2000)
    return () => { live = false; clearInterval(tick); clearInterval(poll) }
  }, [offer, status, until])

  // 关掉窗口不撤销：码在一小时内一直能领
  const close = () => { if (!busy && !lanBusy) onClose() }
  const flash = () => { setCopied(true); window.setTimeout(() => setCopied(false), 1800) }
  const submit = async () => {
    if (busy) return
    if (offer && status === 'claimed') return close()
    setError(''); setBusy(true)
    try {
      if (active) {
        await navigator.clipboard.writeText(offer!.code)
        flash()
      } else {
        const made = api.host_share_create(send.map(h => h.alias))
        const copying = copyWhenReady(made.then(r => r?.ok ? r.code as string : Promise.reject(new Error('no code'))))     // 要在点击的当下发起
        const r = await made
        if (r?.ok) {
          setUntil(Date.now() + r.seconds * 1000); setLeft(r.seconds); setStatus('active'); setCopied(false); setOffer(r)
          void copying.then(ok => { if (ok) flash() })
        } else setError(r?.error || '生成分享码失败。')
      }
    } catch { setError(active ? '复制失败，可选中分享码手动复制。' : '生成分享码失败。') }
    finally { setBusy(false) }
  }

  const chips = !offer && (send.length > 1 || skip.length > 0), lan = !invalid && lanPeers.length > 0
  const note = !!offer && !active && !!(ENDED[status] || ENDED.expired)[1]
  const slide = (what: string) => ({ transition: `${what} ${MOVE.enter}ms ${EASE}`, ...calm })        // 间距和内容的展开同一个节奏，下面的不会跳一下
  const [endTitle, endText] = ENDED[status] || ENDED.expired
  // 分享码还有效时只能点叉关，免得误点一下就看不到码了
  return <>
  <AskDialog open={!!clash} width={400} title={`${clash?.peer.name || '对方'} 上已经有同名主机`} ok="两边改名并发送" onClose={() => setClash(null)}
    onOk={() => { const c = clash!; setClash(null); void pushToLan(c.peer, Object.fromEntries(c.items.map(i => [i.alias, i.to]))) }}>
    <Box sx={{ display: 'grid', gap: 0.7, maxHeight: 'min(260px, 40vh)', overflow: 'auto' }}>
      {clash?.items.map(i => <Box key={i.alias} sx={chipSx}>{i.name} → {i.to}</Box>)}
    </Box>
  </AskDialog>
  <AskDialog open width={400} title={!offer ? !send.length ? '分享主机' : send.length === 1 ? '分享 ' + title(send[0]) : '分享 ' + send.length + ' 台主机' : active ? '一次性分享码' : endTitle}
    onClose={active ? undefined : close} onCancel={close} cancelDisabled={busy || !!lanBusy}
    okDisabled={busy || (!active && !!lanBusy) || ((!offer || again) && !!invalid)} onOk={() => void submit()}
    ok={!offer ? busy ? '生成中…' : '生成分享码' : again ? busy ? '生成中…' : '重新生成' : !active ? '完成'
      : <>{copied ? <CheckRounded fontSize="small" /> : <ContentCopyRounded fontSize="small" />}&nbsp;{copied ? '已复制' : '复制分享码'}</>}>
    <Box sx={{ mt: chips || active || lan || note || error ? 0 : -1.8, ...slide('margin-top') }}>
    <Reveal show={chips}>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.7, maxHeight: 104, overflow: 'auto' }}>
        {send.length > 1 && send.map(h => <Box key={h.alias} sx={chipSx}>{title(h)}</Box>)}
        {skip.length > 0 && (
          <Tooltip title={skip.map(({ host: h, why }) => <div key={h.alias}>{title(h)}：{why}</div>)}>
            <Box sx={{ ...chipSx, bgcolor: 'transparent', color: 'text.secondary', fontWeight: 500 }}>{skip.length} 台不能分享</Box>
          </Tooltip>
        )}
      </Box>
    </Reveal>
    <Reveal show={note}><Typography variant="body2" sx={{ opacity: 0.8 }}>{endText}</Typography></Reveal>
    <Reveal show={active}>
      <Box sx={{ position: 'relative', py: 1.8 }}>
        <Box sx={{ position: 'absolute', inset: 0, borderRadius: 2.5, bgcolor: 'action.hover', animation: `${popPlate} 380ms cubic-bezier(.3,.7,.25,1) both`, ...calm }} />
        <Typography aria-label={offer?.code} sx={{ position: 'relative', userSelect: 'all', textAlign: 'center', animation: `${popText} 340ms ease-out both`, ...calm,
          fontFamily: 'monospace', fontWeight: 700, fontSize: 'clamp(20px, 6vw, 32px)', letterSpacing: '0.13em', color: 'primary.main' }}>
          {offer?.code.slice(0, 3)}<Box component="span" sx={{ ml: '0.45em' }}>{offer?.code.slice(3)}</Box>
        </Typography>
      </Box>
      <Box sx={{ mt: 1.1, textAlign: 'center', fontSize: 12.5, fontVariantNumeric: 'tabular-nums', color: left <= 30 ? 'warning.main' : 'text.secondary' }}>只能领取一次，剩余 {Math.floor(left / 60)}:{String(left % 60).padStart(2, '0')}</Box>
    </Reveal>
    <Reveal show={lan}>
      <Box sx={{ pt: active || chips || note ? 1.8 : 0, ...slide('padding-top') }}>
        <Typography sx={{ fontSize: 13, fontWeight: 600, color: 'text.secondary', mb: 0.9 }}>发给局域网设备</Typography>
        <Box sx={{ display: 'grid', gap: 0.9, maxHeight: 'min(300px, 42vh)', overflow: 'auto' }}>
          {lanPeers.map((p) => {
            const sending = lanBusy === p.id, sent = lanSent[p.id]
            return (
              <ButtonBase key={p.id} aria-label={'发给 ' + p.name} disabled={busy || !!lanBusy} onClick={() => void pushToLan(p)}
                sx={{ width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 1.3, px: 1.4, py: 1.1, borderRadius: 2.5, border: 1, borderColor: 'divider', fontFamily: 'inherit', '&:hover, &:focus-visible': { borderColor: 'primary.main' } }}>
                <Box sx={(th) => ({ width: 36, height: 36, borderRadius: '50%', flexShrink: 0, display: 'grid', placeItems: 'center', color: 'primary.main', bgcolor: alpha(th.palette.primary.main, th.palette.mode === 'dark' ? 0.22 : 0.1) })}><ComputerRounded sx={{ fontSize: 19 }} /></Box>
                <Box sx={{ flex: 1, minWidth: 0 }}>
                  <Typography noWrap sx={{ fontSize: 14, fontWeight: 700, lineHeight: 1.45 }}>{p.name}</Typography>
                  <Typography sx={{ fontSize: 12, lineHeight: 1.4, color: 'text.secondary', fontVariantNumeric: 'tabular-nums' }}>{groupId(p.id)}</Typography>
                </Box>
                {sending ? <CircularProgress size={17} thickness={5} sx={{ mr: 1 }} />
                  : sent ? <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.4, fontSize: 13, fontWeight: 600, color: sent.part ? 'warning.main' : 'success.main', flexShrink: 0 }}>{!sent.part && <CheckRounded sx={{ fontSize: 16 }} />}{sent.text}</Box>
                  : <Typography sx={{ fontSize: 13, fontWeight: 700, color: 'primary.main', flexShrink: 0, mr: 0.4 }}>发送</Typography>}
              </ButtonBase>
            )
          })}
        </Box>
      </Box>
    </Reveal>
    <ErrorText text={error || (!offer || again ? invalid : '')} />
    </Box>
  </AskDialog>
  </>
}

export function ReceiveHosts({ initialCode, onClose, onImported }: { initialCode: string; onClose: () => void; onImported: (saved: string[]) => void }) {
  const [code, setCode] = useState(initialCode.trim().toUpperCase())
  const valid = isHostCode(code)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [off, setOff] = useState<string[]>([])                 // 不导入的（对方的别名）；本机已经有的默认不勾
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const src = (h: Row) => h.source || h.alias
  const chosen = (preview?.hosts || []).filter(h => !off.includes(src(h)))
  const close = () => {
    if (busy) return
    if (preview) void api.host_share_discard(preview.id).catch(() => {})
    onClose()
  }
  const submit = async () => {
    if (busy || (preview ? !chosen.length : !valid)) return
    setError(''); setBusy(true)
    try {
      if (!preview) {
        const r = await api.host_share_preview(code)
        if (r?.ok) { setCode(''); setOff(r.hosts.filter((h: Row) => h.same).map(src)); setPreview(r) }
        else setError(r?.error || '领取失败。')
      } else {
        const r = await api.host_share_import(preview.id, chosen.map(src))
        if (r?.saved?.length) onImported(r.saved)
        if (r?.ok) onClose()
        else {
          setError(r?.error || '导入失败。')
          if (r?.hosts) setPreview({ ...preview, hosts: r.hosts })      // 没导成的留着，分享码已经用掉了
        }
      }
    } catch { setError('无法完成操作，请重试。') }
    finally { setBusy(false) }
  }
  // 预览时点到窗口外面不关：分享码已经用掉，关了只能让对方重新生成
  return <AskDialog open width={400} title={preview ? '导入 ' + chosen.length + ' 台主机？' : '用分享码导入'}
    text={preview ? '只导入可信来源，不覆盖已有主机。' : '领取后分享码立即失效，输错 3 次也会失效。'}
    onClose={preview ? undefined : close} onCancel={close} cancelDisabled={busy} okDisabled={busy || (preview ? !chosen.length : !valid)} onOk={() => void submit()}
    ok={preview ? busy ? '导入中…' : '导入主机' : busy ? '领取中…' : '领取并预览'}>
    {preview ? <ListBox>
      {preview.hosts.map(h => {
        const on = !off.includes(src(h))
        return (
          <Box component="label" key={src(h)} sx={{ display: 'flex', alignItems: 'flex-start', gap: 1, px: 1.2, py: 1, cursor: 'pointer' }}>
            <Checkbox size="small" checked={on} disabled={busy} onChange={() => setOff(l => on ? [...l, src(h)] : l.filter(x => x !== src(h)))} sx={{ p: 0.25 }} />
            <Box sx={{ flex: 1, minWidth: 0, opacity: on ? 1 : 0.6, overflowWrap: 'anywhere' }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.2, minHeight: 24 }}>
                <Typography sx={nameSx}>{src(h) !== h.alias ? src(h) + ' → ' : ''}{h.alias}{h.remark && ' · ' + h.remark}</Typography>
              </Box>
              <Typography component="div" sx={{ fontSize: 12.5, color: 'text.secondary', mt: 0.2 }}>
                {h.addrs?.map((a) => <div key={a.host + ':' + a.port}>{h.user && h.user + '@'}{a.host}:{a.port}</div>)}
                {h.same && <div>和本机的 {h.same} 地址相同</div>}
              </Typography>
            </Box>
          </Box>
        )
      })}
    </ListBox> :
      <TextField fullWidth autoFocus name="shareCode" autoComplete="off" value={code} disabled={busy} placeholder="6 位字母数字分享码"
        inputProps={{ 'aria-label': '分享码', spellCheck: false, autoCapitalize: 'characters' }}
        sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 }, '& input': { fontFamily: 'monospace', textAlign: 'center', fontSize: 22, letterSpacing: '0.12em' },
          '& input::placeholder': { fontFamily: 'inherit', fontSize: 15, letterSpacing: 0 } }}
        onPaste={e => {
          const v = findHostCode(e.clipboardData.getData('text'))
          e.preventDefault()
          if (v) { setCode(v); setError('') }
          else setError('粘贴的内容里没有认出分享码。')
        }}
        onChange={e => {
          const v = e.target.value.toUpperCase().replace(/[\s-]/g, '').slice(0, 6)
          setCode(v)
          setError(/[^A-HJ-NP-Z2-9]/.test(v) || (v.length === 6 && !isHostCode(v)) ? '分享码格式不对。' : '')
        }}
        onKeyDown={e => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) void submit() }} />}
    <ErrorText text={error} />
  </AskDialog>
}
