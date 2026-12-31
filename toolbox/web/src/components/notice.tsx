// 全局提示条：任何地方调 notify() 就在右上角弹一条。只用来说“没成功、为什么”，以及少数需要确认的结果；成功的日常操作不弹。
import CloseRounded from '@mui/icons-material/CloseRounded'
import { Alert, Button, IconButton, Snackbar } from '@mui/material'
import { useEffect, useState } from 'react'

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

export function NoticeHost() {
  const [, bump] = useState(0)
  useEffect(() => { tell = () => bump((v) => v + 1); tell(); return () => { tell = () => {} } }, [])
  return (
    <>
      {items.map((x, i) => (
        <Snackbar key={x.id + '-' + x.n} open autoHideDuration={x.act ? 30_000 : x.severity === 'error' ? 8000 : 3800} onClose={(_, why) => { if (why !== 'clickaway') drop(x.id) }}
          anchorOrigin={{ vertical: 'top', horizontal: 'right' }} sx={{ top: { xs: 72 + i * 58, sm: 72 + i * 58 }, right: { xs: 20, sm: 20 }, maxWidth: 460 }}>
          <Alert onClose={() => drop(x.id)} action={x.act && <><Button color="inherit" size="small" sx={{ fontWeight: 700, minWidth: 0 }} onClick={() => { drop(x.id); x.act!.run() }}>{x.act.label}</Button><IconButton color="inherit" size="small" aria-label="关闭" onClick={() => drop(x.id)}><CloseRounded fontSize="small" /></IconButton></>} severity={x.severity} variant="filled" sx={{ borderRadius: 2, fontWeight: 600, wordBreak: 'break-word' }}>{x.text}</Alert>
        </Snackbar>
      ))}
    </>
  )
}
