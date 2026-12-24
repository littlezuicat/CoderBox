// 主机页各部分共用的类型、小工具和图标
import AppleIcon from '@mui/icons-material/Apple'
import { Box } from '@mui/material'

type Addr = { host: string; port: number; internal?: boolean | null }
export type HostOs = { family: 'linux' | 'windows' | 'macos'; name: string }
export type Host = { os?: HostOs | null; jump?: string; common_key?: boolean; auto?: boolean; temp_share?: boolean; self_host?: boolean; same_account?: boolean; remark?: string; pinned?: boolean; pinned_at?: number; alias: string; host: string; user: string; port: number; identity: string; has_password: boolean; managed: boolean; addrs?: Addr[] }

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
// 操作系统图标：单色，跟随文字颜色。Ubuntu 单独一个，其余 Linux 用企鹅。图形取自开源图标库，别手画：Ubuntu 是 Simple Icons（CC0），企鹅是 Material Design Icons 的 penguin（Apache-2.0）
export function OsIcon({ os, size = 18 }: { os: HostOs; size?: number }) {
  if (os.family === 'macos') return <AppleIcon sx={{ fontSize: size, display: 'block' }} />
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" style={{ display: 'block', flexShrink: 0 }}>
      {os.family === 'windows' ? <path d="M3 5.3l7.6-1.05v7.2H3zM11.7 4.1L21 2.8v8.65h-9.3zM3 12.55h7.6v7.2L3 18.7zM11.7 12.55H21v8.65l-9.3-1.3z" />
        : /ubuntu/i.test(os.name) ? <path transform="translate(1.2 1.2) scale(.9)" d="M17.61.455a3.41 3.41 0 0 0-3.41 3.41 3.41 3.41 0 0 0 3.41 3.41 3.41 3.41 0 0 0 3.41-3.41 3.41 3.41 0 0 0-3.41-3.41zM12.92.8C8.923.777 5.137 2.941 3.148 6.451a4.5 4.5 0 0 1 .26-.007 4.92 4.92 0 0 1 2.585.737A8.316 8.316 0 0 1 12.688 3.6 4.944 4.944 0 0 1 13.723.834 11.008 11.008 0 0 0 12.92.8zm9.226 4.994a4.915 4.915 0 0 1-1.918 2.246 8.36 8.36 0 0 1-.273 8.303 4.89 4.89 0 0 1 1.632 2.54 11.156 11.156 0 0 0 .559-13.089zM3.41 7.932A3.41 3.41 0 0 0 0 11.342a3.41 3.41 0 0 0 3.41 3.409 3.41 3.41 0 0 0 3.41-3.41 3.41 3.41 0 0 0-3.41-3.41zm2.027 7.866a4.908 4.908 0 0 1-2.915.358 11.1 11.1 0 0 0 7.991 6.698 11.234 11.234 0 0 0 2.422.249 4.879 4.879 0 0 1-.999-2.85 8.484 8.484 0 0 1-.836-.136 8.304 8.304 0 0 1-5.663-4.32zm11.405.928a3.41 3.41 0 0 0-3.41 3.41 3.41 3.41 0 0 0 3.41 3.41 3.41 3.41 0 0 0 3.41-3.41 3.41 3.41 0 0 0-3.41-3.41z" />
        : <path d="M19,16C19,17.72 18.37,19.3 17.34,20.5C17.75,20.89 18,21.41 18,22H6C6,21.41 6.25,20.89 6.66,20.5C5.63,19.3 5,17.72 5,16H3C3,14.75 3.57,13.64 4.46,12.91L4.47,12.89C6,11.81 7,10 7,8V7A5,5 0 0,1 12,2A5,5 0 0,1 17,7V8C17,10 18,11.81 19.53,12.89L19.54,12.91C20.43,13.64 21,14.75 21,16H19M16,16A4,4 0 0,0 12,12A4,4 0 0,0 8,16A4,4 0 0,0 12,20A4,4 0 0,0 16,16M10,9L12,10.5L14,9L12,7.5L10,9M10,5A1,1 0 0,0 9,6A1,1 0 0,0 10,7A1,1 0 0,0 11,6A1,1 0 0,0 10,5M14,5A1,1 0 0,0 13,6A1,1 0 0,0 14,7A1,1 0 0,0 15,6A1,1 0 0,0 14,5Z" />}
    </svg>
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
