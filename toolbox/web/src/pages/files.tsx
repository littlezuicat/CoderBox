// 文件处理：把「PPT 定图」「格式转换」「PDF 划词修复」合并到一个功能入口，三个子功能保活切换。
import PictureAsPdfOutlined from '@mui/icons-material/PictureAsPdfOutlined'
import SlideshowOutlined from '@mui/icons-material/SlideshowOutlined'
import SwapHorizRounded from '@mui/icons-material/SwapHorizRounded'
import { alpha, Box, useTheme } from '@mui/material'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { emitLocal } from '../bridge'
import { Glide } from '../components/glide'
import { useEvent, useSetting } from '../hooks'
import ConvertPage from './convert'
import PdfFixPage from './pdffix'
import PptPage from './ppt'

type SubTab = 'ppt' | 'convert' | 'pdf'

const TABS: { key: SubTab; label: string; icon: React.ReactNode }[] = [
  { key: 'ppt', label: 'PPT定图', icon: <SlideshowOutlined sx={{ fontSize: 16 }} /> },
  { key: 'convert', label: '格式转换', icon: <SwapHorizRounded sx={{ fontSize: 16 }} /> },
  { key: 'pdf', label: 'PDF划词修复', icon: <PictureAsPdfOutlined sx={{ fontSize: 16 }} /> },
]

function queryTab(): SubTab | null {
  const q = new URLSearchParams(location.search)
  const v = q.get('tool') || q.get('page')
  if (v === 'ppt' || v === 'convert' || v === 'pdf') return v
  return null
}

export default function FilesPage() {
  const theme = useTheme()
  const dark = theme.palette.mode === 'dark'
  const [savedTab, setSavedTab] = useSetting<SubTab>('files_tab', 'ppt')
  const [tab, setTab] = useState<SubTab>(() => queryTab() || 'ppt')
  const [busyMap, setBusyMap] = useState<Record<SubTab, boolean>>({ ppt: false, convert: false, pdf: false })
  const tabRef = useRef<SubTab>(tab)
  tabRef.current = tab

  useEffect(() => {
    if (!queryTab() && (savedTab === 'ppt' || savedTab === 'convert' || savedTab === 'pdf')) {
      setTab(savedTab)
    }
  }, [savedTab])

  const switchTab = useCallback((k: SubTab) => {
    setTab(k)
    setSavedTab(k)
  }, [setSavedTab])

  useEvent('files:ppt', () => switchTab('ppt'))
  useEvent('files:convert', () => switchTab('convert'))
  useEvent('files:pdf', () => switchTab('pdf'))
  useEvent('files:active', (paths: string[]) => emitLocal(`files:${tabRef.current}`, paths))

  const onPptBusy = useCallback((v: boolean) => setBusyMap((m) => (m.ppt === v ? m : { ...m, ppt: v })), [])
  const onCvBusy = useCallback((v: boolean) => setBusyMap((m) => (m.convert === v ? m : { ...m, convert: v })), [])
  const onPdfBusy = useCallback((v: boolean) => setBusyMap((m) => (m.pdf === v ? m : { ...m, pdf: v })), [])

  const tabBar = useMemo(() => (
    <Glide memo="files" pill={{ borderRadius: 1.5, bgcolor: alpha(theme.palette.primary.main, dark ? 0.25 : 0.12) }} sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.4 }}>
      {TABS.map((t) => {
        const sel = tab === t.key
        const running = busyMap[t.key]
        return (
          <Box
            key={t.key}
            data-on={sel ? '1' : '0'}
            onClick={() => switchTab(t.key)}
            sx={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 0.65,
              px: 1.4,
              height: 32,
              borderRadius: 1.5,
              cursor: 'pointer',
              userSelect: 'none',
              fontSize: 13.5,
              fontWeight: sel ? 700 : 500,
              color: sel ? 'text.primary' : 'text.secondary',
              transition: 'background-color .15s, color .15s',
              '&:hover': sel ? {} : { bgcolor: 'action.hover', color: 'text.primary' },
            }}
          >
            {t.icon}
            {t.label}
            {running && (
              <Box component="span" sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: 'primary.main', ml: 0.2 }} />
            )}
          </Box>
        )
      })}
    </Glide>
  ), [tab, busyMap, dark, theme.palette.primary.main, switchTab])

  return (
    <Box sx={{ height: '100%', position: 'relative' }}>
      <div style={{ display: tab === 'ppt' ? 'block' : 'none', height: '100%' }}>
        <PptPage titleSlot={tabBar} onBusyChange={onPptBusy} />
      </div>
      <div style={{ display: tab === 'convert' ? 'block' : 'none', height: '100%' }}>
        <ConvertPage titleSlot={tabBar} onBusyChange={onCvBusy} />
      </div>
      <div style={{ display: tab === 'pdf' ? 'block' : 'none', height: '100%' }}>
        <PdfFixPage titleSlot={tabBar} onBusyChange={onPdfBusy} />
      </div>
    </Box>
  )
}
