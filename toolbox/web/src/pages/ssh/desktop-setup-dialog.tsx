// 对方电脑没装（或没开着）码境工具箱时，一键装好再连
import { Alert, Box, LinearProgress, Typography } from '@mui/material'

import { AskDialog } from '../../components/common'
import { useMorph } from '../../components/morph'
import type { Desktop } from './use-desktop'

export function DesktopSetupDialog({ rdSetup, setRdSetup, rdSetupBusy, rdSetupProg, rdSetupErr, runRemoteSetup }: Desktop) {
  const morph = useMorph(`${rdSetupBusy}${rdSetupErr}`)
  const has = !!rdSetup?.installed, mac = rdSetup?.platform === 'darwin'
  return (
    <AskDialog open={!!rdSetup} paperRef={morph} width={380} onClose={() => !rdSetupBusy && setRdSetup(null)}
      title={has ? `「${rdSetup?.alias}」的码境工具箱没有打开` : '被控电脑需要安装码境工具箱'}
      text={mac ? '首次连接需要在那台 Mac 的系统设置里允许「屏幕录制」和「辅助功能」。' : has ? undefined : `${rdSetup?.alias} 上还没有安装。`}
      cancelDisabled={rdSetupBusy} ok={rdSetupBusy ? (has ? '正在启动…' : '正在安装…') : rdSetupErr ? '重试' : has ? '一键启动' : '一键安装'} okDisabled={rdSetupBusy} onOk={runRemoteSetup}>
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
