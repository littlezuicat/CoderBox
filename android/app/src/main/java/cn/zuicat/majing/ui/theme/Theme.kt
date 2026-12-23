package cn.zuicat.majing.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.remember
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import top.yukonga.miuix.kmp.theme.ColorSchemeMode
import top.yukonga.miuix.kmp.theme.LocalContentColor
import top.yukonga.miuix.kmp.theme.MiuixTheme
import top.yukonga.miuix.kmp.theme.ThemeController

private val LocalDark = staticCompositionLocalOf { false }

@Composable
@ReadOnlyComposable
fun isInDarkTheme(): Boolean = LocalDark.current

/** mode：0 跟随系统，1 浅色，2 深色 */
@Composable
fun isDark(mode: Int): Boolean = mode == 2 || (mode == 0 && isSystemInDarkTheme())

@Composable
fun MajingTheme(dark: Boolean, content: @Composable () -> Unit) {
    val controller = remember(dark) {
        ThemeController(colorSchemeMode = if (dark) ColorSchemeMode.Dark else ColorSchemeMode.Light, isDark = dark)
    }
    MiuixTheme(controller = controller) {
        CompositionLocalProvider(LocalDark provides dark, LocalContentColor provides MiuixTheme.colorScheme.onBackground, content = content)
    }
}

val Good = Color(0xFF34B36A)
val Bad = Color(0xFFE5484D)
val Warm = Color(0xFFF0902F)
