// 分享主机用到的纯判断：认分享码、挑出能分享的主机（tests/web.test.mjs 会测）
import type { Host } from './shared'

export const isHostCode = (v: string) => /^(?=.*[A-Z])(?=.*[2-9])[A-HJ-NP-Z2-9]{6}$/i.test(v.trim())

// 别的输入框里粘贴时只认全大写的（复制出来就是大写），免得 gpu622 这样的主机名被当成分享码
export const isPastedCode = (v: string) => isHostCode(v) && v === v.toUpperCase()

/** 从粘贴的内容里找分享码：中间带空格或横线、夹在一句话里都认；认不出或不止一个就返回空。 */
export function findHostCode(text: string) {
  const whole = text.replace(/[\s-]/g, '')
  if (isHostCode(whole)) return whole.toUpperCase()
  // 不用后行断言：旧版 macOS 的 WebKit 不认，整个界面都会打不开
  const found = new Set([...text.matchAll(/(?:^|[^A-Z0-9])([A-Z0-9]{3})[\s-]?([A-Z0-9]{3})(?![A-Z0-9])/gi)].map(m => (m[1] + m[2]).toUpperCase()).filter(isHostCode))
  return found.size === 1 ? [...found][0] : ''
}

/** 发给局域网设备后，对方那边的结果，一句话。 */
export function pushResult(r: { saved?: string[]; updated?: string[]; same?: string[]; failed?: number }) {
  const n = (l?: string[]) => l?.length || 0
  const parts = [n(r.saved) && `新增 ${n(r.saved)} 台`, n(r.updated) && `更新 ${n(r.updated)} 台`, r.failed && `${r.failed} 台没存上`].filter(Boolean)
  return parts.join('，') || (n(r.same) ? '对方已有' : '已发送')
}

const hops = (via?: string) => (via || '').split(',').map(p => p.trim().replace(/^.*@/, '').split(':')[0].toLowerCase()).filter(x => x && x !== 'none')

/** 选中的主机分成能分享的和不能分享的（附原因）。跳板的判断与 hosttransfer._targets 一致：多选整条链时只发末端目标。 */
export function pickShare(hosts: Host[], aliases: string[], isDevice: (h: Host) => boolean) {
  const index = new Map(hosts.map(h => [h.alias.toLowerCase(), h]))
  const jumps = new Set<string>()
  const pending = aliases.map(n => n.toLowerCase())
  const seen = new Set<string>()
  while (pending.length) {
    const name = pending.pop()!
    const h = index.get(name)
    if (!h || seen.has(name)) continue
    seen.add(name)
    for (const hop of [h.jump, ...(h.addrs || []).map(a => a.via)].flatMap(hops)) { jumps.add(hop); pending.push(hop) }
  }
  const send: Host[] = [], skip: { host: Host; why: string }[] = []
  for (const h of hosts.filter(x => aliases.includes(x.alias))) {
    const why = h.temp_share || isDevice(h) ? '用设备 ID 连的，不能转分享'
      : jumps.has(h.alias.toLowerCase()) ? '跳板机，不分享'
        : h.addrs?.some(a => a.user && a.user !== h.user) ? '各地址的用户不同，不能分享' : ''
    if (why) skip.push({ host: h, why })
    else send.push(h)
  }
  return { send, skip }
}

/** 每个地址都要经跳板才能连：地址自己的设置优先，没有就按主机的。 */
export const needsJump = (h: Host) => (h.addrs?.length ? h.addrs : [{ via: undefined }]).every(a => hops(a.via ?? h.jump).length > 0)
