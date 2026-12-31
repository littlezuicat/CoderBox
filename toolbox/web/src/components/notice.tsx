// 全局提示条：任何地方调 notify() 就在右上角弹一条。只用来说“没成功、为什么”，以及少数需要确认的结果；成功的日常操作不弹。
import CloseRounded from '@mui/icons-material/CloseRounded'
import { Alert, Box, Button, IconButton } from '@mui/material'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import { useFlip } from './glide'
import { EASE, SLIDE, still } from './motion'

type Severity = 'error' | 'warning' | 'success'
type Act = { label: string; run: () => void }              // 提示条右边的按钮，点了就收；带按钮的多留一会儿
type Item = { id: number; text: string; severity: Severity; n: number; act?: Act }
let items: Item[] = [], seq = 0
let tell: () => void = () => {}

export function notify(text: string, severity: Severity = 'error', act?: Act) {
  const t = String(text || '').trim()
  if (!t) return
  const same = items.find((x) => x.text === t && !x.act && !act)                    // 同一句话正显示着：重新计时，不叠第二条（带按钮的各管各的，不能合）
  if (same) items = items.map((x) => (x === same ? { ...x, n: x.n + 1 } : x))
  else items = [...items.slice(-2), { id: ++seq, text: t, severity, n: 0, act }]      // 最多同时三条
  tell()
}
const drop = (id: number) => { items = items.filter((x) => x.id !== id); tell() }

// 一条提示：到时间自己收；鼠标停在上面、窗口不在前台时不计时。收的时候往右淡出，下面的滑上来（useFlip）
function Notice({ x, gone, onGone }: { x: Item; gone: boolean; onGone: () => void }) {
  const box = useRef<HTMLDivElement>(null), hover = useRef(false)
  useEffect(() => {
    if (gone) return
    let left = x.act ? 30_000 : x.severity === 'error' ? 8000 : 3800
    const t = window.setInterval(() => { if (!hover.current && document.hasFocus() && (left -= 200) <= 0) { window.clearInterval(t); drop(x.id) } }, 200)
    return () => window.clearInterval(t)
  }, [x.id, x.n, gone])
  const bye = useRef(onGone); bye.current = onGone
  useLayoutEffect(() => {
    if (!gone) return
    const a = still() ? null : box.current?.animate([{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'translateX(24px)' }], { duration: SLIDE, easing: EASE, fill: 'forwards' })
    if (a) a.onfinish = () => bye.current(); else bye.current()
  }, [gone])
  return (
    <Box ref={box} onMouseEnter={() => { hover.current = true }} onMouseLeave={() => { hover.current = false }} sx={{ pointerEvents: gone ? 'none' : 'auto' }}>
      <Alert key={x.n} onClose={() => drop(x.id)} action={x.act && <><Button color="inherit" size="small" sx={{ fontWeight: 700, minWidth: 0 }} onClick={() => { drop(x.id); x.act!.run() }}>{x.act.label}</Button><IconButton color="inherit" size="small" aria-label="关闭" onClick={() => drop(x.id)}><CloseRounded fontSize="small" /></IconButton></>} severity={x.severity} variant="filled" sx={{ borderRadius: 2, fontWeight: 600, wordBreak: 'break-word' }}>{x.text}</Alert>
    </Box>
  )
}

export function NoticeHost() {
  const [, bump] = useState(0)
  const shown = useRef<Item[]>([])                         // 正显示着的，包括正在往外走的
  useEffect(() => { tell = () => bump((v) => v + 1); tell(); return () => { tell = () => {} } }, [])
  shown.current = [...shown.current.map((o) => items.find((x) => x.id === o.id) || o), ...items.filter((x) => !shown.current.some((o) => o.id === x.id))]
  const list = useFlip(items.map((x) => x.id).join())
  return (
    <Box sx={{ position: 'fixed', top: 72, right: 20, zIndex: 'snackbar', width: 'min(460px, calc(100vw - 40px))', pointerEvents: 'none' }}>
      <Box ref={list} sx={{ position: 'relative', display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 1.25 }}>
        {shown.current.map((x) => {
          const gone = !items.some((y) => y.id === x.id)
          return (
            // 往外走的那条马上让出位置（高度算 0，间距也抵掉），自己留在原处淡出
            <Box key={x.id} data-flip={x.id} sx={{ display: 'flex', justifyContent: 'flex-end', maxWidth: '100%', ...(gone && { height: 0, mb: -1.25 }) }}>
              <Notice x={x} gone={gone} onGone={() => { shown.current = shown.current.filter((y) => y.id !== x.id); bump((v) => v + 1) }} />
            </Box>
          )
        })}
      </Box>
    </Box>
  )
}
