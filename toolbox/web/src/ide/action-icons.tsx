// 文件栏的“新建文件 / 新建文件夹”图标：文件（文件夹）轮廓 + 右下角带圈的加号，线条风格和旁边的图标一致。
import { SvgIcon, type SvgIconProps } from '@mui/material'

const Plus = () => (
  <>
    <circle cx="17" cy="17" r="4.4" />
    <path d="M17 14.9v4.2M14.9 17h4.2" />
  </>
)

export function NewFileIcon(props: SvgIconProps) {
  return (
    <SvgIcon {...props} viewBox="0 0 24 24">
      <g fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
        <path d="M11.5 21H8a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5.6L18 7.4V11" />
        <path d="M13.5 3v3.4a1 1 0 0 0 1 1H18" />
        <Plus />
      </g>
    </SvgIcon>
  )
}

export function NewFolderIcon(props: SvgIconProps) {
  return (
    <SvgIcon {...props} viewBox="0 0 24 24">
      <g fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
        <path d="M11.5 19.5H5a2 2 0 0 1-2-2V6.5a2 2 0 0 1 2-2h3.6l2 2.3H18a2 2 0 0 1 2 2V11" />
        <Plus />
      </g>
    </SvgIcon>
  )
}
