package cn.zuicat.majing.ui.viewmodel

import android.content.SharedPreferences
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import cn.zuicat.majing.core.AccountClient
import cn.zuicat.majing.core.DeviceIdentity
import cn.zuicat.majing.data.repository.HostRepository
import cn.zuicat.majing.data.repository.SettingsRepositoryImpl
import cn.zuicat.majing.ui.UiMode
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

    private val _loginWaitCode = MutableStateFlow<String?>(null)
    val loginWaitCode: StateFlow<String?> = _loginWaitCode.asStateFlow()

    private val _toast = MutableStateFlow("")
    val toast: StateFlow<String> = _toast.asStateFlow()

    private var pollJob: Job? = null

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
        pollJob?.cancel()
        viewModelScope.launch {
            val res = AccountClient.startLogin()
            if (res.isFailure) {
                _toast.value = res.exceptionOrNull()?.message ?: "无法发起授权登录"
                return@launch
            }
            val start = res.getOrThrow()
            _loginWaitCode.value = start.userCode
            onOpenUrl(start.verificationUrl)
            pollJob = viewModelScope.launch {
                val deadline = System.currentTimeMillis() + start.expiresIn * 1000L
                while (isActive && System.currentTimeMillis() < deadline) {
                    delay(2500)
                    when (val p = AccountClient.pollLogin(start.deviceCode)) {
                        AccountClient.PollResult.Pending -> Unit
                        is AccountClient.PollResult.Ok -> {
                            _loginWaitCode.value = null
                            _toast.value = "登录成功：${p.profile.name}"
                            refreshDynamic()
                            return@launch
                        }
                        AccountClient.PollResult.Denied -> {
                            _loginWaitCode.value = null
                            _toast.value = "你拒绝了本次授权"
                            return@launch
                        }
                        AccountClient.PollResult.Expired -> {
                            _loginWaitCode.value = null
                            _toast.value = "授权请求已过期，请重试"
                            return@launch
                        }
                        is AccountClient.PollResult.Error -> {
                            _loginWaitCode.value = null
                            _toast.value = p.message
                            return@launch
                        }
                    }
                }
                _loginWaitCode.value = null
            }
        }
    }

    fun cancelAccountLogin() {
        pollJob?.cancel()
        pollJob = null
        _loginWaitCode.value = null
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
        HostRepository.disableSync()
        _uiState.update { it.copy(syncEnabled = false, syncLastOk = 0L, syncMessage = "已关闭本机云同步") }
        _toast.value = "已关闭本机云同步"
    }

    fun getUniversalPublicKey(): Pair<String, String> {
        val (_, pub) = DeviceIdentity.ensureUniversalSshKey()
        val fp = DeviceIdentity.universalPublicKeyFingerprint()
        return pub to fp
    }

    private fun readPrefs(cur: SettingsUiState): SettingsUiState = cur.copy(
        uiMode = repo.uiMode,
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

    fun setUiMode(mode: UiMode) { repo.uiMode = mode.value }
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
