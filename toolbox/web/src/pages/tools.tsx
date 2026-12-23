// 小工具：头像菜单里打开的大弹窗。顶上一排切换，各页保活（切走、关掉弹窗都不影响正在跑的转换）
import LibraryBooksOutlined from '@mui/icons-material/LibraryBooksOutlined'
import PictureAsPdfOutlined from '@mui/icons-material/PictureAsPdfOutlined'
import PublicOutlined from '@mui/icons-material/PublicOutlined'
import ShieldOutlined from '@mui/icons-material/ShieldOutlined'
import SlideshowOutlined from '@mui/icons-material/SlideshowOutlined'
import SwapHorizRounded from '@mui/icons-material/SwapHorizRounded'
import { alpha, Box, ButtonBase } from '@mui/material'
import { memo, useCallback, useRef, useState, type ReactNode } from 'react'

import { api, emitLocal } from '../bridge'
import { InfoTip } from '../components/common'
import { ErrorBoundary } from '../components/error-boundary'
import { Glide } from '../components/glide'
import { PanelDialog } from '../components/panel-dialog'
import { useEvent, useSetting } from '../hooks'
import ConvertPage from './convert'
import LibraryPage from './library'
import OnlinePage from './online'
import PdfFixPage from './pdffix'
import PptPage from './ppt'
import SecurityPage from './security'

// 图书馆页（检索 + 服务器取 PDF）先关闭：页面还在，要恢复把它改成 true
const SHOW_LIBRARY = false

export type ToolKey = 'ppt' | 'convert' | 'pdf' | 'security' | 'online' | 'library'
const TABS: { key: ToolKey; label: string; icon: ReactNode; info?: string; Page: React.ComponentType<any> }[] = [
  { key: 'ppt', label: 'PPT 定图', icon: <SlideshowOutlined />, info: '把每页变成高清图片装回 PPT，换电脑也不会乱版。', Page: memo(PptPage) },
  { key: 'convert', label: '格式转换', icon: <SwapHorizRounded />, Page: memo(ConvertPage) },
  { key: 'pdf', label: 'PDF 修复', icon: <PictureAsPdfOutlined />, info: '修复 WPS 里选 PDF 文字会跳行的问题，外观不变。', Page: memo(PdfFixPage) },
  { key: 'security', label: '安全检测', icon: <ShieldOutlined />, info: '检测时会把出口 IP 发给 ip.net.coffee。', Page: memo(SecurityPage) },
  { key: 'online', label: '网页工具', icon: <PublicOutlined />, Page: memo(OnlinePage) },
  ...(SHOW_LIBRARY ? [{ key: 'library' as const, label: '图书馆', icon: <LibraryBooksOutlined />, Page: memo(LibraryPage) }] : []),
]
const isTool = (v: unknown): v is ToolKey => TABS.some((t) => t.key === v)

/** 网址里 ?page= 或 ?tool= 指定的小工具（浏览器里调界面用）。 */
export function queryTool(): ToolKey | null {
  const q = new URLSearchParams(location.search)
  const v = q.get('tool') || q.get('page')
  return isTool(v) ? v : v === 'files' ? 'ppt' : null
}

export function ToolsDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [saved, setSaved] = useSetting<string>('tools_tab', 'ppt')
  const [tab, setTab] = useState<ToolKey>(() => queryTool() || (isTool(saved) ? saved : 'ppt'))
  const [busy, setBusy] = useState<Record<string, boolean>>({})
  const tabRef = useRef(tab); tabRef.current = tab
  const pick = (k: ToolKey) => { setTab(k); setSaved(k) }

  // 弹窗开着时拖进来的文件：按类型换到对应的那一页
  useEvent('files:tools', async (paths: string[]) => {
    for (const [kind, k] of [['pdf', 'pdf'], ['ppt', 'ppt'], ['media', 'convert']] as const) {
      if ((await api.file_info(paths, kind)).length) { pick(k); emitLocal(`files:${k}`, paths); return }
    }
    emitLocal(`files:${tabRef.current}`, paths)
  })
  const onPpt = useCallback((v: boolean) => setBusy((m) => ({ ...m, ppt: v })), [])
  const onConvert = useCallback((v: boolean) => setBusy((m) => ({ ...m, convert: v })), [])
  const onPdf = useCallback((v: boolean) => setBusy((m) => ({ ...m, pdf: v })), [])
  const onBusy: Partial<Record<ToolKey, (v: boolean) => void>> = { ppt: onPpt, convert: onConvert, pdf: onPdf }
  const info = TABS.find((t) => t.key === tab)?.info

  const macGlass = typeof document !== 'undefined' && document.documentElement.dataset.macGlass === '1'

  return (
    <PanelDialog open={open} onClose={onClose} label="小工具" width={980} height={680} head={<>
      <Glide className={macGlass ? 'lg-tools-tabs' : undefined} role="tablist" aria-label="小工具" pill={(th) => ({ borderRadius: macGlass ? 999 : 1.5, bgcolor: alpha(th.palette.primary.main, th.palette.mode === 'dark' ? 0.25 : macGlass ? 0.14 : 0.12) })} sx={{ display: 'inline-flex', gap: 0.4 }}>
        {TABS.map((t) => (
          <ButtonBase key={t.key} role="tab" aria-selected={tab === t.key} data-on={tab === t.key ? '1' : '0'} onClick={() => pick(t.key)}
            sx={{ height: 32, px: 1.4, gap: 0.65, borderRadius: 1.5, fontFamily: 'inherit', fontSize: 13.5, fontWeight: 600, whiteSpace: 'nowrap', color: tab === t.key ? 'text.primary' : 'text.secondary',
              '& svg': { fontSize: 16 }, '&:hover': tab === t.key ? {} : { bgcolor: 'action.hover', color: 'text.primary' } }}>
            {t.icon}{t.label}
            {busy[t.key] && <Box component="span" sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: 'primary.main' }} />}
          </ButtonBase>
        ))}
      </Glide>
      {info && <InfoTip text={info} />}
    </>}>
      {TABS.map(({ key, label, Page }) => (
        <div key={key} role="tabpanel" aria-label={label} style={{ display: tab === key ? 'block' : 'none', height: '100%' }}>
          <ErrorBoundary name={label}><Page active={open && tab === key} onBusyChange={onBusy[key]} /></ErrorBoundary>
        </div>
      ))}
    </PanelDialog>
  )
}
