package cn.zuicat.majing.ui.viewmodel

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import cn.zuicat.majing.core.AccountClient
import cn.zuicat.majing.core.ExperimentSubscriptions
import cn.zuicat.majing.core.GpuExpMonitor
import cn.zuicat.majing.data.model.ExperimentRecord
import cn.zuicat.majing.data.repository.HostRepository
import cn.zuicat.majing.data.repository.SettingsRepositoryImpl
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class ExperimentUiState(
    val experiments: List<ExperimentRecord> = emptyList(),
    val isRefreshing: Boolean = false,
    val showFinished: Boolean = false,
    val query: String = "",
    val toastMessage: String = "",
)

class ExperimentViewModel : ViewModel() {

    private val _uiState = MutableStateFlow(ExperimentUiState(
        experiments = ExperimentSubscriptions.entries.value.values.map { it.record }
    ))
    val uiState: StateFlow<ExperimentUiState> = _uiState.asStateFlow()

    init {
        ExperimentSubscriptions.schedule()
        viewModelScope.launch {
            ExperimentSubscriptions.entries.collect { entries ->
                _uiState.update { current ->
                    val records = current.experiments.associateBy { it.id }
                        .mapValues { (id, record) -> entries[id]?.record ?: record.copy(subscribed = false) }
                    current.copy(experiments = (records + entries.mapValues { it.value.record }).values.toList())
                }
            }
        }
    }

    fun setShowFinished(show: Boolean) {
        _uiState.update { it.copy(showFinished = show) }
    }

    fun setQuery(q: String) {
        _uiState.update { it.copy(query = q) }
    }

    fun clearToast() {
        _uiState.update { it.copy(toastMessage = "") }
    }

    fun findById(id: String): ExperimentRecord? = _uiState.value.experiments.find { it.id == id }

    fun refreshAll() {
        if (_uiState.value.isRefreshing) return
        val hosts = HostRepository.getAll()
        if (hosts.isEmpty()) {
            _uiState.update { it.copy(toastMessage = "请先在「主机」页添加或同步 Linux 服务器") }
            return
        }
        viewModelScope.launch {
            _uiState.update { it.copy(isRefreshing = true) }
            try {
                val scanStartedAt = System.currentTimeMillis()
                val scans = hosts.map { host ->
                    async { host.alias to GpuExpMonitor.scanHostExperiments(host.alias) }
                }.awaitAll()
                val successful = scans.mapNotNull { (alias, result) ->
                    result.getOrNull()?.let { alias to it }
                }.toMap()
                ExperimentSubscriptions.applyScan(successful, scanStartedAt)
                val scanned = successful.values.flatten()
                val subscriptions = ExperimentSubscriptions.entries.value
                val previous = _uiState.value.experiments.associateBy { it.id }
                val now = System.currentTimeMillis() / 1000L
                val merged = scanned.associateBy { it.id }.toMutableMap()
                for (record in previous.values) {
                    if (record.id in merged) continue
                    merged[record.id] = if (record.status == "running" && record.host in successful) {
                        record.copy(status = "done", endTs = now, stage = "已结束")
                    } else record
                }
                subscriptions.forEach { (id, entry) ->
                    if (entry.record.status == "running" || id !in merged || merged[id]?.status != "running") {
                        merged[id] = entry.record
                    }
                }
                val failed = scans.size - successful.size
                _uiState.update {
                    it.copy(
                        experiments = merged.values.toList(),
                        toastMessage = if (failed > 0) "${failed} 台主机的实验扫描未完成" else it.toastMessage,
                    )
                }
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                _uiState.update { it.copy(toastMessage = error.message ?: "实验刷新失败") }
            } finally {
                _uiState.update { it.copy(isRefreshing = false) }
            }
        }
    }

    fun toggleSubscribe(expId: String) {
        viewModelScope.launch {
            val target = findById(expId) ?: return@launch
            try {
                val message = if (target.subscribed) {
                    ExperimentSubscriptions.unsubscribe(expId)
                    "已取消订阅"
                } else {
                    if (target.status != "running") return@launch
                    val email = AccountClient.detail().getOrNull()?.takeIf { it.emailVerified }?.username
                    val local = SettingsRepositoryImpl().expNotifyLocal && ExperimentSubscriptions.canNotifyLocally()
                    if (email == null && !local) {
                        _uiState.update { it.copy(toastMessage = "请开启本地通知，或登录码境账号并验证邮箱") }
                        return@launch
                    }
                    ExperimentSubscriptions.subscribe(target, email)
                    if (email != null && local) "已订阅本地和邮件提醒"
                    else if (email != null) "已订阅邮件提醒"
                    else "已订阅本地提醒"
                }
                _uiState.update { it.copy(toastMessage = message) }
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                _uiState.update { it.copy(toastMessage = error.message ?: "无法保存实验订阅") }
            }
        }
    }

    fun fetchLog(exp: ExperimentRecord, onResult: (Result<String>) -> Unit) {
        viewModelScope.launch {
            onResult(GpuExpMonitor.fetchLogTail(exp.host, exp.logFile))
        }
    }
}
