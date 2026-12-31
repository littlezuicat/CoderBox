// 插件页（小工具内）：分为「我的插件」和「插件市场」。支持手动导入 .coderland 插件包，登录后自动同步算力主机。
import CloudOutlined from '@mui/icons-material/CloudOutlined'
import DeleteOutline from '@mui/icons-material/DeleteOutline'
import LoginRounded from '@mui/icons-material/LoginRounded'
import LogoutRounded from '@mui/icons-material/LogoutRounded'
import MemoryRounded from '@mui/icons-material/MemoryRounded'
import SettingsOutlined from '@mui/icons-material/SettingsOutlined'
import SyncRounded from '@mui/icons-material/SyncRounded'
import UploadFileOutlined from '@mui/icons-material/UploadFileOutlined'
import VisibilityOffRounded from '@mui/icons-material/VisibilityOffRounded'
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import { Alert, alpha, Box, Button, IconButton, InputAdornment, TextField, Tooltip, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { BasePage } from '../components/base-page'
import { AskDialog, HostDialogLayout, rounded, Segment, useDropHighlight } from '../components/common'
import { notify } from '../components/notice'
import { Reveal } from '../components/reveal'
import { useEvent } from '../hooks'
import { field } from './ssh/shared'

type PluginField = { key: string; label: string; type: 'text' | 'password' | 'url'; required?: boolean; placeholder?: string; default?: string }
type PluginItem = {
  id: string; name: string; category: 'gpu' | 'cloud'; version: string; description: string
  builtin?: boolean; local?: boolean; ready?: boolean; installed?: boolean; status_text?: string
  logged_in?: boolean; account?: string; saved_fields?: Record<string, string>
  last_sync?: number; last_error?: string; instances_count?: number; running_count?: number
  fields?: PluginField[]
}

const fmtTime = (t?: number) => {
  if (!t) return ''
  const d = new Date(t * 1000)
  return d.toLocaleTimeString('zh-CN', { hour12: false, hour: '2-digit', minute: '2-digit' })
}

const cardSx = (th: any) => ({
  display: 'flex', flexDirection: 'column', gap: 1.1, p: 1.8, borderRadius: 3, border: '1px solid', borderColor: 'divider',
  bgcolor: th.palette.mode === 'dark' ? '#282a36' : '#ffffff', minWidth: 0,
})

function CatIcon({ category }: { category: 'gpu' | 'cloud' }) {
  const gpu = category === 'gpu'
  return (
    <Box sx={(th) => ({
      width: 40, height: 40, borderRadius: 2.5, flexShrink: 0, display: 'flex', alignItems: 'center', justifyContent: 'center',
      color: gpu ? 'primary.main' : 'info.main',
      bgcolor: alpha(gpu ? th.palette.primary.main : th.palette.info.main, th.palette.mode === 'dark' ? 0.16 : 0.1),
    })}>
      {gpu ? <MemoryRounded sx={{ fontSize: 22 }} /> : <CloudOutlined sx={{ fontSize: 22 }} />}
    </Box>
  )
}

function Badge({ label, color = 'default' }: { label: string; color?: 'default' | 'primary' | 'success' | 'error' }) {
  return (
    <Box component="span" sx={(th) => {
      const c = color === 'default' ? th.palette.text.secondary : th.palette[color].main
      return {
        display: 'inline-flex', alignItems: 'center', px: 0.85, height: 21, borderRadius: 99, fontSize: 11.5, fontWeight: 600, flexShrink: 0,
        color: c, bgcolor: color === 'default' ? th.palette.action.hover : alpha(c, th.palette.mode === 'dark' ? 0.18 : 0.11),
      }
    }}>{label}</Box>
  )
}

function LoginDialog({ plugin, onClose, onDone }: { plugin: PluginItem | null; onClose: () => void; onDone: () => void }) {
  const [vals, setVals] = useState<Record<string, string>>({})
  const [showPw, setShowPw] = useState<Record<string, boolean>>({})
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    if (!plugin) return
    const init: Record<string, string> = {}
    for (const f of plugin.fields || []) init[f.key] = plugin.saved_fields?.[f.key] ?? f.default ?? ''
    setVals(init); setShowPw({}); setErr(''); setBusy(false)
  }, [plugin])

  const fields = plugin?.fields || []
  const canSubmit = !!plugin && !busy && fields.every((f) => !f.required || !!(vals[f.key] || '').trim())
  const submit = async () => {
    if (!plugin || !canSubmit) return
    setBusy(true); setErr('')
    try {
      const r: any = await api.plugin_login(plugin.id, vals)
      if (!r?.ok) { setErr(r?.error || '登录失败'); setBusy(false); return }
      setBusy(false)
      onDone()
      onClose()
    } catch (e: any) {
      setErr(e?.message || '登录失败')
      setBusy(false)
    }
  }

  return (
    <HostDialogLayout open={!!plugin} onClose={() => { if (!busy) onClose() }} closeDisabled={busy}
      heading={plugin ? `${plugin.logged_in ? '修改账号' : '登录'} · ${plugin.name}` : '登录'}
      actions={<Button variant="contained" disabled={!canSubmit} onClick={() => void submit()}>{busy ? '登录并同步中…' : '登录并同步'}</Button>}>
      <Box sx={{ pt: 0.8 }}>
        {fields.map((f, i) => {
          const isPw = f.type === 'password', vis = !!showPw[f.key]
          return (
            <TextField key={f.key} {...field} autoFocus={i === 0} label={f.label} placeholder={f.placeholder || ''} required={!!f.required}
              type={isPw ? (vis ? 'text' : 'password') : 'text'} autoComplete={isPw ? 'new-password' : 'off'}
              value={vals[f.key] || ''} disabled={busy}
              onChange={(e) => { setVals((m) => ({ ...m, [f.key]: e.target.value })); setErr('') }}
              onKeyDown={(e) => { if (e.key === 'Enter' && canSubmit) { e.preventDefault(); void submit() } }}
              sx={{ ...field.sx, ...(isPw && { '& input::-ms-reveal, & input::-ms-clear': { display: 'none' } }) }}
              inputProps={{ spellCheck: false }}
              InputProps={isPw ? {
                endAdornment: (
                  <InputAdornment position="end">
                    <IconButton size="small" tabIndex={-1} title={vis ? '隐藏' : '显示'} onClick={() => setShowPw((m) => ({ ...m, [f.key]: !m[f.key] }))}>
                      {vis ? <VisibilityRounded fontSize="small" /> : <VisibilityOffRounded fontSize="small" />}
                    </IconButton>
                  </InputAdornment>
                ),
              } : undefined} />
          )
        })}
        <Reveal show={!!err}><Alert severity="error" sx={{ borderRadius: 2, mt: 0.5 }}>{err}</Alert></Reveal>
      </Box>
    </HostDialogLayout>
  )
}

export default function PluginsPage({ active }: { active?: boolean }) {
  const [view, setView] = useState(0)                         // 0 = 我的插件, 1 = 插件市场
  const [mine, setMine] = useState<PluginItem[]>([])
  const [market, setMarket] = useState<PluginItem[]>([])
  const [importing, setImporting] = useState(false)
  const [syncing, setSyncing] = useState<Record<string, boolean>>({})
  const [loginTarget, setLoginTarget] = useState<PluginItem | null>(null)
  const [removeTarget, setRemoveTarget] = useState<{ item: PluginItem; busy: boolean } | null>(null)
  const boxRef = useRef<HTMLDivElement>(null)
  const dropping = useDropHighlight(boxRef, !active || importing)

  const load = async () => {
    try {
      const r: any = await api.plugin_list()
      if (r?.ok) { setMine(r.mine || []); setMarket(r.market || []) }
    } catch { /* */ }
  }
  useEffect(() => { void load() }, [])
  useEffect(() => { if (active) void load() }, [active])
  useEvent('plugins:changed', () => { void load() })

  const importFiles = async (paths: string[]) => {
    const pkgs = (paths || []).filter((p) => p.toLowerCase().endsWith('.coderland'))
    if (!pkgs.length) { notify('只支持导入 .coderland 格式的插件包'); return }
    setImporting(true)
    try {
      for (const p of pkgs) {
        const r: any = await api.plugin_import(p)
        if (!r?.ok) notify(r?.error || '导入插件失败')
      }
      setView(0)
      await load()
    } catch (e: any) {
      notify(e?.message || '导入插件失败')
    } finally {
      setImporting(false)
    }
  }
  useEvent('files:plugins', (paths: string[]) => { void importFiles(paths) })

  const pickImport = async () => {
    if (importing) return
    const p = await api.plugin_pick_file()
    if (p) await importFiles([p])
  }

  const doSync = async (id = '') => {
    const key = id || '__all__'
    if (syncing[key]) return
    setSyncing((m) => ({ ...m, [key]: true }))
    try {
      const r: any = await api.plugin_sync(id)
      if (r && !r.ok) notify(r.error || '同步失败')
      await load()
    } catch (e: any) {
      notify(e?.message || '同步失败')
    } finally {
      setSyncing((m) => ({ ...m, [key]: false }))
    }
  }

  const doLogout = async (p: PluginItem) => {
    const r: any = await api.plugin_logout(p.id)
    if (!r?.ok) notify(r?.error || '退出失败')
    await load()
  }

  const confirmRemove = async () => {
    if (!removeTarget || removeTarget.busy) return
    setRemoveTarget((x) => (x ? { ...x, busy: true } : null))
    try {
      const r: any = await api.plugin_remove(removeTarget.item.id)
      if (!r?.ok) notify(r?.error || '卸载失败')
      setRemoveTarget(null)
      await load()
    } catch (e: any) {
      setRemoveTarget(null)
      notify(e?.message || '卸载失败')
    }
  }

  const hasLogged = mine.some((p) => p.logged_in)
  const marketGroups: { title: string; items: PluginItem[] }[] = [
    { title: '算力平台主机对接', items: market.filter((x) => x.category === 'gpu') },
    { title: '云服务器服务', items: market.filter((x) => x.category === 'cloud') },
  ]

  return (
    <BasePage title="插件">
      <Box ref={boxRef} sx={{
        position: 'relative', minHeight: '100%', borderRadius: 3,
        ...(dropping && { outline: '2px dashed', outlineColor: 'primary.main', outlineOffset: 4 }),
      }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.2, mb: 2, flexWrap: 'wrap' }}>
          <Segment value={view} options={['我的插件', '插件市场']} onChange={setView} />
          <Box sx={{ flex: 1 }} />
          {view === 0 && hasLogged && (
            <Button size="small" variant="outlined" disabled={!!syncing.__all__}
              startIcon={<SyncRounded className={syncing.__all__ ? 'mj-spin' : undefined} />}
              onClick={() => void doSync('')} sx={{ ...rounded, px: 1.4, height: 32 }}>
              {syncing.__all__ ? '同步中…' : '全部同步'}
            </Button>
          )}
          {view === 0 && (
            <Button size="small" variant="contained" disabled={importing}
              startIcon={<UploadFileOutlined />} onClick={() => void pickImport()}
              sx={{ ...rounded, px: 1.5, height: 32, textTransform: 'none' }}>
              {importing ? '导入中…' : '导入 .coderland'}
            </Button>
          )}
        </Box>

        {view === 0 ? (
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 1.5 }}>
            {mine.map((p) => {
              const busy = !!syncing[p.id] || !!syncing.__all__
              return (
                <Box key={p.id} sx={cardSx}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.3 }}>
                    <CatIcon category={p.category} />
                    <Box sx={{ flex: 1, minWidth: 0 }}>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.8 }}>
                        <Typography noWrap sx={{ fontSize: 15, fontWeight: 700 }}>{p.name}</Typography>
                        <Typography sx={{ fontSize: 11.5, color: 'text.disabled', flexShrink: 0 }}>v{p.version}</Typography>
                      </Box>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.7, mt: 0.35 }}>
                        <Badge label={p.category === 'gpu' ? '算力平台' : '云服务器'} />
                        {p.ready ? (
                          <Badge label={p.logged_in ? '已登录' : '未登录'} color={p.logged_in ? 'success' : 'default'} />
                        ) : (
                          <Badge label={p.status_text || '即将支持'} color="primary" />
                        )}
                      </Box>
                    </Box>
                  </Box>
                  {p.description && (
                    <Typography sx={{ fontSize: 12.5, lineHeight: 1.55, color: 'text.secondary', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
                      {p.description}
                    </Typography>
                  )}
                  {p.logged_in && (
                    <Box sx={{ fontSize: 12, color: p.last_error ? 'error.main' : 'text.secondary', display: 'flex', alignItems: 'center', gap: 0.8, flexWrap: 'wrap' }}>
                      <span>{p.account}</span>
                      <span>·</span>
                      <span>{p.running_count || 0} 台运行中</span>
                      {p.last_sync ? <><span>·</span><span>同步于 {fmtTime(p.last_sync)}</span></> : null}
                      {p.last_error && <Box component="span" sx={{ color: 'error.main', width: '100%' }}>{p.last_error}</Box>}
                    </Box>
                  )}
                  <Box sx={{ mt: 'auto', pt: 0.4, display: 'flex', alignItems: 'center', gap: 0.8 }}>
                    {p.ready ? (
                      p.logged_in ? (
                        <>
                          <Button size="small" variant="contained" disabled={busy} startIcon={<SyncRounded className={busy ? 'mj-spin' : undefined} />}
                            onClick={() => void doSync(p.id)} sx={{ ...rounded, px: 1.4, height: 30, fontSize: 12.5 }}>
                            {busy ? '同步中…' : '立即同步'}
                          </Button>
                          <Button size="small" variant="outlined" disabled={busy} startIcon={<SettingsOutlined sx={{ fontSize: '16px !important' }} />}
                            onClick={() => setLoginTarget(p)} sx={{ ...rounded, px: 1.2, height: 30, fontSize: 12.5 }}>
                            账号
                          </Button>
                          <Tooltip title="退出登录">
                            <IconButton size="small" aria-label={`退出 ${p.name}`} disabled={busy} onClick={() => void doLogout(p)} sx={{ ml: 'auto', color: 'text.secondary' }}>
                              <LogoutRounded sx={{ fontSize: 17 }} />
                            </IconButton>
                          </Tooltip>
                          {p.local && (
                            <Tooltip title="卸载插件">
                              <IconButton size="small" aria-label={`卸载 ${p.name}`} disabled={busy} onClick={() => setRemoveTarget({ item: p, busy: false })} sx={{ color: 'text.secondary', '&:hover': { color: 'error.main' } }}>
                                <DeleteOutline sx={{ fontSize: 18 }} />
                              </IconButton>
                            </Tooltip>
                          )}
                        </>
                      ) : (
                        <>
                          <Button size="small" variant="contained" startIcon={<LoginRounded sx={{ fontSize: '16px !important' }} />}
                            onClick={() => setLoginTarget(p)} sx={{ ...rounded, px: 1.5, height: 30, fontSize: 12.5 }}>
                            登录
                          </Button>
                          {p.local && (
                            <Tooltip title="卸载插件">
                              <IconButton size="small" aria-label={`卸载 ${p.name}`} onClick={() => setRemoveTarget({ item: p, busy: false })} sx={{ ml: 'auto', color: 'text.secondary', '&:hover': { color: 'error.main' } }}>
                                <DeleteOutline sx={{ fontSize: 18 }} />
                              </IconButton>
                            </Tooltip>
                          )}
                        </>
                      )
                    ) : (
                      <Typography sx={{ fontSize: 12, color: 'text.disabled' }}>公开插件 · 对接开发中</Typography>
                    )}
                  </Box>
                </Box>
              )
            })}
          </Box>
        ) : (
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2.4 }}>
            {marketGroups.map((g) => (
              <Box key={g.title}>
                <Typography sx={{ fontSize: 13.5, fontWeight: 700, color: 'text.secondary', mb: 1.1, ml: 0.4 }}>{g.title}</Typography>
                <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 1.5 }}>
                  {g.items.map((p) => (
                    <Box key={p.id} sx={cardSx}>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.3 }}>
                        <CatIcon category={p.category} />
                        <Box sx={{ flex: 1, minWidth: 0 }}>
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.8 }}>
                            <Typography noWrap sx={{ fontSize: 15, fontWeight: 700 }}>{p.name}</Typography>
                            <Typography sx={{ fontSize: 11.5, color: 'text.disabled', flexShrink: 0 }}>v{p.version}</Typography>
                          </Box>
                          <Box sx={{ mt: 0.35 }}>
                            <Badge label={p.installed ? '已在我的插件' : p.status_text || '即将上线'} color={p.installed ? 'primary' : 'default'} />
                          </Box>
                        </Box>
                      </Box>
                      <Typography sx={{ fontSize: 12.5, lineHeight: 1.55, color: 'text.secondary' }}>{p.description}</Typography>
                    </Box>
                  ))}
                </Box>
              </Box>
            ))}
          </Box>
        )}
      </Box>
      <LoginDialog plugin={loginTarget} onClose={() => setLoginTarget(null)} onDone={() => { void load() }} />
      <AskDialog open={!!removeTarget} onClose={() => !removeTarget?.busy && setRemoveTarget(null)}
        title={`卸载 ${removeTarget?.item.name || ''}？`}
        text="只移除本机插件和登录凭据，已同步到主机列表的记录保留。"
        cancelDisabled={!!removeTarget?.busy} ok={removeTarget?.busy ? '卸载中…' : '卸载'} okColor="error"
        okDisabled={!!removeTarget?.busy} onOk={() => void confirmRemove()} />
    </BasePage>
  )
}
