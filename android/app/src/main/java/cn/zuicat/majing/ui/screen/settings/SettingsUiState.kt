package cn.zuicat.majing.ui.screen.settings

import androidx.compose.runtime.Immutable
import cn.zuicat.majing.ui.UiMode

@Immutable
data class SettingsUiState(
    val uiMode: String = UiMode.DEFAULT_VALUE,
    val checkUpdate: Boolean = true,
    val themeMode: Int = 0,
    val miuixMonet: Boolean = false,
    val keyColor: Int = 0,
    val colorStyle: String = "TonalSpot",
    val colorSpec: String = "SPEC_2025",
    val enablePredictiveBack: Boolean = false,
    val enableSwipeDismiss: Boolean = true,
    val pagerInterceptionMode: Int = 1,
    val enableBlur: Boolean = true,
    val enableFloatingBottomBar: Boolean = false,
    val enableFloatingBottomBarBlur: Boolean = false,
    val enableNavigationBadge: Boolean = true,
    val pageScale: Float = 1.0f,
    val moduleDescriptionMaxLines: Int = 4,
    val expNotifyLocal: Boolean = true,
    val logLevel: String = "info",
    val deviceId: String = "",
    val accountBound: Boolean = false,
    val accountName: String = "",
    val accountUsername: String = "",
    val accountAvatar: String = "",
    val accountBio: String = "",
    val accountEmail: String = "",
    val accountEmailVerified: Boolean = false,
    val accountOffline: Boolean = false,
    val syncEnabled: Boolean = false,
    val syncLastOk: Long = 0L,
    val syncBusy: Boolean = false,
    val syncMessage: String = "",
)
