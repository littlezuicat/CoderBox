// Word 文档预览：
// · .docx（含伪装为 .doc 的 ZIP/OOXML）：用 docx-preview 原样还原 A4 分页、样式、表格、图片与页眉页脚。
// · .doc（Word 97–2003 二进制 OLE2）：复用已有 xlsx(CFB) 解析官方 MS-DOC FIB + Piece Table，精准还原中英文段落与表格；
//   同时兼容国内常见的 RTF / HTML 另存为 .doc 文件。
import ErrorOutlineRounded from '@mui/icons-material/ErrorOutlineRounded'
import KeyboardArrowDownRounded from '@mui/icons-material/KeyboardArrowDownRounded'
import KeyboardArrowUpRounded from '@mui/icons-material/KeyboardArrowUpRounded'
import SearchRounded from '@mui/icons-material/SearchRounded'
import ZoomInRounded from '@mui/icons-material/ZoomInRounded'
import ZoomOutRounded from '@mui/icons-material/ZoomOutRounded'
import { Box, CircularProgress, IconButton, Typography } from '@mui/material'
import DOMPurify from 'dompurify'
import { useEffect, useRef, useState } from 'react'

import { useCtrlWheel } from './preview'

const sizeText = (n: number) => (n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB')

// CP1252 0x80..0x9F 映射表（MS-DOC 压缩 8 位字符块使用 CP1252）
const CP1252_HI = [
  0x20ac, 0x0081, 0x201a, 0x0192, 0x201e, 0x2026, 0x2020, 0x2021,
  0x02c6, 0x2030, 0x0160, 0x2039, 0x0152, 0x008d, 0x017d, 0x008f,
  0x0090, 0x2018, 0x2019, 0x201c, 0x201d, 0x2022, 0x2013, 0x2014,
  0x02dc, 0x2122, 0x0161, 0x203a, 0x0153, 0x009d, 0x017e, 0x0178,
]

function decodeCp1252(buf: Uint8Array): string {
  let out = ''
  for (let i = 0; i < buf.length; i++) {
    const b = buf[i]
    out += String.fromCharCode(b >= 0x80 && b <= 0x9f ? CP1252_HI[b - 0x80] : b)
  }
  return out
}

function decodeTextSmart(bytes: Uint8Array): string {
  if (bytes.length >= 2 && bytes[0] === 0xff && bytes[1] === 0xfe) {
    return new TextDecoder('utf-16le').decode(bytes.subarray(2))
  }
  if (bytes.length >= 3 && bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf) {
    return new TextDecoder('utf-8').decode(bytes.subarray(3))
  }
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(bytes)
  } catch {
    try {
      return new TextDecoder('gb18030').decode(bytes)
    } catch {
      return new TextDecoder('latin1').decode(bytes)
    }
  }
}

type WordFormat = 'docx' | 'ole-doc' | 'rtf' | 'html' | 'text'

function detectFormat(bytes: Uint8Array): WordFormat {
  if (bytes.length >= 4 && bytes[0] === 0x50 && bytes[1] === 0x4b && bytes[2] === 0x03 && bytes[3] === 0x04) {
    return 'docx'
  }
  if (
    bytes.length >= 8 &&
    bytes[0] === 0xd0 && bytes[1] === 0xcf && bytes[2] === 0x11 && bytes[3] === 0xe0 &&
    bytes[4] === 0xa1 && bytes[5] === 0xb1 && bytes[6] === 0x1a && bytes[7] === 0xe1
  ) {
    return 'ole-doc'
  }
  const head = decodeTextSmart(bytes.subarray(0, Math.min(bytes.length, 512))).trimStart().toLowerCase()
  if (head.startsWith('{\\rtf')) return 'rtf'
  if (head.startsWith('<!doctype html') || head.startsWith('<html') || head.startsWith('<head') || head.startsWith('<body') || head.includes('<html') || head.includes('w:worddocument')) {
    return 'html'
  }
  return 'text'
}

function escapeHtml(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
}

/** 清理 Word 字段控制码（\x13 指令 \x14 可见文本 \x15），只保留用户实际看到的文本。 */
function stripWordFields(raw: string): string {
  const out: string[] = []
  let depth = 0
  let inInstr = 0
  for (let i = 0; i < raw.length; i++) {
    const c = raw.charCodeAt(i)
    if (c === 0x13) {
      depth++
      inInstr++
      continue
    }
    if (c === 0x14) {
      if (inInstr > 0) inInstr--
      continue
    }
    if (c === 0x15) {
      if (depth > 0) depth--
      if (inInstr > depth) inInstr = depth
      continue
    }
    if (inInstr > 0) continue
    if (c === 0x01 || c === 0x08 || c === 0x02 || c === 0x05) continue // 内嵌对象/批注锚点
    out.push(raw[i])
  }
  return out.join('')
}

/** 将提取出的 Word 纯文本（含 \r 段落与 \x07 表格单元格分隔符）拼成带表格/段落结构的干净 HTML。 */
function wordTextToHtml(raw: string): string {
  const cleaned = stripWordFields(raw).replace(/\r\n/g, '\r').replace(/\n/g, '\r')
  const blocks: string[] = []
  let tableRows: string[][] = []
  let curRow: string[] = []
  let curCell = ''
  let i = 0

  const flushTable = () => {
    if (!tableRows.length) return
    const maxCols = Math.max(1, ...tableRows.map((r) => r.length))
    const trHtml = tableRows
      .map((r) => {
        const tds = Array.from({ length: maxCols }, (_, ci) => `<td>${escapeHtml(r[ci] || '').replace(/\x0b/g, '<br/>')}</td>`).join('')
        return `<tr>${tds}</tr>`
      })
      .join('')
    blocks.push(`<table class="mj-doc-tbl"><tbody>${trHtml}</tbody></table>`)
    tableRows = []
  }

  while (i < cleaned.length) {
    const ch = cleaned[i]
    if (ch === '\x07') {
      // \x07\x07 表示行尾；单个 \x07 表示单元格结束
      if (curCell.length > 0 || curRow.length > 0) {
        if (cleaned[i + 1] === '\x07') {
          if (curCell.length > 0) curRow.push(curCell.trim())
          if (curRow.length > 0) tableRows.push(curRow)
          curRow = []
          curCell = ''
          i += 2
          continue
        }
        curRow.push(curCell.trim())
        curCell = ''
      } else if (cleaned[i + 1] === '\x07') {
        i += 2
        continue
      }
      i++
      continue
    }
    if (ch === '\r' || ch === '\x0c') {
      if (curRow.length > 0) {
        if (curCell.trim()) curRow.push(curCell.trim())
        tableRows.push(curRow)
        curRow = []
        curCell = ''
      } else {
        flushTable()
        const line = curCell.replace(/[\x00-\x08\x0e-\x1f]/g, '').trim()
        curCell = ''
        if (line) {
          blocks.push(`<p>${escapeHtml(line).replace(/\x0b/g, '<br/>')}</p>`)
        } else if (blocks.length > 0 && !blocks[blocks.length - 1].endsWith('mj-doc-gap"></div>')) {
          blocks.push('<div class="mj-doc-gap"></div>')
        }
      }
      if (ch === '\x0c') {
        flushTable()
        blocks.push('<hr class="mj-doc-pb"/>')
      }
      i++
      continue
    }
    curCell += ch
    i++
  }
  if (curRow.length > 0) {
    if (curCell.trim()) curRow.push(curCell.trim())
    tableRows.push(curRow)
  }
  flushTable()
  const tail = curCell.replace(/[\x00-\x08\x0e-\x1f]/g, '').trim()
  if (tail) blocks.push(`<p>${escapeHtml(tail)}</p>`)

  return blocks.join('\n') || '<p class="mj-doc-empty">（文档内容为空）</p>'
}

/** 解析 Word 97–2003 二进制 OLE2 (.doc) 的 FIB + Piece Table（支持中英文 Unicode + 压缩 CP1252）。 */
async function parseOleDoc(bytes: Uint8Array): Promise<string> {
  const XLSX = await import('xlsx')
  const cfb = XLSX.CFB.read(bytes, { type: 'array' })
  const wdEntry = XLSX.CFB.find(cfb, 'WordDocument')
  if (!wdEntry || !wdEntry.content || wdEntry.content.length < 0x1b0) {
    throw new Error('不是有效的 Word 97–2003 (.doc) 文档')
  }
  const wd = new Uint8Array(wdEntry.content as Uint8Array)
  const dv = new DataView(wd.buffer, wd.byteOffset, wd.byteLength)
  const wIdent = dv.getUint16(0, true)
  if (wIdent !== 0xa5ec && wIdent !== 0xa5dc) {
    throw new Error('不是有效的 Word 97–2003 (.doc) 文档')
  }
  const flags = dv.getUint16(0x0a, true)
  if (flags & 0x0100) {
    throw new Error('此 .doc 文档受密码保护，暂不支持直接预览')
  }
  const tableName = (flags & 0x0200) ? '1Table' : '0Table'
  const tblEntry = XLSX.CFB.find(cfb, tableName)
  if (!tblEntry || !tblEntry.content) {
    throw new Error('缺少 .doc 内部表流（' + tableName + '）')
  }
  const tbl = new Uint8Array(tblEntry.content as Uint8Array)
  const tdv = new DataView(tbl.buffer, tbl.byteOffset, tbl.byteLength)

  // 按 [MS-DOC] FIB 结构动态定位 fibRgLw.ccpText 与 fibRgFcLcb97.fcClx/lcbClx
  const csw = dv.getUint16(0x20, true)
  const cslwOff = 0x22 + csw * 2
  const cslw = dv.getUint16(cslwOff, true)
  const fibRgLwOff = cslwOff + 2
  const ccpText = cslw >= 4 ? dv.getUint32(fibRgLwOff + 12, true) : 0
  const cbRgFcLcbOff = fibRgLwOff + cslw * 4
  const cbRgFcLcb = dv.getUint16(cbRgFcLcbOff, true)
  const rgStart = cbRgFcLcbOff + 2
  if (cbRgFcLcb < 34 || rgStart + 34 * 8 > wd.length) {
    throw new Error('不支持的旧版 .doc FIB 格式')
  }
  const fcClx = dv.getUint32(rgStart + 33 * 8, true)
  const lcbClx = dv.getUint32(rgStart + 33 * 8 + 4, true)
  if (lcbClx === 0 || fcClx + lcbClx > tbl.length) {
    throw new Error('无法定位 .doc 文本表（Clx）')
  }

  let pos = fcClx
  const clxEnd = fcClx + lcbClx
  while (pos < clxEnd && tbl[pos] === 0x01) {
    if (pos + 3 > clxEnd) break
    const cbGrpprl = tdv.getUint16(pos + 1, true)
    pos += 3 + cbGrpprl
  }
  if (pos >= clxEnd || tbl[pos] !== 0x02 || pos + 5 > clxEnd) {
    throw new Error('无法解析 .doc 文本片段表（Pcdt）')
  }
  const lcbPcdt = tdv.getUint32(pos + 1, true)
  const pcdtStart = pos + 5
  const nPieces = Math.floor((lcbPcdt - 4) / 12)
  if (nPieces <= 0 || pcdtStart + lcbPcdt > tbl.length) {
    throw new Error('文档中未找到可读取的文本片段')
  }

  const u16Dec = new TextDecoder('utf-16le')
  const chunks: string[] = []
  let totalChars = 0
  for (let i = 0; i < nPieces; i++) {
    const cpStart = tdv.getUint32(pcdtStart + i * 4, true)
    const cpEnd = tdv.getUint32(pcdtStart + (i + 1) * 4, true)
    if (cpEnd <= cpStart) continue
    const charLen = cpEnd - cpStart
    const pcdOff = pcdtStart + (nPieces + 1) * 4 + i * 8
    const rawFc = tdv.getUint32(pcdOff + 2, true)
    const compressed = (rawFc & 0x40000000) !== 0
    if (compressed) {
      const byteOff = (rawFc & 0x3fffffff) >>> 1
      if (byteOff < wd.length) {
        const end = Math.min(wd.length, byteOff + charLen)
        chunks.push(decodeCp1252(wd.subarray(byteOff, end)))
        totalChars += end - byteOff
      }
    } else {
      const byteOff = rawFc & 0x3fffffff
      if (byteOff < wd.length) {
        const end = Math.min(wd.length, byteOff + charLen * 2)
        const alignedEnd = byteOff + ((end - byteOff) & ~1)
        chunks.push(u16Dec.decode(wd.subarray(byteOff, alignedEnd)))
        totalChars += (alignedEnd - byteOff) / 2
      }
    }
    if (ccpText > 0 && totalChars >= ccpText) break
  }

  let full = chunks.join('')
  if (ccpText > 0 && full.length > ccpText) {
    full = full.slice(0, ccpText)
  }
  return wordTextToHtml(full)
}

/** 轻量 RTF 解码器（处理保存为 .doc 的 RTF 文件，含 \uN Unicode 与 \'xx GB18030 中文字节）。 */
function parseRtfToHtml(bytes: Uint8Array): string {
  const src = new TextDecoder('latin1').decode(bytes)
  const skipGroups = new Set([
    'fonttbl', 'colortbl', 'stylesheet', 'info', 'pict', 'object', 'header', 'footer',
    'headerl', 'headerr', 'headerf', 'footerl', 'footerr', 'footerf', 'listtable',
    'listoverridetable', 'revtbl', 'rsidtbl', 'mmathPr', 'themedata', 'colorschememapping',
    'datastore', 'latentstyles', 'xmlnstbl', 'generator', 'fldinst',
  ])
  const gbDec = (() => {
    try { return new TextDecoder('gb18030') } catch { return new TextDecoder('utf-8') }
  })()

  const out: string[] = []
  let hexBuf: number[] = []
  const flushHex = () => {
    if (!hexBuf.length) return
    out.push(gbDec.decode(new Uint8Array(hexBuf)))
    hexBuf = []
  }

  const stack: { skip: boolean; uc: number }[] = [{ skip: false, uc: 1 }]
  let i = 0
  while (i < src.length) {
    const ch = src[i]
    const top = stack[stack.length - 1]
    if (ch === '{') {
      flushHex()
      stack.push({ skip: top.skip, uc: top.uc })
      i++
      continue
    }
    if (ch === '}') {
      flushHex()
      if (stack.length > 1) stack.pop()
      i++
      continue
    }
    if (ch === '\r' || ch === '\n') {
      i++
      continue
    }
    if (ch === '\\') {
      i++
      if (i >= src.length) break
      const c2 = src[i]
      if (c2 === '\\' || c2 === '{' || c2 === '}') {
        flushHex()
        if (!top.skip) out.push(c2)
        i++
        continue
      }
      if (c2 === '*') {
        top.skip = true
        i++
        continue
      }
      if (c2 === '~') { flushHex(); if (!top.skip) out.push('\u00a0'); i++; continue }
      if (c2 === '_') { flushHex(); if (!top.skip) out.push('-'); i++; continue }
      if (c2 === '\'') {
        const hex = src.slice(i + 1, i + 3)
        const v = parseInt(hex, 16)
        if (!isNaN(v) && !top.skip) hexBuf.push(v)
        i += 3
        continue
      }
      flushHex()
      let word = ''
      while (i < src.length && /[a-zA-Z]/.test(src[i])) word += src[i++]
      let numStr = ''
      if (i < src.length && (src[i] === '-' || /\d/.test(src[i]))) {
        numStr += src[i++]
        while (i < src.length && /\d/.test(src[i])) numStr += src[i++]
      }
      if (i < src.length && src[i] === ' ') i++
      const num = numStr ? parseInt(numStr, 10) : NaN
      if (skipGroups.has(word)) {
        top.skip = true
        continue
      }
      if (top.skip) continue
      if (word === 'uc' && !isNaN(num)) {
        top.uc = Math.max(0, num)
      } else if (word === 'u' && !isNaN(num)) {
        const cp = num < 0 ? num + 65536 : num
        out.push(String.fromCharCode(cp))
        // 跳过随后的 uc 个回退替代字符（常见为 ? 或 \'xx）
        let skipN = top.uc
        while (skipN > 0 && i < src.length) {
          if (src[i] === '\\' && src[i + 1] === '\'') i += 4
          else i++
          skipN--
        }
      } else if (word === 'par' || word === 'line') {
        out.push('\r')
      } else if (word === 'tab') {
        out.push('\t')
      } else if (word === 'page') {
        out.push('\x0c')
      }
      continue
    }
    flushHex()
    if (!top.skip) out.push(ch)
    i++
  }
  flushHex()
  return wordTextToHtml(out.join(''))
}

const ZOOMS = ['fit', '0.75', '1', '1.25', '1.5', '2']
const zoomLabel = (z: string) => (z === 'fit' ? '适应宽度' : Math.round(parseFloat(z) * 100) + '%')
const inputSx = { height: 24, fontSize: 13, border: 1, borderColor: 'divider', borderRadius: 0.8, bgcolor: 'background.default', color: 'text.primary', outline: 'none', '&:focus': { borderColor: 'primary.main' } }

const Btn = ({ tip, onClick, children, disabled }: { tip: string; onClick: () => void; children: React.ReactNode; disabled?: boolean }) => (
  <IconButton size="small" title={tip} onClick={onClick} disabled={disabled} sx={{ borderRadius: 1 }}>{children}</IconButton>
)

export default function DocView({ pv, dark, onMeta }: { pv: { bytes?: Uint8Array; size: number }; dark: boolean; onMeta: (s: string) => void }) {
  const wrap = useRef<HTMLDivElement>(null)
  const contentRef = useRef<HTMLDivElement>(null)
  const styleRef = useRef<HTMLDivElement>(null)
  const marksRef = useRef<HTMLElement[]>([])
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState('')
  const [fmtLabel, setFmtLabel] = useState('')
  const [zoom, setZoom] = useState('fit')
  const [scale, setScale] = useState(1)
  const [q, setQ] = useState('')
  const [found, setFound] = useState('')
  const [hitIdx, setHitIdx] = useState(-1)

  // 计算「适应宽度」缩放比
  const recalcFit = () => {
    const w = wrap.current
    const c = contentRef.current
    if (!w || !c) return
    const page = c.querySelector('section.mj-docx, .mj-doc-paper') as HTMLElement | null
    const pageW = page ? page.offsetWidth : 816
    const avail = w.clientWidth - 40
    if (pageW > 0 && avail > 120) {
      setScale(Math.min(1.15, Math.max(0.4, avail / pageW)))
    } else {
      setScale(1)
    }
  }

  useEffect(() => {
    let dead = false
    setLoading(true); setErr('')
    ;(async () => {
      try {
        const bytes = pv.bytes
        if (!bytes || bytes.length === 0) throw new Error('文档为空')
        const fmt = detectFormat(bytes)
        if (dead) return
        if (fmt === 'docx') {
          const { renderAsync } = await import('docx-preview')
          if (dead || !contentRef.current || !styleRef.current) return
          contentRef.current.innerHTML = ''
          styleRef.current.innerHTML = ''
          await renderAsync(bytes.slice(), contentRef.current, styleRef.current, {
            className: 'mj-docx',
            inWrapper: true,
            ignoreWidth: false,
            ignoreHeight: false,
            ignoreFonts: false,
            breakPages: true,
            ignoreLastRenderedPageBreak: true,
            experimental: false,
            trimXmlDeclaration: true,
            useBase64URL: true,
            renderHeaders: true,
            renderFooters: true,
            renderFootnotes: true,
            renderEndnotes: true,
          })
          if (dead) return
          const pages = contentRef.current.querySelectorAll('section.mj-docx').length
          setFmtLabel('DOCX')
          onMeta(`Word 文档 (.docx)${pages ? ` · ${pages} 页` : ''} · ${sizeText(pv.size)}`)
        } else if (fmt === 'ole-doc') {
          const html = await parseOleDoc(bytes)
          if (dead || !contentRef.current) return
          contentRef.current.innerHTML = `<div class="mj-doc-paper">${DOMPurify.sanitize(html, { USE_PROFILES: { html: true } })}</div>`
          setFmtLabel('DOC')
          onMeta(`Word 97–2003 (.doc) · ${sizeText(pv.size)}`)
        } else if (fmt === 'rtf') {
          const html = parseRtfToHtml(bytes)
          if (dead || !contentRef.current) return
          contentRef.current.innerHTML = `<div class="mj-doc-paper">${DOMPurify.sanitize(html, { USE_PROFILES: { html: true } })}</div>`
          setFmtLabel('DOC (RTF)')
          onMeta(`Word 文档 (RTF) · ${sizeText(pv.size)}`)
        } else if (fmt === 'html') {
          const raw = decodeTextSmart(bytes)
          const bodyMatch = /<body[^>]*>([\s\S]*?)<\/body>/i.exec(raw)
          const clean = DOMPurify.sanitize(bodyMatch ? bodyMatch[1] : raw, { USE_PROFILES: { html: true } })
          if (dead || !contentRef.current) return
          contentRef.current.innerHTML = `<div class="mj-doc-paper">${clean}</div>`
          setFmtLabel('DOC (HTML)')
          onMeta(`Word 文档 (HTML) · ${sizeText(pv.size)}`)
        } else {
          const txt = decodeTextSmart(bytes)
          if (dead || !contentRef.current) return
          contentRef.current.innerHTML = `<div class="mj-doc-paper">${DOMPurify.sanitize(wordTextToHtml(txt), { USE_PROFILES: { html: true } })}</div>`
          setFmtLabel('DOC')
          onMeta(`Word 文档 · ${sizeText(pv.size)}`)
        }
        setLoading(false)
        requestAnimationFrame(() => recalcFit())
      } catch (e: any) {
        if (!dead) {
          setErr('文档打不开：' + String(e?.message || e))
          setLoading(false)
        }
      }
    })()
    return () => { dead = true }
  }, [pv])

  useEffect(() => {
    if (zoom !== 'fit') return
    recalcFit()
    const el = wrap.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => recalcFit())
    ro.observe(el)
    return () => ro.disconnect()
  }, [zoom, loading])

  const applyZoom = (z: string) => {
    setZoom(z)
    if (z === 'fit') recalcFit()
    else setScale(Math.min(3, Math.max(0.4, parseFloat(z) || 1)))
  }
  const zoomBy = (k: number) => {
    const next = Math.min(3, Math.max(0.4, scale * k))
    setZoom(String(next))
    setScale(next)
  }
  useCtrlWheel(wrap, (k) => zoomBy(k))

  // 文档内关键词高亮与跳转
  const clearMarks = () => {
    for (const m of marksRef.current) {
      const parent = m.parentNode
      if (parent) {
        parent.replaceChild(document.createTextNode(m.textContent || ''), m)
        parent.normalize()
      }
    }
    marksRef.current = []
  }

  const runSearch = (kw: string, step = 0) => {
    const root = contentRef.current
    if (!root) return
    const trimmed = kw.trim()
    if (!trimmed) {
      clearMarks(); setFound(''); setHitIdx(-1); return
    }
    if (step !== 0 && marksRef.current.length > 0) {
      const total = marksRef.current.length
      const next = (hitIdx + step + total) % total
      marksRef.current.forEach((m, i) => { m.style.background = i === next ? '#f59e0b' : '#fef08a' })
      marksRef.current[next].scrollIntoView({ behavior: 'smooth', block: 'center' })
      setHitIdx(next)
      setFound(`${next + 1}/${total}`)
      return
    }
    clearMarks()
    const low = trimmed.toLowerCase()
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
    const nodes: Text[] = []
    let nd = walker.nextNode()
    while (nd) {
      if (nd.nodeValue && nd.nodeValue.toLowerCase().includes(low)) nodes.push(nd as Text)
      nd = walker.nextNode()
    }
    const created: HTMLElement[] = []
    for (const tn of nodes) {
      const val = tn.nodeValue || ''
      const valLow = val.toLowerCase()
      let idx = 0
      const frag = document.createDocumentFragment()
      while (true) {
        const at = valLow.indexOf(low, idx)
        if (at < 0) break
        if (at > idx) frag.appendChild(document.createTextNode(val.slice(idx, at)))
        const mk = document.createElement('mark')
        mk.textContent = val.slice(at, at + trimmed.length)
        mk.style.cssText = 'background:#fef08a;color:#111;padding:0 1px;border-radius:2px;'
        frag.appendChild(mk)
        created.push(mk)
        idx = at + trimmed.length
      }
      if (idx < val.length) frag.appendChild(document.createTextNode(val.slice(idx)))
      tn.parentNode?.replaceChild(frag, tn)
    }
    marksRef.current = created
    if (created.length) {
      created[0].style.background = '#f59e0b'
      created[0].scrollIntoView({ behavior: 'smooth', block: 'center' })
      setHitIdx(0)
      setFound(`1/${created.length}`)
    } else {
      setHitIdx(-1)
      setFound('没找到')
    }
  }

  return (
    <Box sx={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', bgcolor: dark ? '#1e1f29' : '#e4e4e8' }}>
      <Box sx={{ flex: '0 0 38px', display: 'flex', alignItems: 'center', gap: 0.6, px: 1, bgcolor: 'background.paper', borderBottom: 1, borderColor: 'divider', overflow: 'hidden' }}>
        {fmtLabel && (
          <Typography sx={{ fontSize: 11.5, fontWeight: 700, px: 0.8, py: 0.2, borderRadius: 1, bgcolor: 'action.hover', color: 'primary.main', whiteSpace: 'nowrap', mr: 0.4 }}>
            {fmtLabel}
          </Typography>
        )}
        <Btn tip="缩小" onClick={() => zoomBy(1 / 1.15)}><ZoomOutRounded fontSize="small" /></Btn>
        <Box component="select" value={ZOOMS.includes(zoom) ? zoom : 'custom'} onChange={(e: any) => applyZoom(e.target.value)} sx={{ ...inputSx, height: 26, px: 0.4 }}>
          {!ZOOMS.includes(zoom) && <option value="custom">{Math.round(scale * 100)}%</option>}
          {ZOOMS.map((z) => <option key={z} value={z}>{zoomLabel(z)}</option>)}
        </Box>
        <Btn tip="放大" onClick={() => zoomBy(1.15)}><ZoomInRounded fontSize="small" /></Btn>
        <Box sx={{ flex: 1 }} />
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.4 }}>
          <SearchRounded sx={{ fontSize: 17, color: 'text.secondary' }} />
          <Box component="input" value={q} placeholder="搜索文档内容" onChange={(e: any) => { setQ(e.target.value); if (!e.target.value) runSearch('') }}
            onKeyDown={(e: any) => { if (e.key === 'Enter') runSearch(q, marksRef.current.length ? (e.shiftKey ? -1 : 1) : 0) }}
            onBlur={() => { if (q && !marksRef.current.length) runSearch(q, 0) }} sx={{ ...inputSx, width: 150, px: 1 }} />
          <Typography sx={{ fontSize: 12, color: 'text.secondary', minWidth: 40, whiteSpace: 'nowrap' }}>{found}</Typography>
          <Btn tip="上一个（Shift+Enter）" onClick={() => runSearch(q, -1)} disabled={!q}><KeyboardArrowUpRounded fontSize="small" /></Btn>
          <Btn tip="下一个（Enter）" onClick={() => runSearch(q, 1)} disabled={!q}><KeyboardArrowDownRounded fontSize="small" /></Btn>
        </Box>
      </Box>

      <Box sx={{ flex: 1, minHeight: 0, position: 'relative' }}>
        <div ref={styleRef} />
        <Box ref={wrap} sx={{
          position: 'absolute', inset: 0, overflow: 'auto', userSelect: 'text',
          '& .mj-docx-wrapper': {
            background: 'transparent !important',
            padding: '16px 20px !important',
            display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '14px',
          },
          '& .mj-docx-wrapper > section.mj-docx': {
            background: '#ffffff !important',
            color: '#1f2328',
            boxShadow: '0 2px 10px rgba(0,0,0,.22) !important',
            marginBottom: '0 !important',
          },
          '& .mj-doc-paper': {
            width: '794px', minHeight: '960px', margin: '16px auto', padding: '56px 68px',
            boxSizing: 'border-box', background: '#ffffff', color: '#1f2328',
            boxShadow: '0 2px 10px rgba(0,0,0,.22)',
            fontFamily: '"Microsoft YaHei UI", "PingFang SC", "SimSun", sans-serif',
            fontSize: '14.5px', lineHeight: 1.8, wordBreak: 'break-word',
          },
          '& .mj-doc-paper p': { margin: '0 0 10px 0' },
          '& .mj-doc-paper .mj-doc-gap': { height: '10px' },
          '& .mj-doc-paper hr.mj-doc-pb': { border: 0, borderTop: '1px dashed #cbd5e1', margin: '24px 0' },
          '& .mj-doc-paper table, & .mj-doc-paper .mj-doc-tbl': {
            borderCollapse: 'collapse', width: '100%', margin: '12px 0', fontSize: '13.5px',
          },
          '& .mj-doc-paper td, & .mj-doc-paper th': {
            border: '1px solid #cbd5e1', padding: '6px 10px', verticalAlign: 'top',
          },
          '& .mj-doc-paper img': { maxWidth: '100%', height: 'auto' },
          '& .mj-doc-paper .mj-doc-empty': { color: '#94a3b8', textAlign: 'center', marginTop: '48px' },
        }}>
          <div ref={contentRef} style={{ zoom: scale, visibility: loading || err ? 'hidden' : 'visible' }} />
        </Box>

        {loading && (
          <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 1.2, userSelect: 'none' }}>
            <CircularProgress size={26} />
            <Typography sx={{ fontSize: 13.5, fontWeight: 600, color: 'text.secondary' }}>正在解析 Word 文档…</Typography>
          </Box>
        )}
        {err && !loading && (
          <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 1, px: 3, userSelect: 'none' }}>
            <ErrorOutlineRounded sx={{ fontSize: 38, color: 'warning.main', opacity: 0.9 }} />
            <Typography sx={{ fontSize: 14, color: 'text.secondary', textAlign: 'center', maxWidth: 460, lineHeight: 1.6 }}>{err}</Typography>
          </Box>
        )}
      </Box>
    </Box>
  )
}
