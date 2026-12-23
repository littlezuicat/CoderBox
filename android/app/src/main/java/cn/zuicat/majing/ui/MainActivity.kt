package cn.zuicat.majing.ui

import android.graphics.Color
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import cn.zuicat.majing.core.AccountClient
import cn.zuicat.majing.core.HostMonitor
import cn.zuicat.majing.core.SshManager
import cn.zuicat.majing.core.UpdateChecker
import cn.zuicat.majing.data.repository.HostRepository
import cn.zuicat.majing.data.repository.Settings
import cn.zuicat.majing.ui.component.Notice
import cn.zuicat.majing.ui.component.NoticeHost
import cn.zuicat.majing.ui.component.miuix.GlassMenuHost
import cn.zuicat.majing.ui.navigation3.LocalNavigator
import cn.zuicat.majing.ui.navigation3.Route
import cn.zuicat.majing.ui.navigation3.rememberNavigator
import cn.zuicat.majing.ui.screen.AccountScreen
import cn.zuicat.majing.ui.screen.FileScreen
import cn.zuicat.majing.ui.screen.HomeScreen
import cn.zuicat.majing.ui.screen.HostScreen
import cn.zuicat.majing.ui.screen.SettingsScreen
import cn.zuicat.majing.ui.theme.MajingTheme
import cn.zuicat.majing.ui.theme.isDark
import cn.zuicat.majing.ui.util.LocalPageBackdrop
import cn.zuicat.majing.ui.util.rememberBlurBackdrop
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import top.yukonga.miuix.kmp.basic.Scaffold
import top.yukonga.miuix.kmp.blur.layerBackdrop
import top.yukonga.miuix.kmp.nav.core.NavDisplay
import top.yukonga.miuix.kmp.nav.core.NavDisplayEffects
import top.yukonga.miuix.kmp.nav.core.rememberNavSystemCornerRadius
import top.yukonga.miuix.kmp.nav.transition.NavSwipeDirection

class MainActivity : ComponentActivity() {
    private companion object {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        var closing: Job? = null
    }

    private var drawn = false

    override fun onCreate(savedInstanceState: Bundle?) {
        installSplashScreen().setKeepOnScreenCondition { !drawn }
        super.onCreate(savedInstanceState)
        HostRepository.ensureLoaded()

        // 只在软件开着的时候查主机、同步、看有没有新版本
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                closing?.cancel()
                launch { HostMonitor.run() }
                launch { AccountClient.refresh() }
                launch { HostRepository.runAutoSync { Notice.good("${it.from} 分享了 ${it.names.joinToString("、")}") } }
                launch { UpdateChecker.run() }
            }
        }

        setContent {
            val mode by Settings.theme.collectAsStateWithLifecycle()
            val dark = isDark(mode)
            DisposableEffect(dark) {
                val style = SystemBarStyle.auto(Color.TRANSPARENT, Color.TRANSPARENT) { dark }
                enableEdgeToEdge(statusBarStyle = style, navigationBarStyle = style)
                window.isNavigationBarContrastEnforced = false
                onDispose { }
            }
            val nav = rememberNavigator(Route.Home)
            CompositionLocalProvider(LocalNavigator provides nav) {
                MajingTheme(dark) {
                    val backdrop = rememberBlurBackdrop(true)
                    Scaffold {
                        CompositionLocalProvider(LocalPageBackdrop provides backdrop) {
                            GlassMenuHost {
                                Box(Modifier.fillMaxSize().then(if (backdrop != null) Modifier.layerBackdrop(backdrop) else Modifier)) {
                                    NavDisplay(
                                        backStack = nav.backStack,
                                        effects = NavDisplayEffects(cornerClipRadius = rememberNavSystemCornerRadius()),
                                        onBack = { nav.pop() },
                                    ) {
                                        entry<Route.Home>(swipeDismiss = NavSwipeDirection.None) { HomeScreen() }
                                        entry<Route.Host>(swipeDismiss = NavSwipeDirection.None) { HostScreen(it.alias) }
                                        entry<Route.File>(swipeDismiss = NavSwipeDirection.None) { FileScreen(it.alias, it.path) }
                                        entry<Route.Settings>(swipeDismiss = NavSwipeDirection.LeftToRight) { SettingsScreen() }
                                        entry<Route.Account>(swipeDismiss = NavSwipeDirection.LeftToRight) { AccountScreen() }
                                    }
                                }
                            }
                            Box(Modifier.fillMaxSize()) { NoticeHost() }
                        }
                    }
                    LaunchedEffect(Unit) { HostMonitor.focus.value = null }
                    SideEffect { drawn = true }
                }
            }
        }
    }

    override fun onStop() {
        super.onStop()
        // 切出去一会儿就断开查状态的连接；正在传文件就等它传完
        closing = scope.launch {
            delay(120_000)
            while (SshManager.transferring) delay(5_000)
            SshManager.dropAll()
        }
    }
}
