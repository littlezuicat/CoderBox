// 这台电脑显示给别人看的名字：头像菜单和设置页共用一份，一处改了另一处跟着变
import { useEffect, useState } from 'react'

import { api, emitLocal } from '../bridge'
import { useEvent } from '../hooks'

export function useMyName(): [string, (name?: string) => void] {
  const [name, setName] = useState('')
  useEffect(() => { api.my_name().then((n: string) => setName(n || '')) }, [])
  useEvent('name:changed', (n: string) => setName(n))
  return [name, (n = '') => { api.my_name_set(n).then((v: string) => emitLocal('name:changed', v)) }]
}
/** 6 位核对码，三位一组好念。 */
export const codeText = (c?: string) => (c || '').replace(/(\d{3})(?=\d)/g, '$1 ')
