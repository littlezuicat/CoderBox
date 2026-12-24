// 防火墙还没放行工具箱：要管理员确认一次，不同意就退出
import { useEffect, useState } from 'react'

import { api } from '../bridge'
import { AskDialog } from './common'

export function FirewallDialog() {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  useEffect(() => { api.fw_need().then((v: any) => setOpen(!!v)).catch(() => {}) }, [])
  const go = async () => {
    setBusy(true)
    const r = await api.fw_confirm(true).catch(() => 'failed')
    setBusy(false)
    if (r !== 'timeout') setOpen(false)                      // 没人理会、自己消失的：留着，回来再点
  }
  return (
    <AskDialog open={open} width={380} title="需要管理员确认一次" text="让 Windows 防火墙放行码境工具箱。不同意就会退出。"
      onCancel={() => api.fw_confirm(false)} closeTip="退出" cancelDisabled={busy} ok={busy ? '等待确认…' : '去确认'} okDisabled={busy} onOk={go} />
  )
}
