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
        val hosts = HostRepository.getAll()
        if (hosts.isEmpty()) {
            _uiState.update { it.copy(toastMessage = "请先在「主机」页添加或同步 Linux 服务器") }
            return
        }
        viewModelScope.launch {
            _uiState.update { it.copy(isRefreshing = true) }
            val prevMap = _uiState.value.experiments.associateBy { it.id }
            val scanned = hosts.map { h ->
                async { GpuExpMonitor.scanHostExperiments(h.alias).getOrDefault(emptyList()) }
            }.awaitAll().flatten()

            val scannedIds = scanned.map { it.id }.toSet()
            val merged = mutableListOf<ExperimentRecord>()
            for (rec in scanned) {
                val old = prevMap[rec.id]
                merged.add(rec.copy(subscribed = old?.subscribed ?: false, mailState = old?.mailState.orEmpty()))
            }
            // Mark previously running experiments that disappeared as finished
            val now = System.currentTimeMillis() / 1000L
            for ((id, old) in prevMap) {
                if (id !in scannedIds) {
                    val finishedRec = if (old.status == "running") {
                        old.copy(status = "done", endTs = now, stage = "已结束")
                    } else old
                    merged.add(finishedRec)
                    if (old.status == "running" && old.subscribed && old.mailState != "sent") {
                        triggerEmailNotification(finishedRec)
                    }
                }
            }
            _uiState.update { it.copy(experiments = merged, isRefreshing = false) }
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
