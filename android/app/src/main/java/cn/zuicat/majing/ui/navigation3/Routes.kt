package cn.zuicat.majing.ui.navigation3

import android.os.Parcelable
import kotlinx.parcelize.Parcelize
import kotlinx.serialization.Serializable
import top.yukonga.miuix.kmp.nav.core.NavKey

@Serializable
sealed interface Route : NavKey, Parcelable {
    @Parcelize @Serializable data object Main : Route
    @Parcelize @Serializable data class HostDetail(val alias: String) : Route
    @Parcelize @Serializable data class Terminal(val alias: String) : Route
    @Parcelize @Serializable data class Sftp(val alias: String, val initialPath: String = "") : Route
    @Parcelize @Serializable data class ExperimentDetail(val expId: String) : Route
    @Parcelize @Serializable data object Security : Route
    @Parcelize @Serializable data object ColorPalette : Route
    @Parcelize @Serializable data object About : Route
}
