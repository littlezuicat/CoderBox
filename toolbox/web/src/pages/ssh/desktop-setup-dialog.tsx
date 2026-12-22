// 对方还没装远控组件/工具箱时，问一句要不要自动装
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, LinearProgress, Typography } from '@mui/material'

import { rounded } from '../../components/common'
import type { Desktop } from './use-desktop'

export function DesktopSetupDialog({ rdSetup, setRdSetup, rdSetupBusy, rdSetupProg, rdSetupErr, runRemoteSetup }: Desktop) {
  return (
    <Dialog open={!!rdSetup} onClose={() => !rdSetupBusy && setRdSetup(null)} PaperProps={{ sx: { borderRadius: 3, width: 440 } }}>
      <DialogTitle sx={{ fontWeight: 700, pb: 1 }}>
        {rdSetup?.setup_kind === 'agent'
          ? '部署码境轻量远控组件'
          : rdSetup?.installed
            ? (rdSetup.platform === 'darwin' ? '启动码境工具箱' : '更新并启动码境工具箱')
            : '安装码境工具箱'}
      </DialogTitle>
      <DialogContent>
        <Typography variant="body2" sx={{ mb: rdSetupBusy || rdSetupErr ? 1.5 : 0, lineHeight: 1.7 }}>
          {rdSetup?.setup_kind === 'agent'
            ? `主机“${rdSetup.alias}”尚未部署码境轻量远控组件。是否直接推送轻量远控后台与右下角控制浮窗并连接？（无需安装完整工具箱，${rdSetup.has_rd_cache ? '可复用已有内核缓存，约 5 MB 秒装' : '局域网离线直传，用完自动休眠'}）`
            : rdSetup?.installed
              ? rdSetup.platform === 'darwin'
                ? '将在远端 Mac 已登录的桌面会话启动工具箱，首次连接需要在系统设置允许屏幕录制和辅助功能。'
                : `主机“${rdSetup.alias}”已安装码境工具箱${rdSetup.installed_ver ? `（v${rdSetup.installed_ver}）` : ''}，但未运行或版本过旧。是否自动更新到最新版并打开远程桌面？`
              : `主机“${rdSetup?.alias || ''}”尚未安装码境工具箱，是否自动安装最新版并打开远程桌面？`}
        </Typography>
        {rdSetupBusy && (
          <Box sx={{ mt: 1 }}>
            <LinearProgress variant={rdSetupProg.pct > 0 ? 'determinate' : 'indeterminate'} value={rdSetupProg.pct} sx={{ borderRadius: 1, height: 6, mb: 0.8 }} />
            <Typography variant="caption" color="text.secondary">{rdSetupProg.text || '正在处理…'}</Typography>
          </Box>
        )}
        {rdSetupErr && <Alert severity="error" sx={{ borderRadius: 2, mt: 1 }}>{rdSetupErr}</Alert>}
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2 }}>
        <Button onClick={() => setRdSetup(null)} sx={rounded} disabled={rdSetupBusy}>取消</Button>
        <Button variant="contained" onClick={runRemoteSetup} sx={rounded} disabled={rdSetupBusy}>
          {rdSetupBusy
            ? '处理中…'
            : rdSetup?.setup_kind === 'agent'
              ? '部署并连接'
              : (rdSetup?.installed ? (rdSetup.platform === 'darwin' ? '启动并连接' : '更新并连接') : '安装并连接')}
        </Button>
      </DialogActions>
    </Dialog>
  )
}
