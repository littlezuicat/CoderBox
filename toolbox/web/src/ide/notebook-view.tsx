// Jupyter 笔记本：按单元格排好，代码上色，结果里的图、表格、报错都显示出来。只看，不运行；要改点「源码」
import { Box, Typography } from '@mui/material'
import DOMPurify from 'dompurify'
import { useEffect, useMemo, useState } from 'react'

import { monaco } from './monaco'
import { mdHtml, mdSx, openLink, useZoom } from './preview'

const str = (v: any) => (Array.isArray(v) ? v.join('') : String(v ?? ''))
const plain = (s: string) => s.replace(/\x1b\[[\d;]*[A-Za-z]/g, '').split('\n').map((l) => l.replace(/\r$/, '').split('\r').pop()).join('\n')      // 去掉颜色码；进度条只留最后一次刷新
const IMG = ['image/png', 'image/jpeg', 'image/gif', 'image/webp']

function Code({ text, lang }: { text: string; lang: string }) {
  const [html, setHtml] = useState('')
  useEffect(() => { let on = true; void monaco.editor.colorize(text, lang, { tabSize: 4 }).then((h) => { if (on) setHtml(h) }); return () => { on = false } }, [text, lang])
  return html ? <pre dangerouslySetInnerHTML={{ __html: html }} /> : <pre>{text}</pre>
}
function Out({ o }: { o: any }) {
  const d = o.data || {}, img = IMG.find((k) => d[k])
  if (o.output_type === 'error') return <Box component="pre" sx={{ color: 'error.main' }}>{plain((o.traceback || [`${o.ename}: ${o.evalue}`]).join('\n'))}</Box>
  if (o.output_type === 'stream') return <pre>{plain(str(o.text))}</pre>
  if (img) return <img alt="" src={`data:${img};base64,${str(d[img]).replace(/\s/g, '')}`} />
  if (d['image/svg+xml']) return <img alt="" src={'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(str(d['image/svg+xml']))} />
  if (d['text/html']) return <div dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(str(d['text/html']), { USE_PROFILES: { html: true }, FORBID_TAGS: ['style', 'form'] }) }} />
  return d['text/plain'] ? <pre>{plain(str(d['text/plain']))}</pre> : null
}

export default function NotebookView({ text, dark, onMeta }: { text: string; dark: boolean; onMeta: (s: string) => void }) {
  const nb = useMemo(() => { try { const j = JSON.parse(text); return Array.isArray(j.cells) ? j : null } catch { return null } }, [text])
  const [wrap, zoom] = useZoom()
  const lang = String(nb?.metadata?.language_info?.name || nb?.metadata?.kernelspec?.language || 'python').toLowerCase()
  useEffect(() => { onMeta(nb ? `${nb.cells.length} 个单元格` : '') }, [nb])
  if (!nb) return <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center' }}><Typography sx={{ fontSize: 14, color: 'text.secondary' }}>笔记本内容不完整，可以切到源码查看</Typography></Box>
  return (
    <Box ref={wrap} onClick={openLink} sx={{ position: 'absolute', inset: 0, overflow: 'auto', py: 2, userSelect: 'text' }}>
      <Box style={{ zoom }} sx={{ maxWidth: 980, mx: 'auto', px: 2, display: 'flex', flexDirection: 'column', gap: 1.4,
        '& pre': { m: 0, fontFamily: 'Menlo, Monaco, "SF Mono", Consolas, monospace', fontSize: 13, lineHeight: 1.55, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }, '& img': { maxWidth: '100%', bgcolor: '#fff', borderRadius: 1 } }}>
        {nb.cells.map((c: any, i: number) => c.cell_type === 'markdown' ? (
          <Box key={i} className="md" sx={{ ...mdSx(dark), fontSize: 14.5, pl: 6.5 }} dangerouslySetInnerHTML={{ __html: mdHtml(str(c.source)) }} />
        ) : (
          <Box key={i} sx={{ display: 'grid', gridTemplateColumns: '44px minmax(0, 1fr)', columnGap: 1 }}>
            <Box sx={{ pt: 1.1, textAlign: 'right', fontSize: 11.5, color: 'text.disabled', fontFamily: 'Consolas, monospace', userSelect: 'none' }}>{c.cell_type === 'code' ? `[${c.execution_count ?? ' '}]` : ''}</Box>
            <Box sx={{ px: 1.4, py: 1, borderRadius: 2, border: 1, borderColor: 'divider', bgcolor: dark ? 'rgba(255,255,255,.03)' : 'rgba(0,0,0,.022)' }}><Code text={str(c.source)} lang={c.cell_type === 'code' ? lang : 'plaintext'} /></Box>
            {!!c.outputs?.length && <Box sx={{ gridColumn: 2, px: 1.4, pt: 1, maxHeight: 520, overflow: 'auto', display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 1, '& pre': { alignSelf: 'stretch' }, '& table': { borderCollapse: 'collapse', fontSize: 12.5 }, '& th, & td': { px: 1.2, py: 0.5, textAlign: 'right', borderBottom: 1, borderColor: 'divider' } }}>{c.outputs.map((o: any, k: number) => <Out key={k} o={o} />)}</Box>}
          </Box>
        ))}
      </Box>
    </Box>
  )
}
