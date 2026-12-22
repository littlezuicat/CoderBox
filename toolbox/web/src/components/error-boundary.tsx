// 错误隔离：某一块渲染出错时只有这一块变成“重新加载”，别的页面、远程桌面和终端照常用。
import { Box, Button, Typography } from '@mui/material'
import { Component, type ReactNode } from 'react'

import { api } from '../bridge'

export class ErrorBoundary extends Component<{ name: string; children: ReactNode }, { err: Error | null }> {
  state = { err: null as Error | null }
  static getDerivedStateFromError(err: Error) { return { err } }
  componentDidCatch(err: Error, info: { componentStack?: string | null }) {
    api.log_js('error', `[${this.props.name}] 渲染出错：${err?.stack || err}\n${(info?.componentStack || '').slice(0, 1500)}`).catch(() => {})
  }
  render() {
    if (!this.state.err) return this.props.children
    return (
      <Box role="alert" sx={{ height: '100%', minHeight: 120, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 1.2, p: 3, textAlign: 'center' }}>
        <Typography sx={{ fontWeight: 700 }}>{this.props.name}出错了</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ maxWidth: 460, wordBreak: 'break-word' }}>{String(this.state.err?.message || this.state.err).slice(0, 200)}</Typography>
        <Button variant="contained" size="small" sx={{ borderRadius: 2, fontWeight: 700 }} onClick={() => this.setState({ err: null })}>重新加载</Button>
      </Box>
    )
  }
}
