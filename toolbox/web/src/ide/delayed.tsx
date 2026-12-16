import { useEffect, useState, type ReactNode } from 'react'

/** 子内容挂上 ms 毫秒后才显示：加载很快就完成的话，转圈圈一闪而过反而难看。 */
export function Delayed({ ms = 1000, children }: { ms?: number; children: ReactNode }) {
  const [on, setOn] = useState(false)
  useEffect(() => { const t = setTimeout(() => setOn(true), ms); return () => clearTimeout(t) }, [ms])
  return on ? <>{children}</> : null
}
