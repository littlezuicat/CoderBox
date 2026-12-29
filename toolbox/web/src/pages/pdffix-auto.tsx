// “PDF 修复”页顶上的自动修复：盯着几个文件夹，新来的 PDF 在后台修好并替换原件（逻辑在 py/majing/core/pdfwatch.py）。
import AddRounded from '@mui/icons-material/AddRounded'
import FolderOpenOutlined from '@mui/icons-material/FolderOpenOutlined'
import { Box, Button, Chip, IconButton, Tooltip, Typography, useTheme } from '@mui/material'
import { useEffect, useState } from 'react'

import { api } from '../bridge'
import { rounded } from '../components/common'
import { BarSwitch } from '../components/flow'
import { notify } from '../components/notice'
import { useEvent } from '../hooks'

type Info = { on: boolean; dirs: string[]; backup: string; has_backup: boolean; fixed: number; last: string; problem: string }

export function AutoFix({ active }: { active?: boolean }) {
  const dark = useTheme().palette.mode === 'dark'
  const [info, setInfo] = useState<Info | null>(null)
  const [boot, setBoot] = useState<{ enabled: boolean; supported: boolean } | null>(null)

  // 每次切到这一页都重新问一遍：开机自启在设置里也能改
  useEffect(() => {
    if (active === false) return
    api.pdf_watch_info().then((r: Info) => { if (r) setInfo(r) })
    api.autostart_get().then((r: any) => { if (r) setBoot(r) })
  }, [active])
  useEvent('pdf:watch', (d: Info) => setInfo(d))

  const apply = async (p: Promise<any>) => {
    const r: Info | undefined = await p
    if (!r) return
    setInfo(r)
    if (r.problem) notify(r.problem)
  }
  const setAutostart = async (v: boolean) => {
    const r: any = await api.autostart_set(v)
    if (r?.ok) setBoot(r)
    else notify(r?.error || '没设置成')
  }

  if (!info) return null
  return (
    <Box sx={{ flexShrink: 0, borderRadius: 3, bgcolor: dark ? '#282a36' : '#ffffff', border: 1, borderColor: 'divider', px: 2.4, py: 1.4, mb: 1.4 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', columnGap: 2.4, rowGap: 0.8 }}>
        <BarSwitch label="新 PDF 自动修复" checked={info.on} onChange={(v) => apply(api.pdf_watch_set(v))} />
        <Typography variant="caption" color="text.secondary" sx={{ flex: 1, minWidth: 0 }} noWrap title={info.backup}>
          会替换原文件，原件备份在 {info.backup}
        </Typography>
        {info.has_backup && <Tooltip title="打开备份文件夹"><IconButton size="small" aria-label="打开备份文件夹" onClick={() => api.open_path(info.backup)}><FolderOpenOutlined fontSize="small" /></IconButton></Tooltip>}
        {info.on && boot?.supported && <BarSwitch label="开机自启" checked={boot.enabled} onChange={setAutostart} />}
      </Box>
      {info.on && (
        <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1, mt: 1 }}>
          {info.dirs.map((d) => <Chip key={d} label={d} title={d} onDelete={() => apply(api.pdf_watch_remove_dir(d))} sx={{ maxWidth: 360, borderRadius: 1.5 }} />)}
          <Button size="small" startIcon={<AddRounded />} sx={rounded} onClick={() => apply(api.pdf_watch_add_dir())}>添加文件夹</Button>
        </Box>
      )}
      {info.on && (info.fixed > 0 || info.problem) && (
        <Typography variant="caption" color={info.problem ? 'error' : 'text.secondary'} sx={{ display: 'block', mt: 0.8 }} noWrap title={info.problem || info.last}>
          {info.problem || `已自动修好 ${info.fixed} 个，最近：${info.last}`}
        </Typography>
      )}
    </Box>
  )
}
