import { Chip } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { BasePage } from '../components/base-page'
import { Segment, StateChip } from '../components/common'
import { BarSwitch, FileFlow } from '../components/flow'
import { human, useEvent, useSetting } from '../hooks'
import { OS } from '../ide/os-words'

const RES = ['1080P', '2K', '4K', '6K']
const WIDTH = [1920, 2560, 3840, 5760]

// 一个文件从头到尾都在同一行；失败/取消的可以再转，转好的（done）点开始时跳过
type Q = { path: string; name: string; size: number; state: 'idle' | 'wait' | 'run' | 'done' | 'err' | 'cancel'; progress: number | null; info: string; meta: string; out?: string }

const chipOf = (s: Q['state'], p: number | null): StateChip =>
  s === 'run' ? { label: p != null ? `转换中 ${Math.round(p)}%` : '转换中', color: 'primary' } : s === 'err' ? { label: '失败', color: 'error' } : s === 'cancel' ? { label: '已取消', color: 'default' } : { label: '等待', color: 'default' }
const base = (p: string) => p.split(/[\\/]/).pop() || p

export default function PptPage({ onBusyChange }: { onBusyChange?: (busy: boolean) => void } = {}) {
  const [items, setItems] = useState<Q[]>([])
  const [busy, setBusy] = useState(false)
  const [batch, setBatch] = useState({ n: 0, done: 0 })
  const [engine, setEngine] = useState<string | null | undefined>(undefined)
  const [status, setStatus] = useState('')
  const [stopping, setStopping] = useState(false)
  const [res, setRes] = useSetting('ppt_res4k', 2)
  const [notes, setNotes] = useSetting('ppt_notes', true)
  const [autoOpen, setAutoOpen] = useSetting('ppt_auto_open', true)
  const batchRef = useRef<string[]>([])         // 这一批的文件路径（后端按序号回报，队列会变，所以按路径找）
  const okRef = useRef(0)
  const lastOut = useRef<string | null>(null)

  useEffect(() => { api.ppt_detect().then((e: any) => setEngine(e)) }, [])
  useEffect(() => { onBusyChange?.(busy) }, [busy, onBusyChange])

  const patch = (path: string, p: Partial<Q>) => setItems((a) => a.map((it) => (it.path === path ? { ...it, ...p } : it)))
  const add = async (paths: string[]) => {
    if (busy) return setStatus('正在转换，等这一批完了再加。')
    const info = await api.file_info(paths, 'ppt')
    if (!info.length) return setStatus('没有可以转换的演示文稿。')
    setStatus('')
    setItems((a) => {
      const have = new Map(a.map((x) => [x.path.toLowerCase(), x]))
      const again = new Set(info.map((f: any) => f.path.toLowerCase()).filter((k: string) => have.get(k)?.state === 'done'))      // 转好的又拖进来 = 再转一次
      return [...a.map((x) => (again.has(x.path.toLowerCase()) ? { ...x, state: 'idle' as const, progress: null, meta: '', out: undefined } : x)), ...info.filter((f: any) => !have.has(f.path.toLowerCase())).map((f: any): Q => ({ path: f.path, name: f.name, size: f.size, state: 'idle', progress: null, info: human(f.size), meta: '' }))]
    })
  }
  useEvent('files:ppt', (paths: string[]) => add(paths))
  useEvent('ppt:engine', (n: string) => n && setEngine(n))
  useEvent('ppt:file', (d: any) => {
    const path = batchRef.current[d.idx]; if (!path) return
    if (d.state === 'run') patch(path, { state: 'run', progress: 0, meta: '正在转换…' })
    else if (d.state === 'done') {
      okRef.current += 1; lastOut.current = d.output
      patch(path, { state: 'done', progress: null, out: d.output, meta: `${d.pages} 页 · ${d.w}×${d.h}${d.warning ? ' · ' + d.warning : ''}` })
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    } else if (d.state === 'err') { patch(path, { state: 'err', progress: null, meta: d.error }); setBatch((b) => ({ ...b, done: b.done + 1 })) }
    else { patch(path, { state: 'cancel', progress: null, meta: '已取消' }); setBatch((b) => ({ ...b, done: b.done + 1 })) }
  })
  useEvent('ppt:progress', (d: any) => { const path = batchRef.current[d.idx]; if (path) patch(path, { progress: (d.i * 100) / Math.max(1, d.n), meta: `正在导出第 ${d.i} / ${d.n} 页` }) })
  useEvent('ppt:done', () => {
    setBusy(false); setStopping(false)
    setItems((a) => a.map((x) => (x.state === 'wait' ? { ...x, state: 'idle', meta: '' } : x)))        // 被停止后没轮到的，回到待转状态
    setStatus(okRef.current === batchRef.current.length ? `${okRef.current} 个都转好了` : `转好 ${okRef.current} 个，${batchRef.current.length - okRef.current} 个没成功`)
    if (autoOpen && lastOut.current) api.reveal(lastOut.current)       // 转完自动打开文件所在位置
  })

  const todo = items.filter((x) => x.state !== 'done')
  const start = async () => {
    if (busy || !todo.length) return
    batchRef.current = todo.map((x) => x.path); okRef.current = 0; lastOut.current = null
    setBatch({ n: todo.length, done: 0 })
    setItems((a) => a.map((x) => (x.state === 'done' ? x : { ...x, state: 'wait', progress: null, meta: '' })))
    setBusy(true); setStatus('')
    await api.ppt_start(batchRef.current, { width: WIDTH[res], jpeg: false, notes, skipHidden: true })
  }

  const cur = items.find((x) => x.state === 'run')
  const percent = busy && batch.n ? ((batch.done + (cur ? (cur.progress || 0) / 100 : 0)) * 100) / batch.n : null
  const text = busy ? stopping ? '正在停止…' : (cur ? `正在转换 ${Math.min(batch.done + 1, batch.n)} / ${batch.n}` : '准备中…') : status

  return (
    <BasePage contentStyle={{ height: '100%' }} title="PPT 定图" info="把每页变成高清图片装回 PPT，换电脑也不会乱版。" header={engine === undefined || engine ? null : <Chip color="warning" variant="outlined" label={OS === 'win' ? '没找到 PowerPoint 或 WPS' : '没找到 LibreOffice'} sx={{ fontWeight: 700 }} />}>
      <FileFlow title="拖入或点击选择 PPT" startLabel="开始转换" busy={busy} text={text} percent={percent} pending={todo.length}
        files={items.map((x) => ({ key: x.path, chip: 'PPT', color: 'warning', name: x.out ? base(x.out) : x.name, meta: x.meta || x.info, state: x.state === 'idle' ? undefined : chipOf(x.state, x.progress), progress: x.state === 'run' ? x.progress : null, done: x.state === 'done', out: x.out }))}
        onPick={async () => { const f = await api.pick_files('ppt'); if (f?.length) add(f) }} onClear={() => { setItems([]); setStatus('') }} onRemove={(i) => { setItems((a) => a.filter((_, k) => k !== i)); setStatus('') }}
        onStart={start} onStop={() => { api.ppt_stop(); setStopping(true) }}
        settings={<>
          <Segment disabled={busy} value={res} options={RES} onChange={setRes} />
          <BarSwitch label="保留备注" checked={notes} disabled={busy} onChange={setNotes} />
          <BarSwitch label="转完打开位置" checked={autoOpen} disabled={busy} onChange={setAutoOpen} />
        </>} />
    </BasePage>
  )
}
