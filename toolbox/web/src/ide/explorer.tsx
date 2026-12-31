// 资源管理器：VS Code 那样的可展开文件树，点文件夹才去服务器读它。
// 支持多选（Ctrl/Shift+点击）、右键菜单和快捷键：剪切/复制/粘贴、下载、复制路径、重命名、删除、压缩、解压。
// “复制”会把文件下载到本机临时目录并放上 Windows 的文件剪贴板，之后在资源管理器/桌面里直接 Ctrl+V 就是粘贴出来；也可以在树里 Ctrl+V 粘贴到服务器的另一个文件夹，或者另一台主机上。
import ChevronRightRounded from '@mui/icons-material/ChevronRightRounded'
import FolderOpenOutlined from '@mui/icons-material/FolderOpenOutlined'
import MoreHorizRounded from '@mui/icons-material/MoreHorizRounded'
import ContentCopyRounded from '@mui/icons-material/ContentCopyRounded'
import ContentCutRounded from '@mui/icons-material/ContentCutRounded'
import ContentPasteRounded from '@mui/icons-material/ContentPasteRounded'
import DeleteOutlineRounded from '@mui/icons-material/DeleteOutlineRounded'
import DriveFileRenameOutlineRounded from '@mui/icons-material/DriveFileRenameOutlineRounded'
import FileDownloadOutlined from '@mui/icons-material/FileDownloadOutlined'
import FolderZipOutlined from '@mui/icons-material/FolderZipOutlined'
import LinkRounded from '@mui/icons-material/LinkRounded'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import TerminalRounded from '@mui/icons-material/TerminalRounded'
import UnarchiveOutlined from '@mui/icons-material/UnarchiveOutlined'
import UndoRounded from '@mui/icons-material/UndoRounded'
import SearchRounded from '@mui/icons-material/SearchRounded'
import { alpha, Box, Button, IconButton, InputBase, LinearProgress, Tooltip, Typography, useTheme } from '@mui/material'
import { memo, useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'

import { api } from '../bridge'
import { still } from '../components/motion'
import { getSetting, putSetting, useEvent } from '../hooks'
import { tip, useShortcuts } from '../shortcuts'
import { ActMenu } from './act-menu'
import FileIcon, { FolderGlyph } from './file-icon'
import FolderPicker from './folder-picker'
import { NewFileIcon, NewFolderIcon } from './action-icons'
import { dropCached, readAhead } from './file-cache'
import { FILES, keys, OS } from './os-words'
import { LOCAL, winPath } from '../pages/ssh/shared'
import { WS } from './workspace'

type Ent = { name: string; dir: boolean; size: number; mtime: number }
type Item = { path: string; name: string; dir: boolean }
const join = (a: string, b: string) => (a.endsWith('/') ? a + b : a + '/' + b)
const parentOf = (p: string) => { const s = p.replace(/\/+$/, ''); const i = s.lastIndexOf('/'); return i <= 0 ? '/' : s.slice(0, i) }
const copied = (n: number) => (OS === 'linux' ? `已复制 ${n} 项。` : `已复制 ${n} 项，到${OS === 'mac' ? '访达' : ' Windows '}里按 ${keys('Ctrl+V')} 就能粘贴出来。`)
const baseOf = (p: string) => p.replace(/\/+$/, '').split('/').pop() || '/'
export const ARC = /\.(zip|jar|tar|tgz|tbz2|txz|tar\.(gz|bz2|xz|zst|lz)|7z|rar|gz|bz2|xz)$/i
// 选中了文件夹又选中了它里面的东西：只动外面那个，里面的会跟着走（不然移完外面的，里面的就“文件不存在”了）
const tops = (items: Item[]) => { const s = new Set(items.map((i) => i.path)); return items.filter((i) => { for (let p = parentOf(i.path); p !== '/'; p = parentOf(p)) if (s.has(p)) return false; return true }) }
const ROW = 24                 // 每一行的高度，拖动时的高亮框、只画一屏时的留白都按它算位置
const LONG = 400               // 行数超过这么多（数据集文件夹常有几千张图）就只画看得见的那一段
const groupByDir = (items: Item[]) => { const m = new Map<string, string[]>(); items.forEach((i) => { const d = parentOf(i.path); m.set(d, [...(m.get(d) || []), i.name]) }); return m }

const sameList = (a: Ent[] | undefined, b: Ent[]) => !!a && a.length === b.length && a.every((x, i) => x.name === b[i].name && x.dir === b[i].dir && x.size === b[i].size && x.mtime === b[i].mtime)
// 上次看到的根目录和它下面一层，存在本机：下次打开先显示出来，连上后再换成最新的
type Snap = { root: string; dirs: Record<string, Ent[]> }
const snapKey = (alias: string, folder: string) => `ide.tree.${alias}|${folder}`
function readSnap(alias: string, folder: string): Snap | null {
  try { const s = JSON.parse(localStorage.getItem(snapKey(alias, folder)) || 'null'); return s?.root && s.dirs?.[s.root] ? s : null } catch { return null }
}
function saveSnap(alias: string, folder: string, root: string, all: Record<string, Ent[]>) {
  const dirs: Record<string, Ent[]> = {}
  let n = 0
  for (const p of [root, ...(all[root] || []).filter((e) => e.dir).map((e) => join(root, e.name))]) { const l = all[p]; if (!l) continue; n += l.length; if (n > 3000) break; dirs[p] = l }
  try { if (dirs[root]) localStorage.setItem(snapKey(alias, folder), JSON.stringify({ root, dirs })) } catch { /* 存满了：下次照常等服务器 */ }
}

type Edit = null | { kind: 'file' | 'dir' | 'rename'; dir: string; old?: string; isDir?: boolean; text: string; err?: string }      // 树里正在行内输入名字的那一行
type Undo = { label: string; run: () => Promise<any>; refresh: string[]; pairs?: string[][] }      // pairs：撤销的是移动时，每一项从哪回到哪
export const CUR_DIR: Record<string, string> = {}      // 每台主机文件树里“当前所在的目录”（选中的文件夹，没选就是打开的根目录），给“在系统终端打开”用
let CLIP: null | { alias: string; items: Item[]; cut: boolean } = null      // 树里的剪切/复制板，所有主机共用一份：在这台复制，到另一台能粘贴

type RowAct = { click: (e: React.MouseEvent, path: string, ent: Ent) => void; rest: (path: string, ent: Ent) => void; leave: () => void; drag: (e: React.MouseEvent, path: string, ent: Ent) => void; menu: (e: React.MouseEvent, path: string) => void }
type RowProps = { path: string; ent: Ent; depth: number; on: boolean; open: boolean; busy: boolean; dragging: boolean; dim: boolean; dark: boolean; act: RefObject<RowAct> }
const sameEnt = (a: Ent, b: Ent) => a === b || (a.name === b.name && a.dir === b.dir && a.size === b.size && a.mtime === b.mtime)
// 文件树的一行。单独缓存：点一下、滚一下、来了后台数据，只重算真的变了的那几行，几百行的树也不卡
const TreeRow = memo(function TreeRow({ path, ent, depth, on, open, busy, dragging, dim, dark, act }: RowProps) {
  return (
    <Box data-exrow={path} data-dir={ent.dir ? '1' : '0'} onClick={(e) => act.current.click(e, path, ent)} onMouseEnter={() => act.current.rest(path, ent)} onMouseLeave={() => act.current.leave()} onMouseDown={(e) => act.current.drag(e, path, ent)}
      onContextMenu={(e) => act.current.menu(e, path)}
      sx={{ display: 'flex', alignItems: 'center', height: ROW, position: 'relative', mx: 0.5, borderRadius: '5px', pl: `${4 + depth * 11}px`, pr: 0.8, cursor: 'pointer', userSelect: 'none', fontSize: 12.5, transition: 'background-color .1s, opacity .12s', bgcolor: on && !dragging ? (th: any) => alpha(th.palette.primary.main, 0.2) : 'transparent', '&:hover': dragging ? {} : { bgcolor: on ? (th: any) => alpha(th.palette.primary.main, 0.2) : 'action.hover' },
        opacity: dim ? 0.5 : 1 }}>
      <span style={{ width: 16, flexShrink: 0, display: 'flex' }}>{ent.dir ? <ChevronRightRounded sx={{ fontSize: 16, transition: 'transform .16s ease', transform: open ? 'rotate(90deg)' : 'none' }} /> : null}</span>
      {ent.dir ? <FolderGlyph size={20} mr={0.5} /> : <FileIcon name={ent.name} dark={dark} size={20} mr={0.5} />}
      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{ent.name}</span>
      {busy && <Box sx={{ ml: 'auto', width: 10, height: 10, borderRadius: '50%', border: 2, borderColor: 'primary.main', borderTopColor: 'transparent', animation: 'spin 0.8s linear infinite', '@keyframes spin': { to: { transform: 'rotate(360deg)' } } }} />}
    </Box>
  )
}, (a, b) => a.path === b.path && a.depth === b.depth && a.on === b.on && a.open === b.open && a.busy === b.busy && a.dragging === b.dragging && a.dim === b.dim && a.dark === b.dark && a.act === b.act && sameEnt(a.ent, b.ent))

const Explorer = memo(function Explorer({ alias, active, connected = true, compact = false, cloudPath, startFolder, onOpen, onSearch, onTerm, onResult }: { alias: string; active?: boolean; connected?: boolean; compact?: boolean; cloudPath?: string; startFolder?: string; onOpen: (path: string) => void; onSearch?: () => void; onTerm?: (dir: string) => void; onResult?: (ok: boolean, conn: boolean, err?: string) => void }) {
  useShortcuts()                                            // 改了键位，按钮提示跟着变
  const dark = useTheme().palette.mode === 'dark'
  const [root, setRoot] = useState('')
  const [dirs, setDirs] = useState<Record<string, Ent[]>>({})
  const [open, setOpen] = useState<Set<string>>(new Set())
  const [busy, setBusy] = useState<Set<string>>(new Set())
  const [sel, setSel] = useState<Set<string>>(new Set())
  const [err, setErr] = useState('')
  const [initBusy, setInitBusy] = useState(false)
  const [sftpProg, setSftpProg] = useState<null | { pct: number; text: string }>(null)
  const [info, setInfo] = useState('')
  const [work, setWork] = useState(false)
  const [slow, setSlow] = useState(false)                                      // 干了一秒半还没完才显示顶上的进度条，一下就好的不闪
  useEffect(() => { if (!work) { setSlow(false); return } const t = window.setTimeout(() => setSlow(true), 1500); return () => window.clearTimeout(t) }, [work])
  const [moving, setMoving] = useState<Set<string>>(new Set())                  // 正在移走的，行变淡
  const [prog, setProg] = useState<null | { sent: number; total: number; file: string }>(null)
  const [, setClipVer] = useState(0)
  const [menu, setMenu] = useState<null | { x: number; y: number }>(null)
  const [edit, setEdit] = useState<Edit>(null)
  const [undos, setUndos] = useState<Undo[]>([])
  const [picker, setPicker] = useState(false)
  const dirsRef = useRef(dirs); dirsRef.current = dirs
  const openRef = useRef(open); openRef.current = open
  const anchor = useRef('')
  const box = useRef<HTMLDivElement>(null), rowsEl = useRef<HTMLDivElement>(null)
  const chord = useRef(0)
  const upDir = useRef('')                    // 正在上传到哪个文件夹（传完刷新它）
  const mine = useRef(false)                  // 这个面板自己发起的传输（别的主机面板收到同样的事件要忽略）

  const aliveRef = useRef(true)
  const connRef = useRef(connected); connRef.current = connected
  const loadedRef = useRef(false)
  const runSeq = useRef(0)
  const progAt = useRef(0)                       // 最近一次收到传输进度的时间（用来兜底：太久没动静就撤掉卡住的进度条）
  const workAt = useRef(0)                       // 最近一次开始“操作中”的时间
  useEvent('sftp:progress', (d: any) => {
    if (d?.alias !== alias || !connRef.current) return
    setSftpProg(d.done ? null : { pct: Number(d.pct) || 0, text: d.text || '正在配置 SFTP 文件服务…' })
  })

  const stamp = useRef<Record<string, number>>({})                               // 每个文件夹上次读到内容的时间（预加载/缓存新不新）
  const deep = useRef(false)                     // 服务器上的小助手在用：每次读文件夹都会顺带送来下一层，不用自己再预读
  useEvent('fs:sub', (d: any) => {
    if (d?.alias !== alias || !d.dirs) return
    const now = Date.now()
    for (const p of Object.keys(d.dirs)) stamp.current[p] = now
    const ls = Object.entries(d.dirs as Record<string, Ent[]>).filter(([p, l]) => !hold(p, l))
    setDirs((m) => { const ch = ls.filter(([p, l]) => !sameList(m[p], l)); return ch.length ? { ...m, ...Object.fromEntries(ch) } : m })
  })
  // 正在移动的：涉及的文件夹先不换内容（自动刷新推来的收在 got 里），等移完和结果一起换，列表只动一次
  const moves = useRef(new Set<{ paths: string[]; dirs: Set<string>; got: Record<string, Ent[]> }>())
  const hold = (p: string, l: Ent[]) => { let h = false; if (dirsRef.current[p]) for (const m of moves.current) if (m.dirs.has(p)) { m.got[p] = l; h = true } return h }
  const loadEx = async (p: string, silentErr = false, quiet = false, later = false) => {          // later = 只读回来，由调用的地方自己换上
    if (!connRef.current) return { ok: false as const, r: { ok: false, conn: true } }
    const t = quiet ? 0 : setTimeout(() => setBusy((b) => (connRef.current ? new Set(b).add(p) : b)), 1000)           // 很快就读完的不显示转圈；等了一秒还没好才出现（顶上的进度条也跟着它）；quiet = 后台悄悄读，永远不转圈
    let r: any
    try {
      r = await api.ssh_ls(alias, p, true)
    } catch (e: any) {
      r = { ok: false, error: String(e?.message || e || '读取失败') }              // 后端抛异常也要往下走，不能让进度条卡住
    } finally {
      clearTimeout(t)
      setBusy((b) => { if (!b.has(p)) return b; const n = new Set(b); n.delete(p); return n })
    }
    if (!quiet && (!silentErr || r.ok)) onResult?.(!!r.ok, !!r.conn, r.error)
    if (!r.ok) {
      if (!silentErr && connRef.current) setErr(r.error || '读取失败')
      return { ok: false as const, r }
    }
    if (!quiet) { setErr(''); setSftpProg(null) }
    if (r.deep) deep.current = true
    stamp.current[r.path] = Date.now(); if (!later && !hold(r.path, r.entries)) setDirs((d) => (sameList(d[r.path], r.entries) ? d : { ...d, [r.path]: r.entries }))
    return { ok: true as const, path: r.path as string, r }
  }
  const load = async (p: string) => {
    const res = await loadEx(p, false)
    return res.ok ? res.path : null
  }
  const loadRoot = async () => {
    if (!connRef.current) return
    const seq = ++runSeq.current
    setInitBusy(true); setErr(''); setSftpProg(null)
    const saved = getSetting('ide.folder.' + alias, startFolder ?? '') as string
    const snap = readSnap(alias, saved)
    let shown = ''                                // 先显示的是上次的哪个根目录
    if (snap) { shown = snap.root; setDirs(snap.dirs); setRoot(shown); setOpen(new Set([shown])) }
    const opened = (p: string) => { loadedRef.current = true; if (p !== shown) { setRoot(p); setOpen(new Set([p])) } setInitBusy(false) }          // 根目录没变就别动，用户可能已经点开了几个文件夹
    defaultRoot.current = !saved; switched.current = false
    let lastErr = ''
    const t0 = Date.now()
    for (let round = 0; round < 3; round++) {
      // 偶发的断连一两秒就能重试成功，值得自动再试；等了 8 秒以上还没连上的（超时、关机）直接把原因告诉用户
      if (round > 0 && Date.now() - t0 > 8000) break
      if (!aliveRef.current || !connRef.current || seq !== runSeq.current) return
      if (round > 0) {
        setSftpProg((cur) => cur || { pct: round === 1 ? 55 : 80, text: '正在准备文件服务并重试连接…' })
        await new Promise((res) => setTimeout(res, 1500))
        if (!aliveRef.current || !connRef.current || seq !== runSeq.current) return
      }
      const trySaved = saved ? await loadEx(saved, true) : null
      if (!aliveRef.current || !connRef.current || seq !== runSeq.current) return              // 期间改了密码/地址或断连，不再继续
      if (trySaved && !trySaved.ok && trySaved.r?.stop) { lastErr = trySaved.r.error; break }      // 密码不对、被对方挡住：再试只会让对方挡得更久
      if (trySaved?.ok) {
        opened(trySaved.path); return
      }
      // 仅当 saved 不存在/无权限时立刻退回主目录；若因连接或 SFTP 尚未就绪，走静默等待重试
      if (trySaved && !trySaved.r?.nosftp && !trySaved.r?.conn) {
        const home = await loadEx('', true)
        if (!aliveRef.current || !connRef.current || seq !== runSeq.current) return
        if (home.ok) { opened(home.path); return }
        lastErr = home.r?.error || '读取失败'
        if (!home.r?.nosftp && !home.r?.conn) break
        continue
      }
      if (!saved) {
        const home = await loadEx('', true)
        if (!aliveRef.current || !connRef.current || seq !== runSeq.current) return
        if (!home.ok && home.r?.stop) { lastErr = home.r.error; break }
        if (home.ok) { opened(home.path); return }
        lastErr = home.r?.error || '读取失败'
        if (!home.r?.nosftp && !home.r?.conn) break
      } else {
        lastErr = trySaved?.r?.error || '读取失败'
      }
    }
    if (!aliveRef.current || !connRef.current || seq !== runSeq.current) return
    setInitBusy(false); setSftpProg(null)
    if (shown) { setRoot(''); setDirs({}); setOpen(new Set()) }
    if (lastErr) { setErr(lastErr); onResult?.(false, true, lastErr) }
  }
  useEffect(() => {
    aliveRef.current = true
    loadedRef.current = false
    runSeq.current++
    setRoot(''); setUndos([]); setEdit(null); setSel(new Set()); setDirs({}); setSftpProg(null)
    setBusy(new Set()); setWork(false); setMoving(new Set()); moves.current.clear(); setProg(null); mine.current = false
    setErr(''); setInitBusy(false)
    return () => { aliveRef.current = false; runSeq.current++ }
  }, [alias, startFolder])

  // 只有主机已连接时才加载文件树；未连接或断连时不显示加载，也不发列目录请求
  useEffect(() => {
    if (!connected) {
      runSeq.current++
      setInitBusy(false); setSftpProg(null); setBusy(new Set())
      if (!loadedRef.current) { setRoot(''); setDirs({}); setOpen(new Set()); setErr('') }
      return
    }
    if (!loadedRef.current) void loadRoot()
  }, [alias, startFolder, connected])

  // 改了这台主机的密码/地址：已连接且还没读出文件树时马上重新读
  useEvent('host:saved', (d: any) => { if (d?.alias === alias && connRef.current && !loadedRef.current) void loadRoot() })

  // 兜底：顶部那条进度条只表示“正在干活”。后端一直没回话（断网、掉线、事件丢了）时不能一直转下去：
  // 读目录/文件操作超过 40 秒、传输 90 秒没有任何进度，就撤掉进度条（不影响真正在传的任务，它有进度就会续命）
  useEffect(() => {
    if (!busy.size && !work && !prog) return
    const t = setInterval(() => {
      const now = Date.now()
      if (work && now - workAt.current > 40000) setWork(false)
      if (prog && now - progAt.current > 90000) { mine.current = false; setProg(null) }
    }, 5000)
    return () => clearInterval(t)
  }, [busy, work, prog])
  useEffect(() => { if (work) workAt.current = Date.now() }, [work])
  useEffect(() => { if (busy.size) { const t = setTimeout(() => setBusy((b) => (b.size ? new Set() : b)), 40000); return () => clearTimeout(t) } }, [busy])
  // 识别到云盘就默认打开云盘目录（只在没手动选过文件夹、也还没动过树的时候；不写进设置，以后换了云盘位置会跟着变）
  const defaultRoot = useRef(false), switched = useRef(false)
  useEffect(() => {
    if (!connected || !cloudPath || !defaultRoot.current || switched.current || !root || root === cloudPath || sel.size || edit) return
    switched.current = true
    load(cloudPath).then((q) => { if (q) { setRoot(q); setOpen(new Set([q])) } })
  }, [connected, cloudPath, root])
  const openFolder = (p: string) => {
    putSetting('ide.folder.' + alias, p)
    setPicker(false); setUndos([]); setSel(new Set()); setEdit(null); setDirs({})
    load(p).then((q) => { if (q) { setRoot(q); setOpen(new Set([q])) } })
  }

  const toggle = async (p: string) => {
    if (open.has(p)) { setOpen((o) => { const n = new Set(o); n.delete(p); return n }); return }
    setOpen((o) => new Set(o).add(p))                       // 马上展开，内容到了再填进去
    if (!connRef.current) return
    if (!dirsRef.current[p]) await load(p)
    else if (Date.now() - (stamp.current[p] || 0) > (deep.current ? 1500 : 20000)) loadEx(p, true, true)      // 已经读好的直接用，后台悄悄核对一次（不显示加载标）
    else if (deep.current) loadEx(p, true, true)             // 刚送来的：内容不用核对，但要它的下一层
  }
  // 鼠标停在一行上：没读过的文件夹、没读过的小文件提前读回来，点下去就在手边了
  const restT = useRef(0)
  const rest = (path: string, ent: Ent) => {
    window.clearTimeout(restT.current)
    if (dragging.current || !connRef.current) return
    restT.current = window.setTimeout(() => { if (!connRef.current) return; if (!ent.dir) readAhead(alias, path, ent.size); else if (!dirsRef.current[path] && !preSeen.current.has(path)) { preSeen.current.add(path); void loadEx(path, true, true) } }, 50)
  }
  useEffect(() => () => window.clearTimeout(restT.current), [])
  // 根目录和下一层存一份在本机，下次打开先显示
  useEffect(() => {
    if (!root || initBusy) return
    const t = window.setTimeout(() => saveSnap(alias, getSetting('ide.folder.' + alias, startFolder ?? '') as string, root, dirsRef.current), 1500)
    return () => window.clearTimeout(t)
  }, [dirs, root, initBusy])
  const refresh = (p: string) => load(p)
  // 几个文件夹都读好了再一起换上，不然文件会在一边先消失、过一下才在另一边出现
  const reload = async (ds: Iterable<string>, before?: () => void) => {
    const rs = await Promise.all([...new Set(ds)].filter((d) => d === root || dirsRef.current[d]).map((d) => loadEx(d, true, true, true)))
    before?.()
    const ls = rs.flatMap((x) => (x.ok && !hold(x.path, x.r.entries) ? [[x.path, x.r.entries] as [string, Ent[]]] : []))
    setDirs((m) => { const ch = ls.filter(([p, l]) => !sameList(m[p], l)); return ch.length ? { ...m, ...Object.fromEntries(ch) } : m })
  }
  // 移好了换位置的那一下：移过来的淡入，旁边的行滑一格补上（文件夹是刚展开的就不滑，免得整个列表都在动）
  const flip = useRef<null | { tops: Map<string, number>; fresh: string[] }>(null)
  const settle = (fresh: string[], slide: boolean) => {
    if (still() || !rowsEl.current) return
    flip.current = { fresh, tops: new Map(slide ? [...rowsEl.current.querySelectorAll<HTMLElement>('[data-exrow]')].map((e) => [e.dataset.exrow!, e.offsetTop]) : []) }
  }
  useLayoutEffect(() => {
    const f = flip.current; if (!f) return
    flip.current = null
    rowsEl.current?.querySelectorAll<HTMLElement>('[data-exrow]').forEach((e) => {
      const p = e.dataset.exrow!, y = f.tops.get(p)
      if (f.fresh.some((q) => p === q || p.startsWith(q + '/'))) e.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 180, easing: 'ease-out' })
      else if (y !== undefined && y !== e.offsetTop) e.animate([{ transform: `translateY(${y - e.offsetTop}px)` }, { transform: 'none' }], { duration: 150, easing: 'ease-out' })
    })
  })
  // 文件夹换了位置：它和它里面已经读好的内容、展开状态跟着走
  const relocate = (pairs: string[][]) => {
    const to = (p: string) => { for (const [a, b] of pairs) if (p === a || p.startsWith(a + '/')) return b + p.slice(a.length); return p }
    setDirs((m) => Object.fromEntries(Object.entries(m).map(([p, l]) => [to(p), l])))
    setOpen((o) => new Set([...o].map(to)))
  }

  // ---- 盯着展开的文件夹：服务器上多了、少了文件，后端推 fs:sub 过来；文件夹没了推 fs:chg
  useEvent('fs:chg', (d: any) => {
    if (d?.alias !== alias || !d.gone?.length) return
    const going = (g: string) => [...moves.current].some((m) => m.paths.some((q) => g === q || g.startsWith(q + '/')))      // 自己正在移走的不算没了，移完展开状态要跟着走
    const dead = (p: string) => d.gone.some((g: string) => p !== root && !going(g) && (p === g || p.startsWith(g + '/')))
    setDirs((m) => (Object.keys(m).some(dead) ? Object.fromEntries(Object.entries(m).filter(([p]) => !dead(p))) : m))
    setOpen((o) => ([...o].some(dead) ? new Set([...o].filter((p) => !dead(p))) : o))
  })
  const [seen, setSeen] = useState(!document.hidden)
  useEffect(() => { const f = () => setSeen(!document.hidden); document.addEventListener('visibilitychange', f); return () => document.removeEventListener('visibilitychange', f) }, [])
  const eyes = active && connected && seen && root && !initBusy ? [...open].filter((p) => dirs[p]).sort().join('\n') : ''
  useEffect(() => {
    if (!eyes) return
    const go = () => { void api.ssh_watch(alias, eyes.split('\n')).catch(() => {}) }
    const a = window.setTimeout(go, 200), b = window.setInterval(go, 20000)
    return () => { clearTimeout(a); clearInterval(b) }
  }, [alias, eyes])
  useEffect(() => { if (!eyes) return; return () => { void api.ssh_watch(alias, []).catch(() => {}) } }, [alias, !eyes])

  // ---- 预加载一层：展开着的文件夹里，下一层的子文件夹提前在后台读好，点开时不用再等。
  // 每次最多同时读 2 个，读不了的（没权限、断线）悄悄跳过；node_modules、.git 这类又大又用不到的不读。
  const preSeen = useRef<Set<string>>(new Set())
  const preQueue = useRef<string[]>([])
  const preRun = useRef(0)
  const SKIP_PRE = /^(node_modules|\.git|__pycache__|\.cache|\.venv|venv|\.npm|\.conda|site-packages)$/
  useEffect(() => { preSeen.current = new Set(); preQueue.current = [] }, [alias, root])
  useEffect(() => {
    if (!connected || !root || initBusy || deep.current) return
    for (const p of open) {
      for (const e of dirs[p] || []) {
        if (!e.dir || SKIP_PRE.test(e.name)) continue
        const q = join(p, e.name)
        if (dirs[q] || preSeen.current.has(q)) continue
        preSeen.current.add(q); preQueue.current.push(q)
      }
    }
    const seq = runSeq.current
    const pump = () => {
      while (preRun.current < 2 && preQueue.current.length && connRef.current) {
        const q = preQueue.current.shift()!
        preRun.current++
        api.ssh_ls(alias, q).then((r: any) => {
          if (r?.ok && aliveRef.current && connRef.current && seq === runSeq.current) { stamp.current[r.path] = Date.now(); setDirs((d) => (d[r.path] ? d : { ...d, [r.path]: r.entries })) }
        }).catch(() => {}).finally(() => { preRun.current--; pump() })
      }
    }
    pump()
  }, [connected, dirs, open, root, alias, initBusy])

  // ---- 传输事件（复制到 Windows 剪贴板 / 下载）
  // Mac：在访达里按了 ⌘V，这时才开始从服务器下
  useEvent('ssh:paste', (d: any) => { if (d.alias === alias && !mine.current) { mine.current = true; progAt.current = Date.now(); setProg({ sent: 0, total: 0, file: '' }); setInfo('') } })
  useEvent('ssh:progress', (d: any) => { if (mine.current) { progAt.current = Date.now(); setProg({ sent: d.sent || 0, total: d.total || 0, file: d.file || '' }) } })
  useEvent('ssh:done', (d: any) => {
    if (!mine.current || d.alias !== alias) return
    mine.current = false; setProg(null)
    if (d.kind === 'copy') return pasted(d)
    if (!d.ok && d.kind === 'up' && upDir.current) void reload([upDir.current])       // 传了一半：已经上去的也要看得到
    if (!d.ok) return setInfo(d.cancelled ? '已取消。' : d.error || '传输失败。')
    if (d.kind === 'up') { const to = upDir.current; setInfo(`已上传 ${d.count} 个文件到 ${baseOf(to)}。`); if (to) void loadEx(to, true, true).then(() => setOpen((o) => new Set(o).add(to))); return }
    if (d.kind === 'paste') setInfo(`已粘贴 ${d.count} 项。`)
    else if (d.kind === 'clip') setInfo(copied(d.count))
    else setInfo(`已下载 ${d.count} 个文件到 ${d.dest || '下载文件夹'}${d.links ? `，${d.links} 个指向文件夹的链接没有下载` : ''}。`)
  })

  // ---- 行 / 选择
  const rows: { path: string; ent: Ent; depth: number }[] = []
  const view: ({ path: string; ent: Ent; depth: number } | { edit: true; depth: number })[] = []
  const walk = (p: string, depth: number) => {
    const es = dirsRef.current[p] || []
    const nd = es.filter((e) => e.dir).length
    if (edit && edit.kind === 'dir' && edit.dir === p) view.push({ edit: true, depth })              // 新建文件夹：在这个目录的最上面
    es.forEach((e, i) => {
      if (edit && edit.kind === 'file' && edit.dir === p && i === nd) view.push({ edit: true, depth })  // 新建文件：排在文件夹后面、文件前面
      const q = join(p, e.name)
      const r = { path: q, ent: e, depth }
      rows.push(r); view.push(r)
      if (e.dir && open.has(q)) walk(q, depth + 1)
    })
    if (edit && edit.kind === 'file' && edit.dir === p && nd >= es.length) view.push({ edit: true, depth })
  }
  if (root && open.has(root)) walk(root, 0)
  const selItems = (): Item[] => rows.filter((r) => sel.has(r.path)).map((r) => ({ path: r.path, name: r.ent.name, dir: r.ent.dir }))
  const items = selItems()
  const single = items.length === 1 ? items[0] : null
  const sameParent = items.length > 0 && items.every((i) => parentOf(i.path) === parentOf(items[0].path))
  const pasteDir = () => (single ? (single.dir ? single.path : parentOf(single.path)) : sameParent ? parentOf(items[0].path) : root)
  CUR_DIR[alias] = pasteDir() || root
  WS.roots[alias] = root

  // ---- 上传：按钮，或把文件/文件夹拖进窗口（传到选中的文件夹；没选就传到根目录）
  const upload = async (paths: string[]) => {
    if (!paths?.length || mine.current || !root) return
    const dir = (Date.now() - osDrop.current.at < 3000 && osDrop.current.dir) || pasteDir() || root          // 从 Windows 拖进来：松在哪个文件夹上就传到哪
    osDrop.current = { dir: '', at: 0 }
    upDir.current = dir; mine.current = true; progAt.current = Date.now(); setProg({ sent: 0, total: 0, file: '' }); setInfo(`上传到 ${baseOf(dir)}…`)
    const r = await api.ssh_upload(alias, paths, dir).catch((e: any) => ({ ok: false, error: String(e?.message || e) }))
    if (!r.ok) { mine.current = false; setProg(null); setInfo(r.error || '上传失败') }
  }
  useEvent('files:ssh', (paths: string[]) => { if (active) upload(paths) })

  // 按住文件/文件夹拖动：松在某个文件夹上 = 移动到那里；拖出窗口外（资源管理器、桌面）= 下载
  // （虚拟文件：拖的时候不下载，放下那一刻才从服务器读）。拖动中悬停的文件夹高亮，悬停久了会自动展开。
  // 拖动时不重画整棵树：标签和高亮框直接改位置。整个目标文件夹（连同它展开的内容）一整块亮，文件夹那一行和鼠标所在的一行更亮。
  type DragMode = 'move' | 'copy' | 'link'
  const [ghost, setGhost] = useState<null | { name: string; n: number; dir: boolean; paths: Set<string>; mode: DragMode }>(null)      // 跟着鼠标的“拿起来”标签
  const dragging = useRef(false)
  const [from, setFrom] = useState(0)                                          // 只画一屏时，大约从第几行开始
  const onScroll = (e: React.UIEvent<HTMLElement>) => setFrom(Math.floor(e.currentTarget.scrollTop / ROW / 10) * 10)
  const editAt = edit ? view.findIndex((v) => 'edit' in v || (edit.kind === 'rename' && edit.dir === parentOf(v.path) && edit.old === v.ent.name)) : -1
  useEffect(() => { if (editAt >= 0 && view.length > LONG && listEl.current) { const l = listEl.current, y = editAt * ROW; if (y < l.scrollTop || y > l.scrollTop + l.clientHeight - ROW) l.scrollTop = y - l.clientHeight / 2 } }, [edit])
  const shown = (() => {
    if (view.length <= LONG) return view.map((_, i) => i)
    const a = Math.max(0, from - 20), b = Math.min(view.length, from + 40 + Math.ceil((window.screen.height / ROW) * 1.6)), out: number[] = []
    if (editAt >= 0 && editAt < a) out.push(editAt)                             // 正在输入名字的那行一直留着，滚远了也不丢
    for (let i = a; i < b; i++) out.push(i)
    if (editAt >= b) out.push(editAt)
    return out
  })()
  const gap = (n: number, key: string) => (n > 0 ? [<div key={key} style={{ height: n * ROW }} />] : [])
  const ghostEl = useRef<HTMLDivElement>(null), listEl = useRef<HTMLDivElement>(null), rootEl = useRef<HTMLDivElement>(null)
  const zoneEl = useRef<HTMLDivElement>(null), headEl = useRef<HTMLDivElement>(null)
  const at = useRef({ x: 0, y: 0, dir: '' })
  const osDrop = useRef({ dir: '', at: 0 })
  const paint = (dir: string) => {
    at.current.dir = dir
    const list = listEl.current
    rootEl.current?.toggleAttribute('data-drop', !!dir && dir === root)
    list?.toggleAttribute('data-drop', !!dir && dir === root)
    const put = (el: HTMLElement | null, i: number, n: number) => { if (!el) return; el.style.display = i < 0 ? 'none' : 'block'; if (i >= 0) { el.style.top = `${i * ROW}px`; el.style.height = `${n * ROW}px` } }
    const idx = (p: string) => (p ? view.findIndex((v) => !('edit' in v) && v.path === p) : -1)
    const h = dir === root ? -1 : idx(dir)
    let n = 1
    if (h >= 0) while (h + n < view.length) { const v = view[h + n]; if ('edit' in v ? v.depth <= (view[h] as any).depth : !v.path.startsWith(dir + '/')) break; n++ }
    put(zoneEl.current, h, n); put(headEl.current, h, 1)
  }
  const paintRef = useRef(paint); paintRef.current = paint
  // 松手会放进哪个文件夹
  const hit = (el0: Element | null) => {
    const el = el0?.closest('[data-exrow]') as HTMLElement | null
    if (!el && el0 && box.current?.contains(el0) && el0.closest('[data-exblank]')) return root       // 松在文件树下面的空白处 = 移到最外层（根文件夹）
    if (!el || !box.current?.contains(el)) return ''
    const row = el.getAttribute('data-exrow') || ''
    return el.getAttribute('data-dir') === '1' ? row : parentOf(row)       // 悬停在文件上 = 它所在的文件夹
  }
  useEffect(() => { if (at.current.dir && dragging.current) paintRef.current(hit(document.elementFromPoint(at.current.x, at.current.y))) })           // 悬停久了文件夹自己展开，高亮框跟着变长
  const moveTo = async (all: Item[], dest: string, label = '移动'): Promise<boolean> => {
    const picked = tops(all).filter((it) => parentOf(it.path) !== dest)
    if (!picked.length) return true
    for (const it of picked) if (it.dir && (dest === it.path || dest.startsWith(it.path + '/'))) { setInfo('不能把文件夹移动到它自己里面。'); return false }
    const paths = picked.map((it) => it.path)
    if ([...moves.current].some((m) => m.paths.some((p) => paths.includes(p)))) return false          // 还在移，别再移一次
    picked.forEach((it) => dropCached(alias, it.path, it.dir))           // 文件要换位置了：旧位置的缓存作废
    const from = [...new Set(paths.map(parentOf))], seq = runSeq.current
    // 先不挪：原来那行变淡，服务器真移好了再一次换到位（用户嫌秒移看不出成没成，中间也不许反复刷新列表）。太快也停一小下
    const mv = { paths, dirs: new Set([dest, ...from]), got: {} as Record<string, Ent[]> }
    moves.current.add(mv); setMoving((m) => new Set([...m, ...paths])); setWork(true); setInfo('')
    const pause = new Promise((ok) => setTimeout(ok, 220))
    let r: any
    try { r = await api.ssh_move(alias, paths, dest); if (r.dirs && Object.keys(r.dirs).length) mv.got = {} } catch (err: any) { r = { ok: false, error: String(err?.message || err) } }
    await pause
    moves.current.delete(mv)
    if (!aliveRef.current || seq !== runSeq.current) return !!r.ok
    const pairs: string[][] = r.pairs || [], lists: Record<string, Ent[]> = { ...r.dirs, ...mv.got }, t = Date.now()
    for (const d of Object.keys(r.dirs || {})) stamp.current[d] = t
    setWork(false); setMoving((m) => new Set([...m].filter((p) => !paths.includes(p))))
    if (pairs.length) {
      const now = pairs.map((p) => p[1])
      settle(now, openRef.current.has(dest))
      relocate(pairs); setOpen((o) => new Set(o).add(dest))
      setSel((s) => ([...s].every((p) => paths.includes(p)) ? new Set(now) : s))          // 移过去的接着选中，一眼看得到放哪了；这期间点了别的就不动
      pushUndo({ label: `${label} ${pairs.length} 项`, run: () => api.ssh_mv_paths(alias, pairs.map(([a, b]) => [b, a])), refresh: [dest, ...from], pairs: pairs.map(([a, b]) => [b, a]) })
    }
    setDirs((m) => ({ ...m, ...lists }))
    if (!r.dirs?.[dest]) void reload([dest, ...from])
    setInfo(r.ok ? `已移动 ${pairs.length} 项到 ${baseOf(dest)}` : r.error || '移动失败')
    return !!r.ok
  }
  const copyTo = async (all: Item[], dest0: string): Promise<boolean> => {
    const picked = tops(all)
    if (!picked.length) return true
    let dest = dest0
    if (picked.some((it) => it.dir && dest === it.path)) dest = parentOf(dest)
    if (picked.some((it) => it.dir && dest.startsWith(it.path + '/'))) { setInfo('不能把文件夹复制到它自己里面。'); return false }
    const groups = groupByDir(picked)
    setWork(true); setInfo('')
    let n = 0, e = ''
    const made: string[] = []
    try {
      for (const [dir, names] of groups) {
        const r = await api.ssh_cp(alias, dir, names, dest)
        made.push(...(r.created || []))
        if (!r.ok) { e = r.error || '操作失败'; break }
        n += r.count ?? names.length
      }
    } catch (err: any) { e = String(err?.message || err) } finally { setWork(false) }
    if (made.length) {
      settle(made, openRef.current.has(dest))
      pushUndo({ label: `复制 ${made.length} 项`, run: () => api.ssh_rm_paths(alias, made), refresh: [dest] })
      setSel(new Set(made))
    }
    setInfo(e || `已复制 ${n} 项到 ${baseOf(dest)}`)
    await reload([dest])
    setOpen((o) => new Set(o).add(dest))
    return !e
  }
  const linkTo = async (all: Item[], dest0: string): Promise<boolean> => {
    const picked = tops(all)
    if (!picked.length) return true
    let dest = dest0
    if (picked.some((it) => it.dir && dest === it.path)) dest = parentOf(dest)
    setWork(true); setInfo('')
    let r: any
    try { r = await api.ssh_symlink(alias, picked.map((i) => i.path), dest) } catch (err: any) { r = { ok: false, error: String(err?.message || err) } } finally { setWork(false) }
    const made: string[] = r?.created || []
    if (made.length) {
      settle(made, openRef.current.has(dest))
      pushUndo({ label: `创建链接 ${made.length} 项`, run: () => api.ssh_rm_paths(alias, made), refresh: [dest] })
      setSel(new Set(made))
    }
    setInfo(r?.ok ? `已在 ${baseOf(dest)} 创建 ${made.length} 个链接` : r?.error || '创建链接失败')
    await reload([dest])
    setOpen((o) => new Set(o).add(dest))
    return !!r?.ok
  }
  const startDrag = (e: React.MouseEvent, path: string, ent: Ent) => {
    if (e.button !== 0 || e.shiftKey || dragging.current) return
    const x0 = e.clientX, y0 = e.clientY
    const modeOf = (ev: { altKey: boolean; ctrlKey: boolean; metaKey: boolean }): DragMode => (ev.altKey ? 'link' : (ev.ctrlKey || ev.metaKey) ? 'copy' : 'move')
    const cursorOf = (m: DragMode) => (m === 'link' ? 'alias' : m === 'copy' ? 'copy' : 'grabbing')
    let started = false, hover = '', hoverT = 0, mode: DragMode = modeOf(e)
    const picked: Item[] = sel.has(path) ? selItems() : [{ path, name: ent.name, dir: ent.dir }]
    const syncMode = (ev: { altKey: boolean; ctrlKey: boolean; metaKey: boolean }) => {
      const next = modeOf(ev)
      if (next === mode) return
      mode = next
      if (started) {
        document.body.style.cursor = cursorOf(mode)
        setGhost((g) => (g ? { ...g, mode } : g))
      }
    }
    const onModKey = (ev: KeyboardEvent) => { if (started && (ev.key === 'Alt' || ev.key === 'Control' || ev.key === 'Meta')) { if (ev.key === 'Alt') ev.preventDefault(); syncMode(ev) } }
    const stop = () => {
      window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up)
      window.removeEventListener('keydown', onModKey); window.removeEventListener('keyup', onModKey)
      clearTimeout(hoverT); paintRef.current(''); setGhost(null); document.body.style.cursor = ''
    }
    const move = (m: MouseEvent) => {
      syncMode(m)
      if (!started) {
        if (Math.hypot(m.clientX - x0, m.clientY - y0) < 6) return
        started = true; dragging.current = true
        if (!sel.has(path)) { setSel(new Set([path])); anchor.current = path }
        document.body.style.cursor = cursorOf(mode)
        at.current = { x: m.clientX, y: m.clientY, dir: '' }
        setGhost({ name: ent.name, n: tops(picked).length, dir: ent.dir, paths: new Set(picked.map((i) => i.path)), mode })
      }
      if (m.clientX < 0 || m.clientY < 0 || m.clientX >= window.innerWidth || m.clientY >= window.innerHeight) {
        // 拖出窗口：交给系统拖放（此时左键还按着）
        stop()
        setInfo(`正在拖出 ${picked.length} 项，放到${FILES}或桌面里就开始复制…`)
        api.ssh_drag(alias, picked).then((r: any) => { if (!r?.ok) setInfo(r?.error || '拖出失败') }).finally(() => { dragging.current = false })
        return
      }
      at.current.x = m.clientX; at.current.y = m.clientY
      if (ghostEl.current) ghostEl.current.style.transform = `translate(${m.clientX + 14}px, ${m.clientY + 10}px)`
      const h = hit(document.elementFromPoint(m.clientX, m.clientY))
      if (h === hover) return
      paintRef.current(h)
      hover = h; clearTimeout(hoverT)
      if (hover && hover !== root && !openRef.current.has(hover)) { const d = hover; hoverT = window.setTimeout(() => toggle(d), 700) }
    }
    const up = (u: MouseEvent) => {
      syncMode(u)
      const finalMode = mode
      stop(); dragging.current = false
      if (!started) return
      suppressClick.current = true; setTimeout(() => { suppressClick.current = false }, 0)
      if (hover) {
        if (finalMode === 'link') void linkTo(picked, hover)
        else if (finalMode === 'copy') void copyTo(picked, hover)
        else void moveTo(picked, hover)
      }
    }
    window.addEventListener('mousemove', move); window.addEventListener('mouseup', up)
    window.addEventListener('keydown', onModKey); window.addEventListener('keyup', onModKey)
  }
  const suppressClick = useRef(false)
  // 从 Windows 拖文件进来：pywebview 在 document 上拦了拖放事件，元素自己的 onDragOver 收不到，挂在 window 的捕获阶段；外面拖进来的坐标有时是物理像素，只认事件目标
  const hitRef = useRef(hit); hitRef.current = hit
  useEffect(() => {
    if (!active) return
    let t = 0
    const clear = () => { clearTimeout(t); if (!dragging.current) paintRef.current('') }
    const over = (e: DragEvent) => { if (dragging.current) return; paintRef.current(hitRef.current(e.target as Element | null)); clearTimeout(t); t = window.setTimeout(clear, 350) }
    const drop = (e: DragEvent) => { osDrop.current = { dir: hitRef.current(e.target as Element | null), at: Date.now() }; clear() }
    window.addEventListener('dragover', over, true); window.addEventListener('drop', drop, true)
    return () => { clear(); window.removeEventListener('dragover', over, true); window.removeEventListener('drop', drop, true) }
  }, [active])

  const clickRow = (e: React.MouseEvent, path: string, ent: Ent) => {
    if (suppressClick.current) return
    box.current?.focus()
    if (e.ctrlKey || e.metaKey) { setSel((s) => { const n = new Set(s); n.has(path) ? n.delete(path) : n.add(path); return n }); anchor.current = path; return }
    if (e.shiftKey && anchor.current) {
      const a = rows.findIndex((r) => r.path === anchor.current), b = rows.findIndex((r) => r.path === path)
      if (a >= 0 && b >= 0) { setSel(new Set(rows.slice(Math.min(a, b), Math.max(a, b) + 1).map((r) => r.path))); return }
    }
    setSel(new Set([path])); anchor.current = path
    ent.dir ? toggle(path) : onOpen(path)
  }

  // ---- 操作
  const run = async (fn: () => Promise<any>, ok: string, dir: string) => {
    setWork(true); setInfo('')
    let r: any
    try { r = await fn() } catch (e: any) { r = { ok: false, error: String(e?.message || e) } } finally { setWork(false) }
    void loadEx(dir, true, true)                          // 没成也刷新：多半是服务器上已经变了
    if (!r.ok) { setInfo(r.error || '操作失败'); return false }
    setInfo(ok); return true
  }
  const pushUndo = (u: Undo) => setUndos((s) => [...s.slice(-49), u])
  const doUndo = async () => {
    const u = undos[undos.length - 1]; if (!u || work) return
    setUndos((s) => s.slice(0, -1)); setWork(true); setInfo('')
    let r: any
    try { r = await u.run() } catch (e: any) { r = { ok: false, error: String(e?.message || e) } } finally { setWork(false) }
    setInfo(r?.ok ? '已撤销：' + u.label : r?.error || '撤销失败')
    await reload(u.refresh, () => { if (r?.ok && u.pairs) { settle(u.pairs.map((p) => p[1]), true); relocate(u.pairs) } })
  }
  // 行内新建 / 重命名（像 VS Code：树里直接出现一行输入框）
  const startCreate = async (kind: 'file' | 'dir') => {
    if (!root) return
    const dir = pasteDir() || root
    if (!open.has(dir)) { if (!dirsRef.current[dir]) await load(dir); setOpen((o) => new Set(o).add(dir)) }
    setEdit({ kind, dir, text: '' })
  }
  const startRename = () => { if (single) setEdit({ kind: 'rename', dir: parentOf(single.path), old: single.name, isDir: single.dir, text: single.name }) }
  const submitEdit = async (ed: NonNullable<Edit>) => {
    const name = ed.text.trim()
    if (!name || (ed.kind === 'rename' && name === ed.old)) return setEdit(null)
    if (/[\\/]/.test(name) || name === '.' || name === '..') return setEdit({ ...ed, err: '名字里不能有 / 或 \\' })
    if ((dirsRef.current[ed.dir] || []).some((e) => e.name === name)) return setEdit({ ...ed, err: `这里已经有“${name}”了` })
    setEdit(null)
    const full = join(ed.dir, name)
    if (ed.kind === 'file') {
      if (await run(() => api.ssh_write_file(alias, full, '', 'utf-8', 'new'), `已新建 ${name}`, ed.dir)) { pushUndo({ label: `新建 ${name}`, run: () => api.ssh_rm_paths(alias, [full]), refresh: [ed.dir] }); onOpen(full) }
    } else if (ed.kind === 'dir') {
      if (await run(() => api.ssh_mkdir(alias, ed.dir, name), `已新建文件夹 ${name}`, ed.dir)) pushUndo({ label: `新建文件夹 ${name}`, run: () => api.ssh_rm_paths(alias, [full]), refresh: [ed.dir] })
    } else if (ed.old) {
      const from = join(ed.dir, ed.old)
      dropCached(alias, from, true)
      if (await run(() => api.ssh_rename(alias, ed.dir, ed.old!, name), '已重命名', ed.dir)) pushUndo({ label: `重命名 ${ed.old}`, run: () => api.ssh_mv_paths(alias, [[full, from]]), refresh: [ed.dir] })
    }
  }
  const editRow = (depth: number, isDir: boolean, key: string) => edit && (
    <Box key={key} sx={{ display: 'flex', alignItems: 'center', height: ROW, mx: 0.5, pl: `${4 + depth * 11}px`, pr: 0.8, fontSize: 12.5 }}>
      <Box sx={{ width: 16, flexShrink: 0, display: 'flex' }}>{isDir ? <ChevronRightRounded sx={{ fontSize: 16 }} /> : null}</Box>
      {isDir ? <FolderGlyph size={20} mr={0.5} /> : <FileIcon name={edit.text || 'x'} dark={dark} size={20} mr={0.5} />}
      <Tooltip open={!!edit.err} title={edit.err || ''} placement="bottom-start" arrow>
        <InputBase autoFocus value={edit.text} spellCheck={false} onChange={(e) => setEdit((x) => x && { ...x, text: e.target.value, err: undefined })}
          onFocus={(e) => { const v = e.target.value, dot = v.lastIndexOf('.'); e.target.setSelectionRange(0, edit.kind === 'rename' && !isDir && dot > 0 ? dot : v.length) }}
          onKeyDown={(e) => { e.stopPropagation(); if (e.key === 'Enter') submitEdit(edit); else if (e.key === 'Escape') setEdit(null) }}
          onBlur={() => { if (edit.text.trim() && !edit.err) submitEdit(edit); else setEdit(null) }}
          onClick={(e) => e.stopPropagation()} onContextMenu={(e) => e.stopPropagation()}
          sx={{ flex: 1, minWidth: 0, height: 22, px: 0.6, fontSize: 13, borderRadius: 0.5, border: 1, borderColor: edit.err ? 'error.main' : 'primary.main', bgcolor: 'background.paper' }} />
      </Tooltip>
    </Box>
  )

  const doCut = () => {
    if (!items.length) return
    CLIP = { alias, items, cut: true }; setClipVer((v) => v + 1)
    setInfo(`已剪切 ${items.length} 项，选中目标文件夹后按 ${keys('Ctrl+V')} 粘贴。`)
  }
  const doCopy = async () => {
    if (!items.length) return
    CLIP = { alias, items, cut: false }; setClipVer((v) => v + 1)
    mine.current = true; progAt.current = Date.now(); setProg({ sent: 0, total: 0, file: '' }); setInfo('正在复制到剪贴板…')
    const r = await api.ssh_clip_copy(alias, items).catch((e: any) => ({ ok: false, error: String(e?.message || e) }))
    // 复制只是往剪贴板放一份“虚拟文件”清单，后端立刻返回、不会再发 ssh:done；真正读文件是在 Windows 里粘贴时才发生。
    // 所以这里不管成功失败都立刻收掉进度条（以前成功后一直等 ssh:done，进度条就永远转下去）
    mine.current = false; setProg(null)
    setInfo(r.ok ? copied(items.length) : (r.error || '复制失败'))
  }
  const doDownload = async (which = items) => {
    if (!which.length || mine.current) return
    mine.current = true; progAt.current = Date.now(); setProg({ sent: 0, total: 0, file: '' }); setInfo('')
    const r = await api.ssh_download(alias, which).catch((e: any) => ({ ok: false, error: String(e?.message || e) }))
    if (!r.ok) { mine.current = false; setProg(null); setInfo(r.error || '下载失败') }
  }
  // 从另一台主机粘贴过来：后台传，传完发 ssh:done（kind = copy）。剪切的也只是复制，绝不去删那台主机上的东西
  const across = useRef({ dest: '', cut: false })
  const pasteAcross = async (c: NonNullable<typeof CLIP>, dest: string) => {
    if (mine.current) return
    across.current = { dest, cut: c.cut }; mine.current = true; progAt.current = Date.now(); setProg({ sent: 0, total: 0, file: '' }); setInfo(`正在复制到 ${baseOf(dest)}…`)
    const r = await api.ssh_copy_across(alias, c.alias, tops(c.items), dest).catch((e: any) => ({ ok: false, error: String(e?.message || e) }))
    if (!r.ok) { mine.current = false; setProg(null); setInfo(r.error || '复制失败') }
  }
  const pasted = (d: any) => {
    const { dest, cut } = across.current, made: string[] = d.created || []
    if (made.length) {                                    // 没复制完的也算：已经过去的看得到、能撤销
      settle(made, openRef.current.has(dest))
      pushUndo({ label: `复制 ${made.length} 项`, run: () => api.ssh_rm_paths(alias, made), refresh: [dest] })
      setSel(new Set(made))
    }
    setInfo(d.cancelled ? '已取消。' : !d.ok ? d.error || '复制失败' : cut ? '复制好了，原来那台主机上的没有删除。' : `已复制 ${d.count} 个文件到 ${baseOf(dest)}`)
    void reload([dest]).then(() => setOpen((o) => new Set(o).add(dest)))
  }
  const doPaste = async () => {
    const c = CLIP; if (!c || !root) return
    const dest = pasteDir()
    if (c.alias !== alias) return void pasteAcross(c, dest || root)
    if (c.cut) { if (await moveTo(c.items, dest)) { CLIP = null; setClipVer((v) => v + 1) } return }
    await copyTo(c.items, dest)
  }
  // 没选中任何东西（在空白处右键）时，复制的是打开的这个文件夹本身
  const copyPath = (rel: boolean) => {
    const ps = items.length ? items.map((i) => i.path) : [root], out = alias === LOCAL ? winPath : (p: string) => p
    navigator.clipboard?.writeText(ps.map((p) => (rel ? p.slice(root.length).replace(/^\//, '') || (p === root ? '.' : baseOf(p)) : out(p))).join('\n'))
    setInfo(rel ? '已复制相对路径' : '已复制路径')
  }
  const termDir = single ? (single.dir ? single.path : parentOf(single.path)) : items.length ? '' : root      // “在此打开终端”打开哪个目录
  // 手动刷新时列表闪一下：先暗下去，内容回来再亮（最多等 0.45 秒），看得出刷过了。自动更新不闪
  const blink = useRef(false)
  const refreshAll = async () => {
    const done = Promise.all([...open].map((p) => refresh(p))), n = rowsEl.current
    if (!n || blink.current || still()) return
    blink.current = true
    const dim = n.animate([{ opacity: 1 }, { opacity: 0.1 }], { duration: 70, easing: 'ease-out', fill: 'forwards' })
    try { await Promise.all([dim.finished, Promise.race([done, new Promise((r) => setTimeout(r, 450))])]) } catch { /* 面板关了 */ }
    n.animate([{ opacity: 0.1 }, { opacity: 1 }], { duration: 180, easing: 'ease-out' }); dim.cancel()
    blink.current = false
  }
  // 删除：100MB 以内悄悄移进服务器的垃圾目录；超过的弹窗确认后永久删除
  const doDelete = async () => {
    if (!items.length) return
    items.forEach((it) => dropCached(alias, it.path, it.dir))
    setWork(true); setInfo('')
    const groups = groupByDir(tops(items))
    let n = 0, e = ''
    const trashed: string[][] = []
    try {
      for (const [dir, names] of groups) {
        const r = await api.ssh_trash(alias, dir, names)
        if (!r.big) trashed.push(...(r.pairs || []))                  // 删了一半出错的，已经删掉的那些也要能撤销
        if (!r.ok) { e = r.error || '删除失败'; break }
        if (r.big) {
          if (!window.confirm(`“${names.join('、')}”${r.nobin ? '所在的盘没有回收站' : '超过 100MB'}，删除后无法恢复，确定删除吗？`)) continue
          const r2 = await api.ssh_rm(alias, dir, names)
          if (!r2.ok) { e = r2.error || '删除失败'; break }
        }
        n += names.length
      }
    } catch (err: any) { e = String(err?.message || err) } finally { setWork(false) }
    setSel(new Set())
    if (trashed.length) pushUndo({ label: `删除 ${trashed.length} 项`, run: () => api.ssh_restore(alias, trashed), refresh: [...groups.keys()] })
    await reload(groups.keys())
    setInfo(e || `已删除 ${n} 项`)
  }
  const doArchive = () => {
    if (!sameParent) return
    const parent = parentOf(items[0].path)
    let made: string[] = []
    run(async () => { const r = await api.ssh_archive(alias, parent, items.map((i) => i.name), 'zip'); made = r.created || []; return r }, `已压缩 ${items.length} 项`, parent).then((ok) => { if (ok && made.length) pushUndo({ label: '压缩', run: () => api.ssh_rm_paths(alias, made), refresh: [parent] }) })
  }
  const doExtract = (it = single) => {
    if (!it) return
    const par = parentOf(it.path)
    let made: string[] = []
    run(async () => { const r = await api.ssh_extract(alias, par, [it.name], false); made = r.created || []; return r }, `已解压 ${it.name}`, par).then((ok) => { if (ok && made.length) pushUndo({ label: '解压', run: () => api.ssh_rm_paths(alias, made), refresh: [par] }) })
  }

  // 编辑区里打不开的文件、压缩包：那边点「下载」「解压」也走这里
  useEvent('ide:file', (d: any) => {
    if (d?.alias !== alias) return
    const it = { path: d.path, name: baseOf(d.path), dir: false }
    if (d.act === 'extract') doExtract(it); else void doDownload([it])
  })

  // ---- 快捷键（树获得焦点时）：Ctrl+X/C/V、Shift+Alt+C、Ctrl+K Ctrl+Shift+C、F2、Delete
  const onKey = (e: React.KeyboardEvent) => {
    if (edit || menu) return
    const c = e.ctrlKey || e.metaKey
    if (c && e.code === 'KeyK') { e.preventDefault(); chord.current = Date.now(); return }
    const chorded = chord.current && Date.now() - chord.current < 2000; chord.current = 0
    if (chorded && c && e.shiftKey && e.code === 'KeyC') { e.preventDefault(); copyPath(true); return }
    if (c && !e.shiftKey && !e.altKey && e.code === 'KeyC') { e.preventDefault(); doCopy() }
    else if (c && !e.shiftKey && !e.altKey && e.code === 'KeyX') { e.preventDefault(); doCut() }
    else if (c && !e.shiftKey && !e.altKey && e.code === 'KeyV') { e.preventDefault(); doPaste() }
    else if (e.shiftKey && e.altKey && !c && e.code === 'KeyC') { e.preventDefault(); copyPath(false) }
    else if (c && !e.shiftKey && !e.altKey && e.code === 'KeyZ') { e.preventDefault(); doUndo() }
    else if (e.key === 'F2') { e.preventDefault(); startRename() }
    else if (e.key === 'Delete' || (OS === 'mac' && e.metaKey && e.key === 'Backspace')) {      // Mac 笔记本没有 Delete 键，照访达用 ⌘⌫
      e.preventDefault(); doDelete() }
  }

  const rowAct = useRef<RowAct>(null as any)
  rowAct.current = {
    click: clickRow, rest, leave: () => window.clearTimeout(restT.current), drag: startDrag,
    menu: (e, path) => { e.preventDefault(); e.stopPropagation(); box.current?.focus(); if (!sel.has(path)) { setSel(new Set([path])); anchor.current = path } setMenu({ x: e.clientX, y: e.clientY }) },
  }
  const pct = prog && prog.total ? Math.min(100, (prog.sent / prog.total) * 100) : 0
  const hasMenu = !!root

  return (
    <Box ref={box} tabIndex={0} onKeyDown={onKey} sx={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0, userSelect: 'none', outline: 'none' }}
      onContextMenu={(e) => { e.preventDefault(); setSel(new Set()); setMenu({ x: e.clientX, y: e.clientY }) }}>
      {ghost && (
        <Box ref={ghostEl} style={{ transform: `translate(${at.current.x + 14}px, ${at.current.y + 10}px)` }} sx={{ position: 'fixed', left: 0, top: 0, zIndex: 3000, pointerEvents: 'none', display: 'flex', alignItems: 'center', gap: 0.7, px: 1, height: 26, borderRadius: 1.5, fontSize: 13, maxWidth: 290,
          bgcolor: 'background.paper', color: 'text.primary', border: 1, borderColor: ghost.mode === 'link' ? 'warning.main' : ghost.mode === 'copy' ? 'success.main' : 'primary.main', boxShadow: 4 }}>
          {ghost.dir ? <FolderGlyph mr={0} /> : <FileIcon name={ghost.name} dark={dark} />}
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{ghost.name}</span>
          {ghost.n > 1 && <Box component="span" sx={{ ml: 0.3, px: 0.7, minWidth: 18, textAlign: 'center', borderRadius: 9, bgcolor: 'primary.main', color: 'primary.contrastText', fontSize: 11.5, fontWeight: 700, lineHeight: '18px' }}>{ghost.n}</Box>}
          {ghost.mode !== 'move' && <Box component="span" sx={{ ml: 0.2, px: 0.65, borderRadius: 1, bgcolor: ghost.mode === 'link' ? 'warning.main' : 'success.main', color: '#fff', fontSize: 11, fontWeight: 700, lineHeight: '18px', flexShrink: 0 }}>{ghost.mode === 'link' ? '链接' : '复制'}</Box>}
        </Box>
      )}
      <Box sx={{ display: 'flex', alignItems: 'center', px: compact ? 0.5 : 0.6, height: 32, flexShrink: 0,
        ...(compact && { '& .MuiIconButton-root': { p: 0.375 }, '& .MuiSvgIcon-root': { fontSize: 15 } }) }}>
        <Typography sx={{ fontSize: 12, fontWeight: 700, pl: 0.75, letterSpacing: 0.3, color: 'text.secondary' }}>文件</Typography>
        <Box sx={{ flex: 1 }} />
        {onSearch && <Tooltip title={tip('搜索', 'search')}><span><IconButton size="small" aria-label="搜索" disabled={!root} onClick={onSearch}><SearchRounded sx={{ fontSize: 16 }} /></IconButton></span></Tooltip>}
        <Tooltip title="打开文件夹"><span><IconButton size="small" disabled={!root} onClick={() => setPicker(true)}><FolderOpenOutlined sx={{ fontSize: 16 }} /></IconButton></span></Tooltip>
        {compact ? (
          <Tooltip title="文件操作"><span><IconButton size="small" aria-label="文件操作" disabled={!root} onClick={(e) => {
            const button = e.currentTarget.getBoundingClientRect()
            setMenu({ x: button.left, y: button.bottom })
          }}><MoreHorizRounded /></IconButton></span></Tooltip>
        ) : <>
          <Tooltip title="新建文件"><span><IconButton size="small" disabled={!root} onClick={() => startCreate('file')}><NewFileIcon sx={{ fontSize: 17 }} /></IconButton></span></Tooltip>
          <Tooltip title="新建文件夹"><span><IconButton size="small" disabled={!root} onClick={() => startCreate('dir')}><NewFolderIcon sx={{ fontSize: 17 }} /></IconButton></span></Tooltip>
        </>}
        <Tooltip title="刷新"><span><IconButton size="small" disabled={!connected || initBusy} onClick={() => void (root ? refreshAll() : loadRoot())}><RefreshRounded sx={{ fontSize: 16 }} /></IconButton></span></Tooltip>
      </Box>
      {root && <Box ref={rootEl} data-exrow={root} data-dir="1" onClick={() => toggle(root)} sx={{ '&[data-drop]': { bgcolor: (th: any) => alpha(th.palette.primary.main, 0.3) }, display: 'flex', alignItems: 'center', px: 0.8, height: 25, flexShrink: 0, cursor: 'pointer', fontSize: 12, fontWeight: 700, '&:hover': { bgcolor: 'action.hover' } }}>
        <ChevronRightRounded sx={{ fontSize: 16, transition: 'transform .16s ease', transform: open.has(root) ? 'rotate(90deg)' : 'none' }} /><span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{baseOf(root).toUpperCase()}</span>
      </Box>}
      <Box sx={{ position: 'relative', height: 0, flexShrink: 0, zIndex: 2, '& > *': { position: 'absolute', top: 0, left: 0, right: 0, height: 2 } }}>   {/* 盖在列表上面，不占高度：出现、消失时列表不能跟着上下跳 */}
        {prog ? <LinearProgress variant={prog.total ? 'determinate' : 'indeterminate'} value={pct} /> : (connected && root && (busy.size > 0 || slow)) && <LinearProgress />}
      </Box>
      <Box ref={listEl} data-exblank="1" onScroll={onScroll} onClick={(e) => { if (e.target === e.currentTarget) { setSel(new Set()); anchor.current = ''; box.current?.focus() } }} sx={{ flex: 1, minHeight: 0, overflow: 'auto', pb: 1, '&[data-drop]': { bgcolor: (th: any) => alpha(th.palette.primary.main, 0.1) } }}>   {/* 点空白处 = 取消选中，新建/粘贴就落在最外层 */}
        {!root && connected && (initBusy || sftpProg) ? (
          <Box sx={{ px: 2, py: 4, display: 'flex', flexDirection: 'column', gap: 1 }}>
            <LinearProgress variant={sftpProg?.pct ? 'determinate' : 'indeterminate'} value={sftpProg?.pct || 0} sx={{ borderRadius: 1, height: 5 }} />
            <Typography variant="caption" color="text.secondary" sx={{ textAlign: 'center' }}>
              {sftpProg?.text || '正在连接文件服务…'}{sftpProg?.pct ? ` ${sftpProg.pct}%` : ''}
            </Typography>
          </Box>
        ) : err && connected && (
          <Box sx={{ m: 1.5, display: 'flex', flexDirection: 'column', gap: 0.8 }}>
            <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>{err}</Typography>
            {!root && <Typography onClick={loadRoot} sx={{ fontSize: 12.5, color: 'primary.main', cursor: 'pointer', fontWeight: 600, width: 'fit-content' }}>重试连接</Typography>}
          </Box>
        )}
        <Box ref={rowsEl} sx={{ position: 'relative' }}>
        {[zoneEl, headEl].map((r, i) => <Box key={i} ref={r} sx={{ display: 'none', position: 'absolute', left: 4, right: 4, borderRadius: '5px', pointerEvents: 'none', bgcolor: (th: any) => alpha(th.palette.primary.main, [0.12, 0.3][i]) }} />)}
        {shown.flatMap((vi, n) => { const v = view[vi]; return [...gap(vi - (n ? shown[n - 1] + 1 : 0), 'gap' + n), 'edit' in v ? editRow(v.depth, edit?.kind === 'dir', 'edit' + vi) : (edit?.kind === 'rename' && edit.dir === parentOf(v.path) && edit.old === v.ent.name) ? editRow(v.depth, v.ent.dir, v.path) : (
          <TreeRow key={v.path} path={v.path} ent={v.ent} depth={v.depth} on={sel.has(v.path)} open={v.ent.dir && open.has(v.path)} busy={busy.has(v.path)} dragging={!!ghost} dark={dark} act={rowAct}
            dim={(ghost?.mode === 'move' && !!ghost.paths.has(v.path)) || moving.has(v.path) || !!(CLIP?.cut && CLIP.alias === alias && CLIP.items.some((i) => i.path === v.path))} />
        )] })}
        {gap(view.length - 1 - (shown[shown.length - 1] ?? -1), 'tail')}
        </Box>
      </Box>
      {(prog || (info && !/^(已|正在|上传到)/.test(info))) && (      // 成功/进度的提示不占地方（文件树里已经看得到结果）；传输进度和出错的提示才显示
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 1, py: 0.5, borderTop: 1, borderColor: 'divider' }}>
          <Typography sx={{ fontSize: 11.5, color: 'text.secondary', flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={info}>
            {prog ? `${info || '传输中…'}${prog.total ? ` ${Math.round(pct)}%` : ''}` : info}
          </Typography>
          {prog && <Typography onClick={() => api.ssh_cancel()} sx={{ fontSize: 11.5, color: 'primary.main', cursor: 'pointer', flexShrink: 0 }}>取消</Typography>}
        </Box>
      )}

      <ActMenu at={hasMenu ? menu : null} onClose={() => setMenu(null)} groups={[
        [
          (!items.length || single?.dir) && { icon: NewFileIcon, label: '新建文件', run: () => void startCreate('file') },
          (!items.length || single?.dir) && { icon: NewFolderIcon, label: '新建文件夹', run: () => void startCreate('dir') },
          !!termDir && { icon: TerminalRounded, label: '在终端中打开', run: () => onTerm?.(termDir) },
        ],
        [
          items.length > 0 && { icon: ContentCutRounded, label: '剪切', key: keys('Ctrl+X'), run: doCut },
          items.length > 0 && { icon: ContentCopyRounded, label: '复制', key: keys('Ctrl+C'), run: () => void doCopy() },
          !!CLIP && { icon: ContentPasteRounded, label: '粘贴', key: keys('Ctrl+V'), run: () => void doPaste() },
          !items.length && undos.length > 0 && { icon: UndoRounded, label: `撤销${undos[undos.length - 1].label}`, key: keys('Ctrl+Z'), run: () => void doUndo() },
        ],
        [
          alias === LOCAL ? { icon: FolderOpenOutlined, label: OS === 'mac' ? '在访达中显示' : OS === 'win' ? '在资源管理器中显示' : '在文件管理器中显示', run: () => void api.reveal(winPath(single?.path || items[0]?.path || root)) }
            : items.length > 0 && { icon: FileDownloadOutlined, label: '下载', run: () => void doDownload() },
          single && !single.dir && ARC.test(single.name) ? { icon: UnarchiveOutlined, label: '解压', run: () => doExtract() } : sameParent && { icon: FolderZipOutlined, label: '压缩', run: doArchive },
        ],
        [
          { icon: LinkRounded, label: '复制路径', run: () => copyPath(false) },
          items.length > 0 && { icon: LinkRounded, label: '复制相对路径', run: () => copyPath(true) },
          !items.length && { icon: RefreshRounded, label: '刷新', run: () => void refreshAll() },
        ],
        [
          single && { icon: DriveFileRenameOutlineRounded, label: '重命名', key: 'F2', run: startRename },
          items.length > 0 && { icon: DeleteOutlineRounded, label: items.length > 1 ? `删除 ${items.length} 项` : '删除', key: 'Del', danger: true, run: () => void doDelete() },
        ],
      ]} />
      <FolderPicker alias={alias} open={picker} initial={root} onClose={() => setPicker(false)} onPick={openFolder} />
    </Box>
  )
})
export default Explorer
