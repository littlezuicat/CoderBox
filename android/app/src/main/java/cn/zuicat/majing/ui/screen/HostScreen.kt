package cn.zuicat.majing.ui.screen

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.MoreHoriz
import androidx.compose.material.icons.rounded.Speed
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.layout
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import cn.zuicat.majing.core.AccountClient
import cn.zuicat.majing.core.HostMonitor
import cn.zuicat.majing.data.model.HostState
import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.data.repository.HostRepository
import cn.zuicat.majing.ui.component.FloatingBottomBar
import cn.zuicat.majing.ui.component.FloatingBottomBarItem
import cn.zuicat.majing.ui.component.miuix.GlassMenuButton
import cn.zuicat.majing.ui.component.miuix.GlassMenuItem
import cn.zuicat.majing.ui.navigation3.LocalNavigator
import top.yukonga.miuix.kmp.basic.Icon
import top.yukonga.miuix.kmp.basic.Scaffold
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.material.isRuntimeShaderSupported
import top.yukonga.miuix.kmp.blur.layerBackdrop
import top.yukonga.miuix.kmp.blur.rememberLayerBackdrop
import top.yukonga.miuix.kmp.glass.GlassIconButton
import top.yukonga.miuix.kmp.glass.GlassTopAppBar
import top.yukonga.miuix.kmp.theme.MiuixTheme
import androidx.compose.material.icons.automirrored.rounded.ArrowBack

private val tabs = listOf<Pair<String, ImageVector>>("监控" to Icons.Rounded.Speed, "文件" to Icons.Rounded.Folder, "终端" to Icons.Rounded.Terminal)

@Composable
fun BackButton(onClick: () -> Unit) = GlassIconButton(onClick = onClick) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, "返回", Modifier.size(24.dp)) }

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun HostScreen(alias: String) {
    val nav = LocalNavigator.current
    val hosts by HostRepository.hosts.collectAsStateWithLifecycle()
    val states by HostMonitor.states.collectAsStateWithLifecycle()
    val host = hosts.firstOrNull { it.alias == alias }
    LaunchedEffect(host == null) { if (host == null && nav.current() != null) nav.popUntil { it is cn.zuicat.majing.ui.navigation3.Route.Home } }
    DisposableEffect(alias) {
        HostMonitor.focus.value = alias
        // 上次没连上的，点进来就再试一次
        if (HostMonitor.states.value[alias]?.online == false) HostMonitor.refresh(alias)
        onDispose { if (HostMonitor.focus.value == alias) HostMonitor.focus.value = null }
    }
    if (host == null) return
    val state = states[alias] ?: HostState()

    var page by rememberSaveable { mutableIntStateOf(0) }
    var seen by remember { mutableStateOf(setOf(page)) }
    if (page !in seen) seen = seen + page
    var edit by remember { mutableStateOf<SshHost?>(null) }
    var share by remember { mutableStateOf<SshHost?>(null) }
    var login by remember { mutableStateOf(false) }
    var remove by remember { mutableStateOf<String?>(null) }
    val files = remember(alias) { Sessions.files(alias) }

    val surface = MiuixTheme.colorScheme.surface
    val backdrop = rememberLayerBackdrop {
        drawRect(surface)
        drawContent()
    }
    val ime = WindowInsets.isImeVisible
    val navBottom = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding()
    val barSpace = 64.dp + 12.dp + navBottom

    Scaffold(
        popupHost = {},
        topBar = {
            GlassTopAppBar(
                title = host.title, expandable = false, backdrop = backdrop, progressiveBlur = page != 2,
                navigationIcon = { BackButton { nav.pop() } },
                actions = {
                    when (page) {
                        0 -> GlassMenuButton(Icons.Rounded.MoreHoriz, "更多") { dismiss ->
                            if (!host.isShare) GlassMenuItem("分享") { dismiss(); if (AccountClient.loadToken() == null) login = true else share = host }
                            GlassMenuItem("编辑") { dismiss(); edit = host }
                            GlassMenuItem("删除") { dismiss(); remove = "删除 ${host.title}" }
                        }
                        1 -> if (files.path.isNotEmpty()) GlassMenuButton(Icons.Rounded.Add, "新建或上传") { dismiss ->
                            GlassMenuItem("上传文件") { dismiss(); files.ask = FilesState.Ask.Upload }
                            GlassMenuItem("新建文件") { dismiss(); files.ask = FilesState.Ask.NewFile }
                            GlassMenuItem("新建文件夹") { dismiss(); files.ask = FilesState.Ask.NewDir }
                        }
                    }
                },
            )
        },
    ) { inner ->
        Box(Modifier.fillMaxSize()) {
            Box(Modifier.fillMaxSize().layerBackdrop(backdrop)) {
                // 三页都留着：切走再切回来，终端不断、文件夹还在原处
                for (i in tabs.indices) if (i in seen) Box(
                    Modifier.fillMaxSize().layout { m, c -> val p = m.measure(c); layout(p.width, p.height) { if (i == page) p.place(0, 0) } },
                ) {
                    val top = inner.calculateTopPadding()
                    when (i) {
                        0 -> MonitorPage(host, state, PaddingValues(start = 14.dp, end = 14.dp, top = top + 8.dp, bottom = barSpace + 16.dp)) { edit = host }
                        1 -> FilesPage(files, i == page, top, barSpace + 12.dp)
                        2 -> TerminalPage(alias, i == page, Modifier.padding(top = top), if (ime) 0.dp else barSpace + 6.dp)
                    }
                }
            }
            if (!ime) FloatingBottomBar(
                modifier = Modifier.align(Alignment.BottomCenter).padding(bottom = navBottom + 12.dp),
                selectedIndex = page, onSelected = { page = it }, backdrop = backdrop, tabsCount = tabs.size, isBlurEnabled = isRuntimeShaderSupported(),
            ) { activate ->
                tabs.forEachIndexed { i, (name, icon) ->
                    FloatingBottomBarItem(selected = i == page, onClick = { activate(i) }, modifier = Modifier.width(88.dp)) {
                        Icon(icon, null, Modifier.size(23.dp))
                        Text(name, fontSize = 11.5.sp, maxLines = 1)
                    }
                }
            }
        }
    }
    HostDialog(edit) { edit = null }
    ShareDialog(share) { share = null }
    LoginDialog(login) { login = false }
    ConfirmDialog(remove, if (AccountClient.loadToken() != null) "登录了同一个账号的其他设备上也会一起删掉。" else "", "删除", { remove = null }) {
        Sessions.close(alias)
        HostRepository.deleteHost(alias)
    }
}
