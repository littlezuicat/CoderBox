// 取自 clash-verge-rev：components/base/base-page.tsx（去掉 Tauri 拖拽属性）
import { Box, Typography } from '@mui/material'
import { InfoTip } from './common'
import { useTheme } from '@mui/material/styles'
import React, { createContext, ReactNode, useContext } from 'react'

/** 放在大弹窗里的页面不画自己的标题（弹窗有），只在有状态要显示时留一行。 */
export const BarePages = createContext(false)

interface Props { info?: React.ReactNode; title?: React.ReactNode; header?: React.ReactNode; contentStyle?: React.CSSProperties; children?: ReactNode; full?: boolean }

export const BasePage: React.FC<Props> = ({ title, info, header, contentStyle, full, children }) => {
  const isDark = useTheme().palette.mode === 'dark'
  const bare = useContext(BarePages)
  return (
    <div className="base-page">
      {(!bare || header) && (
        <header style={{ userSelect: 'none' }}>
          {!bare && <Box sx={{ display: 'flex', alignItems: 'center', fontSize: '20px', fontWeight: 700 }}>
            {typeof title === 'string' ? <Typography sx={{ fontSize: '20px', fontWeight: 700 }}>{title}</Typography> : title}
            {info && <InfoTip text={info} />}
          </Box>}
          {header}
        </header>
      )}
      <div className={full ? 'base-container no-padding' : 'base-container'} style={{ backgroundColor: isDark ? '#1e1f27' : '#ffffff' }}>
        <section style={{ backgroundColor: isDark ? '#1e1f27' : 'var(--background-color)' }}>
          <div className="base-content" style={contentStyle}>{children}</div>
        </section>
      </div>
    </div>
  )
}
