// 远程桌面掉线后的自动恢复：5 分钟内按退避间隔反复重连，超时才放弃
import { useRef, useState, type RefObject } from 'react'

export const RECOVER_TIMEOUT_MS = 5 * 60 * 1000 // 被控掉线后持续尝试恢复 5 分钟，超时再断开
const RECOVER_BACKOFF_MS = [1500, 2500, 4000, 6000, 8000]

export type DeskStatus = 'connecting' | 'connected' | 'reconnecting' | 'disconnected' | 'error'

export function useRecovery({ onRecover, onRecoveryTimeout, onReconnectingChange, closingRef, unmountedRef, setStatus, setStatusMsg }: {
  onRecover?: () => Promise<{ ok: boolean; error?: string }>
  onRecoveryTimeout?: () => void
  onReconnectingChange?: (info: { active: boolean; remainingSec: number; attempt: number }) => void
  closingRef: RefObject<boolean>
  unmountedRef: RefObject<boolean>
  setStatus: (s: DeskStatus) => void
  setStatusMsg: (s: string) => void
}) {
  const [recoverAttempt, setRecoverAttempt] = useState(0)
  const [recoverRemainSec, setRecoverRemainSec] = useState(300)
  const [recoverLastErr, setRecoverLastErr] = useState('')
  const onRecoverRef = useRef(onRecover)
  onRecoverRef.current = onRecover
  const onRecoveryTimeoutRef = useRef(onRecoveryTimeout)
  onRecoveryTimeoutRef.current = onRecoveryTimeout
  const onReconnectingChangeRef = useRef(onReconnectingChange)
  onReconnectingChangeRef.current = onReconnectingChange
  const recoverDeadlineRef = useRef(0)
  const recoverAttemptRef = useRef(0)
  const recoverInFlightRef = useRef(false)
  const recoverTimerRef = useRef<number | null>(null)
  const recoverTickRef = useRef<number | null>(null)
  const wsGuardTimerRef = useRef<number | null>(null)

  const clearRecoverTimers = () => {
    if (recoverTimerRef.current !== null) {
      window.clearTimeout(recoverTimerRef.current)
      recoverTimerRef.current = null
    }
    if (recoverTickRef.current !== null) {
      window.clearInterval(recoverTickRef.current)
      recoverTickRef.current = null
    }
    if (wsGuardTimerRef.current !== null) {
      window.clearTimeout(wsGuardTimerRef.current)
      wsGuardTimerRef.current = null
    }
  }

  const stopRecovery = () => {
    const wasActive = recoverDeadlineRef.current > 0
    recoverDeadlineRef.current = 0
    recoverAttemptRef.current = 0
    recoverInFlightRef.current = false
    clearRecoverTimers()
    setRecoverAttempt(0)
    setRecoverLastErr('')
    if (wasActive) {
      onReconnectingChangeRef.current?.({ active: false, remainingSec: 0, attempt: 0 })
    }
  }

  const runRecoveryAttemptRef = useRef<() => void>(() => {})

  const scheduleRecoveryAttempt = (delayMs: number) => {
    if (unmountedRef.current || closingRef.current || recoverDeadlineRef.current <= 0) return
    if (recoverTimerRef.current !== null) {
      window.clearTimeout(recoverTimerRef.current)
      recoverTimerRef.current = null
    }
    const left = recoverDeadlineRef.current - Date.now()
    if (left <= 0) {
      stopRecovery()
      onRecoveryTimeoutRef.current?.()
      return
    }
    recoverTimerRef.current = window.setTimeout(() => {
      recoverTimerRef.current = null
      runRecoveryAttemptRef.current()
    }, Math.min(delayMs, left))
  }

  const runRecoveryAttempt = async () => {
    if (unmountedRef.current || closingRef.current || recoverDeadlineRef.current <= 0) return
    if (Date.now() >= recoverDeadlineRef.current) {
      stopRecovery()
      onRecoveryTimeoutRef.current?.()
      return
    }
    if (recoverInFlightRef.current) return
    const fn = onRecoverRef.current
    if (!fn) return
    recoverInFlightRef.current = true
    const nextAttempt = recoverAttemptRef.current + 1
    recoverAttemptRef.current = nextAttempt
    setRecoverAttempt(nextAttempt)
    const remSec = Math.max(0, Math.ceil((recoverDeadlineRef.current - Date.now()) / 1000))
    setRecoverRemainSec(remSec)
    onReconnectingChangeRef.current?.({ active: true, remainingSec: remSec, attempt: nextAttempt })
    try {
      const r = await fn()
      recoverInFlightRef.current = false
      if (unmountedRef.current || closingRef.current || recoverDeadlineRef.current <= 0) return
      if (r?.ok) {
        setRecoverLastErr('')
        // 新 ws_url 已下发，若 12 秒内未能收到 peer_info 则继续下一轮重连（保留原始 5 分钟截止时间）
        if (wsGuardTimerRef.current !== null) window.clearTimeout(wsGuardTimerRef.current)
        wsGuardTimerRef.current = window.setTimeout(() => {
          wsGuardTimerRef.current = null
          if (!unmountedRef.current && !closingRef.current && recoverDeadlineRef.current > 0) {
            scheduleRecoveryAttempt(1500)
          }
        }, 12000)
        return
      }
      setRecoverLastErr(r?.error || '目标主机暂不可达')
    } catch (e: any) {
      recoverInFlightRef.current = false
      if (unmountedRef.current || closingRef.current || recoverDeadlineRef.current <= 0) return
      setRecoverLastErr(e?.message || '重连请求异常')
    }
    if (Date.now() >= recoverDeadlineRef.current) {
      stopRecovery()
      onRecoveryTimeoutRef.current?.()
      return
    }
    const idx = Math.min(recoverAttemptRef.current, RECOVER_BACKOFF_MS.length - 1)
    scheduleRecoveryAttempt(RECOVER_BACKOFF_MS[idx])
  }
  runRecoveryAttemptRef.current = () => { void runRecoveryAttempt() }

  const beginRecovery = (reason: string) => {
    if (unmountedRef.current || closingRef.current) return
    if (!onRecoverRef.current) {
      setStatus('disconnected')
      setStatusMsg(reason || '远程桌面已断开')
      return
    }
    const now = Date.now()
    if (recoverDeadlineRef.current <= 0) {
      recoverDeadlineRef.current = now + RECOVER_TIMEOUT_MS
      recoverAttemptRef.current = 0
      setRecoverAttempt(0)
      setRecoverLastErr('')
    }
    const remMs = recoverDeadlineRef.current - now
    if (remMs <= 0) {
      stopRecovery()
      onRecoveryTimeoutRef.current?.()
      return
    }
    const remSec = Math.ceil(remMs / 1000)
    setStatus('reconnecting')
    setStatusMsg(reason || '远端已掉线，正在尝试恢复连接…')
    setRecoverRemainSec(remSec)
    onReconnectingChangeRef.current?.({ active: true, remainingSec: remSec, attempt: recoverAttemptRef.current })

    if (recoverTickRef.current === null) {
      recoverTickRef.current = window.setInterval(() => {
        if (unmountedRef.current || closingRef.current || recoverDeadlineRef.current <= 0) {
          clearRecoverTimers()
          return
        }
        const leftSec = Math.max(0, Math.ceil((recoverDeadlineRef.current - Date.now()) / 1000))
        setRecoverRemainSec(leftSec)
        onReconnectingChangeRef.current?.({ active: true, remainingSec: leftSec, attempt: recoverAttemptRef.current })
        if (leftSec <= 0) {
          stopRecovery()
          onRecoveryTimeoutRef.current?.()
        }
      }, 1000)
    }

    if (!recoverInFlightRef.current) {
      const idx = Math.min(recoverAttemptRef.current, RECOVER_BACKOFF_MS.length - 1)
      scheduleRecoveryAttempt(RECOVER_BACKOFF_MS[idx])
    }
  }

  // “立即重试”：不等退避间隔
  const retryNow = () => {
    if (recoverTimerRef.current !== null) {
      window.clearTimeout(recoverTimerRef.current)
      recoverTimerRef.current = null
    }
    runRecoveryAttemptRef.current()
  }

  return { recoverDeadlineRef, attempt: recoverAttempt, remainSec: recoverRemainSec, lastErr: recoverLastErr, beginRecovery, stopRecovery, clearRecoverTimers, retryNow }
}
