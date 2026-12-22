// 主机页各部分共用的类型、小工具和图标
import { Box } from '@mui/material'

type Addr = { host: string; port: number; internal?: boolean | null }
export type Host = { jump?: string; common_key?: boolean; auto?: boolean; temp_share?: boolean; self_host?: boolean; same_account?: boolean; remark?: string; pinned?: boolean; pinned_at?: number; alias: string; host: string; user: string; port: number; identity: string; has_password: boolean; managed: boolean; addrs?: Addr[] }

// 顶部栏“共享设备/远控”图标：圆角显示器 + 居中指针箭头 + 底座
export function RemoteControlIcon({ color = 'inherit', size = 19 }: { color?: 'inherit' | 'success'; size?: number }) {
  return (
    <Box
      component="svg"
      viewBox="0 0 24 24"
      aria-hidden="true"
      sx={{ width: size, height: size, display: 'block', color: color === 'success' ? 'success.main' : 'currentColor' }}
    >
      <rect x="3" y="4" width="18" height="12.5" rx="2.8" fill="none" stroke="currentColor" strokeWidth="2.1" />
      <path d="M10.1 7.4 L10.1 13.7 L11.9 12.1 L13.3 14.7 L14.7 13.9 L13.3 11.4 L15.6 11.1 Z" fill="currentColor" strokeLinejoin="round" />
      <path d="M12 16.5 L12 20 M8.5 20 L15.5 20" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" />
    </Box>
  )
}
export const isPrivate = (h: string) => /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(h.trim())
export const field = { size: 'small' as const, fullWidth: true, sx: { mb: 1.2, '& .MuiOutlinedInput-root': { borderRadius: 2 } } }
export const fmtDate = (t: number) => (t ? new Date(t * 1000).toLocaleString('zh-CN', { hour12: false, year: '2-digit', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '')
export const soft = (e?: string) => (e || '').replace(/^连接失败：/, '').replace(/^所有地址都连不上/, '所有地址都没连上')
// 连接类的提示用平和口吻：SSH 主机可能长期不在线，不是需要马上修的故障
export const softMsg = (e: string) => (/^(连接失败|所有地址|连接 .*超时|.*拒绝了连接|找不到主机)/.test(e) ? '暂时没连上这台主机（可能不在线，或不在同一网络）。' + soft(e) : e)
export const parentOf = (p: string) => { const s = p.replace(/\/+$/, ''); const i = s.lastIndexOf('/'); return i <= 0 ? '/' : s.slice(0, i) }
export const joinPath = (a: string, b: string) => (a.endsWith('/') ? a + b : a + '/' + b)
export const ARC_RE = /\.(zip|jar|tar|tgz|tbz2|txz|tar\.(gz|bz2|xz|zst|lz)|7z|rar|gz|bz2|xz)$/i
export const arcStem = (n: string) => n.replace(ARC_RE, '') || n
export const target = (h: Host) => `${h.user ? h.user + '@' : ''}${h.host}${h.port !== 22 ? ':' + h.port : ''}`
export type PaneResult = (alias: string, ok: boolean, conn: boolean, error?: string, addr?: any) => void

/** 删除主机的后果，两处确认窗共用。 */
export const deleteEffect = (sync: boolean) => (sync ? '同账号的其他设备上也会删除，服务器上的文件不受影响。' : '只删除这条主机记录，服务器上的文件不受影响。')
