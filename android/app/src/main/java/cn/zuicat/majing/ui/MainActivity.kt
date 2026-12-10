package cn.zuicat.majing.ui

import android.annotation.SuppressLint
import android.os.Bundle
import android.os.SystemClock
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.displayCutout
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.union
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.PagerDefaults.flingBehavior
import androidx.compose.foundation.pager.PagerDefaults.pageNestedScrollConnection
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.focus.focusRestorer
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.UriHandler
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.constrainWidth
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigationevent.NavigationEventInfo
import androidx.navigationevent.compose.NavigationBackHandler
import androidx.navigationevent.compose.rememberNavigationEventState
import cn.zuicat.majing.majingApp
import cn.zuicat.majing.R
import cn.zuicat.majing.ui.component.bottombar.BottomBar
import cn.zuicat.majing.ui.component.bottombar.MainPagerState
import cn.zuicat.majing.ui.component.bottombar.NavigationBadgeState
import cn.zuicat.majing.ui.component.bottombar.NavigationRailMaterial
import cn.zuicat.majing.ui.component.bottombar.NavigationRailMiuix
import cn.zuicat.majing.ui.component.bottombar.WithMiuixPageRailInsets
import cn.zuicat.majing.ui.component.bottombar.rememberMainPagerState
import cn.zuicat.majing.ui.component.bottombar.rememberMaterialNavigationRailState
import cn.zuicat.majing.ui.component.bottombar.rememberMiuixNavigationRailState
import cn.zuicat.majing.ui.component.bottombar.useNavigationRail
import cn.zuicat.majing.ui.component.dialog.GlassModalFocusHost
import cn.zuicat.majing.ui.component.miuix.GlassMenuHost
import cn.zuicat.majing.ui.component.miuix.GlassSearchRoute
import cn.zuicat.majing.ui.navigation3.LocalNavigator
import cn.zuicat.majing.ui.navigation3.Navigator
import cn.zuicat.majing.ui.navigation3.Route
import cn.zuicat.majing.ui.navigation3.rememberNavigator
import cn.zuicat.majing.ui.screen.about.AboutScreen
import cn.zuicat.majing.ui.screen.colorpalette.ColorPaletteScreen
import cn.zuicat.majing.ui.screen.experiments.ExperimentDetailScreen
import cn.zuicat.majing.ui.screen.experiments.ExperimentPager
import cn.zuicat.majing.ui.screen.hosts.HostDetailScreen
import cn.zuicat.majing.ui.screen.hosts.HostPager
import cn.zuicat.majing.ui.screen.hosts.SftpScreen
import cn.zuicat.majing.ui.screen.hosts.TerminalScreen
import cn.zuicat.majing.ui.screen.settings.SettingPager
import cn.zuicat.majing.ui.screen.tools.SecurityScreen
import cn.zuicat.majing.ui.screen.tools.ToolsPager
import cn.zuicat.majing.ui.theme.LocalColorMode
import cn.zuicat.majing.ui.theme.LocalEnableBlur
import cn.zuicat.majing.ui.theme.LocalEnableFloatingBottomBar
import cn.zuicat.majing.ui.theme.LocalEnableFloatingBottomBarBlur
import cn.zuicat.majing.ui.theme.LocalEnableNavigationBadge
import cn.zuicat.majing.ui.theme.LocalModuleDescriptionMaxLines
import cn.zuicat.majing.ui.theme.MajingTheme
import cn.zuicat.majing.ui.util.LocalPageBackdrop
import cn.zuicat.majing.ui.util.rememberBlurBackdrop
import cn.zuicat.majing.ui.util.rememberContentReady
import cn.zuicat.majing.ui.viewmodel.ExperimentViewModel
import cn.zuicat.majing.ui.viewmodel.MainActivityViewModel
import cn.zuicat.majing.ui.viewmodel.MainPagerConfig
import top.yukonga.miuix.kmp.basic.Scaffold
import top.yukonga.miuix.kmp.blur.layerBackdrop
import top.yukonga.miuix.kmp.blur.rememberLayerBackdrop
import top.yukonga.miuix.kmp.nav.core.NavDisplay
import top.yukonga.miuix.kmp.nav.core.NavDisplayEffects
import top.yukonga.miuix.kmp.nav.core.rememberNavSystemCornerRadius
import top.yukonga.miuix.kmp.nav.transition.NavSwipeDirection
import top.yukonga.miuix.kmp.theme.MiuixTheme
import top.yukonga.miuix.kmp.utils.PagerGestureNestedScrollConnection
import top.yukonga.miuix.kmp.utils.PagerInterceptionMode
import top.yukonga.miuix.kmp.utils.PagerNavigationSpringSpec
import top.yukonga.miuix.kmp.utils.pagerGestureOverride

class MainActivity : ComponentActivity() {

    private var contentReady = false
    private var splashStartedAt = 0L
    private val splashAnimationDurationMs = 350L

    @SuppressLint("UnusedMaterial3ScaffoldPaddingParameter")
    override fun onCreate(savedInstanceState: Bundle?) {
        val splashScreen = installSplashScreen()
        splashStartedAt = SystemClock.uptimeMillis()
        super.onCreate(savedInstanceState)
        splashScreen.setKeepOnScreenCondition {
            !contentReady || SystemClock.uptimeMillis() - splashStartedAt < splashAnimationDurationMs
        }

        setContent {
            val viewModel = viewModel<MainActivityViewModel>()
            val uiState by viewModel.uiState.collectAsStateWithLifecycle()
            val selectedMainPage by viewModel.selectedMainPage.collectAsStateWithLifecycle()
            val appSettings = uiState.appSettings
            val uiMode = uiState.uiMode
            val darkMode = appSettings.colorMode.isDark || (appSettings.colorMode.isSystem && isSystemInDarkTheme())

            DisposableEffect(darkMode) {
                enableEdgeToEdge(
                    statusBarStyle = SystemBarStyle.auto(
                        android.graphics.Color.TRANSPARENT,
                        android.graphics.Color.TRANSPARENT
                    ) { darkMode },
                    navigationBarStyle = SystemBarStyle.auto(
                        android.graphics.Color.TRANSPARENT,
                        android.graphics.Color.TRANSPARENT
                    ) { darkMode },
                )
                window.isNavigationBarContrastEnforced = false
                onDispose { }
            }

            val navigator = rememberNavigator(Route.Main)
            val context = LocalContext.current
            val uriHandler = LocalUriHandler.current
            val systemDensity = LocalDensity.current
            val density = remember(systemDensity, uiState.pageScale) {
                Density(systemDensity.density * uiState.pageScale, systemDensity.fontScale)
            }

            CompositionLocalProvider(
                LocalUriHandler provides object : UriHandler {
                    override fun openUri(uri: String) {
                        try {
                            uriHandler.openUri(uri)
                        } catch (_: Exception) {
                            Toast.makeText(context, R.string.external_link_open_failed, Toast.LENGTH_SHORT).show()
                        }
                    }
                },
                LocalNavigator provides navigator,
                LocalDensity provides density,
                LocalColorMode provides appSettings.colorMode.value,
                LocalEnableBlur provides uiState.enableBlur,
                LocalEnableFloatingBottomBar provides uiState.enableFloatingBottomBar,
                LocalEnableFloatingBottomBarBlur provides uiState.enableFloatingBottomBarBlur,
                LocalEnableNavigationBadge provides uiState.enableNavigationBadge,
                LocalModuleDescriptionMaxLines provides uiState.moduleDescriptionMaxLines,
                LocalUiMode provides uiMode,
            ) {
                MajingTheme(appSettings = appSettings, uiMode = uiMode) {
                    val swipeDismiss = if (uiState.enableSwipeDismiss) {
                        if (LocalLayoutDirection.current == androidx.compose.ui.unit.LayoutDirection.Rtl) {
                            NavSwipeDirection.RightToLeft
                        } else {
                            NavSwipeDirection.LeftToRight
                        }
                    } else {
                        NavSwipeDirection.None
                    }

                    val navDisplay = @Composable {
                        NavDisplay(
                            backStack = navigator.backStack,
                            effects = NavDisplayEffects(cornerClipRadius = rememberNavSystemCornerRadius()),
                            onBack = { navigator.pop() },
                        ) {
                            entry<Route.Main>(swipeDismiss = swipeDismiss) { route ->
                                GlassSearchRoute(active = navigator.current() == route) {
                                    MainScreen(
                                        initialPage = selectedMainPage,
                                        pagerInterceptionMode = uiState.pagerInterceptionMode,
                                        onPageChanged = viewModel::setSelectedMainPage,
                                    )
                                }
                            }
                            entry<Route.HostDetail>(swipeDismiss = swipeDismiss) { key ->
                                HostDetailScreen(alias = key.alias)
                            }
                            entry<Route.Terminal>(swipeDismiss = NavSwipeDirection.None) { key ->
                                TerminalScreen(alias = key.alias)
                            }
                            entry<Route.Sftp>(swipeDismiss = swipeDismiss) { key ->
                                SftpScreen(alias = key.alias, initialPath = key.initialPath)
                            }
                            entry<Route.ExperimentDetail>(swipeDismiss = swipeDismiss) { key ->
                                ExperimentDetailScreen(expId = key.expId)
                            }
                            entry<Route.Security>(swipeDismiss = swipeDismiss) {
                                SecurityScreen()
                            }
                            entry<Route.ColorPalette>(swipeDismiss = swipeDismiss) {
                                ColorPaletteScreen()
                            }
                            entry<Route.About>(swipeDismiss = swipeDismiss) {
                                AboutScreen()
                            }
                        }
                    }

                    when (uiMode) {
                        UiMode.Material -> androidx.compose.material3.Scaffold(
                            containerColor = MaterialTheme.colorScheme.surfaceContainer
                        ) {
                            navDisplay()
                        }

                        UiMode.Miuix -> {
                            val pageBackdrop = rememberBlurBackdrop(uiState.enableBlur)
                            Scaffold {
                                CompositionLocalProvider(LocalPageBackdrop provides pageBackdrop) {
                                    GlassModalFocusHost(activeDestination = navigator.current()) {
                                        GlassMenuHost {
                                            Box(
                                                Modifier.then(
                                                    if (pageBackdrop != null) Modifier.layerBackdrop(pageBackdrop)
                                                    else Modifier
                                                )
                                            ) {
                                                navDisplay()
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                    SideEffect { contentReady = true }
                }
            }
        }
    }
}

val LocalMainPagerState = staticCompositionLocalOf<MainPagerState> {
    error("LocalMainPagerState not provided")
}

@SuppressLint("UnusedMaterial3ScaffoldPaddingParameter")
@Composable
fun MainScreen(
    initialPage: Int = 0,
    pagerInterceptionMode: Int = PagerInterceptionMode.CrossAxis.ordinal,
    onPageChanged: (Int) -> Unit = {},
) {
    val navController = LocalNavigator.current
    val enableBlur = LocalEnableBlur.current
    val enableFloatingBottomBar = LocalEnableFloatingBottomBar.current
    val enableFloatingBottomBarBlur = LocalEnableFloatingBottomBarBlur.current
    val useNavigationRail = useNavigationRail(enableFloatingBottomBar)
    val uiMode = LocalUiMode.current

    val glassRailState = if (useNavigationRail && uiMode == UiMode.Miuix) {
        rememberMiuixNavigationRailState()
    } else null
    val materialRailState = if (useNavigationRail && uiMode == UiMode.Material) {
        rememberMaterialNavigationRailState()
    } else null

    val railAnimating: (() -> Boolean)? = remember(glassRailState, materialRailState) {
        when {
            glassRailState != null -> ({ glassRailState.progress != if (glassRailState.expanded) 1f else 0f })
            materialRailState != null -> ({ materialRailState.isAnimating })
            else -> null
        }
    }

    val pagerState = rememberPagerState(initialPage = initialPage, pageCount = { MainPagerConfig.PAGE_COUNT })
    val mainPagerState = rememberMainPagerState(
        pagerState = pagerState,
        animatePageChanges = { glassRailState?.let { !it.expanded } ?: !useNavigationRail },
    )
    val pagerMode = PagerInterceptionMode.entries.getOrElse(pagerInterceptionMode) {
        PagerInterceptionMode.Native
    }
    val interceptPagerGestures = pagerMode == PagerInterceptionMode.CrossAxis

    val expVm = viewModel<ExperimentViewModel>(viewModelStoreOwner = majingApp)
    val expState by expVm.uiState.collectAsStateWithLifecycle()
    val runningExpCount = remember(expState.experiments) {
        expState.experiments.count { it.status == "running" }
    }
    val navigationBadge = NavigationBadgeState(superuserCount = runningExpCount)
    val surfaceColor = when (uiMode) {
        UiMode.Material -> MaterialTheme.colorScheme.surface
        UiMode.Miuix -> MiuixTheme.colorScheme.surface
    }
    val blurBackdrop = rememberBlurBackdrop(
        uiMode == UiMode.Miuix && enableBlur && !useNavigationRail && !enableFloatingBottomBar
    )
    val backdrop = rememberLayerBackdrop {
        drawRect(surfaceColor)
        drawContent()
    }

    val settledPage = mainPagerState.pagerState.settledPage
    LaunchedEffect(settledPage) { onPageChanged(settledPage) }

    val currentPage = mainPagerState.pagerState.currentPage
    LaunchedEffect(currentPage) { mainPagerState.syncPage() }

    MainScreenBackHandler(mainPagerState, navController)

    CompositionLocalProvider(LocalMainPagerState provides mainPagerState) {
        val contentReady = rememberContentReady()
        val pagerFlingBehavior = flingBehavior(
            state = mainPagerState.pagerState,
            snapAnimationSpec = PagerNavigationSpringSpec,
        )
        val pagerContent = @Composable { bottomInnerPadding: Dp ->
            Box(modifier = if (blurBackdrop != null) Modifier.layerBackdrop(blurBackdrop) else Modifier) {
                HorizontalPager(
                    modifier = Modifier
                        .then(if (uiMode == UiMode.Miuix) Modifier.focusRestorer() else Modifier)
                        .pagerGestureOverride(
                            pagerState = mainPagerState.pagerState,
                            flingBehavior = pagerFlingBehavior,
                            mode = pagerMode,
                            enabled = true,
                        )
                        .then(
                            if (enableFloatingBottomBar && enableFloatingBottomBarBlur) Modifier.layerBackdrop(backdrop)
                            else Modifier
                        ),
                    state = mainPagerState.pagerState,
                    beyondViewportPageCount = if (contentReady) 3 else 0,
                    overscrollEffect = null,
                    userScrollEnabled = !interceptPagerGestures,
                    pageNestedScrollConnection = if (interceptPagerGestures) {
                        PagerGestureNestedScrollConnection
                    } else {
                        pageNestedScrollConnection(
                            state = mainPagerState.pagerState,
                            orientation = androidx.compose.foundation.gestures.Orientation.Horizontal,
                        )
                    },
                    flingBehavior = pagerFlingBehavior,
                ) { page ->
                    val isCurrentPage = page == settledPage
                    MainPagerPage(page, uiMode, railAnimating) {
                        when (page) {
                            0 -> if (contentReady || isCurrentPage) HostPager(navController, bottomInnerPadding, isCurrentPage)
                            1 -> if (contentReady || isCurrentPage) ExperimentPager(navController, bottomInnerPadding, isCurrentPage)
                            2 -> if (contentReady || isCurrentPage) ToolsPager(navController, bottomInnerPadding, isCurrentPage)
                            3 -> if (contentReady || isCurrentPage) SettingPager(navController, bottomInnerPadding, isCurrentPage)
                        }
                    }
                }
            }
        }

        if (useNavigationRail) {
            val startInsets = WindowInsets.systemBars.union(WindowInsets.displayCutout)
                .only(WindowInsetsSides.Start)
            val navBarBottomPadding = WindowInsets.systemBars.asPaddingValues().calculateBottomPadding()

            when (uiMode) {
                UiMode.Material -> androidx.compose.material3.Scaffold(
                    containerColor = MaterialTheme.colorScheme.surfaceContainer
                ) {
                    Row {
                        if (materialRailState != null) {
                            NavigationRailMaterial(navigationBadge, materialRailState)
                        }
                        Box(
                            modifier = Modifier
                                .weight(1f)
                                .consumeWindowInsets(startInsets)
                        ) {
                            pagerContent(navBarBottomPadding)
                        }
                    }
                }

                UiMode.Miuix -> Scaffold(popupHost = {}) { _ ->
                    if (glassRailState != null) {
                        NavigationRailMiuix(navigationBadge, glassRailState) { pagerContent(navBarBottomPadding) }
                    } else {
                        pagerContent(navBarBottomPadding)
                    }
                }
            }
        } else {
            val bottomBar = @Composable {
                Box(modifier = Modifier.fillMaxWidth()) {
                    BottomBar(
                        blurBackdrop = blurBackdrop,
                        backdrop = backdrop,
                        navigationBadge = navigationBadge,
                        modifier = Modifier.align(Alignment.BottomCenter),
                    )
                }
            }

            when (uiMode) {
                UiMode.Material -> androidx.compose.material3.Scaffold(
                    bottomBar = bottomBar,
                    containerColor = MaterialTheme.colorScheme.surfaceContainer
                ) { innerPadding ->
                    pagerContent(innerPadding.calculateBottomPadding())
                }

                UiMode.Miuix -> Scaffold(bottomBar = bottomBar, popupHost = {}) { innerPadding ->
                    pagerContent(innerPadding.calculateBottomPadding())
                }
            }
        }
    }
}

@Composable
private fun MainPagerPage(
    page: Int,
    uiMode: UiMode,
    railAnimating: (() -> Boolean)?,
    content: @Composable () -> Unit,
) {
    if (railAnimating == null) {
        content()
        return
    }
    val pagerState = LocalMainPagerState.current.pagerState
    val freeze = remember(pagerState, page, railAnimating) {
        derivedStateOf {
            kotlin.math.abs(page - pagerState.currentPage - pagerState.currentPageOffsetFraction) >= 1f && railAnimating()
        }
    }
    val shouldFreeze = remember(freeze) { { freeze.value } }
    when (uiMode) {
        UiMode.Miuix -> WithMiuixPageRailInsets(shouldFreeze, content)
        UiMode.Material -> Box(remember(shouldFreeze) { Modifier.keepPageWidthWhileFrozen(shouldFreeze) }) { content() }
    }
}

private fun Modifier.keepPageWidthWhileFrozen(freeze: () -> Boolean): Modifier {
    var lastWidth: Constraints? = null
    return clipToBounds().layout { measurable, constraints ->
        val held = lastWidth
        val used = if (freeze() && held != null) {
            constraints.copy(minWidth = held.minWidth, maxWidth = held.maxWidth)
        } else {
            constraints.also { lastWidth = it }
        }
        val placeable = measurable.measure(used)
        layout(constraints.constrainWidth(placeable.width), placeable.height) {
            placeable.placeRelative(0, 0)
        }
    }
}

@Composable
private fun MainScreenBackHandler(
    mainState: MainPagerState,
    navController: Navigator,
) {
    val isPagerBackHandlerEnabled by remember {
        derivedStateOf {
            navController.current() is Route.Main && navController.backStackSize() == 1 && mainState.selectedPage != 0
        }
    }
    val navEventState = rememberNavigationEventState(NavigationEventInfo.None)
    NavigationBackHandler(
        state = navEventState,
        isBackEnabled = isPagerBackHandlerEnabled,
        onBackCompleted = { mainState.animateToPage(0) }
    )
}
