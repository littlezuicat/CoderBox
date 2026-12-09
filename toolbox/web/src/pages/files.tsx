// 文件处理：把「PPT 定图」「格式转换」「PDF 划词修复」合并到一个功能入口，三个子功能保活切换。
import { alpha, Box, useTheme } from '@mui/material'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { emitLocal } from '../bridge'
import { NavIcon } from '../components/nav-icons'
import { useEvent, useSetting } from '../hooks'
import ConvertPage from './convert'
import PdfFixPage from './pdffix'
import PptPage from './ppt'

type SubTab = 'ppt' | 'convert' | 'pdf'

const TABS: { key: SubTab; label: string; icon: string }[] = [
  { key: 'ppt', label: 'PPT定图', icon: 'ppt' },
  { key: 'convert', label: '格式转换', icon: 'convert' },
  { key: 'pdf', label: 'PDF划词修复', icon: 'pdf' },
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

  // 读取持久化设置里的上次子页（除非 URL 显式指定了 ?page= / ?tool=）
  useEffect(() => {
    if (!queryTab() && (savedTab === 'ppt' || savedTab === 'convert' || savedTab === 'pdf')) {
      setTab(savedTab)
    }
  }, [savedTab])

  const switchTab = useCallback((k: SubTab) => {
    setTab(k)
    setSavedTab(k)
  }, [setSavedTab])

  // 拖入文件时自动切到对应子功能
  useEvent('files:ppt', () => switchTab('ppt'))
  useEvent('files:convert', () => switchTab('convert'))
  useEvent('files:pdf', () => switchTab('pdf'))
  useEvent('files:active', (paths: string[]) => emitLocal(`files:${tabRef.current}`, paths))

  const onPptBusy = useCallback((v: boolean) => setBusyMap((m) => (m.ppt === v ? m : { ...m, ppt: v })), [])
  const onCvBusy = useCallback((v: boolean) => setBusyMap((m) => (m.convert === v ? m : { ...m, convert: v })), [])
  const onPdfBusy = useCallback((v: boolean) => setBusyMap((m) => (m.pdf === v ? m : { ...m, pdf: v })), [])

  const tabBar = useMemo(() => (
    <Box sx={{
      display: 'inline-flex',
      alignItems: 'center',
      gap: 0.4,
      p: '3px',
      borderRadius: 2,
      bgcolor: dark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.055)',
    }}>
      {TABS.map((t) => {
        const sel = tab === t.key
        const running = busyMap[t.key]
        return (
          <Box
            key={t.key}
            onClick={() => switchTab(t.key)}
            sx={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 0.65,
              px: 1.5,
              height: 30,
              borderRadius: 1.6,
              cursor: 'pointer',
              userSelect: 'none',
              fontSize: 13.5,
              fontWeight: sel ? 700 : 500,
              color: sel ? (dark ? '#ffffff' : theme.palette.primary.main) : 'text.secondary',
              bgcolor: sel ? (dark ? alpha(theme.palette.primary.main, 0.28) : '#ffffff') : 'transparent',
              border: '1px solid',
              borderColor: sel ? (dark ? alpha(theme.palette.primary.main, 0.4) : 'rgba(0,0,0,0.06)') : 'transparent',
              transition: 'background-color .15s, color .15s, border-color .15s',
              '&:hover': sel ? {} : { color: 'text.primary', bgcolor: dark ? 'rgba(255,255,255,0.05)' : 'rgba(255,255,255,0.55)' },
            }}
          >
            <NavIcon k={t.icon} size={16} />
            {t.label}
            {running && (
              <Box component="span" sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: 'primary.main', ml: 0.2 }} />
            )}
          </Box>
        )
      })}
    </Box>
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
