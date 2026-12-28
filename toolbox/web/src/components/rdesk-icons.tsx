// 远程桌面的两个小图标：内网直连的闪电、主机列表里“正在控制”的窗口
import { alpha, Box } from '@mui/material'

// 动感极速闪电图标（前倾锐角 + 左侧速度流线，体现内网直连速度感）
export function FastBoltIcon({ size = 16 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" style={{ display: 'block', flexShrink: 0 }}>
      <path d="M2.2 8.2H7.0" stroke="currentColor" strokeWidth="2" strokeLinecap="round" opacity="0.6" />
      <path d="M1.0 13.4H5.0" stroke="currentColor" strokeWidth="2" strokeLinecap="round" opacity="0.38" />
      <path d="M15.8 2.0L6.6 13.1H12.2L10.1 22.0L20.8 10.0H14.9L15.8 2.0Z" fill="currentColor" />
    </svg>
  )
}

// 正在远程桌面控制中的动态蓝色窗口图标（替代主机列表绿点：屏幕微光脉冲 + 窗口内鼠标指针持续游动）
// still：正在看桌面时不要动画，免得一直重绘、跟视频画面抢主线程
export function ActiveRdeskIcon({ reconnecting = false, still = false }: { reconnecting?: boolean; still?: boolean }) {
  return (
    <Box
      component="span"
      sx={(th) => {
        const col = reconnecting ? th.palette.warning.main : th.palette.primary.main
        return {
          position: 'relative',
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          width: 16,
          height: 16,
          mr: 0.55,
          ml: -0.25,
          flexShrink: 0,
          color: col,
          '&::before': {
            content: '""',
            position: 'absolute',
            inset: -2,
            borderRadius: '5px',
            bgcolor: alpha(col, 0.22),
            animation: 'mj-rd-halo 1.8s ease-in-out infinite',
          },
          // 指针和小点各放一层：svg 里面的元素不能由显卡合成，桌面连着的时候会一直占着主线程重画
          '& .mj-rd-cur, & .mj-rd-dot': { position: 'absolute', left: 0.5, top: 0.5, width: 15, height: 15, zIndex: 1 },
          '& .mj-rd-cur': {
            animation: 'mj-rd-cursor 2.2s ease-in-out infinite',
          },
          '& .mj-rd-dot': {
            animation: 'mj-rd-blink 1.2s ease-in-out infinite',
          },
          ...(still && { '&&::before, && .mj-rd-cur, && .mj-rd-dot': { animation: 'none' } }),
          '@keyframes mj-rd-halo': {
            '0%, 100%': { opacity: 0.25, transform: 'scale(0.92)' },
            '50%': { opacity: 0.85, transform: 'scale(1.12)' },
          },
          '@keyframes mj-rd-cursor': {
            '0%, 100%': { transform: 'translate(-1.125px, -0.75px)' },
            '35%': { transform: 'translate(1.5px, 0.25px)' },
            '70%': { transform: 'translate(0.3125px, 1.375px)' },
          },
          '@keyframes mj-rd-blink': {
            '0%, 100%': { opacity: 0.35 },
            '50%': { opacity: 1 },
          },
        }
      }}
    >
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" style={{ position: 'relative', zIndex: 1, display: 'block' }}>
        <rect x="2.2" y="3.5" width="19.6" height="13.5" rx="2.8" fill="currentColor" fillOpacity="0.16" stroke="currentColor" strokeWidth="2.1" />
        <path d="M8.5 20.5H15.5M12 17V20.5" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" />
      </svg>
      <span className="mj-rd-dot"><svg width="15" height="15" viewBox="0 0 24 24" style={{ display: 'block' }}><circle cx="5.7" cy="6.8" r="1.15" fill="currentColor" /></svg></span>
      <span className="mj-rd-cur"><svg width="15" height="15" viewBox="0 0 24 24" style={{ display: 'block' }}><path d="M10.2 7.2L15.4 10.6L12.7 11.3L14.2 13.7L12.9 14.5L11.4 12.1L9.8 13.6Z" fill="currentColor" /></svg></span>
    </Box>
  )
}
