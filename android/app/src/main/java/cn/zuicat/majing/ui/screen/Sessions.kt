package cn.zuicat.majing.ui.screen

/** 每台主机的文件夹位置和终端：退出主机页也留着，回来还在。终端最多留 3 个，再开就关掉最早的。 */
object Sessions {
    private val files = mutableMapOf<String, FilesState>()
    private val terminals = linkedMapOf<String, TerminalSession>()

    fun files(alias: String) = files.getOrPut(alias) { FilesState(alias) }

    fun terminal(alias: String): TerminalSession {
        val t = terminals.remove(alias) ?: TerminalSession(alias)
        terminals[alias] = t
        while (terminals.size > 3) terminals.remove(terminals.keys.first())?.close()
        return t
    }

    fun close(alias: String) {
        files.remove(alias)
        terminals.remove(alias)?.close()
    }
}
