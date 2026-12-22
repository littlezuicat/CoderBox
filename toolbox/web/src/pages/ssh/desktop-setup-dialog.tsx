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
            ? `“${rdSetup.alias}”上还没有远控组件，现在部署并连接？`
            : rdSetup?.installed
              ? rdSetup.platform === 'darwin'
                ? '首次连接需要在那台 Mac 的系统设置里允许「屏幕录制」和「辅助功能」。'
                : `“${rdSetup.alias}”上的工具箱没在运行或版本过旧，更新并打开远程桌面？`
              : `“${rdSetup?.alias || ''}”上还没有工具箱，安装并打开远程桌面？`}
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
