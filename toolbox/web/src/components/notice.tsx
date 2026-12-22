// 全局提示条：任何地方调 notify() 就在右上角弹一条。只用来说“没成功、为什么”，以及少数需要确认的结果；成功的日常操作不弹。
import { Alert, Snackbar } from '@mui/material'
import { useEffect, useState } from 'react'

type Severity = 'error' | 'warning' | 'success'
type Item = { id: number; text: string; severity: Severity; n: number }
let items: Item[] = [], seq = 0
let tell: () => void = () => {}

export function notify(text: string, severity: Severity = 'error') {
  const t = String(text || '').trim()
  if (!t) return
  const same = items.find((x) => x.text === t)                    // 同一句话正显示着：重新计时，不叠第二条
  if (same) items = items.map((x) => (x === same ? { ...x, n: x.n + 1 } : x))
  else items = [...items.slice(-2), { id: ++seq, text: t, severity, n: 0 }]      // 最多同时三条
  tell()
}
const drop = (id: number) => { items = items.filter((x) => x.id !== id); tell() }

export function NoticeHost() {
  const [, bump] = useState(0)
  useEffect(() => { tell = () => bump((v) => v + 1); tell(); return () => { tell = () => {} } }, [])
  return (
    <>
      {items.map((x, i) => (
        <Snackbar key={x.id + '-' + x.n} open autoHideDuration={x.severity === 'error' ? 8000 : 3800} onClose={(_, why) => { if (why !== 'clickaway') drop(x.id) }}
          anchorOrigin={{ vertical: 'top', horizontal: 'right' }} sx={{ top: { xs: 72 + i * 58, sm: 72 + i * 58 }, right: { xs: 20, sm: 20 }, maxWidth: 460 }}>
          <Alert onClose={() => drop(x.id)} severity={x.severity} variant="filled" sx={{ borderRadius: 2, fontWeight: 600, wordBreak: 'break-word' }}>{x.text}</Alert>
        </Snackbar>
      ))}
    </>
  )
}
