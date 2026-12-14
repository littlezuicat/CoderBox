package cn.zuicat.majing.ui.viewmodel

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import cn.zuicat.majing.core.DeviceIdentity
import cn.zuicat.majing.core.GpuExpMonitor
import cn.zuicat.majing.core.RDeskBridge
import cn.zuicat.majing.core.SshManager
import cn.zuicat.majing.data.model.HostRuntimeState
import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.data.repository.HostRepository
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class HostListUiState(
    val deviceId: String = "",
    val hosts: List<SshHost> = emptyList(),
    val runtime: Map<String, HostRuntimeState> = emptyMap(),
    val isProbing: Boolean = false,
    val busyMessage: String = "",
    val toastMessage: String = "",
)

class HostViewModel : ViewModel() {

    private val _uiState = MutableStateFlow(HostListUiState())
    val uiState: StateFlow<HostListUiState> = _uiState.asStateFlow()

    init {
        HostRepository.startAutoSyncLoop()
        HostRepository.triggerAutoSync()
        viewModelScope.launch {
            HostRepository.ensureLoaded()
            val did = runCatching { DeviceIdentity.getDeviceId() }.getOrDefault("")
            _uiState.update { it.copy(deviceId = did) }
            HostRepository.hosts.collect { list ->
                val prevAliases = _uiState.value.hosts.map { it.alias }.toSet()
                _uiState.update { it.copy(hosts = list) }
                // 云同步拉到新增主机时自动探测其在线与 GPU 状态
                list.filter { it.alias !in prevAliases && it.alias !in _uiState.value.runtime }
                    .forEach { h -> launch { probeOneInternal(h) } }
            }
        }
    }

    fun clearToast() {
        _uiState.update { it.copy(toastMessage = "") }
    }

    fun probeAll() {
        viewModelScope.launch {
            _uiState.update { it.copy(isProbing = true) }
            HostRepository.syncAuto()
            val list = HostRepository.getAll()
            list.map { h ->
                async { probeOneInternal(h) }
            }.awaitAll()
            _uiState.update { it.copy(isProbing = false) }
        }
    }

    fun probeOne(alias: String) {
        val h = HostRepository.getByAlias(alias) ?: return
        viewModelScope.launch { probeOneInternal(h) }
    }

    private suspend fun probeOneInternal(h: SshHost) {
        val t0 = System.currentTimeMillis()
        val tel = GpuExpMonitor.sampleHostTelemetry(h.alias)
        val ms = (System.currentTimeMillis() - t0).toInt()
        val st = if (tel.isSuccess) {
            val (sys, gpus) = tel.getOrThrow()
            HostRuntimeState(
                alias = h.alias,
                online = true,
                activeAddr = h.host,
                latencyMs = ms,
                gpus = gpus,
                sysInfo = sys,
                lastCheckedAt = System.currentTimeMillis(),
            )
        } else {
            HostRuntimeState(
                alias = h.alias,
                online = false,
                error = tel.exceptionOrNull()?.message.orEmpty(),
                lastCheckedAt = System.currentTimeMillis(),
            )
        }
        _uiState.update { cur ->
            cur.copy(runtime = cur.runtime + (h.alias to st))
        }
    }

    fun saveHost(host: SshHost, oldAlias: String? = null) {
        HostRepository.saveHost(host, oldAlias)
        _uiState.update { it.copy(toastMessage = "已保存主机 ${host.alias}") }
        probeOne(host.alias)
    }

    fun deleteHost(alias: String) {
        SshManager.dropPool(alias)
        HostRepository.deleteHost(alias)
        _uiState.update { cur ->
            cur.copy(
                runtime = cur.runtime - alias,
                toastMessage = "已删除主机 $alias",
            )
        }
    }

    fun connectShare(
        codeOrUsername: String,
        alias: String,
        password: String,
        openRemoteDesktop: Boolean = false,
        onRemoteReady: (RDeskBridge.RemoteSessionTarget) -> Unit = {},
    ) {
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    busyMessage = if (password.isBlank()) "正在等待对方电脑点击「允许连接」…" else "正在校验密码并连接共享设备…"
                )
            }
            val res = SshManager.connectShare(codeOrUsername, alias, password)
            if (res.isFailure) {
                _uiState.update {
                    it.copy(
                        busyMessage = "",
                        toastMessage = "连接失败：${res.exceptionOrNull()?.message ?: "未知错误"}"
                    )
                }
                return@launch
            }
            val saved = res.getOrThrow()
            if (openRemoteDesktop) {
                _uiState.update { it.copy(busyMessage = "正在唤醒对端远程桌面并探测内网直连…") }
                val rd = RDeskBridge.prepareForHost(saved.alias)
                _uiState.update { it.copy(busyMessage = "") }
                if (rd.isSuccess) {
                    onRemoteReady(rd.getOrThrow())
                } else {
                    _uiState.update { it.copy(toastMessage = "远程桌面启动失败：${rd.exceptionOrNull()?.message}") }
                }
            } else {
                _uiState.update { it.copy(busyMessage = "", toastMessage = "已连接并保存主机 ${saved.alias}") }
                probeOne(saved.alias)
            }
        }
    }

    fun prepareRemoteDesktop(
        alias: String,
        forceRelay: Boolean = false,
        onReady: (RDeskBridge.RemoteSessionTarget) -> Unit,
    ) {
        viewModelScope.launch {
            _uiState.update { it.copy(busyMessage = "正在经 SSH 唤醒 $alias 远程桌面…") }
            val res = RDeskBridge.prepareForHost(alias, forceRelay = forceRelay)
            _uiState.update { it.copy(busyMessage = "") }
            if (res.isSuccess) {
                onReady(res.getOrThrow())
            } else {
                _uiState.update { it.copy(toastMessage = res.exceptionOrNull()?.message ?: "打开远程桌面失败") }
            }
        }
    }
}
