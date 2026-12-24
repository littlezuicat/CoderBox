// 主机页各部分共用的类型、小工具和图标
import AppleIcon from '@mui/icons-material/Apple'
import PersonRounded from '@mui/icons-material/PersonRounded'
import { Box } from '@mui/material'

type Addr = { host: string; port: number; internal?: boolean | null }
export type HostOs = { family: 'linux' | 'windows' | 'macos'; name: string }
export type Host = { os?: HostOs | null; jump?: string; common_key?: boolean; auto?: boolean; temp_share?: boolean; self_host?: boolean; same_account?: boolean; synced?: boolean; remark?: string; pinned?: boolean; pinned_at?: number; alias: string; host: string; user: string; port: number; identity: string; has_password: boolean; managed: boolean; addrs?: Addr[] }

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
// 操作系统图标：单色，跟随文字颜色。Ubuntu 单独一个，其余 Linux 用企鹅
export function OsIcon({ os, size = 18 }: { os: HostOs; size?: number }) {
  if (os.family === 'macos') return <AppleIcon sx={{ fontSize: size, display: 'block' }} />
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" style={{ display: 'block', flexShrink: 0 }}>
      {os.family === 'windows' ? <path d="M3 5.3l7.6-1.05v7.2H3zM11.7 4.1L21 2.8v8.65h-9.3zM3 12.55h7.6v7.2L3 18.7zM11.7 12.55H21v8.65l-9.3-1.3z" />
        : /ubuntu/i.test(os.name) ? <>
          <circle cx="12.4" cy="12" r="5.9" fill="none" stroke="currentColor" strokeWidth="2.7" pathLength={360} strokeDasharray="74 46" strokeDashoffset={-83} />
          <circle cx="3.9" cy="12" r="2.2" /><circle cx="16.6" cy="4.6" r="2.2" /><circle cx="16.6" cy="19.4" r="2.2" />
        </> : <path fillRule="evenodd" d="M12 2c-2.5 0-4 1.9-4 4.4 0 2.3-.2 3.2-1.5 5.1-1.2 1.8-2 3.4-2 5.2 0 .6.1 1.100.3 1.600-.9.6-1.600 1.200-1.600 1.900 0 1.100 2.300 1.800 4.300 1.800 1.100 0 1.900-.3 2.400-.8.7.1 1.400.2 2.100.2s1.400-.1 2.100-.2c.5.5 1.300.8 2.400.8 2 0 4.300-.7 4.300-1.800 0-.7-.7-1.300-1.600-1.900.2-.5.3-1 .3-1.600 0-1.800-.8-3.400-2-5.200C16.200 9.600 16 8.700 16 6.400 16 3.900 14.500 2 12 2zm-1.500 3.600a.9.9 0 1 1 0 1.800.9.9 0 0 1 0-1.800zm3 0a.9.9 0 1 1 0 1.800.9.9 0 0 1 0-1.800zM12 8.300l1.700.9L12 10.300l-1.700-1.100zM12 11.600c2.300 0 3.900 2.400 3.900 4.800S14.300 20 12 20s-3.900-1.200-3.900-3.600 1.600-4.800 3.900-4.800z" />}
    </svg>
  )
}
/** 同账号设备：系统图标右上角的小人。bg 是它底下那块的颜色，用来和图标隔开。 */
export const MateBadge = ({ bg = 'background.paper', size = 11 }: { bg?: any; size?: number }) => (
  <Box aria-hidden="true" sx={{ position: 'absolute', top: -5, right: -6, width: size, height: size, borderRadius: '50%', bgcolor: bg, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'primary.main', '& svg': { fontSize: size + 1 } }}><PersonRounded /></Box>
)
export const RELAY = 'code.zuicat.cn'          // 码境公网中转
/** 别人共享给我的电脑（自己账号的设备不算）。 */
export const isShared = (h: Host) => h.host === RELAY && !h.auto && !h.same_account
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

/** 删除主机的后果，两处确认窗共用。sync：在账号里的，云端和其他设备跟着删。 */
export const deleteEffect = (sync: boolean) => (sync ? '同账号的其他设备上也会删除，服务器上的文件不受影响。' : '只删除这条主机记录，服务器上的文件不受影响。')
