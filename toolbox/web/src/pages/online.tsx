import CodeRounded from '@mui/icons-material/CodeRounded'
import OndemandVideoRounded from '@mui/icons-material/OndemandVideoRounded'
import QrCode2Rounded from '@mui/icons-material/QrCode2Rounded'
import QrCodeScannerRounded from '@mui/icons-material/QrCodeScannerRounded'
import SendOutlined from '@mui/icons-material/SendOutlined'
import SlideshowOutlined from '@mui/icons-material/SlideshowOutlined'
import SwapHorizOutlined from '@mui/icons-material/SwapHorizOutlined'
import { alpha, Box, ButtonBase, Typography } from '@mui/material'
import type { ReactNode } from 'react'

import { api } from '../bridge'
import { BasePage } from '../components/base-page'

type Link = { name: string; tip: string; url: string; icon: ReactNode; color: 'primary' | 'error' | 'success' | 'warning' | 'info' | 'secondary'; third?: string }
const GROUPS: { title: string; links: Link[] }[] = [
  { title: '', links: [
    { name: '聚合收款码', tip: '把微信、支付宝等多个收款码合成一个二维码，生成可打印的底牌。', url: 'https://www.zuicat.cn/agg/', icon: <QrCode2Rounded />, color: 'primary' },
    { name: '聚合码链接提取', tip: '上传聚合码牌图片或输入 UUID，提取旗下全部商户名称与支付链接。', url: 'https://www.zuicat.cn/qrextract/', icon: <QrCodeScannerRounded />, color: 'info' },
    { name: '视频下载器', tip: 'B站、抖音视频下载（第三方站点 PeanutDL）。', url: 'https://peanutdl.com/zh/tools', icon: <OndemandVideoRounded />, color: 'error', third: '第三方 peanutdl.com' },
    { name: 'CoderLand 码境', tip: '面向 C、C++、Python 与 Java 学习者的编程闯关练习平台。', url: 'https://code.zuicat.cn/', icon: <CodeRounded />, color: 'success' },
  ] },
  { title: '网页版', links: [
    { name: 'PPT 转图片', tip: '没装 Office 的电脑用这个：上传后由服务器排版出图。', url: 'https://www.zuicat.cn/ppt/', icon: <SlideshowOutlined />, color: 'warning' },
    { name: '格式转换', tip: '手机上或者别人的电脑上临时转个格式。', url: 'https://www.zuicat.cn/converter/', icon: <SwapHorizOutlined />, color: 'info' },
    { name: '文件快传', tip: '手机和电脑之间互传，凭取件码下载。', url: 'https://www.zuicat.cn/file/', icon: <SendOutlined />, color: 'secondary' },
  ] },
]

export default function OnlinePage() {
  return (
    <BasePage title="在线工具">
      {GROUPS.map((g) => (
        <Box key={g.title}>
          {g.title && <Typography sx={{ fontSize: 13.5, fontWeight: 700, color: 'text.secondary', mt: 2.6, mb: 1.1, ml: 0.6 }}>{g.title}</Typography>}
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(4, minmax(0, 1fr))' }, gap: 1.5 }}>
            {g.links.map((l) => (
              <ButtonBase key={l.name} title={l.tip} onClick={() => api.open_url(l.url)} sx={(th) => ({
                display: 'flex', position: 'relative', flexDirection: 'column', height: 168, px: 1.5, borderRadius: 3, border: '1.5px solid transparent', bgcolor: th.palette.mode === 'dark' ? '#282a36' : '#ffffff',
                '& .ic': { transition: 'transform .22s cubic-bezier(.3,1.5,.5,1)' }, '&:hover .ic': { transform: 'scale(1.09)' },
                '&:hover, &:focus-visible': { borderColor: alpha(th.palette[l.color].main, 0.55) },
              })}>
                <Box className="ic" sx={(th) => ({ width: 60, height: 60, borderRadius: '50%', mb: 1.5, display: 'flex', alignItems: 'center', justifyContent: 'center', color: `${l.color}.main`, bgcolor: alpha(th.palette[l.color].main, 0.13), '& svg': { fontSize: 29 } })}>{l.icon}</Box>
                <Typography noWrap sx={{ fontSize: 15, fontWeight: 700, maxWidth: '100%' }}>{l.name}</Typography>
                {l.third && <Typography noWrap sx={{ fontSize: 12, color: 'text.secondary', position: 'absolute', bottom: 14, maxWidth: '100%' }}>{l.third}</Typography>}
              </ButtonBase>
            ))}
          </Box>
        </Box>
      ))}
    </BasePage>
  )
}
