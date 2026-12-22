// 工作区里几处都要用到的小状态：当前选中的主机、每台主机打开的文件夹。只在内存里。
export const WS: { host: string; roots: Record<string, string> } = { host: '', roots: {} }
/** 从别处（快速跳转）要求主机页做的事 */
export type Goto = { alias: string; path?: string; line?: number; term?: boolean; desktop?: boolean; vscode?: boolean }
export const joinPath = (a: string, b: string) => (a.endsWith('/') ? a + b : a + '/' + b)
