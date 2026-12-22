// 工作区里几处都要用到的小状态：每台主机打开的文件夹。只在内存里。
export const WS: { roots: Record<string, string> } = { roots: {} }
export const joinPath = (a: string, b: string) => (a.endsWith('/') ? a + b : a + '/' + b)
