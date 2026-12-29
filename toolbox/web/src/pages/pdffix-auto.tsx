// “PDF 修复”页顶上的“划词自动修复”组件：装上以后有个后台进程盯着文件夹，工具箱关着也在修（py/majing/core/pdfagent.py）。
import AddRounded from '@mui/icons-material/AddRounded'
import AutoFixHighRounded from '@mui/icons-material/AutoFixHighRounded'
import DownloadRounded from '@mui/icons-material/DownloadRounded'
import FolderOpenOutlined from '@mui/icons-material/FolderOpenOutlined'
import { alpha, Box, Button, Chip, IconButton, Tooltip, Typography, useTheme } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { rounded } from '../components/common'
import { notify } from '../components/notice'

type Info = { supported: boolean; installed: boolean; running: boolean; dirs: string[]; backup: string; has_backup: boolean; fixed: number; last: string; problem: string; error?: string }

export function AutoFix({ active }: { active?: boolean }) {
  const theme = useTheme()
  const dark = theme.palette.mode === 'dark'
  const [info, setInfo] = useState<Info | null>(null)
  const [doing, setDoing] = useState<'' | 'install' | 'uninstall'>('')
  const working = useRef(false)

  // 干活的是另一个进程：这一页开着时隔几秒问一次它修到哪了
  useEffect(() => {
    if (active === false) return
    const ask = () => { if (!working.current) api.pdf_watch_info().then((r: Info) => { if (r && !working.current) setInfo(r) }) }
    ask()
    const t = window.setInterval(ask, 3000)
    return () => window.clearInterval(t)
  }, [active])

  const apply = async (p: Promise<any>) => {
    const r: Info | undefined = await p
    if (!r) return
    setInfo(r)
    if (r.error) notify(r.error)
  }
  const run = async (what: 'install' | 'uninstall') => {
    working.current = true; setDoing(what)
    try { await apply(what === 'install' ? api.pdf_watch_install() : api.pdf_watch_uninstall()) }
    finally { working.current = false; setDoing('') }
  }

  if (!info?.supported) return null
  const main = theme.palette.primary.main
  return (
    <Box sx={{ flexShrink: 0, borderRadius: 3, bgcolor: dark ? '#282a36' : '#ffffff', border: 1, borderColor: 'divider', px: 2, py: 1.4, mb: 1.4 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
        <Box sx={{ width: 40, height: 40, borderRadius: 1.5, bgcolor: alpha(main, 0.12), color: 'primary.main', display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}><AutoFixHighRounded /></Box>
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <Typography noWrap sx={{ fontWeight: 700, fontSize: 14.5 }}>划词自动修复</Typography>
            <Chip size="small" sx={{ height: 20, fontSize: 11.5, fontWeight: 700, borderRadius: 1 }}
              color={!info.installed ? 'default' : info.running ? 'success' : 'error'} variant={info.installed ? 'filled' : 'outlined'}
              label={!info.installed ? '未安装' : info.running ? '运行中' : '没在运行'} />
          </Box>
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block' }} title={info.backup}>
            {info.installed ? `原件备份在 ${info.backup}` : `安装后开机在后台运行，替换新下载的 PDF，原件备份到 ${info.backup}`}
          </Typography>
        </Box>
        {info.has_backup && <Tooltip title="打开备份文件夹"><IconButton size="small" aria-label="打开备份文件夹" onClick={() => api.open_path(info.backup)}><FolderOpenOutlined fontSize="small" /></IconButton></Tooltip>}
        {info.installed && !info.running && <Button variant="contained" disabled={!!doing} sx={rounded} onClick={() => run('install')}>启动</Button>}
        {info.installed
          ? <Button variant="outlined" color="inherit" disabled={!!doing} sx={{ ...rounded, color: 'text.secondary' }} onClick={() => run('uninstall')}>{doing === 'uninstall' ? '卸载中…' : '卸载'}</Button>
          : <Button variant="contained" disabled={!!doing} startIcon={<DownloadRounded />} sx={{ ...rounded, px: 2.4 }} onClick={() => run('install')}>{doing === 'install' ? '安装中…' : '安装'}</Button>}
      </Box>
      {info.installed && (
        <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1, mt: 1.2 }}>
          {info.dirs.map((d) => <Chip key={d} label={d} title={d} onDelete={info.dirs.length > 1 ? () => apply(api.pdf_watch_remove_dir(d)) : undefined} sx={{ maxWidth: 360, borderRadius: 1.5 }} />)}
          <Button size="small" startIcon={<AddRounded />} sx={rounded} onClick={() => apply(api.pdf_watch_add_dir())}>添加文件夹</Button>
        </Box>
      )}
      {info.installed && (info.fixed > 0 || info.problem) && (
        <Typography variant="caption" color={info.problem ? 'error' : 'text.secondary'} sx={{ display: 'block', mt: 0.8 }} noWrap title={info.problem || info.last}>
          {info.problem || `已修好 ${info.fixed} 个，最近：${info.last}`}
        </Typography>
      )}
    </Box>
  )
}
