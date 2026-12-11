package cn.zuicat.majing.ui.viewmodel

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import cn.zuicat.majing.core.AccountClient
import cn.zuicat.majing.core.GpuExpMonitor
import cn.zuicat.majing.data.model.ExperimentRecord
import cn.zuicat.majing.data.repository.HostRepository
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

data class ExperimentUiState(
    val experiments: List<ExperimentRecord> = emptyList(),
    val isRefreshing: Boolean = false,
    val showFinished: Boolean = false,
    val query: String = "",
    val toastMessage: String = "",
)

class ExperimentViewModel : ViewModel() {

    private val _uiState = MutableStateFlow(ExperimentUiState())
    val uiState: StateFlow<ExperimentUiState> = _uiState.asStateFlow()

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
                val scans = hosts.map { host ->
                    async { host.alias to GpuExpMonitor.scanHostExperiments(host.alias) }
                }.awaitAll()
                val successful = scans.mapNotNull { (alias, result) ->
                    result.getOrNull()?.let { alias to it }
                }.toMap()
                val scanned = successful.values.flatten()
                val scannedIds = scanned.mapTo(mutableSetOf()) { it.id }
                val previous = _uiState.value.experiments.associateBy { it.id }
                val now = System.currentTimeMillis() / 1000L
                val completed = mutableListOf<ExperimentRecord>()
                val merged = scanned.map { record ->
                    val old = previous[record.id]
                    val subscribed = old?.subscribed ?: false
                    val mailState = old?.mailState.orEmpty().takeIf { old?.status == "running" }.orEmpty()
                    record.copy(subscribed = subscribed, mailState = mailState)
                }.toMutableList()
                for (record in previous.values) {
                    if (record.id in scannedIds) continue
                    if (record.status == "running" && record.host in successful) {
                        val finished = record.copy(status = "done", endTs = now, stage = "已结束")
                        merged.add(finished)
                        if (finished.subscribed && finished.mailState != "sent") completed.add(finished)
                    } else {
                        merged.add(record)
                    }
                }
                val failed = scans.size - successful.size
                _uiState.update {
                    it.copy(
                        experiments = merged,
                        toastMessage = if (failed > 0) "${failed} 台主机的实验扫描未完成" else it.toastMessage,
                    )
                }
                completed.forEach(::triggerEmailNotification)
            } finally {
                _uiState.update { it.copy(isRefreshing = false) }
            }
        }
    }

    fun toggleSubscribe(expId: String) {
        viewModelScope.launch {
            val target = findById(expId) ?: return@launch
            val next = !target.subscribed
            if (next) {
                val detail = AccountClient.detail().getOrNull()
                if (detail == null || !detail.emailVerified) {
                    _uiState.update { it.copy(toastMessage = "订阅邮件提醒需先登录码境账号并验证邮箱") }
                    return@launch
                }
            }
            _uiState.update { cur ->
                cur.copy(
                    experiments = cur.experiments.map { if (it.id == expId) it.copy(subscribed = next) else it },
                    toastMessage = if (next) "已订阅实验结束邮件通知" else "已取消订阅",
                )
            }
        }
    }

    private fun triggerEmailNotification(rec: ExperimentRecord) {
        viewModelScope.launch {
            val metricsObj = JSONObject()
            rec.metrics.forEach { (k, v) -> metricsObj.put(k, v) }
            val payload = JSONObject()
                .put("id", rec.id)
                .put("status", rec.status)
                .put("name", rec.name)
                .put("note", rec.note)
                .put("host", rec.host)
                .put("gpus", JSONArray(rec.gpus))
                .put("start", rec.startTs)
                .put("end", rec.endTs)
                .put("label", rec.progressText)
                .put("metrics", metricsObj)
                .put("error", "")
            val res = AccountClient.notifyExperiment(payload)
            val state = if (res.optBoolean("ok")) "sent" else "failed"
            _uiState.update { cur ->
                cur.copy(experiments = cur.experiments.map { if (it.id == rec.id) it.copy(mailState = state) else it })
            }
        }
    }

    fun fetchLog(exp: ExperimentRecord, onResult: (Result<String>) -> Unit) {
        viewModelScope.launch {
            onResult(GpuExpMonitor.fetchLogTail(exp.host, exp.logFile))
        }
    }
}
