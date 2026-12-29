// “PDF 修复”页：“划词自动修复”组件的介绍、安装卸载和修复进度。装上以后有个后台进程盯着文件夹，工具箱关着也在修
// （py/majing/core/pdfagent.py）。用不了这个组件的系统（macOS / Linux）显示 fallback，也就是手动拖文件修。
import AutoFixHighRounded from '@mui/icons-material/AutoFixHighRounded'
import CheckCircleRounded from '@mui/icons-material/CheckCircleRounded'
import DeleteOutlineRounded from '@mui/icons-material/DeleteOutlineRounded'
import DownloadRounded from '@mui/icons-material/DownloadRounded'
import ErrorRounded from '@mui/icons-material/ErrorRounded'
import FolderRounded from '@mui/icons-material/FolderRounded'
import RemoveCircleRounded from '@mui/icons-material/RemoveCircleRounded'
import ScheduleRounded from '@mui/icons-material/ScheduleRounded'
import { alpha, Box, Button, ButtonBase, Chip, CircularProgress, IconButton, LinearProgress, Tooltip, Typography, useTheme } from '@mui/material'
import { ReactNode, useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { AskDialog, rounded } from '../components/common'
import { notify } from '../components/notice'

type Done = { name: string; path: string; time: number; result: 'fixed' | 'skipped' | 'failed'; note: string; seconds: number }
type Old = { id: string; name: string; path: string; time: number; size: number }
type Info = {
  supported: boolean; installed: boolean; running: boolean; dir: string; recycle: Old[]; fixed: number; skipped: number; waiting: number
  current: { name: string; page: number; pages: number } | null; queue: string[]; open: string[]; recent: Done[]; problem: string; error?: string
}

const STEPS = [
  ['选文件夹', '里面已有的英文论文会全部修一遍，以后新放进来的也自动修。'],
  ['安装', '后台运行，开机自动启动，工具箱关着也在修。'],
  ['直接打开', '还没修完就打开，会停在“正在打开”，修完自动进去。'],
]

const mb = (n: number) => `${(n / 1048576).toFixed(n < 10485760 ? 1 : 0)} MB`
const folderOf = (p: string) => p.replace(/[\\/][^\\/]*$/, '')

function when(t: number) {
  const d = new Date(t * 1000), now = new Date()
  const two = (n: number) => String(n).padStart(2, '0')
  const clock = `${two(d.getHours())}:${two(d.getMinutes())}`
  return d.toDateString() === now.toDateString() ? `今天 ${clock}` : `${d.getMonth() + 1}-${d.getDate()} ${clock}`
}

export function AutoFix({ active, fallback }: { active?: boolean; fallback: ReactNode }) {
  const theme = useTheme()
  const dark = theme.palette.mode === 'dark'
  const [info, setInfo] = useState<Info | null>(null)
  const [doing, setDoing] = useState<'' | 'install' | 'uninstall'>('')
  const [tab, setTab] = useState<'progress' | 'recycle'>('progress')
  const [ask, setAsk] = useState<{ title: string; text: string; ok: string; go: () => Promise<any> } | null>(null)
  const working = useRef(false)
  const busy = !!(info?.current || info?.queue?.length)

  // 干活的是另一个进程：这一页开着时隔一会儿问一次它修到哪了，正在修的时候问得勤一点
  useEffect(() => {
    if (active === false) return
    const ask = () => { if (!working.current) api.pdf_watch_info().then((r: Info) => { if (r && !working.current) setInfo(r) }) }
    ask()
    const t = window.setInterval(ask, busy ? 700 : 2000)
    return () => window.clearInterval(t)
  }, [active, busy])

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

  if (!info) return null
  if (!info.supported) return <>{fallback}</>

  const main = theme.palette.primary.main
  const card = { borderRadius: 3, bgcolor: dark ? '#282a36' : '#ffffff', border: 1, borderColor: 'divider', px: 2, py: 1.6 } as const
  const cur = info.current
  const empty = !cur && !info.queue.length && !info.open.length && !info.recent.length

  return (
    <Box sx={{ height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column', gap: 1.4 }}>
      <Box sx={{ ...card, flexShrink: 0 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
          <Box sx={{ width: 40, height: 40, borderRadius: 1.5, bgcolor: alpha(main, 0.12), color: 'primary.main', display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}><AutoFixHighRounded /></Box>
          <Box sx={{ flex: 1, minWidth: 0, display: 'flex', alignItems: 'center', gap: 1 }}>
            <Typography noWrap sx={{ fontWeight: 700, fontSize: 15.5 }}>划词自动修复</Typography>
            <Chip size="small" sx={{ height: 20, fontSize: 11.5, fontWeight: 700, borderRadius: 1 }}
              color={!info.installed ? 'default' : info.running ? 'success' : 'error'} variant={info.installed ? 'filled' : 'outlined'}
              label={!info.installed ? '未安装' : info.running ? '运行中' : '没在运行'} />
          </Box>
          {info.installed && !info.running && <Button variant="contained" disabled={!!doing} sx={rounded} onClick={() => run('install')}>启动</Button>}
          {info.installed
            ? <Button variant="outlined" color="inherit" disabled={!!doing} sx={{ ...rounded, color: 'text.secondary' }} onClick={() => run('uninstall')}>{doing === 'uninstall' ? '卸载中…' : '卸载'}</Button>
            : <Button variant="contained" disabled={!!doing} startIcon={<DownloadRounded />} sx={{ ...rounded, px: 2.4 }} onClick={() => run('install')}>{doing === 'install' ? '安装中…' : '安装'}</Button>}
        </Box>

        <Typography variant="body2" sx={{ mt: 1.2 }}>有些论文 PDF 在 WPS 里划词、翻译时会画歪。它在后台把英文论文修好，版面看起来不变。只改认得出是英文论文的，中文文件、发票、合同、幻灯片等一律不动。</Typography>
        <Box sx={{ mt: 1.2, display: 'flex', flexDirection: 'column', gap: 0.8 }}>
          {STEPS.map(([title, text], i) => (
            <Box key={title} sx={{ display: 'flex', alignItems: 'baseline', gap: 1 }}>
              <Box sx={{ width: 18, height: 18, borderRadius: '50%', bgcolor: alpha(main, 0.12), color: 'primary.main', fontSize: 11.5, fontWeight: 700, display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0, alignSelf: 'flex-start', mt: '1px' }}>{i + 1}</Box>
              <Typography variant="body2" color="text.secondary"><Box component="span" sx={{ color: 'text.primary', fontWeight: 700, mr: 1 }}>{title}</Box>{text}</Typography>
            </Box>
          ))}
        </Box>

        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 1.4, pl: 1.2, pr: 0.6, py: 0.6, border: 1, borderColor: 'divider', borderRadius: 2 }}>
          <FolderRounded sx={{ fontSize: 19, color: 'primary.main', flexShrink: 0 }} />
          <Typography variant="body2" noWrap title={info.dir} sx={{ flex: 1, minWidth: 0 }}>{info.dir}</Typography>
          <Button size="small" sx={{ ...rounded, flexShrink: 0 }} onClick={() => apply(api.pdf_watch_choose_dir())}>更换文件夹</Button>
        </Box>
        <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.8 }}>修好的版本会替换原文件（名字不变），原件收在回收站，随时能找回。</Typography>
      </Box>

      <Box sx={{ ...card, flex: 1, minHeight: 150, display: 'flex', flexDirection: 'column' }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 0.8 }}>
          {([['progress', '修复进度'], ['recycle', info.recycle.length ? `回收站 ${info.recycle.length}` : '回收站']] as const).map(([key, label]) => (
            <ButtonBase key={key} onClick={() => setTab(key)} sx={{ px: 1.4, py: 0.5, borderRadius: 1.5, fontSize: 13.5, fontWeight: 700, color: tab === key ? 'primary.main' : 'text.secondary', bgcolor: tab === key ? alpha(main, 0.12) : 'transparent' }}>{label}</ButtonBase>
          ))}
          <Box sx={{ flex: 1 }} />
          {tab === 'progress' && info.fixed + info.skipped + info.waiting > 0 && (
            <Typography variant="caption" color="text.secondary">{info.waiting ? `还剩 ${info.waiting} 个 · ` : ''}已修好 {info.fixed} · 没改 {info.skipped}</Typography>
          )}
          {tab === 'recycle' && info.recycle.length > 0 && <>
            <Typography variant="caption" color="text.secondary">占用 {mb(info.recycle.reduce((n, x) => n + x.size, 0))}</Typography>
            <Button size="small" color="error" sx={rounded} onClick={() => setAsk({ title: '清空回收站？', text: `${info.recycle.length} 个原件会永久删除，修好的文件不受影响。`, ok: '清空', go: () => api.pdf_recycle_clear() })}>清空</Button>
          </>}
        </Box>
        {tab === 'progress' && info.problem && <Typography variant="caption" color="error" sx={{ display: 'block', mb: 0.6 }} title={info.problem}>{info.problem}</Typography>}
        <Box sx={{ flex: 1, minHeight: 0, overflowY: 'auto' }}>
          {tab === 'recycle' && !info.recycle.length && (
            <Box sx={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
              <Typography variant="body2" color="text.secondary">回收站是空的</Typography>
            </Box>
          )}
          {tab === 'recycle' && info.recycle.map((x) => (
            <Box key={x.id} sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.7, px: 1, borderRadius: 2, '&:hover': { bgcolor: 'action.hover' } }}>
              <Box sx={{ flex: 1, minWidth: 0 }} title={x.path}>
                <Typography variant="body2" noWrap>{x.name}</Typography>
                <Typography variant="caption" color="text.secondary" noWrap sx={{ display: 'block' }}>{when(x.time)} · {mb(x.size)} · {folderOf(x.path)}</Typography>
              </Box>
              <Button size="small" variant="outlined" sx={{ ...rounded, flexShrink: 0 }} onClick={() => apply(api.pdf_recycle_restore(x.id))}>找回</Button>
              <Tooltip title="永久删除"><IconButton size="small" aria-label="永久删除" onClick={() => setAsk({ title: '永久删除这个原件？', text: `${x.name} 的原件删掉后找不回来。`, ok: '删除', go: () => api.pdf_recycle_delete(x.id) })}><DeleteOutlineRounded fontSize="small" /></IconButton></Tooltip>
            </Box>
          ))}
          {tab === 'progress' && empty && (
            <Box sx={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
              <Typography variant="body2" color="text.secondary">{info.installed ? '还没有修过文件' : '安装后在这里看到正在修和修好的文件'}</Typography>
            </Box>
          )}
          {tab === 'progress' && cur && (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.2, py: 0.9, px: 1, borderRadius: 2, bgcolor: alpha(main, 0.08) }}>
              <CircularProgress size={18} />
              <Box sx={{ flex: 1, minWidth: 0 }}>
                <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 1 }}>
                  <Typography variant="body2" noWrap title={cur.name} sx={{ fontWeight: 700 }}>{cur.name}</Typography>
                  <Typography variant="caption" color="primary" sx={{ flexShrink: 0 }}>{cur.pages ? `正在修 ${cur.page} / ${cur.pages} 页` : '正在修'}</Typography>
                </Box>
                <LinearProgress variant={cur.pages && cur.page < cur.pages ? 'determinate' : 'indeterminate'} value={cur.pages ? (cur.page * 100) / cur.pages : 0} sx={{ mt: 0.6, borderRadius: 1 }} />
              </Box>
            </Box>
          )}
          {tab === 'progress' && info.queue.map((name, i) => (
            <Box key={`${name}-${i}`} sx={{ display: 'flex', alignItems: 'center', gap: 1.2, py: 0.7, px: 1 }}>
              <ScheduleRounded sx={{ fontSize: 18, color: 'text.disabled' }} />
              <Typography variant="body2" noWrap title={name} sx={{ flex: 1 }}>{name}</Typography>
              <Typography variant="caption" color="text.secondary">排队中</Typography>
            </Box>
          ))}
          {tab === 'progress' && info.waiting > info.queue.length && (
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', px: 1, py: 0.4 }}>还有 {info.waiting - info.queue.length} 个在排队</Typography>
          )}
          {tab === 'progress' && info.open.map((name, i) => (
            <Box key={`open-${name}-${i}`} sx={{ display: 'flex', alignItems: 'center', gap: 1.2, py: 0.7, px: 1 }}>
              <ScheduleRounded sx={{ fontSize: 18, color: 'text.disabled' }} />
              <Typography variant="body2" noWrap title={name} sx={{ flex: 1 }}>{name}</Typography>
              <Typography variant="caption" color="text.secondary" sx={{ flexShrink: 0 }}>正开着，关掉后自动修</Typography>
            </Box>
          ))}
          {tab === 'progress' && info.recent.map((r) => (
            <ButtonBase key={r.path} onClick={() => api.open_path(r.path)} title={r.path} sx={{ width: '100%', display: 'flex', alignItems: 'center', gap: 1.2, py: 0.7, px: 1, borderRadius: 2, textAlign: 'left', '&:hover': { bgcolor: 'action.hover' } }}>
              {r.result === 'fixed' ? <CheckCircleRounded color="success" sx={{ fontSize: 18 }} />
                : r.result === 'failed' ? <ErrorRounded color="error" sx={{ fontSize: 18 }} />
                  : <RemoveCircleRounded sx={{ fontSize: 18, color: 'text.disabled' }} />}
              <Box sx={{ flex: 1, minWidth: 0 }}>
                <Typography variant="body2" noWrap>{r.name}</Typography>
                <Typography variant="caption" color={r.result === 'failed' ? 'error' : 'text.secondary'} noWrap sx={{ display: 'block' }}>
                  {r.result === 'fixed' ? `已修好${r.seconds ? ` · 用时 ${r.seconds} 秒` : ''}` : `${r.result === 'failed' ? '没修成' : '没改'}：${r.note || '不适用'}`}
                </Typography>
              </Box>
              <Typography variant="caption" color="text.secondary" sx={{ flexShrink: 0 }}>{when(r.time)}</Typography>
            </ButtonBase>
          ))}
        </Box>
      </Box>
      <AskDialog open={!!ask} onClose={() => setAsk(null)} title={ask?.title || ''} text={ask?.text} ok={ask?.ok || ''} okColor="error"
        onOk={() => { const go = ask!.go; setAsk(null); apply(go()) }} />
    </Box>
  )
}
