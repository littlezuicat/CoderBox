package cn.zuicat.majing.ui.viewmodel

import android.content.Context
import android.net.Uri
import android.os.Environment
import android.provider.OpenableColumns
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import cn.zuicat.majing.core.SshManager
import cn.zuicat.majing.data.model.SftpEntry
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.File

data class SftpUiState(
    val alias: String = "",
    val currentPath: String = "",
    val entries: List<SftpEntry> = emptyList(),
    val loading: Boolean = false,
    val error: String = "",
    val previewTitle: String = "",
    val previewContent: String? = null,
    val toastMessage: String = "",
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

    fun download(entry: SftpEntry) {
        viewModelScope.launch {
            _uiState.update { it.copy(loading = true) }
            val dlDir = File(
                Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS),
                "MajingToolbox"
            )
            val dst = File(dlDir, entry.name)
            val res = SshManager.sftpDownload(_uiState.value.alias, entry.path, dst)
            _uiState.update {
                it.copy(
                    loading = false,
                    toastMessage = if (res.isSuccess) "已下载到 Downloads/MajingToolbox/${entry.name}" else "下载失败：${res.exceptionOrNull()?.message}"
                )
            }
        }
    }

    fun uploadUri(context: Context, uri: Uri) {
        viewModelScope.launch(Dispatchers.IO) {
            _uiState.update { it.copy(loading = true) }
            val name = runCatching {
                context.contentResolver.query(uri, null, null, null, null)?.use { c ->
                    val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    if (c.moveToFirst() && idx >= 0) c.getString(idx) else null
                }
            }.getOrNull() ?: "upload_${System.currentTimeMillis()}"
            val cur = _uiState.value.currentPath.trimEnd('/')
            val remote = if (cur.isEmpty()) "/$name" else "$cur/$name"
            val res = runCatching {
                context.contentResolver.openInputStream(uri)?.use { ins ->
                    SshManager.sftpUpload(_uiState.value.alias, ins, remote).getOrThrow()
                } ?: throw IllegalStateException("无法打开所选文件")
            }
            if (res.isSuccess) {
                _uiState.update { it.copy(toastMessage = "已上传 $name") }
                load(_uiState.value.alias, _uiState.value.currentPath)
            } else {
                _uiState.update { it.copy(loading = false, toastMessage = "上传失败：${res.exceptionOrNull()?.message}") }
            }
        }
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
