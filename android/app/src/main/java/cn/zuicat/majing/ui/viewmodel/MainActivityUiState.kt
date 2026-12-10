package cn.zuicat.majing.ui.viewmodel

import androidx.compose.runtime.Immutable
import cn.zuicat.majing.ui.UiMode
import cn.zuicat.majing.ui.theme.AppSettings

object MainPagerConfig {
    const val PAGE_COUNT = 4
}

@Immutable
data class MainActivityUiState(
    val appSettings: AppSettings,
    val pageScale: Float,
    val enableBlur: Boolean,
    val enableFloatingBottomBar: Boolean,
    val enableFloatingBottomBarBlur: Boolean,
    val enableNavigationBadge: Boolean,
    val enableSwipeDismiss: Boolean,
    val pagerInterceptionMode: Int,
    val moduleDescriptionMaxLines: Int = 4,
    val uiMode: UiMode,
)
