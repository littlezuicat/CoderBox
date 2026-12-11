package cn.zuicat.majing.ui.viewmodel

import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.OpenableColumns
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import cn.zuicat.majing.core.SshManager
import cn.zuicat.majing.data.model.SftpEntry
import com.jcraft.jsch.ChannelSftp
import com.jcraft.jsch.SftpException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException

data class SftpTransfer(val label: String, val bytes: Long = 0, val total: Long? = null)

data class SftpUiState(
    val alias: String = "",
    val currentPath: String = "",
    val entries: List<SftpEntry> = emptyList(),
    val loading: Boolean = false,
    val error: String = "",
    val previewTitle: String = "",
    val previewContent: String? = null,
    val toastMessage: String = "",
    val transfer: SftpTransfer? = null,
)

class SftpViewModel : ViewModel() {

    private val _uiState = MutableStateFlow(SftpUiState())
    val uiState: StateFlow<SftpUiState> = _uiState.asStateFlow()

    fun clearToast() {
        _uiState.update { it.copy(toastMessage = "") }
    }

    fun closePreview() {
        _uiState.update { it.copy(previewTitle = "", previewContent = null) }
    }

    fun load(alias: String, path: String = "") {
        if (_uiState.value.loading || _uiState.value.transfer != null) return
        viewModelScope.launch {
            _uiState.update { it.copy(alias = alias, loading = true, error = "") }
            val res = SshManager.sftpLs(alias, path)
            if (res.isSuccess) {
                val (resolved, list) = res.getOrThrow()
                _uiState.update { it.copy(currentPath = resolved, entries = list, loading = false) }
            } else {
                _uiState.update { it.copy(loading = false, error = res.exceptionOrNull()?.message ?: "读取目录失败") }
            }
        }
    }

    fun goUp() {
        val cur = _uiState.value.currentPath
        if (cur.isBlank() || cur == "/") return
        val parent = cur.trimEnd('/').substringBeforeLast('/').ifBlank { "/" }
        load(_uiState.value.alias, parent)
    }

    fun previewText(entry: SftpEntry) {
        viewModelScope.launch {
            _uiState.update { it.copy(loading = true) }
            val res = SshManager.sftpReadText(_uiState.value.alias, entry.path)
            if (res.isSuccess) {
                _uiState.update { it.copy(loading = false, previewTitle = entry.name, previewContent = res.getOrThrow()) }
            } else {
                _uiState.update { it.copy(loading = false, toastMessage = "读取失败：${res.exceptionOrNull()?.message}") }
            }
        }
    }

    fun downloadUri(context: Context, uri: Uri, alias: String, remotePath: String) {
        val name = remotePath.substringAfterLast('/')
        transfer("下载", name) {
            val partial = File.createTempFile("sftp-", ".part", context.cacheDir)
            val resolver = context.contentResolver
            var saved = false
            try {
                SshManager.sftpDownload(alias, remotePath, partial, ::updateProgress)
                _uiState.update { it.copy(transfer = SftpTransfer("正在保存 $name")) }
                val destination = resolver.openOutputStream(uri, "wt") ?: throw IOException("无法写入所选位置")
                destination.use { out -> partial.inputStream().use { it.copyTo(out) } }
                saved = true
                name
            } finally {
                partial.delete()
                if (!saved && DocumentsContract.isDocumentUri(context, uri)) {
                    runCatching { DocumentsContract.deleteDocument(resolver, uri) }
                }
            }
        }
    }

    fun uploadUri(context: Context, uri: Uri) {
        val state = _uiState.value
        if (state.currentPath.isBlank()) return
        transfer("上传", "文件", onSuccess = { load(state.alias, state.currentPath) }) {
            val resolver = context.contentResolver
            var total: Long? = null
            val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)
                ?.use { cursor ->
                    if (!cursor.moveToFirst()) return@use null
                    val sizeIndex = cursor.getColumnIndex(OpenableColumns.SIZE)
                    if (sizeIndex >= 0 && !cursor.isNull(sizeIndex)) total = cursor.getLong(sizeIndex).takeIf { it >= 0 }
                    val nameIndex = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    if (nameIndex >= 0) cursor.getString(nameIndex) else null
                }
                ?.takeIf { it.isNotBlank() && it != "." && it != ".." && '/' !in it && '\u0000' !in it }
                ?: "upload_${System.currentTimeMillis()}"
            _uiState.update { it.copy(transfer = SftpTransfer("正在上传 $name", total = total)) }
            SshManager.sftpUpload(
                state.alias,
                { resolver.openInputStream(uri) ?: throw IOException("无法打开所选文件") },
                "${state.currentPath.trimEnd('/')}/$name",
                total,
                ::updateProgress,
            )
            name
        }
    }

    private fun transfer(
        action: String,
        label: String,
        onSuccess: () -> Unit = {},
        work: suspend () -> String,
    ) {
        if (_uiState.value.loading || _uiState.value.transfer != null) return
        _uiState.update { it.copy(transfer = SftpTransfer("正在$action $label")) }
        viewModelScope.launch {
            try {
                val name = withContext(Dispatchers.IO) { work() }
                _uiState.update { it.copy(transfer = null, toastMessage = "已$action $name") }
                onSuccess()
            } catch (e: CancellationException) {
                _uiState.update { it.copy(transfer = null) }
                throw e
            } catch (e: Exception) {
                val message = when {
                    e is SecurityException -> "系统拒绝访问所选文件或目录，请重新选择"
                    e is SftpException && e.id == ChannelSftp.SSH_FX_PERMISSION_DENIED -> "SSH 用户没有远程文件或目录的访问权限"
                    else -> e.message ?: "文件传输出错"
                }
                _uiState.update { it.copy(transfer = null, toastMessage = "${action}失败：$message") }
            }
        }
    }

    private fun updateProgress(bytes: Long, total: Long?) {
        _uiState.update { state -> state.copy(transfer = state.transfer?.copy(bytes = bytes, total = total)) }
    }

    fun mkdir(name: String) {
        val clean = name.trim()
        if (clean.isBlank()) return
        val cur = _uiState.value.currentPath.trimEnd('/')
        val remote = if (cur.isEmpty()) "/$clean" else "$cur/$clean"
        viewModelScope.launch {
            val res = SshManager.sftpMkdir(_uiState.value.alias, remote)
            if (res.isSuccess) load(_uiState.value.alias, _uiState.value.currentPath)
            else _uiState.update { it.copy(toastMessage = "新建目录失败：${res.exceptionOrNull()?.message}") }
        }
    }

    fun deleteEntry(entry: SftpEntry) {
        viewModelScope.launch {
            val res = SshManager.sftpDelete(_uiState.value.alias, entry.path, entry.isDir)
            if (res.isSuccess) {
                _uiState.update { it.copy(toastMessage = "已删除 ${entry.name}") }
                load(_uiState.value.alias, _uiState.value.currentPath)
            } else {
                _uiState.update { it.copy(toastMessage = "删除失败：${res.exceptionOrNull()?.message}") }
            }
        }
    }
}
