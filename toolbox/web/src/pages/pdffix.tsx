// PDF 划词修复：输出修复后的新 PDF（不修改源文件），版式和 PPT 定图 / 格式转换共用 components/flow.tsx。
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { BasePage } from '../components/base-page'
import { StateChip } from '../components/common'
import { BarSwitch, FileFlow } from '../components/flow'
import { human, useEvent, useSetting } from '../hooks'
import { AutoFix } from './pdffix-auto'

type SkipReason = 'already_fixed' | 'no_text' | 'unsupported_fonts'

type Q = {
  path: string
  name: string
  size: number
  pages: number | null
  state: 'idle' | 'wait' | 'run' | 'done' | 'skip' | 'err' | 'cancel'
  skipReason?: SkipReason
  progress: number | null
  info: string
  meta: string
  out?: string
}

const base = (p: string) => p.split(/[\\/]/).pop() || p

const SKIP_TEXT: Record<SkipReason, string> = {
  already_fixed: '已包含 WOV 修复标记，自动跳过避免重复处理',
  no_text: '未检测到可修复的文字层（可能是扫描件），已跳过',
  unsupported_fonts: '字体未嵌入或暂不支持，已跳过',
}

function chipOf(x: Q): StateChip | undefined {
  if (x.state === 'idle' || x.state === 'done') return undefined
  if (x.state === 'run') return { label: x.progress != null ? `修复中 ${Math.round(x.progress)}%` : '修复中', color: 'primary' }
  if (x.state === 'skip') {
    if (x.skipReason === 'already_fixed') return { label: '已修复过', color: 'success' }
    if (x.skipReason === 'unsupported_fonts') return { label: '暂不支持', color: 'warning' }
    return { label: '无需修复', color: 'default' }
  }
  if (x.state === 'err') return { label: '失败', color: 'error' }
  if (x.state === 'cancel') return { label: '已取消', color: 'default' }
  return { label: '等待', color: 'default' }
}

export default function PdfFixPage({ active, onBusyChange }: { active?: boolean; onBusyChange?: (busy: boolean) => void } = {}) {
  const [items, setItems] = useState<Q[]>([])
  const [busy, setBusy] = useState(false)
  const [batch, setBatch] = useState({ n: 0, done: 0 })
  const [status, setStatus] = useState('')
  const [stopping, setStopping] = useState(false)
  const [autoOpen, setAutoOpen] = useSetting('pdf_auto_open', true)
  const itemsRef = useRef(items); itemsRef.current = items
  const batchRef = useRef<string[]>([])
  const statRef = useRef({ ok: 0, skip: 0, err: 0 })
  const lastOut = useRef<string | null>(null)

  useEffect(() => { onBusyChange?.(busy) }, [busy, onBusyChange])

  const patch = (path: string, p: Partial<Q>) => setItems((a) => a.map((it) => (it.path === path ? { ...it, ...p } : it)))

  const add = async (paths: string[]) => {
    if (busy) return setStatus('正在修复，等这一批完了再加。')
    const info = await api.file_info(paths, 'pdf')
    if (!info.length) return setStatus('没有可以修复的 PDF 文件。')
    setStatus('')
    const again = new Set(info.map((f: any) => f.path.toLowerCase()))
    setItems((a) => a.map((x) => (x.state === 'done' && again.has(x.path.toLowerCase()) ? { ...x, state: 'idle', meta: '', out: undefined } : x)))      // 修好的又拖进来 = 再修一次
    const have = new Set(itemsRef.current.map((x) => x.path.toLowerCase()))
    const fresh = info.filter((f: any) => !have.has(f.path.toLowerCase()))
    if (!fresh.length) return
    setItems((a) => {
      const seen = new Set(a.map((x) => x.path.toLowerCase()))
      return [
        ...a,
        ...fresh.filter((f: any) => !seen.has(f.path.toLowerCase())).map((f: any): Q => ({
          path: f.path, name: f.name, size: f.size, pages: null,
          state: 'idle', progress: null, info: human(f.size), meta: '',
        })),
      ]
    })
    const added = fresh.map((f: any) => f.path)
    if (added.length) {
      try {
        const res = await api.pdf_inspect(added)
        if (res && typeof res === 'object') {
          setItems((a) => a.map((it) => {
            const r = res[it.path]
            if (!r || it.state !== 'idle') return it
            if (!r.ok) return { ...it, state: 'err', meta: r.error || '无法读取 PDF' }
            if (r.encrypted) return { ...it, state: 'err', meta: 'PDF 有密码保护，无法修复' }
            const baseInfo = `${r.pages} 页 · ${human(it.size)}`
            if (r.fixed) return { ...it, pages: r.pages, info: baseInfo, state: 'skip', skipReason: 'already_fixed', meta: `${baseInfo} · ${SKIP_TEXT.already_fixed}` }
            return { ...it, pages: r.pages, info: baseInfo }
          }))
        }
      } catch { /* 预检失败不影响正式修复 */ }
    }
  }

  useEvent('files:pdf', (paths: string[]) => add(paths))
  useEvent('pdf:file', (d: any) => {
    const path = d.path || batchRef.current[d.idx]
    if (!path) return
    if (d.state === 'run') patch(path, { state: 'run', progress: 0, meta: '正在修复…' })
    else if (d.state === 'done') {
      statRef.current.ok += 1
      const outPath = d.output || path
      lastOut.current = outPath
      const warn = d.errors?.length ? `（${d.errors.length} 页跳过）` : ''
      const parts = [
        `${d.pages} 页`,
        d.coverage != null ? `覆盖 ${d.coverage}%` : '',
        d.seconds != null ? `${d.seconds} 秒` : '',
      ].filter(Boolean)
      patch(path, { state: 'done', progress: null, out: outPath, meta: parts.join(' · ') + warn })
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    } else if (d.state === 'skip') {
      statRef.current.skip += 1
      const reason = (d.reason || 'already_fixed') as SkipReason
      patch(path, { state: 'skip', skipReason: reason, progress: null, meta: `${d.pages ? `${d.pages} 页 · ` : ''}${SKIP_TEXT[reason] || '已跳过'}` })
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    } else if (d.state === 'err') {
      statRef.current.err += 1
      patch(path, { state: 'err', progress: null, meta: d.error || '修复失败' })
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    } else {
      patch(path, { state: 'cancel', progress: null, meta: '已取消' })
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    }
  })
  useEvent('pdf:progress', (d: any) => {
    const path = d.path || batchRef.current[d.idx]
    if (path) patch(path, { progress: (d.i * 100) / Math.max(1, d.n), meta: `正在处理第 ${d.i} / ${d.n} 页` })
  })
  useEvent('pdf:done', () => {
    setBusy(false); setStopping(false)
    setItems((a) => a.map((x) => (x.state === 'wait' ? { ...x, state: 'idle', meta: '' } : x)))
    const { ok, skip, err } = statRef.current
    const segs = []
    if (ok) segs.push(`修好 ${ok} 个`)
    if (skip) segs.push(`跳过 ${skip} 个`)
    if (err) segs.push(`失败 ${err} 个`)
    setStatus(segs.join('，'))
    if (autoOpen && lastOut.current) api.open_path(lastOut.current)
  })

  const pending = items.filter((x) => x.state === 'idle' || x.state === 'err' || x.state === 'cancel')

  const start = async () => {
    if (busy || !pending.length) return
    const targets = pending.map((x) => x.path)
    const targetSet = new Set(targets)
    batchRef.current = targets
    statRef.current = { ok: 0, skip: 0, err: 0 }
    lastOut.current = null
    setBatch({ n: targets.length, done: 0 })
    setItems((a) => a.map((x) => (targetSet.has(x.path) ? { ...x, state: 'wait', progress: null, meta: '' } : x)))
    setBusy(true)
    setStatus('')
    const ok = await api.pdf_fix_start(targets)
    if (!ok) {
      setBusy(false)
      setItems((a) => a.map((x) => (x.state === 'wait' ? { ...x, state: 'idle' } : x)))
      setStatus('已有 PDF 修复任务在进行中。')
    }
  }

  const cur = items.find((x) => x.state === 'run')
  const percent = busy && batch.n ? ((batch.done + (cur ? (cur.progress || 0) / 100 : 0)) * 100) / batch.n : null
  const text = busy ? stopping ? '正在停止…' : (cur ? `正在修复 ${Math.min(batch.done + 1, batch.n)} / ${batch.n}` : '准备中…') : status

  return (
    <BasePage
      contentStyle={{ height: '100%', display: 'flex', flexDirection: 'column' }}
      title="PDF 修复"
      info="修复 WPS 里选 PDF 文字会跳行的问题，外观不变。"
    >
      <div style={{ flex: 1, minHeight: 0 }}>
      <AutoFix active={active} fallback={<FileFlow title="拖入或点击选择 PDF" startLabel="开始修复" busy={busy} text={text} percent={percent} pending={pending.length}
        files={items.map((x) => ({ key: x.path, chip: 'PDF', color: 'error', name: x.out ? base(x.out) : x.name, meta: x.meta || x.info, state: chipOf(x), progress: x.state === 'run' ? x.progress : null, done: x.state === 'done', out: x.out }))}
        onPick={async () => { const f = await api.pick_files('pdf'); if (f?.length) add(f) }} onClear={() => { setItems([]); setStatus('') }} onRemove={(i) => { setItems((a) => a.filter((_, k) => k !== i)); setStatus('') }}
        onStart={start} onStop={() => { api.pdf_fix_stop(); setStopping(true) }}
        settings={<BarSwitch label="修完自动打开" checked={autoOpen} disabled={busy} onChange={setAutoOpen} />} />} />
      </div>
    </BasePage>
  )
}
