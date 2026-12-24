import { Avatar, Box, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { AskDialog, CornerNotice } from './common'
import { useEvent } from '../hooks'
import { notify } from './notice'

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
export function groupSessions(list: any[], skipMembers = false) {
  const m = new Map<string, { key: string; uid: string; who: string; name: string; avatar: string; label: string; since: number; sids: any[] }>()
  for (const x of list || []) {
    if (x.self || (skipMembers && x.member)) continue                                     // 同账号自己的设备在后台连，不算“有人连上”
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
  const seed = (d: any) => { known.current = new Set(groupSessions(d?.sessions || [], true).map((g) => g.key)) }
  useEffect(() => { api.share_info().then(seed).catch(() => { known.current = new Set() }) }, [])
  useEvent('share:state', (d: any) => {
    if (!d?.on) { known.current = new Set(); return }
    const groups = groupSessions(d.sessions || [], true)      // 成员常来常往，不每次都弹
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
  const [end, setEnd] = useState(0)                          // 这次共享到什么时候结束
  const [now, setNow] = useState(() => Date.now() / 1000)

  useEffect(() => {
    api.share_info().then((d: any) => {
      setEnd(d?.share_until || 0)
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
    setEnd(d.share_until || 0)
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
  const until = end ? `，${new Date(end * 1000).toTimeString().slice(0, 5)} 自动断开` : ''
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
    <AskDialog open center width={350}
      top={<Avatar src={cur.avatar || undefined} sx={{ width: 76, height: 76, mx: 'auto', mb: 1.5, flexShrink: 0, bgcolor: 'primary.main', fontWeight: 700, fontSize: 30 }}>{displayName[0]?.toUpperCase() || '?'}</Avatar>}
      title={<>
        <Box sx={{ fontSize: 20 }}>{displayName}</Box>
        {cur.username && cur.username !== displayName && <Typography noWrap variant="body2" color="text.secondary">@{cur.username}</Typography>}
        <Box sx={{ mt: 1, fontSize: 15, fontWeight: 600 }}>想连接这台电脑</Box>
      </>}
      text={`允许后对方能看到屏幕、操作电脑、修改文件${until}。`}
      cancel={`拒绝（${left}）`} cancelDisabled={busy} onCancel={() => reply(false)}
      ok="允许" okDisabled={busy} onOk={() => reply(true)}>
      {reqs.length > 1 && <Typography variant="caption" color="text.secondary" component="div" sx={{ textAlign: 'center' }}>还有 {reqs.length - 1} 个人在等</Typography>}
    </AskDialog>
  )
}

// 别人分享来的主机由后端直接加进列表，这里只说一声是谁发来的
export function HostShareNotice() {
  useEvent('hostshare:added', (d: any) => {
    if (d?.error) { notify(`${d.from} 分享的主机没能加入：${d.error}`); return }
    const parts = ([['added', '新增'], ['merged', '补了新地址'], ['skipped', '已经有了'], ['failed', '信息不合法没有加入']] as const).filter(([k]) => d[k]?.length).map(([k, t]) => `${t} ${d[k].join('、')}`)
    if (parts.length) notify(`${d.from} 分享了主机给你：${parts.join('，')}`, d.failed?.length ? 'warning' : 'success')
  })
  return null
}
