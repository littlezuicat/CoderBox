// 从收到的视频帧认出编码格式和尺寸

export type CodecSpec = { name: string; codec: string; is444?: boolean }

// 公网下想用 H.265（同码率画质更好）前先确认本机能硬解
export const H265_CODEC = 'hvc1.1.6.L153.B0'

/** 从 H.265 关键帧（Annex B）的 SPS 读出显示尺寸（已扣掉 conformance window）。
 * WebView2（Edge 159）的 H.265 硬解把 configure 里的尺寸当成可见区域，不给就用默认的 1280×720：
 * 4K 被控端只显示左上角 1280×720 并被拉满（2026-12-15 worker 4K 实测）。H.264 没有这个问题。 */
export function hevcSpsSize(payload: Uint8Array): { w: number; h: number } | null {
  try {
    let sps: Uint8Array | null = null
    for (let i = 0; i + 4 < payload.length; i++) {
      if (payload[i] === 0 && payload[i + 1] === 0 && payload[i + 2] === 1) {
        if (((payload[i + 3] >> 1) & 0x3f) === 33) {
          let end = payload.length
          for (let j = i + 3; j + 2 < payload.length; j++) {
            if (payload[j] === 0 && payload[j + 1] === 0 && (payload[j + 2] === 1 || payload[j + 2] === 0)) { end = j; break }
          }
          sps = payload.subarray(i + 5, end)
          break
        }
        i += 2
      }
    }
    if (!sps) return null
    const rb: number[] = []
    let z = 0
    for (const x of sps) {
      if (z >= 2 && x === 3) { z = 0; continue }
      rb.push(x)
      z = x === 0 ? z + 1 : 0
    }
    let p = 0
    const u = (n: number) => {
      let v = 0
      for (let k = 0; k < n; k++) {
        if ((p >> 3) >= rb.length) throw new Error('eof')
        v = v * 2 + ((rb[p >> 3] >> (7 - (p & 7))) & 1)
        p++
      }
      return v
    }
    const ue = () => {
      let lz = 0
      while (u(1) === 0) { if (++lz > 31) throw new Error('bad ue') }
      return (2 ** lz) - 1 + u(lz)
    }
    u(4)
    const msl = u(3)
    u(1)
    u(2); u(1); u(5); u(32); u(48); u(8) // general profile_tier_level
    const sub: [number, number][] = []
    for (let k = 0; k < msl; k++) sub.push([u(1), u(1)])
    if (msl > 0) for (let k = msl; k < 8; k++) u(2)
    for (const [pp, lp] of sub) { if (pp) u(88); if (lp) u(8) }
    ue()
    const cf = ue()
    if (cf === 3) u(1)
    let w = ue()
    let h = ue()
    if (u(1)) {
      const sx = cf === 1 || cf === 2 ? 2 : 1
      const sy = cf === 1 ? 2 : 1
      const l = ue(), r = ue(), t = ue(), b = ue()
      w -= sx * (l + r)
      h -= sy * (t + b)
    }
    if (w < 16 || h < 16 || w > 16384 || h > 16384) return null
    return { w, h }
  } catch {
    return null
  }
}

function avcSpsCodec(payload: Uint8Array): string | null {
  try {
    for (let i = 0; i + 6 < payload.length; i++) {
      if (payload[i] === 0 && payload[i + 1] === 0 && payload[i + 2] === 1) {
        const nal = payload[i + 3] & 0x1f
        if (nal === 7 && i + 6 < payload.length) {
          const p = payload[i + 4].toString(16).padStart(2, '0')
          const c = payload[i + 5].toString(16).padStart(2, '0')
          const l = payload[i + 6].toString(16).padStart(2, '0')
          return `avc1.${p}${c}${l}`
        }
        i += 2
      }
    }
  } catch { /* */ }
  return null
}

export function detectCodecSpec(codecId: number, payload: Uint8Array, isKey: boolean): CodecSpec | null {
  if (codecId === 1) {
    // VP9 uncompressed header byte 0: [frame_marker:2=0b10][profile_low:1][profile_high:1]...
    if (isKey && payload.length > 0 && (payload[0] & 0xC0) === 0x80) {
      const profile = ((payload[0] >> 5) & 1) | (((payload[0] >> 4) & 1) << 1)
      if (profile === 1) return { name: 'VP9 4:4:4', codec: 'vp09.01.41.08', is444: true }
      if (profile === 2) return { name: 'VP9 10bit', codec: 'vp09.02.41.10' }
      if (profile === 3) return { name: 'VP9 4:4:4 10bit', codec: 'vp09.03.41.10', is444: true }
    }
    return { name: 'VP9', codec: 'vp09.00.41.08' }
  }
  if (codecId === 2) return { name: 'VP8', codec: 'vp8' }
  if (codecId === 3) return { name: 'H.264', codec: (isKey ? avcSpsCodec(payload) : null) || 'avc1.640033' }
  if (codecId === 4) return { name: 'AV1', codec: 'av01.0.08M.08' }
  if (codecId === 5) return { name: 'H.265', codec: H265_CODEC }
  return null
}
