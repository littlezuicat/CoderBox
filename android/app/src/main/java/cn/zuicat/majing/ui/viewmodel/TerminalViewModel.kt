package cn.zuicat.majing.ui.viewmodel

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import cn.zuicat.majing.core.SshManager
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.runInterruptible
import kotlinx.coroutines.withContext

data class TerminalUiState(
    val connected: Boolean = false,
    val connecting: Boolean = false,
    val error: String = "",
)

class TerminalViewModel : ViewModel() {
    private val _uiState = MutableStateFlow(TerminalUiState())
    val uiState = _uiState.asStateFlow()
    private var connectionJob: Job? = null
    private var commands: Channel<suspend (SshManager.ShellHandle) -> Unit>? = null
    private var cols = 80
    private var rows = 24

    fun connect(alias: String, display: suspend (ByteArray) -> Unit) {
        if (_uiState.value.connecting) return
        val previous = connectionJob
        val queue = Channel<suspend (SshManager.ShellHandle) -> Unit>(Channel.UNLIMITED)
        commands = queue
        _uiState.value = TerminalUiState(connecting = true)
        connectionJob = viewModelScope.launch {
            var shell: SshManager.ShellHandle? = null
            try {
                previous?.cancelAndJoin()
                val handle = SshManager.openShell(alias, cols, rows).getOrThrow()
                shell = handle
                withContext(Dispatchers.IO) { handle.resize(cols, rows) }
                _uiState.value = TerminalUiState(connected = true)
                coroutineScope {
                    val writer = launch(Dispatchers.IO) {
                        for (command in queue) command(handle)
                    }
                    try {
                        val chunk = ByteArray(8192)
                        while (true) {
                            val count = runInterruptible(Dispatchers.IO) { handle.input.read(chunk) }
                            if (count < 0) break
                            display(chunk.copyOf(count))
                        }
                    } finally {
                        writer.cancel()
                        withContext(NonCancellable + Dispatchers.IO) { handle.close() }
                        shell = null
                    }
                }
                if (commands === queue) _uiState.value = TerminalUiState()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (commands === queue) _uiState.value = TerminalUiState(error = e.message ?: "SSH 连接失败")
            } finally {
                queue.cancel()
                shell?.let { withContext(NonCancellable + Dispatchers.IO) { it.close() } }
            }
        }
    }

    fun send(bytes: ByteArray) {
        if (_uiState.value.connected) commands?.trySend { it.write(bytes) }
    }

    fun resize(columns: Int, lines: Int) {
        cols = columns.coerceIn(2, 512)
        rows = lines.coerceIn(2, 256)
        val width = cols
        val height = rows
        if (_uiState.value.connected) commands?.trySend { it.resize(width, height) }
    }

    fun disconnect() {
        connectionJob?.cancel()
        commands = null
        _uiState.value = TerminalUiState()
    }
}
