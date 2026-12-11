package cn.zuicat.majing.ui.viewmodel

import android.content.SharedPreferences
import android.os.SystemClock
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import cn.zuicat.majing.core.AccountClient
import cn.zuicat.majing.core.DeviceIdentity
import cn.zuicat.majing.data.repository.HostRepository
import cn.zuicat.majing.data.repository.SettingsRepositoryImpl
import cn.zuicat.majing.ui.screen.settings.SettingsUiState
import cn.zuicat.majing.ui.theme.ColorMode
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

class SettingsViewModel : ViewModel() {

    private val repo = SettingsRepositoryImpl()

    private val _uiState = MutableStateFlow(readPrefs(SettingsUiState()))
    val uiState: StateFlow<SettingsUiState> = _uiState.asStateFlow()

    private val _pendingLogin = MutableStateFlow<PendingAccountLogin?>(null)
    val pendingLogin = _pendingLogin.asStateFlow()

    private val _toast = MutableStateFlow("")
    val toast: StateFlow<String> = _toast.asStateFlow()

    private var pollJob: Job? = null

    data class PendingAccountLogin(val userCode: String, val verificationUrl: String)

    private val listener = SharedPreferences.OnSharedPreferenceChangeListener { _, _ ->
        _uiState.update { readPrefs(it) }
    }

    init {
        repo.prefs.registerOnSharedPreferenceChangeListener(listener)
        refreshDynamic()
    }

    fun clearToast() {
        _toast.value = ""
    }

    fun refreshDynamic() {
        viewModelScope.launch {
            val did = runCatching { DeviceIdentity.getDeviceId() }.getOrDefault("")
            val syncSt = HostRepository.syncStatus()
            _uiState.update {
                it.copy(
                    deviceId = did,
                    syncEnabled = syncSt.enabled,
                    syncLastOk = syncSt.lastOk,
                )
            }
            val acc = AccountClient.status()
            _uiState.update {
                it.copy(
                    accountBound = acc.bound,
                    accountName = acc.name,
                    accountUsername = acc.username,
                    accountAvatar = acc.avatar,
                    accountOffline = acc.offline,
                )
            }
            if (acc.bound && !acc.offline) {
                AccountClient.detail().onSuccess { d ->
                    _uiState.update {
                        it.copy(
                            accountName = d.name,
                            accountUsername = d.username,
                            accountAvatar = d.avatar,
                            accountBio = d.bio,
                            accountEmail = d.email,
                            accountEmailVerified = d.emailVerified,
                        )
                    }
                }
            }
        }
    }

    fun startAccountLogin(onOpenUrl: (String) -> Unit) {
        if (pollJob?.isActive == true) return
        pollJob = viewModelScope.launch {
            val res = AccountClient.startLogin()
            if (res.isFailure) {
                _toast.value = res.exceptionOrNull()?.message ?: "无法发起授权登录"
                return@launch
            }
            val start = res.getOrThrow()
            _pendingLogin.value = PendingAccountLogin(start.userCode, start.verificationUrl)
            onOpenUrl(start.verificationUrl)
            val deadline = SystemClock.elapsedRealtime() + start.expiresIn * 1000L
            while (isActive) {
                delay(2500)
                if (SystemClock.elapsedRealtime() >= deadline) break
                val message = when (val result = AccountClient.pollLogin(start.deviceCode)) {
                    AccountClient.PollResult.Pending -> continue
                    is AccountClient.PollResult.Ok -> {
                        refreshDynamic()
                        "登录成功：${result.profile.name}"
                    }
                    AccountClient.PollResult.Denied -> "已拒绝本次授权"
                    AccountClient.PollResult.Expired -> "授权请求已过期，请重试"
                    is AccountClient.PollResult.Error -> result.message
                }
                _pendingLogin.value = null
                _toast.value = message
                return@launch
            }
            _pendingLogin.value = null
            _toast.value = "授权请求已过期，请重试"
        }
    }

    fun cancelAccountLogin() {
        pollJob?.cancel()
        pollJob = null
        _pendingLogin.value = null
    }

    fun unbindAccount() {
        viewModelScope.launch {
            AccountClient.unbind()
            _toast.value = "已解除码境账号绑定"
            refreshDynamic()
        }
    }

    fun enableHostSync(password: String) {
        viewModelScope.launch {
            _uiState.update { it.copy(syncBusy = true, syncMessage = "") }
            val res = HostRepository.enableSync(password)
            val syncSt = HostRepository.syncStatus()
            _uiState.update {
                it.copy(
                    syncBusy = false,
                    syncEnabled = syncSt.enabled,
                    syncLastOk = syncSt.lastOk,
                    syncMessage = res.getOrElse { e -> e.message ?: "同步失败" },
                )
            }
            _toast.value = res.getOrElse { e -> e.message ?: "同步失败" }
        }
    }

    fun syncHostsNow() {
        viewModelScope.launch {
            _uiState.update { it.copy(syncBusy = true) }
            val res = HostRepository.syncNow()
            val syncSt = HostRepository.syncStatus()
            _uiState.update {
                it.copy(
                    syncBusy = false,
                    syncEnabled = syncSt.enabled,
                    syncLastOk = syncSt.lastOk,
                    syncMessage = res.getOrElse { e -> e.message ?: "同步失败" },
                )
            }
            _toast.value = res.getOrElse { e -> e.message ?: "同步失败" }
        }
    }

    fun disableHostSync() {
        viewModelScope.launch {
            _uiState.update { it.copy(syncBusy = true) }
            val result = HostRepository.disableSync()
            val sync = HostRepository.syncStatus()
            val message = result.fold(
                onSuccess = { "已关闭本机云同步" },
                onFailure = { it.message ?: "无法关闭本机云同步" },
            )
            _uiState.update {
                it.copy(syncBusy = false, syncEnabled = sync.enabled, syncLastOk = sync.lastOk, syncMessage = message)
            }
            _toast.value = message
        }
    }

    fun getUniversalPublicKey(): Pair<String, String> {
        val (_, pub) = DeviceIdentity.ensureUniversalSshKey()
        val fp = DeviceIdentity.universalPublicKeyFingerprint()
        return pub to fp
    }

    private fun readPrefs(cur: SettingsUiState): SettingsUiState = cur.copy(
        checkUpdate = repo.checkUpdate,
        themeMode = repo.themeMode,
        miuixMonet = repo.miuixMonet,
        keyColor = repo.keyColor,
        colorStyle = repo.colorStyle,
        colorSpec = repo.colorSpec,
        enablePredictiveBack = repo.enablePredictiveBack,
        enableSwipeDismiss = repo.enableSwipeDismiss,
        pagerInterceptionMode = repo.pagerInterceptionMode,
        enableBlur = repo.enableBlur,
        enableFloatingBottomBar = repo.enableFloatingBottomBar,
        enableFloatingBottomBarBlur = repo.enableFloatingBottomBarBlur,
        enableNavigationBadge = repo.enableNavigationBadge,
        pageScale = repo.pageScale,
        moduleDescriptionMaxLines = repo.moduleDescriptionMaxLines,
        expNotifyLocal = repo.expNotifyLocal,
        logLevel = repo.logLevel,
    )

    fun setCheckUpdate(enabled: Boolean) { repo.checkUpdate = enabled }
    fun setThemeMode(mode: Int) { repo.themeMode = mode }
    fun setMiuixMonet(enabled: Boolean) {
        repo.miuixMonet = enabled
        val cur = ColorMode.fromValue(repo.themeMode)
        repo.themeMode = if (enabled) cur.toMonetMode() else cur.toNonMonetMode()
    }
    fun setKeyColor(color: Int) { repo.keyColor = color }
    fun setColorMode(mode: ColorMode) { repo.themeMode = mode.value }
    fun setColorStyle(style: String) { repo.colorStyle = style }
    fun setColorSpec(spec: String) { repo.colorSpec = spec }
    fun setEnableBlur(enabled: Boolean) { repo.enableBlur = enabled }
    fun setEnableFloatingBottomBar(enabled: Boolean) { repo.enableFloatingBottomBar = enabled }
    fun setEnableFloatingBottomBarBlur(enabled: Boolean) { repo.enableFloatingBottomBarBlur = enabled }
    fun setEnableNavigationBadge(enabled: Boolean) { repo.enableNavigationBadge = enabled }
    fun setEnablePredictiveBack(enabled: Boolean) { repo.enablePredictiveBack = enabled }
    fun setEnableSwipeDismiss(enabled: Boolean) { repo.enableSwipeDismiss = enabled }
    fun setPagerInterceptionMode(mode: Int) { repo.pagerInterceptionMode = mode }
    fun setPageScale(scale: Float) { repo.pageScale = scale }
    fun setModuleDescriptionMaxLines(lines: Int) { repo.moduleDescriptionMaxLines = lines }
    fun setExpNotifyLocal(enabled: Boolean) { repo.expNotifyLocal = enabled }
    fun setLogLevel(level: String) { repo.logLevel = level }

    override fun onCleared() {
        pollJob?.cancel()
        repo.prefs.unregisterOnSharedPreferenceChangeListener(listener)
        super.onCleared()
    }
}
