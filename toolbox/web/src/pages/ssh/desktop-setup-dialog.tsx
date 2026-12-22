// 对方还没装远控组件/工具箱时，问一句要不要自动装
import { Alert, Box, LinearProgress, Typography } from '@mui/material'

import { AskDialog } from '../../components/common'
import { useMorph } from '../../components/morph'
import type { Desktop } from './use-desktop'

export function DesktopSetupDialog({ rdSetup, setRdSetup, rdSetupBusy, rdSetupProg, rdSetupErr, runRemoteSetup }: Desktop) {
  const morph = useMorph(`${rdSetupBusy}${rdSetupErr}`)
  const mac = !!rdSetup?.installed && rdSetup.platform === 'darwin'
  const verb = rdSetup?.setup_kind === 'agent' ? '部署' : mac ? '启动' : rdSetup?.installed ? '更新' : '安装'
  return (
    <AskDialog open={!!rdSetup} paperRef={morph} width={380} onClose={() => !rdSetupBusy && setRdSetup(null)}
      title={verb === '部署' ? `「${rdSetup?.alias}」还没有远控组件` : verb === '安装' ? `「${rdSetup?.alias}」还没装码境工具箱` : `「${rdSetup?.alias}」的工具箱没在运行${mac ? '' : '或版本过旧'}`}
      text={mac ? '首次连接需要在那台 Mac 的系统设置里允许「屏幕录制」和「辅助功能」。' : undefined}
      cancelDisabled={rdSetupBusy} ok={rdSetupBusy ? '处理中…' : `${verb}并连接`} okDisabled={rdSetupBusy} onOk={runRemoteSetup}>
      {rdSetupBusy || rdSetupErr ? <>
        {rdSetupBusy && (
          <Box data-morph-in>
            <Typography sx={{ fontSize: 12.5, fontWeight: 600, color: 'text.secondary', mb: 0.6 }}>{rdSetupProg.text || '正在处理…'}</Typography>
            <LinearProgress variant={rdSetupProg.pct > 0 ? 'determinate' : 'indeterminate'} value={rdSetupProg.pct} sx={{ borderRadius: 999, height: 6 }} />
          </Box>
        )}
        {rdSetupErr && <Alert severity="error" sx={{ borderRadius: 2, mt: rdSetupBusy ? 1.2 : 0 }}>{rdSetupErr}</Alert>}
      </> : null}
    </AskDialog>
  )
}
