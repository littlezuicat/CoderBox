// 主机跟着账号走的两个问法：退出登录时账号里的主机留不留，登录后本机原来的主机要不要同步到云端
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { useEvent } from '../hooks'
import { AskDialog, PickDialog } from './common'
import { notify } from './notice'

type Item = { alias: string; name: string }
const naming = (l: Item[]) => l.slice(0, 2).map((x) => x.name).join('、') + (l.length > 2 ? ` 等 ${l.length} 台` : '')

/** 退出登录。两处入口（头像菜单、设置）共用；账号里没有能删的主机时只确认一句。 */
export function SignOutDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [hosts, setHosts] = useState<Item[] | null>(null)
  const [busy, setBusy] = useState('')
  useEffect(() => {
    if (!open) return
    let live = true
    setHosts(null)
    api.account_leaving().then((l: Item[]) => live && setHosts(l || [])).catch(() => live && setHosts([]))
    return () => { live = false }
  }, [open])
  const leave = async (wipe: boolean) => {
    setBusy(wipe ? 'wipe' : 'keep')
    try {
      const r: any = await api.account_unbind(wipe)
      if (r?.left?.length) notify(`${r.left.join('、')} 还没存到云端，没有删除`)
      if (r?.jumps?.length) notify(`${r.jumps.join('、')} 没有删除，本机别的主机要经它中转`)
      if (r?.keys?.length) notify(`没能撤掉 ${r.keys.join('、')} 上的免密登录，这台电脑还能登录它`)
      onClose()
    } catch {
      notify('没能退出登录')
    } finally { setBusy('') }
  }
  const shut = () => { if (!busy) onClose() }
  const show = open && !!hosts
  return (
    <>
      <AskDialog open={show && !hosts!.length} onClose={shut} title="退出登录？" ok={busy ? '正在退出…' : '退出登录'} okColor="error" okDisabled={!!busy} onOk={() => void leave(false)} />
      <PickDialog open={show && hosts!.length > 0} onClose={shut} title="要从本机删除云端同步的主机吗？" text={naming(hosts || [])} busy={!!busy} picks={[
        { title: '保留并退出', sub: busy === 'keep' ? '正在退出…' : '本机还能继续连', onClick: () => void leave(false) },
        { title: '删除并退出', sub: busy === 'wipe' ? '正在删除…' : '云端还在，重新登录就回来', danger: true, onClick: () => void leave(true) },
      ]} />
    </>
  )
}

/** 登录后，本机有不在账号里的主机：问一次。关掉等于只留在本机，以后只问新增的。 */
export function SyncAskDialog() {
  const [hosts, setHosts] = useState<Item[]>([])
  const answered = useRef(false)
  const look = () => { api.host_sync_pending().then((l: Item[]) => { answered.current = false; setHosts(l || []) }).catch(() => { /* 下次同步完还会再问 */ }) }
  useEffect(look, [])
  useEvent('hostsync:ask', look)
  useEvent('account:event', (r: any) => { if (r?.state === 'ok' && !r.status?.bound) setHosts([]) })
  const answer = (up: boolean) => {
    if (answered.current) return
    answered.current = true
    setHosts([])
    api.host_sync_choose(hosts.map((h) => h.alias), up).catch(() => notify('没能同步到云端'))
  }
  return (
    <PickDialog open={hosts.length > 0} onClose={() => answer(false)} title="要把本机的主机同步到云端吗？" text={naming(hosts)} picks={[
      { title: '同步到云端', sub: '你的其他设备也能用', onClick: () => answer(true) },
      { title: '只留在本机', sub: '不进你的账号', onClick: () => answer(false) },
    ]} />
  )
}
