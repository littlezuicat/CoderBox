import { Alert, Avatar, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { CornerNotice, rounded } from './common'
import { useEvent } from '../hooks'

export type ShareAskReq = {
  id: string
  uid: string
  username: string
  name: string
  avatar: string
  since: number
  expires: number
}

// 同一个人的多条连接（一个客户端会同时开好几条）合并成一项：公网按码境 uid/用户名，其它按来源地址
export function groupSessions(list: any[]) {
  const m = new Map<string, { key: string; uid: string; who: string; name: string; avatar: string; label: string; since: number; sids: any[] }>()
  for (const x of list || []) {
    if (x.self) continue                                     // 同账号自己的设备在后台连，不算“有人连上”
    const pub = x.ip === '127.0.0.1'
    const key = pub ? `w:${x.uid || x.who || ''}` : `i:${x.ip}`
    const g = m.get(key)
    const display = x.name && x.who && x.name !== x.who ? `${x.name} (@${x.who})` : (x.name || (x.who ? `码境用户 ${x.who}` : '公网访客'))
    if (g) { g.sids.push(x.sid); g.since = Math.min(g.since, x.since) }
    else m.set(key, { key, uid: x.uid || '', who: x.who || '', name: x.name || '', avatar: x.avatar || '', label: pub ? display : x.ip, since: x.since, sids: [x.sid] })
  }
  return [...m.values()]
}

// 有新的人连上共享的电脑就在右上角弹一条提示（挂在 App 最外层，不管当前在哪个页面都能看到）
export function ShareToast() {
  const known = useRef<Set<string> | null>(null)
  const [text, setText] = useState('')
  const [open, setOpen] = useState(false)
  const seed = (d: any) => { known.current = new Set(groupSessions(d?.sessions || []).map((g) => g.key)) }
  useEffect(() => { api.share_info().then(seed).catch(() => { known.current = new Set() }) }, [])
  useEvent('share:state', (d: any) => {
    if (!d?.on) { known.current = new Set(); return }
    const groups = groupSessions(d.sessions || [])
    if (known.current) {
      const fresh = groups.filter((g) => !known.current!.has(g.key))
      if (fresh.length) { setText(`${fresh.map((g) => g.label).join('、')} 连上了你的电脑`); setOpen(true) }
    }
    known.current = new Set(groups.map((g) => g.key))
  })
  return (
    <CornerNotice open={open} severity="info" onClose={() => setOpen(false)}>{text}</CornerNotice>
  )
}

// 有人尝试连接共享电脑时全局弹出授权询问框（显示主控的码境用户名与头像，挂在 App 最外层）
export function ShareApprovalDialog() {
  const [reqs, setReqs] = useState<ShareAskReq[]>([])
  const [busy, setBusy] = useState(false)
  const [now, setNow] = useState(() => Date.now() / 1000)

  useEffect(() => {
    api.share_info().then((d: any) => {
      if (d?.on && Array.isArray(d.pending) && d.pending.length) setReqs(d.pending)
    }).catch(() => { /* */ })
  }, [])

  useEvent('share:ask', (req: ShareAskReq) => {
    if (!req?.id) return
    setReqs((prev) => (prev.some((x) => x.id === req.id) ? prev : [...prev, req]))
    setNow(Date.now() / 1000)
  })

  useEvent('share:state', (d: any) => {
    if (!d?.on) { setReqs([]); setBusy(false); return }
    if (Array.isArray(d.pending)) {
      setReqs(d.pending)
      if (!d.pending.length) setBusy(false)
    }
  })

  const cur = reqs[0] || null
  useEffect(() => {
    if (!cur) return
    const t = setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => clearInterval(t)
  }, [cur?.id])

  if (!cur) return null
  const left = Math.max(0, Math.ceil((cur.expires || (cur.since + 60)) - now))
  const displayName = cur.name || cur.username || '码境用户'

  const reply = async (allow: boolean) => {
    if (busy) return
    setBusy(true)
    try {
      await api.share_respond(cur.id, allow)
    } finally {
      setBusy(false)
      setReqs((prev) => prev.filter((x) => x.id !== cur.id))
    }
  }

  return (
    <Dialog open maxWidth="xs" fullWidth disableEscapeKeyDown PaperProps={{ sx: { borderRadius: 3 } }}>
      <DialogTitle sx={{ fontWeight: 700, pb: 1, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <span>远程连接请求</span>
        {reqs.length > 1 && <Typography variant="caption" color="text.secondary">还有 {reqs.length - 1} 个等待中</Typography>}
      </DialogTitle>
      <DialogContent sx={{ pt: '8px !important' }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.8, p: 1.5, mb: 1.5, borderRadius: 2, bgcolor: 'action.hover' }}>
          <Avatar src={cur.avatar || undefined} sx={{ width: 52, height: 52, bgcolor: 'primary.main', fontWeight: 700, fontSize: 20 }}>
            {displayName[0]?.toUpperCase() || '?'}
          </Avatar>
          <Box sx={{ minWidth: 0 }}>
            <Typography noWrap sx={{ fontWeight: 700, fontSize: 16 }}>{displayName}</Typography>
            {cur.username && <Typography noWrap variant="caption" color="text.secondary">@{cur.username}</Typography>}
          </Box>
        </Box>
        <Typography variant="body2" sx={{ lineHeight: 1.75 }}>
          该码境用户正在请求远程连接你的电脑（允许后可使用命令行、读写文件及远程桌面）。
        </Typography>
        <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 0.8 }}>
          允许后，本次会话期间该用户无需再次确认，退出工具箱后自动撤销（剩余 {left} 秒）。
        </Typography>
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2, gap: 1 }}>
        <Button variant="outlined" color="inherit" sx={rounded} disabled={busy} onClick={() => reply(false)}>拒绝</Button>
        <Button variant="contained" sx={rounded} disabled={busy} onClick={() => reply(true)}>允许连接</Button>
      </DialogActions>
    </Dialog>
  )
}

export type SharedHostItem = {
  alias: string
  remark?: string
  host: string
  port: number
  user: string
  addrs?: { host: string; port: number }[]
  password?: string
  private_key_pem?: string
}

export type HostShareOffer = {
  id: string
  from_uid: string
  from_user: string
  from_name: string
  from_avatar: string
  hosts: SharedHostItem[]
  created_at: number
}

// 收到他人跨账号分享主机配置时，全局弹出接受确认框（所有登录同一账号的设备同时弹出，任一设备处理后其余自动关闭）
export function HostShareOfferDialog() {
  const [offers, setOffers] = useState<HostShareOffer[]>([])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [toast, setToast] = useState<{ open: boolean; text: string; severity: 'success' | 'info' | 'error' }>({ open: false, text: '', severity: 'success' })

  useEffect(() => {
    api.ssh_share_pending().then((r: any) => {
      if (r?.ok && Array.isArray(r.offers) && r.offers.length) {
        setOffers((prev) => {
          const ids = new Set(prev.map((x) => x.id))
          return [...prev, ...r.offers.filter((o: HostShareOffer) => o?.id && !ids.has(o.id))]
        })
      }
    }).catch(() => { /* */ })
  }, [])

  useEvent('hostshare:offer', (offer: HostShareOffer) => {
    if (!offer?.id) return
    setErr('')
    setOffers((prev) => (prev.some((x) => x.id === offer.id) ? prev : [...prev, offer]))
  })

  useEvent('hostshare:done', (d: any) => {
    if (!d?.id) return
    setOffers((prev) => prev.filter((x) => x.id !== d.id))
    setBusy(false)
    setErr('')
  })

  const cur = offers[0] || null
  const displayName = cur ? (cur.from_name || cur.from_user || '码境用户') : ''

  const respond = async (accept: boolean) => {
    if (!cur || busy) return
    setBusy(true)
    setErr('')
    try {
      const r: any = await api.ssh_share_respond(cur.id, accept)
      if (!r?.ok) {
        setErr(r?.error || '处理分享请求失败，请稍后重试')
        setBusy(false)
        return
      }
      setOffers((prev) => prev.filter((x) => x.id !== cur.id))
      if (accept) {
        const parts: string[] = []
        const addN = (r.added || []).length
        const mrgN = (r.merged || []).length
        const skpN = (r.skipped || []).length
        if (addN) parts.push(`新增 ${addN} 台`)
        if (mrgN) parts.push(`合并 IP 池 ${mrgN} 台`)
        if (skpN) parts.push(`过滤同主机 ${skpN} 台`)
        setToast({
          open: true,
          severity: 'success',
          text: `已接受来自 ${displayName} 的主机分享（${parts.join('，') || '已完成'}），正在同步至所有设备`,
        })
      }
    } catch (e: any) {
      setErr(e?.message || '处理分享请求失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      {cur && (
        <Dialog open maxWidth="xs" fullWidth disableEscapeKeyDown PaperProps={{ sx: { borderRadius: 3 } }}>
          <DialogTitle sx={{ fontWeight: 700, pb: 1, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <span>收到主机配置分享</span>
            {offers.length > 1 && <Typography variant="caption" color="text.secondary">还有 {offers.length - 1} 条待处理</Typography>}
          </DialogTitle>
          <DialogContent sx={{ pt: '8px !important' }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, p: 1.4, mb: 1.5, borderRadius: 2, bgcolor: 'action.hover' }}>
              <Avatar src={cur.from_avatar || undefined} sx={{ width: 46, height: 46, bgcolor: 'primary.main', fontWeight: 700, fontSize: 18 }}>
                {displayName[0]?.toUpperCase() || '?'}
              </Avatar>
              <Box sx={{ minWidth: 0 }}>
                <Typography noWrap sx={{ fontWeight: 700, fontSize: 15 }}>{displayName}</Typography>
                <Typography noWrap variant="caption" color="text.secondary">
                  {cur.from_user ? `@${cur.from_user} · ` : ''}向你分享了 {cur.hosts.length} 台主机
                </Typography>
              </Box>
            </Box>
            <Box sx={{ maxHeight: 190, overflowY: 'auto', mb: 1.4, border: 1, borderColor: 'divider', borderRadius: 2, px: 1.2, py: 0.8 }}>
              {cur.hosts.map((h, idx) => {
                const addrCnt = (h.addrs || []).length
                return (
                  <Box key={`${h.alias}-${idx}`} sx={{ py: 0.65, borderBottom: idx < cur.hosts.length - 1 ? 1 : 0, borderColor: 'divider' }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.8, flexWrap: 'wrap' }}>
                      <Typography sx={{ fontWeight: 700, fontSize: 13.5 }}>{h.remark || h.alias}</Typography>
                      {h.remark && h.remark !== h.alias && (
                        <Typography variant="caption" color="text.secondary">({h.alias})</Typography>
                      )}
                      {addrCnt > 1 && <Chip size="small" label={`${addrCnt} 个地址`} sx={{ height: 18, fontSize: 11 }} />}
                      {(h.private_key_pem || h.password) && (
                        <Chip size="small" color="success" variant="outlined" label="可直连" sx={{ height: 18, fontSize: 11 }} />
                      )}
                    </Box>
                    <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'Consolas, monospace' }}>
                      {h.user || 'root'}@{h.host}{h.port && h.port !== 22 ? `:${h.port}` : ''}
                    </Typography>
                  </Box>
                )
              })}
            </Box>
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', lineHeight: 1.65 }}>
              接受后将自动更新你账号下的所有设备；若已存在同一台主机将自动过滤重复，不同地址会自动合并到 IP 池。
            </Typography>
            {err && <Alert severity="error" sx={{ mt: 1.2, borderRadius: 2, py: 0.25 }}>{err}</Alert>}
          </DialogContent>
          <DialogActions sx={{ px: 3, pb: 2, gap: 1 }}>
            <Button variant="outlined" color="inherit" sx={rounded} disabled={busy} onClick={() => respond(false)}>拒绝</Button>
            <Button variant="contained" sx={rounded} disabled={busy} onClick={() => respond(true)}>
              {busy ? '处理中…' : '接受并同步'}
            </Button>
          </DialogActions>
        </Dialog>
      )}
      <CornerNotice open={toast.open} severity={toast.severity} onClose={() => setToast((t) => ({ ...t, open: false }))}>
        {toast.text}
      </CornerNotice>
    </>
  )
}
