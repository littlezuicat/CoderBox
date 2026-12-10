package cn.zuicat.majing.ui.viewmodel

import android.content.SharedPreferences
import androidx.lifecycle.ViewModel
import cn.zuicat.majing.data.repository.SettingsRepositoryImpl
import cn.zuicat.majing.ui.UiMode
import cn.zuicat.majing.ui.screen.settings.SettingsUiState
import cn.zuicat.majing.ui.theme.ColorMode
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

class SettingsViewModel : ViewModel() {

    private val repo = SettingsRepositoryImpl()

    private val _uiState = MutableStateFlow(readPrefs(SettingsUiState()))
    val uiState: StateFlow<SettingsUiState> = _uiState.asStateFlow()

    private val listener = SharedPreferences.OnSharedPreferenceChangeListener { _, _ ->
        _uiState.update { readPrefs(it) }
    }

    init {
        repo.prefs.registerOnSharedPreferenceChangeListener(listener)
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

    fun setUiMode(mode: UiMode) {
        repo.uiMode = mode.value
    }

    fun setCheckUpdate(enabled: Boolean) {
        repo.checkUpdate = enabled
    }

    fun setThemeMode(mode: Int) {
        repo.themeMode = mode
    }

    fun setMiuixMonet(enabled: Boolean) {
        repo.miuixMonet = enabled
        val cur = ColorMode.fromValue(repo.themeMode)
        repo.themeMode = if (enabled) cur.toMonetMode() else cur.toNonMonetMode()
    }

    fun setKeyColor(color: Int) {
        repo.keyColor = color
    }

    fun setColorMode(mode: ColorMode) {
        repo.themeMode = mode.value
    }

    fun setColorStyle(style: String) {
        repo.colorStyle = style
    }

    fun setColorSpec(spec: String) {
        repo.colorSpec = spec
    }

    fun setEnableBlur(enabled: Boolean) {
        repo.enableBlur = enabled
    }

    fun setEnableFloatingBottomBar(enabled: Boolean) {
        repo.enableFloatingBottomBar = enabled
    }

    fun setEnableFloatingBottomBarBlur(enabled: Boolean) {
        repo.enableFloatingBottomBarBlur = enabled
    }

    fun setEnableNavigationBadge(enabled: Boolean) {
        repo.enableNavigationBadge = enabled
    }

    fun setEnablePredictiveBack(enabled: Boolean) {
        repo.enablePredictiveBack = enabled
    }

    fun setEnableSwipeDismiss(enabled: Boolean) {
        repo.enableSwipeDismiss = enabled
    }

    fun setPagerInterceptionMode(mode: Int) {
        repo.pagerInterceptionMode = mode
    }

    fun setPageScale(scale: Float) {
        repo.pageScale = scale
    }

    fun setModuleDescriptionMaxLines(lines: Int) {
        repo.moduleDescriptionMaxLines = lines
    }

    fun setExpNotifyLocal(enabled: Boolean) {
        repo.expNotifyLocal = enabled
    }

    fun setLogLevel(level: String) {
        repo.logLevel = level
    }

    fun updateDynamicState(transform: (SettingsUiState) -> SettingsUiState) {
        _uiState.update(transform)
    }

    override fun onCleared() {
        repo.prefs.unregisterOnSharedPreferenceChangeListener(listener)
        super.onCleared()
    }
}
