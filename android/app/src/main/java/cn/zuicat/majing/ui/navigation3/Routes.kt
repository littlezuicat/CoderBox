package cn.zuicat.majing.ui.navigation3

import android.os.Parcelable
import kotlinx.parcelize.Parcelize
import kotlinx.serialization.Serializable
import top.yukonga.miuix.kmp.nav.core.NavKey

@Serializable
sealed interface Route : NavKey, Parcelable {
    @Parcelize @Serializable data object Home : Route
    @Parcelize @Serializable data class Host(val alias: String) : Route
    @Parcelize @Serializable data class File(val alias: String, val path: String) : Route
    @Parcelize @Serializable data object Settings : Route
    @Parcelize @Serializable data object Account : Route
}
