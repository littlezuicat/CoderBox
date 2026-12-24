import { Avatar, Box, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { AskDialog, CornerNotice } from './common'
import { useEvent } from '../hooks'
import { codeText } from './my-name'

export type ShareAskReq = {
  id: string
  uid: string
  name: string
  code: string
  since: number
  expires: number
}

// 同一个人的多条连接（一个客户端会同时开好几条）合并成一项。uid 是他那台电脑的公钥
export function groupSessions(list: any[], skipMembers = false) {
  const m = new Map<string, { key: string; uid: string; label: string; since: number; sids: any[] }>()
  for (const x of list || []) {
    if (skipMembers && x.member) continue
    const g = m.get(x.uid)
    if (g) { g.sids.push(x.sid); g.since = Math.min(g.since, x.since) }
    else m.set(x.uid, { key: x.uid, uid: x.uid, label: x.name || '未命名', since: x.since, sids: [x.sid] })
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

// 有人尝试连接共享电脑时全局弹出授权询问框（名字是对方自己填的，认人靠两边一样的核对码；挂在 App 最外层）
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
  const displayName = cur.name || '未命名'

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
      top={<Avatar sx={{ width: 76, height: 76, mx: 'auto', mb: 1.5, flexShrink: 0, bgcolor: 'primary.main', fontWeight: 700, fontSize: 30 }}>{displayName[0]?.toUpperCase() || '?'}</Avatar>}
      title={<>
        <Box sx={{ fontSize: 20 }}>{displayName}</Box>
        <Box sx={{ mt: 1, fontSize: 15, fontWeight: 600 }}>想连接这台电脑</Box>
        <Box sx={{ mt: 1.6, fontSize: 32, fontWeight: 700, lineHeight: 1.2, fontFamily: 'Consolas, Menlo, Monaco, monospace' }}>{codeText(cur.code)}</Box>
      </>}
      text="核对码和对方屏幕上的不一样，就是有人冒充，不要允许。允许后对方能看到屏幕、操作电脑、修改文件，一小时后自动断开。"
      cancel={`拒绝（${left}）`} cancelDisabled={busy} onCancel={() => reply(false)}
      ok="允许" okDisabled={busy} onOk={() => reply(true)}>
      {reqs.length > 1 && <Typography variant="caption" color="text.secondary" component="div" sx={{ textAlign: 'center' }}>还有 {reqs.length - 1} 个人在等</Typography>}
    </AskDialog>
  )
}
