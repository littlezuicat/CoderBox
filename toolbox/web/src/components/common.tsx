// 通用小件：拖放高亮、分段选择、设置行。样式沿用 Clash Verge 的 MUI 主题。
import CloseRounded from '@mui/icons-material/CloseRounded'
import InfoRounded from '@mui/icons-material/InfoRounded'
import { Alert, alpha, Box, Button, ButtonBase, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Snackbar, Tooltip, Typography, type DialogProps } from '@mui/material'
import { useEffect, useId, useRef, useState, type ReactNode, type Ref } from 'react'

import { Glide } from './glide'

export function CornerNotice({ open, onClose, severity, children }: {
  open: boolean; onClose: () => void; severity: 'info' | 'success' | 'error'; children: ReactNode
}) {
  return (
    <Snackbar open={open} autoHideDuration={6000} onClose={(_, reason) => { if (reason !== 'clickaway') onClose() }}
      anchorOrigin={{ vertical: 'top', horizontal: 'right' }} sx={{ top: '64px !important' }}>
      <Alert severity={severity} variant="filled" onClose={onClose} sx={{ borderRadius: 2 }}>{children}</Alert>
    </Snackbar>
  )
}

/** 弹窗右上角的叉。所有弹窗都在这里关，底下只放要做的事，不放「取消」（用户定的）。 */
export const DialogClose = ({ onClick, disabled, tip = '关闭', corner }: { onClick: () => void; disabled?: boolean; tip?: string; corner?: boolean }) => (
  <IconButton className="lg-dialog-close" size="small" aria-label={tip} title={tip} disabled={disabled} onClick={onClick} sx={{ color: 'text.secondary', flexShrink: 0, ...(corner ? { position: 'absolute', top: 12, right: 12, zIndex: 1 } : { mr: -0.8 }) }}><CloseRounded fontSize="small" /></IconButton>
)

export function HostDialogLayout({ heading, headingAction, children, actions, paperRef, closeDisabled, onClose, ...props }: Pick<DialogProps, 'open' | 'onClick' | 'onDoubleClick'> & {
  onClose: () => void; closeDisabled?: boolean; heading: string; headingAction?: ReactNode; children: ReactNode; actions: ReactNode; paperRef?: Ref<HTMLDivElement>
}) {
  const titleId = useId()
  return (
    <Dialog {...props} onClose={onClose} aria-labelledby={titleId} PaperProps={{ ref: paperRef, sx: { borderRadius: 3, width: 460 } }}>
      <DialogTitle id={titleId} sx={{ fontWeight: 700, fontSize: 17, pt: 2.2, pb: 1.4, display: 'flex', alignItems: 'center' }}>
        {heading}
        <Box sx={{ flex: 1 }} />{headingAction}
        <Box sx={{ display: 'flex', ml: 1 }}><DialogClose onClick={onClose} disabled={closeDisabled} /></Box>
      </DialogTitle>
      <DialogContent>{children}</DialogContent>
      <DialogActions disableSpacing sx={{ px: 3, pb: 2.4, display: 'grid', gridAutoFlow: 'column', gridAutoColumns: '1fr', gap: 1.2, '& .MuiButton-root': { ...rounded, py: 0.8 } }}>{actions}</DialogActions>
    </Dialog>
  )
}

/** 小确认窗：标题和右上角的叉、一句后果、（可选）内容，底下一个整行的按钮。cancel 只给「拒绝」这种真的要做的第二件事用，这时没有叉。共享、连接请求、分享主机、删除都用这一套排版。 */
export function AskDialog({ open, onClose, title, text, top, center, children, width = 340, ok, okColor = 'primary', okDisabled, onOk, cancel, cancelDisabled, onCancel, closeTip, paperRef, className }: {
  open: boolean; className?: string; onClose?: () => void; title: ReactNode; text?: ReactNode; top?: ReactNode; center?: boolean; children?: ReactNode; width?: number
  ok: ReactNode; okColor?: 'primary' | 'error'; okDisabled?: boolean; onOk: () => void; cancel?: ReactNode; cancelDisabled?: boolean; onCancel?: () => void; closeTip?: string; paperRef?: Ref<HTMLDivElement>
}) {
  const titleId = useId()
  const kept = useRef({ title, text, children })              // 收起的那一瞬间还画着原来的内容，不闪
  if (open) kept.current = { title, text, children }
  const c = kept.current, close = onCancel || onClose
  const x = !cancel && close && <DialogClose onClick={close} disabled={cancelDisabled} tip={closeTip} corner={center} />
  return (
    <Dialog open={open} className={className} onClose={onClose} aria-labelledby={titleId} PaperProps={{ ref: paperRef, sx: { borderRadius: 3, width, maxWidth: 'calc(100vw - 64px)', boxSizing: 'border-box', px: 2.5, pt: center ? 3 : 2.2, pb: 2.2, m: 2 } }}>
      {top}
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
        <Typography id={titleId} component="div" sx={{ flex: 1, minWidth: 0, fontSize: 17, fontWeight: 700, lineHeight: '30px', textAlign: center ? 'center' : 'left', overflowWrap: 'anywhere' }}>{c.title}</Typography>
        {x}
      </Box>
      {c.text && <Typography variant="body2" component="div" sx={{ mt: 0.5, lineHeight: 1.75, opacity: 0.8, textAlign: center ? 'center' : 'left', textWrap: center ? 'balance' : 'wrap' }}>{c.text}</Typography>}
      {c.children && <Box sx={{ mt: 1.8, '&:empty': { display: 'none' } }}>{c.children}</Box>}
      <Box sx={{ display: 'grid', gridAutoFlow: 'column', gridAutoColumns: '1fr', gap: 1.2, mt: 2.2 }}>
        {cancel && <Button variant="outlined" color="inherit" disabled={cancelDisabled} onClick={close} sx={{ ...rounded, py: 0.8 }}>{cancel}</Button>}
        <Button variant="contained" color={okColor} disabled={okDisabled} onClick={onOk} sx={{ ...rounded, py: 0.8 }}>{ok}</Button>
      </Box>
    </Dialog>
  )
}

/** 二选一的确认窗：每个选项是一张卡，下面一行写选了会怎样。第一个是默认的，蓝底，回车就是它（用户定的：两个别同一个颜色）。右上角的叉 = 先不动。 */
export function PickDialog({ open, onClose, title, text, busy, picks }: {
  open: boolean; onClose: () => void; title: string; text?: string; busy?: boolean; picks: { title: string; sub: string; danger?: boolean; onClick: () => void }[]
}) {
  const titleId = useId()
  const kept = useRef({ title, text, picks })
  if (open) kept.current = { title, text, picks }
  const c = kept.current
  return (
    <Dialog open={open} onClose={onClose} aria-labelledby={titleId} PaperProps={{ sx: { borderRadius: 3, width: 360, maxWidth: 'calc(100vw - 64px)', boxSizing: 'border-box', px: 2.5, pt: 2.2, pb: 2.4, m: 2 } }}>
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
        <Typography id={titleId} component="div" sx={{ flex: 1, minWidth: 0, fontSize: 17, fontWeight: 700, lineHeight: '30px' }}>{c.title}</Typography>
        <DialogClose onClick={onClose} disabled={busy} />
      </Box>
      {c.text && <Typography variant="body2" component="div" sx={{ mt: 0.3, lineHeight: 1.75, opacity: 0.8, overflowWrap: 'anywhere' }}>{c.text}</Typography>}
      <Box sx={{ display: 'grid', gap: 1.1, mt: 1.8 }}>
        {c.picks.map((x, i) => (
          <ButtonBase key={x.title} autoFocus={!i} disabled={busy} onClick={x.onClick} sx={(th) => {
            const main = x.danger ? th.palette.error.main : th.palette.primary.main
            const box = { display: 'block', textAlign: 'left', fontFamily: 'inherit', px: 1.8, py: 1.25, borderRadius: 2.5, border: '1.5px solid', '&.Mui-disabled': { opacity: 0.6 } }
            if (!i) return { ...box, bgcolor: main, borderColor: main, color: 'primary.contrastText', '&:hover': { bgcolor: 'primary.dark', borderColor: 'primary.dark' } }
            return { ...box, borderColor: 'divider', '&:hover, &:focus-visible': { borderColor: main, bgcolor: alpha(main, th.palette.mode === 'dark' ? 0.14 : 0.06) } }
          }}>
            <Box sx={{ fontSize: 14.5, fontWeight: 700, lineHeight: 1.5, color: !i ? 'inherit' : x.danger ? (th) => th.palette.mode === 'dark' ? th.palette.error.light : th.palette.error.main : 'text.primary' }}>{x.title}</Box>
            <Box sx={{ fontSize: 12.5, lineHeight: 1.5, ...(i ? { color: 'text.secondary' } : { opacity: 0.85 }) }}>{x.sub}</Box>
          </ButtonBase>
        ))}
      </Box>
    </Dialog>
  )
}

/** 文件拖到 box 上时返回 true（高亮用），拖离/放下/离开窗口就变回 false。 */
export function useDropHighlight(box: React.MutableRefObject<HTMLElement | null>, disabled?: boolean) {
  const [active, setActive] = useState(false)
  const timer = useRef<any>(null)
  // 文件拖到框上时高亮，拖离就熄。pywebview 在 document 上拦了拖放事件，页面元素自己的 onDragOver 收不到，所以挂在 window 的捕获阶段。
  // 判断“在不在框里”用三种办法任一成立：事件目标元素在框内 / 鼠标坐标在框内 / 坐标按屏幕缩放比例还原后在框内
  // （高分屏上外部拖放事件的坐标有时是物理像素）。拖动过程中 dragover 不断触发，350ms 没有新事件就当离开了窗口。
  useEffect(() => {
    const hasFiles = (e: DragEvent) => { const t = Array.from(e.dataTransfer?.types || []); return t.length === 0 || t.includes('Files') }
    const inRect = (r: DOMRect, x: number, y: number) => x >= r.left && x <= r.right && y >= r.top && y <= r.bottom
    const inside = (e: DragEvent) => {
      const el = box.current; if (!el) return false
      if (e.target instanceof Node && el.contains(e.target)) return true
      const r = el.getBoundingClientRect(), k = window.devicePixelRatio || 1
      return inRect(r, e.clientX, e.clientY) || (k !== 1 && inRect(r, e.clientX / k, e.clientY / k))
    }
    const over = (e: DragEvent) => {
      if (disabled || !hasFiles(e)) return
      setActive(inside(e)); clearTimeout(timer.current); timer.current = setTimeout(() => setActive(false), 350)
    }
    const off = () => { clearTimeout(timer.current); setActive(false) }
    window.addEventListener('dragenter', over, true); window.addEventListener('dragover', over, true)
    window.addEventListener('drop', off, true); window.addEventListener('dragend', off, true)
    return () => { clearTimeout(timer.current); window.removeEventListener('dragenter', over, true); window.removeEventListener('dragover', over, true); window.removeEventListener('drop', off, true); window.removeEventListener('dragend', off, true) }
  }, [disabled])
  return active
}

export type StateChip = { label: string; color: 'default' | 'primary' | 'success' | 'error' | 'warning' }

/** 几选一：选中的是实心主色，换选项时色块滑过去。 */
export function Segment({ value, options, onChange, disabled, fullWidth }: { value: number; options: string[]; onChange: (i: number) => void; disabled?: boolean; fullWidth?: boolean }) {
  const macGlass = typeof document !== 'undefined' && document.documentElement.dataset.macGlass === '1'
  return (
    <Glide className="lg-segment" role="radiogroup" pill={macGlass ? { borderRadius: 999, bgcolor: 'primary.main', boxShadow: '0 2px 8px rgba(0, 122, 255, 0.28)' } : { borderRadius: 1.5, bgcolor: 'primary.main' }}
      sx={{ display: fullWidth ? 'flex' : 'inline-flex', p: '2px', borderRadius: 2, border: 1, borderColor: 'divider', opacity: disabled ? 0.5 : 1, flexShrink: 0 }}>
      {options.map((o, i) => (
        <ButtonBase key={o} role="radio" aria-checked={i === value} data-on={i === value ? '1' : '0'} disabled={disabled} onClick={() => onChange(i)}
          sx={{ flex: fullWidth ? 1 : undefined, height: 27, minWidth: 54, px: 1.6, borderRadius: macGlass ? 999 : 1.5, fontFamily: 'inherit', fontSize: 13, fontWeight: 600, whiteSpace: 'nowrap',
            color: i === value ? 'primary.contrastText' : 'text.secondary', '&:hover': i === value ? {} : { color: 'text.primary' } }}>{o}</ButtonBase>
      ))}
    </Glide>
  )
}

export function Row({ label, children }: { label: React.ReactNode; children: React.ReactNode }) {
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', py: 0.6 }}>
      <Typography component="div" sx={{ display: 'inline-flex', alignItems: 'center' }}>
        {label}
      </Typography>
      {children}
    </Box>
  )
}

/** 说明文字收进二级：灰色小圆“!”，悬停才显示。只给确实需要解释的地方加。 */
export function InfoTip({ text }: { text: React.ReactNode }) {
  return (
    <Tooltip placement="bottom-start" enterDelay={120} title={<span style={{ fontSize: 12.5, lineHeight: 1.6 }}>{text}</span>} slotProps={{ tooltip: { sx: { maxWidth: 340, borderRadius: 2, px: 1.5, py: 1 } } }}>
      <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', ml: 0.6, p: '2px', borderRadius: '50%', flexShrink: 0, cursor: 'pointer', color: 'text.disabled', transition: 'box-shadow .15s, color .15s', verticalAlign: 'middle',
        '&:hover': { color: 'text.secondary', boxShadow: (t) => `0 0 0 4px ${t.palette.mode === 'dark' ? 'rgba(255,255,255,0.12)' : 'rgba(0,0,0,0.08)'}` } }}>
        <InfoRounded sx={{ fontSize: 17 }} />
      </Box>
    </Tooltip>
  )
}

export const rounded = { borderRadius: 2, fontWeight: 700 }
