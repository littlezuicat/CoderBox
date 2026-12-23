// 右侧工作区 Safari 式缩放（Cmd + / Cmd - / Cmd 0）：
// 仅缩放右侧工作区（文件树、编辑器、终端、空态页），原生顶栏、红绿灯与左侧栏比例保持稳固不变。
import { useState } from 'react'
import { emitLocal } from '../bridge'
import { getSetting, putSetting, useEvent } from '../hooks'

export const ZOOM_MIN = 0.7
export const ZOOM_MAX = 1.6
export const ZOOM_STEP = 0.1
const STORE_KEY = 'ide.workspace_zoom'

export function clampZoom(v: number): number {
  const n = Number.isFinite(v) ? v : 1
  return Math.round(Math.max(ZOOM_MIN, Math.min(ZOOM_MAX, n)) * 10) / 10
}

export function getWorkspaceZoom(): number {
  const saved = Number(getSetting(STORE_KEY, 0))
  if (saved > 0) return clampZoom(saved)
  try {
    const ls = Number(localStorage.getItem(STORE_KEY) || 0)
    if (ls > 0) return clampZoom(ls)
  } catch { /* ignore */ }
  return 1
}

export function applyWorkspaceZoom(next: number, persist = true): number {
  const z = clampZoom(next)
  document.documentElement.style.setProperty('--mj-zoom', String(z))
  if (persist) {
    putSetting(STORE_KEY, z)
    try { localStorage.setItem(STORE_KEY, String(z)) } catch { /* ignore */ }
  }
  emitLocal('ide:zoom', z)
  return z
}

export function useWorkspaceZoom(): number {
  const [zoom, setZoom] = useState<number>(() => getWorkspaceZoom())
  useEvent('ide:zoom', (v: any) => {
    const n = Number(v)
    if (Number.isFinite(n) && n > 0) setZoom(clampZoom(n))
  })
  return zoom
}
