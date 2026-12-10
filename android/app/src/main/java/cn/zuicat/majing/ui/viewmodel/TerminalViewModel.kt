package cn.zuicat.majing.ui.viewmodel

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import cn.zuicat.majing.core.SshManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

data class TerminalUiState(
    val alias: String = "",
    val connected: Boolean = false,
    val connecting: Boolean = false,
    val error: String = "",
    val outputLines: List<String> = emptyList(),
)

/**
 * Interactive SSH PTY terminal ViewModel with ANSI strip/clean display, ring-buffer lines,
 * and quick-key support (Ctrl+C, Ctrl+D, Ctrl+Z, Tab, Esc, Up/Down arrows).
 */
class TerminalViewModel : ViewModel() {
    companion object {
        private val ANSI_CLEAN = Regex("""\x1B(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1B]*(?:\x07|\x1B\\)|[()][AB012])""")
        private const val MAX_LINES = 800
    }

    private val _uiState = MutableStateFlow(TerminalUiState())
    val uiState: StateFlow<TerminalUiState> = _uiState.asStateFlow()

    private var handle: SshManager.ShellHandle? = null
    private var readerJob: Job? = null
    private val lineBuffer = StringBuilder()

    fun connect(alias: String) {
        if (_uiState.value.connecting || (_uiState.value.connected && _uiState.value.alias == alias)) return
        disconnect()
        _uiState.value = TerminalUiState(alias = alias, connecting = true, outputLines = listOf("正在连接 $alias ..."))
        viewModelScope.launch {
            val res = SshManager.openShell(alias, cols = 100, rows = 32)
            if (res.isFailure) {
                _uiState.update {
                    it.copy(
                        connecting = false,
                        connected = false,
                        error = res.exceptionOrNull()?.message ?: "连接失败",
                        outputLines = it.outputLines + "[错误] ${res.exceptionOrNull()?.message ?: "连接失败"}"
                    )
                }
                return@launch
            }
            val sh = res.getOrThrow()
            handle = sh
            _uiState.update { it.copy(connecting = false, connected = true, error = "") }
            startReader(sh)
        }
    }

    private fun startReader(sh: SshManager.ShellHandle) {
        readerJob?.cancel()
        readerJob = viewModelScope.launch(Dispatchers.IO) {
            val buf = ByteArray(4096)
            try {
                while (isActive && sh.isOpen) {
                    val n = sh.input.read(buf)
                    if (n < 0) break
                    if (n > 0) {
                        val chunk = String(buf, 0, n, Charsets.UTF_8)
                        appendOutput(chunk)
                    }
                }
            } catch (_: Exception) {
            } finally {
                _uiState.update {
                    it.copy(
                        connected = false,
                        outputLines = (it.outputLines + "[连接已断开]").takeLast(MAX_LINES)
                    )
                }
            }
        }
    }

    @Synchronized
    private fun appendOutput(chunk: String) {
        val cleaned = ANSI_CLEAN.replace(chunk, "").replace("\r\n", "\n")
        for (ch in cleaned) {
            when (ch) {
                '\r' -> lineBuffer.clear()
                '\b' -> if (lineBuffer.isNotEmpty()) lineBuffer.deleteCharAt(lineBuffer.length - 1)
                '\n' -> {
                    val finished = lineBuffer.toString()
                    lineBuffer.clear()
                    _uiState.update { cur ->
                        cur.copy(outputLines = (cur.outputLines + finished).takeLast(MAX_LINES))
                    }
                }
                else -> if (ch >= ' ' || ch == '\t') lineBuffer.append(ch)
            }
        }
        if (lineBuffer.isNotEmpty()) {
            val partial = lineBuffer.toString()
            _uiState.update { cur ->
                val list = cur.outputLines
                val next = if (list.isNotEmpty() && list.last().startsWith("\u200B")) {
                    list.dropLast(1) + ("\u200B$partial")
                } else {
                    (list + "\u200B$partial").takeLast(MAX_LINES)
                }
                cur.copy(outputLines = next)
            }
        }
    }

    fun sendLine(command: String) {
        sendRaw("$command\n")
    }

    fun sendRaw(raw: String) {
        val sh = handle ?: return
        viewModelScope.launch(Dispatchers.IO) {
            runCatching { sh.write(raw) }
        }
    }

    fun disconnect() {
        readerJob?.cancel()
        readerJob = null
        handle?.close()
        handle = null
        _uiState.update { it.copy(connected = false, connecting = false) }
    }

    override fun onCleared() {
        disconnect()
        super.onCleared()
    }
}
