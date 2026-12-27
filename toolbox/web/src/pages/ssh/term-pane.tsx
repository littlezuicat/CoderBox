// 内嵌终端：一台主机可以开多个会话
import AddRounded from '@mui/icons-material/AddRounded'
import TerminalOutlined from '@mui/icons-material/TerminalOutlined'
import DeleteOutline from '@mui/icons-material/DeleteOutline'
import { Box, Button, IconButton, Tooltip, Typography, useTheme } from '@mui/material'
import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import '@xterm/xterm/css/xterm.css'
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from '../../bridge'
import { rounded } from '../../components/common'
import { useEvent } from '../../hooks'
import { atPrompt } from '../../ide/term-idle'
import { Hush } from './term-hush'
import { useWorkspaceZoom } from '../../ide/workspace-zoom'
import { notify } from '../../components/notice'
import { LOCAL, softMsg, winPath, type PaneResult } from './shared'

// ----------------------------------------------------------------------------------- 内嵌命令行（一台主机可以开多个会话）
// 终端配色：跟着界面主题走（亮色主题用白底，深色主题用深底）
const TERM_THEME = {
  // 深色：底色用界面面板色 #282A36（和编辑器一致，不再接近纯黑），16 色用 Dracula 的配色（它的底色就是 #282A36，彩色在这个底上最舒服）
  dark: {
    background: '#282A36', foreground: '#f2f2f0', cursor: '#9fc3ff', cursorAccent: '#282A36', selectionBackground: '#44475a',
    black: '#3b3e50', red: '#ff6e6e', green: '#5af78e', yellow: '#f4f99d', blue: '#8fb4ff', magenta: '#ff92d0', cyan: '#9aedfe', white: '#d8dae6',
    brightBlack: '#6c7189', brightRed: '#ff8a8a', brightGreen: '#80ffa8', brightYellow: '#fbfdb4', brightBlue: '#b3ccff', brightMagenta: '#ffb0de', brightCyan: '#b9f3ff', brightWhite: '#ffffff',
  },
  light: {
    background: '#ffffff', foreground: '#1f2328', cursor: '#0969da', cursorAccent: '#ffffff', selectionBackground: '#b6d4fe',
    black: '#24292f', red: '#cf222e', green: '#116329', yellow: '#7d4e00', blue: '#0969da', magenta: '#8250df', cyan: '#1b7c83', white: '#6e7781',
    brightBlack: '#57606a', brightRed: '#a40e26', brightGreen: '#1a7f37', brightYellow: '#9a6700', brightBlue: '#218bff', brightMagenta: '#a475f9', brightCyan: '#3192aa', brightWhite: '#8c959f',
  },
}

// 接口调用是并发的，一个字一发会乱序：同一个会话里上一次没送到，后面的先攒着，一起送
const sending = new Map<string, string>()
function typeTo(id: string, data: string) {
  if (sending.has(id)) { sending.set(id, sending.get(id) + data); return }
  sending.set(id, '')
  const go = (d: string): void => {
    void Promise.race([api.term_input(id, d), new Promise((r) => window.setTimeout(r, 3000))]).catch(() => null).then(() => { const more = sending.get(id); if (more) { sending.set(id, ''); go(more) } else sending.delete(id) })
  }
  go(data)
}

/** 编辑器点「运行」时用：这个会话能不能接着跑，能就把命令送进去。 */
type Runner = { idle: () => boolean; run: (line: string) => void; focus: () => void; envOut: () => { id: string; sure: boolean } | null; envIn: () => void }
export type TermReq = { n: number; dir?: string; run?: string; focus?: boolean } | null      // dir = 新开一个会话并进这个目录；run = 跑这行命令；focus = 光标给眼前这个；都没有 = 新开一个

function TermSession({ alias, shown, visible, onResult, initCd, initRun, runners, k }: { alias: string; shown: boolean; visible: boolean; onResult?: PaneResult; initCd?: string; initRun?: string; runners: Map<number, Runner>; k: number }) {
  const R = useRef({ typed: false, half: false, stale: false, last: '', queue: initRun || '' })      // typed 用户敲过字；half 敲了一半还没回车；stale 开着之后又换了环境；last 上次运行的命令；queue 等连上再送
  const box = useRef<HTMLDivElement>(null)
  const S = useRef<{ term?: Terminal; fit?: FitAddon; id: string | null; buf: { id: string; data: string }[]; alive: boolean; started: boolean; lastCols: number; lastRows: number; had?: boolean; hush?: Hush; retry?: { n: number; until: number; timer?: number } }>({ id: null, buf: [], alive: true, started: false, lastCols: 0, lastRows: 0 })
  const [status, setStatus] = useState<'connecting' | 'on' | 'closed' | 'retry'>('connecting')
  const [msg, setMsg] = useState('')
  const termDark = useTheme().palette.mode === 'dark'
  const darkRef = useRef(termDark)
  const zoom = useWorkspaceZoom()
  const zoomRef = useRef(zoom); zoomRef.current = zoom

  const stopRetry = () => { const s = S.current; if (s.retry?.timer) clearTimeout(s.retry.timer); s.retry = undefined }
  // 连接断了（对方重启、网络断）自动重连：间隔 1、2、3、5 秒…，最多试 5 分钟；shell 自己退出（敲 exit）不重连
  const autoRetry = () => {
    const s = S.current
    if (!s.alive) return
    const r = s.retry || (s.retry = { n: 0, until: Date.now() + 5 * 60_000 })
    if (Date.now() > r.until) { stopRetry(); setStatus('closed'); setMsg(''); return }
    const wait = [1000, 2000, 3000][r.n] ?? 5000
    r.n++; setStatus('retry')
    r.timer = window.setTimeout(() => { if (S.current.alive && S.current.retry === r) connect(true) }, wait)
  }
  const send = (line: string) => { const s = S.current; if (!s.id) { R.current.queue = line; return } const clear = R.current.typed || R.current.last ? (/^cd \/d |; & '/.test(line) ? '\x1b' : '\x15') : ''; R.current.queue = ''; R.current.last = line; typeTo(s.id, clear + line + '\r');      // 提示符上有没敲完的字先清掉
    s.term?.scrollToBottom(); s.term?.focus() }
  // 刚开、没动过的会话直接能用；跑过或敲过字的，要停在提示符上才行
  const idle = () => {
    const r = R.current, s = S.current, b = s.term?.buffer.active
    if (r.stale || r.queue || status === 'closed' || status === 'retry') return false
    if (!r.typed && !r.last) return true
    if (!s.id || !r.last || !b || b.type !== 'normal') return false
    const rows: string[] = [], end = b.baseY + b.cursorY
    for (let i = Math.max(0, end - 3000); i <= end; i++) { const ln = b.getLine(i); if (!ln) continue; const t = ln.translateToString(true); if (ln.isWrapped && rows.length) rows[rows.length - 1] += t; else rows.push(t) }
    return atPrompt(rows, r.last, rows[rows.length - 1] || '')
  }
  // 换环境：envOut 交出能跟着换的会话（敲了一半的不动），envIn = 已经换好，当成刚开的
  const envOut = () => { const sure = idle(), r = R.current, id = S.current.id; r.stale = true; return id && !r.half && !r.queue ? { id, sure } : null }
  const envIn = () => { R.current = { ...R.current, typed: false, stale: false, last: '' } }
  runners.set(k, { idle, run: send, focus: () => S.current.term?.focus(), envOut, envIn })
  useEffect(() => () => { runners.delete(k) }, [])
  const quiet = useRef(0)      // 上次收到输出的时间
  const connSeq = useRef(0)
  const connect = async (auto = false) => {
    const s = S.current; const term = s.term!
    if (!term) return
    const seq = ++connSeq.current
    s.started = true
    if (!auto) stopRetry()
    setStatus(auto ? 'retry' : 'connecting'); if (!auto) setMsg('')
    if (box.current && box.current.offsetParent) { try { s.fit?.fit() } catch { /* */ } }
    s.lastCols = term.cols; s.lastRows = term.rows
    const r = await api.term_open(alias, term.cols, term.rows)
    if (!s.alive || seq !== connSeq.current) { if (r.ok) api.term_close(r.id); return }      // 面板关了，或期间改了密码又重新连了一次
    onResult?.(alias, !!r.ok, !!r.conn, r.error)
    if (!r.ok) {
      if (auto && s.retry && !(r.stop && s.retry.n >= 5)) { autoRetry(); return }      // 对方刚重启时可能短暂拒绝登录，多试几次；一直说密码不对就停
      stopRetry()
      setStatus('closed'); setMsg(r.error || '连接失败'); return
    }
    stopRetry(); s.id = r.id; setStatus('on')
    const win = !!initCd && /^\/[A-Za-z]:/.test(initCd), mine = alias === LOCAL
    const cd = !!initCd && (!win || mine)
    const quietly = !!s.had && !R.current.queue; s.had = true
    if (quietly) s.hush = new Hush(term, (r.clears || 0) + (cd ? 1 : 0), (d) => typeTo(r.id, d), () => { s.hush = undefined })
    const early = s.buf.filter((x) => x.id === r.id); early.forEach((x) => (s.hush || term).write(x.data)); s.buf = []
    if (cd) { const dir = initCd!; typeTo(r.id, win ? `cd /d "${winPath(dir)}" & cls\r` : "cd '" + dir.replace(/'/g, "'\\''") + "' && clear\n") }      // 从文件树“在此打开终端”来的：进到那个目录（别的 Windows 主机不知道用的是 cmd 还是 PowerShell，暂不处理）
    if (R.current.queue) {      // 等欢迎语和提示符出完（安静 0.35 秒）再送，不然命令会在前面多回显一遍；最多等 5 秒
      const id = r.id, t0 = Date.now(); quiet.current = early.length ? t0 : 0
      const t = window.setInterval(() => {
        if (!s.alive || s.id !== id) { clearInterval(t); return }
        if ((quiet.current && Date.now() - quiet.current > 350) || Date.now() - t0 > 5000) { clearInterval(t); if (R.current.queue) send(R.current.queue) }
      }, 60)
    }
    if (!auto) term.focus()      // 自动重连时你可能正在写代码，别把光标抢过来
  }
  useEffect(() => {
    const term = new Terminal({
      // WebKitGTK 若回退到比例字体，xterm 会用较宽的 W 给每个字符分配一格。
      fontFamily: document.documentElement.dataset.platform === 'linux'
        ? '"DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono", "Ubuntu Mono", monospace'
        : 'Menlo, Monaco, "SF Mono", Consolas, "Cascadia Mono", "PingFang SC", "Microsoft YaHei UI", monospace',
      fontSize: Math.max(9, Math.round(13.5 * zoomRef.current * 10) / 10), cursorBlink: true, scrollback: 5000, allowProposedApi: true,
      theme: TERM_THEME[darkRef.current ? 'dark' : 'light'],
    })
    const fit = new FitAddon(); term.loadAddon(fit); term.open(box.current!)
    S.current.term = term; S.current.fit = fit; S.current.started = false; S.current.lastCols = 0; S.current.lastRows = 0
    term.onData((d) => { if (!/^\x1b(\[[\d;?>]*[cRnIO]|[\]P])/.test(d)) { R.current.typed = true; R.current.half = !/[\r\x03\x04\x15]$/.test(d) } if (S.current.id) typeTo(S.current.id, d) })
    let tell = 0
    term.onResize(({ cols, rows }) => {
      const s = S.current
      if (!s.id || (cols === s.lastCols && rows === s.lastRows)) return
      s.lastCols = cols; s.lastRows = rows; s.hush?.resize(cols, rows)
      window.clearTimeout(tell); tell = window.setTimeout(() => { if (s.id) api.term_resize(s.id, s.lastCols, s.lastRows) }, 60)      // 拖动途中每变一行都通知服务器的话，对面会反复重画
    })
    term.attachCustomKeyEventHandler((e) => {      // 选中文字时 Ctrl+C 是复制；Ctrl+Shift+C/V 也可用；Cmd+/-/0 留给工作区缩放不发往远端 shell
      if (e.type === 'keydown' && e.metaKey && !e.ctrlKey && !e.altKey && (e.code === 'Equal' || e.code === 'Minus' || e.code === 'Digit0' || e.code === 'NumpadAdd' || e.code === 'NumpadSubtract' || e.code === 'Numpad0' || e.key === '+' || e.key === '=' || e.key === '-' || e.key === '0')) { return false }
      if (e.type === 'keydown' && e.ctrlKey && (e.key === 'c' || e.key === 'C') && (term.hasSelection() || e.shiftKey)) { navigator.clipboard?.writeText(term.getSelection()); return false }
      return true
    })
    // 拖着改大小：行数跟着变；列数一变所有历史输出都要重新折行，内容多时等手停 80 毫秒再变（VS Code 也这么做）
    let late = 0
    const refit = () => { if (box.current && box.current.offsetParent) { try { fit.fit() } catch { /* 隐藏时忽略 */ } } }
    const ro = new ResizeObserver(() => {
      if (!box.current?.offsetParent) return
      window.clearTimeout(late)
      if (term.buffer.normal.length < 200) { refit(); return }
      try { const d = fit.proposeDimensions(); if (d?.rows && d.rows !== term.rows) term.resize(term.cols, d.rows) } catch { /* 隐藏时忽略 */ }
      late = window.setTimeout(refit, 80)
    })
    ro.observe(box.current!)
    S.current.alive = true
    return () => { S.current.alive = false; S.current.started = false; stopRetry(); S.current.hush?.dispose(); S.current.hush = undefined; ro.disconnect(); window.clearTimeout(late); window.clearTimeout(tell); if (S.current.id) api.term_close(S.current.id); S.current.id = null; term.dispose() }
  }, [alias])
  useEffect(() => { darkRef.current = termDark; if (S.current.term) S.current.term.options.theme = TERM_THEME[termDark ? 'dark' : 'light'] }, [termDark])      // 切换主题时终端跟着换
  useEffect(() => {
    const s = S.current
    if (!s.term) return
    s.term.options.fontSize = Math.max(9, Math.round(13.5 * zoom * 10) / 10)
    const raf = requestAnimationFrame(() => {
      if (box.current && box.current.offsetParent) { try { s.fit?.fit() } catch { /* 隐藏时忽略 */ } }
    })
    return () => cancelAnimationFrame(raf)
  }, [zoom])
  useEffect(() => {
    if (!visible) return
    const t = window.setTimeout(() => {
      const s = S.current
      if (!s.alive) return
      if (box.current && box.current.offsetParent) { try { s.fit?.fit() } catch { /* */ } }
      if (!s.started) { void connect(); return }
      s.term?.focus()
    }, 30)
    return () => window.clearTimeout(t)
  }, [visible, alias])

  // 改了这台主机的密码/地址：没连上的终端马上用新的重新连
  useEvent('host:saved', (d: any) => { const s = S.current; if (d?.alias === alias && s.alive && s.started && !s.id) void connect() })
  useEvent('term:data', (d: any) => { const s = S.current; if (s.id === d.id) { quiet.current = Date.now(); (s.hush || s.term)?.write(d.data) } else if (!s.id) s.buf.push(d) })
  useEvent('term:close', (d: any) => {
    const s = S.current
    if (s.id !== d.id) return
    s.id = null; s.hush?.dispose(); s.hush = undefined
    if (!d.exited && s.alive) {          // 掉线：静默自动重连，不刷提示
      autoRetry(); return
    }
    setStatus('closed'); setMsg(d.reason || '')
    s.term?.write('\r\n\x1b[90m[连接已关闭]\x1b[0m\r\n')
  })

  return (
    <Box sx={{ position: 'absolute', inset: 0, display: shown ? 'flex' : 'none', flexDirection: 'column', minHeight: 0 }}>
      <Box sx={{ flex: 1, minHeight: 0, bgcolor: TERM_THEME[termDark ? 'dark' : 'light'].background, borderRadius: 2, p: 1, overflow: 'hidden', position: 'relative' }}>
        <div ref={box} style={{ width: '100%', height: '100%' }} />
        {status === 'connecting' && <Typography variant="caption" sx={{ position: 'absolute', top: 12, left: 16, color: termDark ? '#9aa0ad' : '#6e7781' }}>正在连接…</Typography>}
      </Box>
      {status === 'closed' && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mt: 1 }}>
          <Button size="small" variant="contained" sx={rounded} onClick={() => connect()}>重新连接</Button>
          {msg && <Typography variant="caption" color="text.secondary" sx={{ userSelect: 'text' }}>{softMsg(msg)}</Typography>}
        </Box>
      )}
    </Box>
  )
}

const MAX_SESSIONS = 8
export function TermPane({ alias, active, shown = active, onResult, slot, onEmpty, tabsSlot, req }: { alias: string; active: boolean; shown?: boolean; onResult?: PaneResult; slot?: HTMLElement | null; onEmpty?: () => void; tabsSlot?: HTMLElement | null; req?: TermReq }) {
  const [list, setList] = useState<number[]>([1])
  const [cur, setCur] = useState(1)
  const next = useRef(2)
  const cds = useRef<Map<number, string>>(new Map())
  const lastReq = useRef(0)
  const runs = useRef<Map<number, string>>(new Map())
  const added = useRef(false)      // 会话清空后点「运行」：已经开了一个，下面别再补一个空的
  const runners = useRef<Map<number, Runner>>(new Map()).current
  useEffect(() => {
    if (!req || req.n === lastReq.current) return
    lastReq.current = req.n
    if (req.focus) { if (list.length) requestAnimationFrame(() => runners.get(cur)?.focus()); return }      // 一个都没有时下面会自动开一个
    if (req.run) {      // 先用眼前这个，再找别的闲着的，都在忙就另开一个
      const free = [cur, ...list].find((k) => list.includes(k) && runners.get(k)?.idle())
      if (free) { setCur(free); runners.get(free)!.run(req.run); return }
    }
    if (list.length >= MAX_SESSIONS) { if (req.run) notify(`${MAX_SESSIONS} 个终端会话都在用，关掉一个再运行`); return }
    added.current = true
    const k = next.current++; if (req.dir) cds.current.set(k, req.dir); if (req.run) runs.current.set(k, req.run); setList((l) => [...l, k]); setCur(k)
  }, [req])
  useEvent('env:changed', (d: any) => {
    if (d?.alias !== alias) return
    const out = list.flatMap((k) => { const r = runners.get(k), o = r?.envOut(); return r && o ? [{ ...o, r }] : [] })
    if (out.length) void api.term_follow_env(alias, out.filter((o) => o.sure).map((o) => o.id), out.filter((o) => !o.sure).map((o) => o.id)).then((r: any) => out.forEach((o) => { if (r?.ids?.includes(o.id)) o.r.envIn() }))
  })
  const add = () => { if (list.length >= MAX_SESSIONS) return; const k = next.current++; setList((l) => [...l, k]); setCur(k) }
  // 关掉最后一个会话 = 关掉终端并让上层把终端面板收起；再展开时自动开一个新会话
  const close = (k: number) => {
    const i = list.indexOf(k), n = list.filter((x) => x !== k)
    setList(n); if (cur === k && n.length) setCur(n[Math.max(0, i - 1)])
    if (!n.length) onEmpty?.()
  }
  useEffect(() => { if (list.length) added.current = false; else if (active && !added.current) { const k = next.current++; setList([k]); setCur(k) } }, [active, list.length])
  const addBtn = <Tooltip title={list.length >= MAX_SESSIONS ? `最多 ${MAX_SESSIONS} 个会话` : '新建会话（再开一个命令行）'}><span><IconButton size="small" disabled={list.length >= MAX_SESSIONS} onClick={add}><AddRounded fontSize="small" /></IconButton></span></Tooltip>
  if (slot !== undefined) {
    // 新布局：“+”放在面板右上角，多个会话缩成右侧一列小图标（只有一个会话时不显示这一列）
    return (
      <Box sx={{ display: shown ? 'flex' : 'none', height: '100%', minHeight: 0 }}>
        {slot && createPortal(<>
          {list.length > 1 && <Tooltip title="关闭当前会话"><IconButton size="small" onClick={() => close(cur)}><DeleteOutline fontSize="small" /></IconButton></Tooltip>}
          {addBtn}
        </>, slot)}
        <Box sx={{ flex: 1, minWidth: 0, minHeight: 0, position: 'relative' }}>
          {list.map((k) => <TermSession key={k} k={k} runners={runners} alias={alias} shown={shown && k === cur} visible={active && k === cur} onResult={onResult} initRun={runs.current.get(k)} />)}
        </Box>
        {list.length > 1 && (
          <Box sx={{ flex: '0 0 32px', zoom: 'var(--mj-zoom, 1)', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 0.3, pt: 0.5, overflowY: 'auto' }}>
            {list.map((k) => (
              <Tooltip key={k} title={`会话 ${k}`} placement="left">
                <Box onClick={() => setCur(k)} onAuxClick={(e) => { if (e.button === 1) close(k) }}
                  sx={{ width: 26, height: 26, flexShrink: 0, borderRadius: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer', color: k === cur ? 'primary.main' : 'text.secondary',
                    bgcolor: k === cur ? 'action.selected' : 'transparent', '&:hover': { bgcolor: k === cur ? 'action.selected' : 'action.hover' } }}>
                  <TerminalOutlined sx={{ fontSize: 17 }} />
                </Box>
              </Tooltip>
            ))}
          </Box>
        )}
      </Box>
    )
  }
  // 新布局：“+”和“关闭当前会话”放在面板标题行右侧（portal），会话列表是终端右边的一列小图标（像 VS Code 的终端标签栏）
  const actions = (
    <>
      <Tooltip title="关闭当前会话"><IconButton size="small" onClick={() => close(cur)}><DeleteOutline fontSize="small" /></IconButton></Tooltip>
      {addBtn}
    </>
  )
  return (
    <Box sx={{ display: shown ? 'flex' : 'none', height: '100%', minHeight: 0 }}>
      {tabsSlot && shown && createPortal(actions, tabsSlot)}
      <Box sx={{ flex: 1, minWidth: 0, minHeight: 0, position: 'relative' }}>
        {list.map((k) => <TermSession key={k} alias={alias} shown={shown && k === cur} visible={active && k === cur} onResult={onResult} initCd={cds.current.get(k)} initRun={runs.current.get(k)} k={k} runners={runners} />)}
      </Box>
      <Box sx={{ flex: '0 0 34px', zoom: 'var(--mj-zoom, 1)', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 0.3, pt: 0.6, overflowY: 'auto' }}>
        {!tabsSlot && actions}
        {list.map((k) => (
          <Tooltip key={k} title={`会话 ${k}`} placement="left">
            <Box onClick={() => setCur(k)} onAuxClick={(e) => { if (e.button === 1) close(k) }}
              sx={{ width: 28, height: 28, flexShrink: 0, borderRadius: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer', color: k === cur ? 'primary.main' : 'text.secondary',
                bgcolor: k === cur ? 'action.selected' : 'transparent', '&:hover': { bgcolor: k === cur ? 'action.selected' : 'action.hover' } }}>
              <TerminalOutlined sx={{ fontSize: 18 }} />
            </Box>
          </Tooltip>
        ))}
      </Box>
    </Box>
  )
}
