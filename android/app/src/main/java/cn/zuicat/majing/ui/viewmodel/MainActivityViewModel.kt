package cn.zuicat.majing.ui.viewmodel

import android.content.SharedPreferences
import androidx.lifecycle.ViewModel
import cn.zuicat.majing.data.repository.SettingsRepositoryImpl
import cn.zuicat.majing.ui.UiMode
import cn.zuicat.majing.ui.theme.ThemeController
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

class MainActivityViewModel : ViewModel() {

    private val repo = SettingsRepositoryImpl()

    private val _uiState = MutableStateFlow(buildState())
    val uiState: StateFlow<MainActivityUiState> = _uiState.asStateFlow()

    private val _selectedMainPage = MutableStateFlow(0)
    val selectedMainPage: StateFlow<Int> = _selectedMainPage.asStateFlow()

    private val listener = SharedPreferences.OnSharedPreferenceChangeListener { _, _ ->
        _uiState.value = buildState()
    }

    init {
        repo.prefs.registerOnSharedPreferenceChangeListener(listener)
    }

    fun setSelectedMainPage(page: Int) {
        if (page in 0 until MainPagerConfig.PAGE_COUNT) {
            _selectedMainPage.value = page
        }
    }

    private fun buildState(): MainActivityUiState {
        return MainActivityUiState(
            appSettings = ThemeController.getAppSettings(repo),
            pageScale = repo.pageScale,
            enableBlur = repo.enableBlur,
            enableFloatingBottomBar = repo.enableFloatingBottomBar,
            enableFloatingBottomBarBlur = repo.enableFloatingBottomBarBlur,
            enableNavigationBadge = repo.enableNavigationBadge,
            enableSwipeDismiss = repo.enableSwipeDismiss,
            pagerInterceptionMode = repo.pagerInterceptionMode,
            moduleDescriptionMaxLines = repo.moduleDescriptionMaxLines,
            uiMode = UiMode.fromValue(repo.uiMode),
        )
    }

    override fun onCleared() {
        repo.prefs.unregisterOnSharedPreferenceChangeListener(listener)
        super.onCleared()
    }
}
