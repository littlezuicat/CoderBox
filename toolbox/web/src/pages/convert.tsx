import DownloadOutlined from '@mui/icons-material/DownloadOutlined'
import { Chip, MenuItem, TextField } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { BasePage } from '../components/base-page'
import { Segment, StateChip } from '../components/common'
import { BarSwitch, FileFlow } from '../components/flow'
import { human, useEvent, useSetting } from '../hooks'

const KIND: any = { video: ['视频', 'primary'], audio: ['音频', 'success'], image: ['图片', 'secondary'] }
const VSCALE = [['orig', '视频原尺寸'], ['1080', '最大 1080p'], ['720', '最大 720p'], ['480', '最大 480p']]
const ISCALE = [['orig', '图片原尺寸'], ['2048', '长边 2048'], ['1024', '长边 1024'], ['512', '长边 512']]
const QUALITY = ['balanced', 'high', 'small']

// 一个文件从头到尾都在同一行；失败/取消的可以再转，转好的（done）点开始时跳过
type Item = { path: string; name: string; size: number; kind: string; state: 'idle' | 'wait' | 'run' | 'done' | 'err' | 'cancel'; progress: number | null; info: string; meta: string; out?: string }
const chipOf = (s: Item['state'], p: number | null): StateChip =>
  s === 'run' ? { label: p != null ? `转换中 ${Math.round(p)}%` : '转换中', color: 'primary' } : s === 'err' ? { label: '失败', color: 'error' } : s === 'cancel' ? { label: '已取消', color: 'default' } : { label: '等待', color: 'default' }
const base = (p: string) => p.split(/[\\/]/).pop() || p

const sel = { size: 'small' as const, select: true, sx: { minWidth: 132, maxWidth: 210, '& .MuiOutlinedInput-root': { borderRadius: 2 } } }

export default function ConvertPage({ titleSlot, onBusyChange }: { titleSlot?: React.ReactNode; onBusyChange?: (busy: boolean) => void } = {}) {
  const [items, setItems] = useState<Item[]>([])
  const [busy, setBusy] = useState(false)
  const [batch, setBatch] = useState({ n: 0, done: 0 })
  const [ff, setFf] = useState<boolean | null>(null)
  const [ffPct, setFfPct] = useState<number | null>(null)
  const [targets, setTargets] = useState<any>({ video: [], audio: [], image: [] })
  const [status, setStatus] = useState('')
  const [tv, setTv] = useSetting('cv_video', 'mp4')
  const [ta, setTa] = useSetting('cv_audio', 'mp3')
  const [ti, setTi] = useSetting('cv_image', 'jpg')
  const [quality, setQuality] = useSetting('cv_quality', 0)
  const [vs, setVs] = useSetting('cv_vscale', 'orig')
  const [is, setIs] = useSetting('cv_iscale', 'orig')
  const [autoOpen, setAutoOpen] = useSetting('cv_auto_open', true)
  const batchRef = useRef<string[]>([])         // 这一批的文件路径（后端按序号回报，队列会变，所以按路径找）
  const okRef = useRef(0)
  const lastOut = useRef<string | null>(null)

  const installFf = () => { setFfPct(0); api.ff_download() }
  // 进入工具箱就检查转换组件；没有就自动下载安装（不用点确认）。下载失败的话页面右上角还能点一下重试，下次打开也会再试
  useEffect(() => { api.convert_targets().then(setTargets); api.ff_status().then((r: any) => { setFf(r.ready); if (!r.ready) installFf() }) }, [])
  useEffect(() => { onBusyChange?.(busy) }, [busy, onBusyChange])
  const patch = (path: string, p: Partial<Item>) => setItems((a) => a.map((it) => (it.path === path ? { ...it, ...p } : it)))
  const add = async (paths: string[]) => {
    if (busy) return setStatus('正在转换，等这一批完了再加。')
    const info = await api.file_info(paths, 'media')
    if (!info.length) return setStatus('这些文件不是音视频或图片。')
    setStatus('')
    setItems((a) => {
      const have = new Map(a.map((x) => [x.path.toLowerCase(), x]))
      const again = new Set(info.map((f: any) => f.path.toLowerCase()).filter((k: string) => have.get(k)?.state === 'done'))      // 转好的又拖进来 = 再转一次
      return [...a.map((x) => (again.has(x.path.toLowerCase()) ? { ...x, state: 'idle' as const, progress: null, meta: '', out: undefined } : x)), ...info.filter((f: any) => !have.has(f.path.toLowerCase())).map((f: any): Item => ({ path: f.path, name: f.name, size: f.size, kind: f.kind, state: 'idle', progress: null, info: `${KIND[f.kind][0]} · ${human(f.size)}`, meta: '' }))]
    })
  }
  useEvent('files:convert', (paths: string[]) => add(paths))
  useEvent('ff:progress', (d: any) => setFfPct(Math.round((d.got * 100) / Math.max(1, d.total))))
  useEvent('ff:done', (d: any) => { setFfPct(null); if (d.error) setStatus('下载失败：' + d.error); api.ff_status().then((r: any) => setFf(r.ready)) })
  useEvent('cv:file', (d: any) => {
    const path = batchRef.current[d.idx]; if (!path) return
    if (d.state === 'run') patch(path, { state: 'run', progress: 0, meta: '转换中…' })
    else if (d.state === 'done') {
      okRef.current += 1; lastOut.current = d.output
      patch(path, { state: 'done', progress: null, out: d.output, meta: human(d.size) })
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    } else if (d.state === 'err') { patch(path, { state: 'err', progress: null, meta: d.error }); setBatch((b) => ({ ...b, done: b.done + 1 })) }
    else { patch(path, { state: 'cancel', progress: null, meta: '已取消' }); setBatch((b) => ({ ...b, done: b.done + 1 })) }
  })
  useEvent('cv:progress', (d: any) => { const path = batchRef.current[d.idx]; if (path) patch(path, { progress: d.f * 100, meta: d.eta > 0 ? `剩余约 ${d.eta} 秒` : '转换中…' }) })
  useEvent('cv:done', () => {
    setBusy(false)
    setItems((a) => a.map((x) => (x.state === 'wait' ? { ...x, state: 'idle', meta: '' } : x)))        // 被停止后没轮到的，回到待转状态
    setStatus(okRef.current === batchRef.current.length ? `${okRef.current} 个都转好了` : `转好 ${okRef.current} 个，${batchRef.current.length - okRef.current} 个没成功`)
    if (autoOpen && lastOut.current) api.reveal(lastOut.current)       // 转完自动打开文件所在位置
  })

  const kinds = new Set(items.map((x) => x.kind))
  const show = (k: string) => kinds.has(k)       // 拖进文件后自动识别是视频/音频/图片，只出对应的那一项
  const todo = items.filter((x) => x.state !== 'done')
  const start = async () => {
    if (busy || !todo.length) return
    if (!ff) return setStatus(ffPct != null ? '转换组件正在安装，装好就能转了。' : '转换组件还没装好，点右上角重试。')
    batchRef.current = todo.map((x) => x.path); okRef.current = 0; lastOut.current = null
    setBatch({ n: todo.length, done: 0 })
    setItems((a) => a.map((x) => (x.state === 'done' ? x : { ...x, state: 'wait', progress: null, meta: '' })))
    setBusy(true); setStatus('')
    const pick = { video: tv, audio: ta, image: ti } as any
    const ok = await api.convert_start(todo.map((x) => ({ path: x.path, kind: x.kind, target: pick[x.kind] })), QUALITY[quality], vs, is)
    if (!ok) { setBusy(false); setItems((a) => a.map((x) => (x.state === 'wait' ? { ...x, state: 'idle' } : x))); setStatus('没法开始转换。') }
  }

  const cur = items.find((x) => x.state === 'run')
  const percent = busy && batch.n ? ((batch.done + (cur ? (cur.progress || 0) / 100 : 0)) * 100) / batch.n : null
  const text = busy ? (cur ? `正在转换 ${Math.min(batch.done + 1, batch.n)} / ${batch.n}` : '准备中…') : status

  return (
    <BasePage contentStyle={{ height: '100%' }} title={titleSlot || '格式转换'} header={ff === null || ff ? null
      : <Chip color="warning" variant="outlined" icon={<DownloadOutlined />} clickable={ffPct == null} onClick={ffPct == null ? installFf : undefined}
          label={ffPct != null ? `正在安装转换组件… ${ffPct}%` : '转换组件没装好，点击重试（约 45 MB）'} sx={{ fontWeight: 700, cursor: ffPct == null ? 'pointer' : 'default' }} />}>
      <FileFlow title="拖入或点击选择视频、音频、图片" startLabel="开始转换" busy={busy} text={text} percent={percent} pending={todo.length}
        files={items.map((x) => ({ key: x.path, chip: KIND[x.kind][0], color: KIND[x.kind][1], name: x.out ? base(x.out) : x.name, meta: x.meta || x.info, state: x.state === 'idle' ? undefined : chipOf(x.state, x.progress), progress: x.state === 'run' ? x.progress : null, done: x.state === 'done', out: x.out }))}
        onPick={async () => { const f = await api.pick_files('media'); if (f?.length) add(f) }} onClear={() => { setItems([]); setStatus('') }} onRemove={(i) => { setItems((a) => a.filter((_, k) => k !== i)); setStatus('') }}
        onStart={start} onStop={() => api.convert_stop()}
        settings={<>
          {show('video') && <TextField {...sel} label="视频转成" value={tv} onChange={(e) => setTv(e.target.value)} disabled={busy}>{targets.video.map((t: any) => <MenuItem key={t.key} value={t.key}>{t.label}</MenuItem>)}</TextField>}
          {show('video') && <TextField {...sel} label="视频尺寸" value={vs} onChange={(e) => setVs(e.target.value)} disabled={busy}>{VSCALE.map(([k, l]) => <MenuItem key={k} value={k}>{l}</MenuItem>)}</TextField>}
          {show('audio') && <TextField {...sel} label="音频转成" value={ta} onChange={(e) => setTa(e.target.value)} disabled={busy}>{targets.audio.map((t: any) => <MenuItem key={t.key} value={t.key}>{t.label}</MenuItem>)}</TextField>}
          {show('image') && <TextField {...sel} label="图片转成" value={ti} onChange={(e) => setTi(e.target.value)} disabled={busy}>{targets.image.map((t: any) => <MenuItem key={t.key} value={t.key}>{t.label}</MenuItem>)}</TextField>}
          {show('image') && <TextField {...sel} label="图片尺寸" value={is} onChange={(e) => setIs(e.target.value)} disabled={busy}>{ISCALE.map(([k, l]) => <MenuItem key={k} value={k}>{l}</MenuItem>)}</TextField>}
          <Segment disabled={busy} value={quality} options={['均衡', '高画质', '小体积']} onChange={setQuality} />
          <BarSwitch label="转完打开位置" checked={autoOpen} disabled={busy} onChange={setAutoOpen} />
        </>} />
    </BasePage>
  )
}
