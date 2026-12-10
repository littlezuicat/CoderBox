package cn.zuicat.majing.ui.screen.hosts

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.widget.Toast
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Computer
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.DesktopWindows
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.ScreenShare
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.focusRestorer
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import cn.zuicat.majing.core.SshManager
import cn.zuicat.majing.data.model.HostRuntimeState
import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.majingApp
import cn.zuicat.majing.ui.LocalUiMode
import cn.zuicat.majing.ui.UiMode
import cn.zuicat.majing.ui.component.bottombar.LocalRailCenterObstructionStart
import cn.zuicat.majing.ui.component.bottombar.LocalRailTitleAlpha
import cn.zuicat.majing.ui.component.bottombar.miuixPageHorizontalInsets
import cn.zuicat.majing.ui.component.bottombar.miuixPageTopBarInsets
import cn.zuicat.majing.ui.component.material.ExpressiveScaffold
import cn.zuicat.majing.ui.component.material.TonalCard
import cn.zuicat.majing.ui.component.statustag.StatusTag
import cn.zuicat.majing.ui.navigation3.Navigator
import cn.zuicat.majing.ui.navigation3.Route
import cn.zuicat.majing.ui.remote.RemoteDesktopLauncher
import cn.zuicat.majing.ui.theme.LocalEnableBlur
import cn.zuicat.majing.ui.util.overScrollTopAppBar
import cn.zuicat.majing.ui.util.rememberBlurBackdrop
import cn.zuicat.majing.ui.util.shouldShowSplitPane
import cn.zuicat.majing.ui.viewmodel.HostViewModel
import top.yukonga.miuix.kmp.basic.Card
import top.yukonga.miuix.kmp.basic.MiuixScrollBehavior
import top.yukonga.miuix.kmp.basic.Scaffold
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.blur.layerBackdrop
import top.yukonga.miuix.kmp.glass.GlassIconButton
import top.yukonga.miuix.kmp.glass.GlassTopAppBar
import top.yukonga.miuix.kmp.theme.MiuixTheme
import top.yukonga.miuix.kmp.utils.scrollEndHaptic

@Composable
fun HostPager(
    navigator: Navigator,
    bottomInnerPadding: Dp,
    isCurrentPage: Boolean,
) {
    val context = LocalContext.current
    val vm = viewModel<HostViewModel>(viewModelStoreOwner = majingApp)
    val state by vm.uiState.collectAsStateWithLifecycle()

    var showAddHost by rememberSaveable { mutableStateOf(false) }
    var editingHost by remember { mutableStateOf<SshHost?>(null) }
    var showShareDialog by rememberSaveable { mutableStateOf(false) }

    LaunchedEffect(state.toastMessage) {
        if (state.toastMessage.isNotBlank()) {
            Toast.makeText(context, state.toastMessage, Toast.LENGTH_SHORT).show()
            vm.clearToast()
        }
    }

    val sortedHosts = remember(state.hosts, state.runtime) {
        state.hosts.sortedWith(
            compareByDescending<SshHost> { state.runtime[it.alias]?.online == true }
                .thenByDescending { state.runtime[it.alias]?.totalVramMb ?: 0 }
                .thenBy { it.alias.lowercase() }
        )
    }

    val copyId = {
        if (state.deviceId.isNotBlank()) {
            val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            cm.setPrimaryClip(ClipData.newPlainText("MajingID", state.deviceId))
            Toast.makeText(context, "已复制本机用户 ID：${state.deviceId}", Toast.LENGTH_SHORT).show()
        }
    }

    val onOpenRemote: (SshHost) -> Unit = { h ->
        vm.prepareRemoteDesktop(h.alias) { target ->
            RemoteDesktopLauncher.launch(context, target)
        }
    }

    when (LocalUiMode.current) {
        UiMode.Miuix -> HostPagerMiuix(
            deviceId = state.deviceId,
            hosts = sortedHosts,
            runtime = state.runtime,
            isProbing = state.isProbing,
            bottomInnerPadding = bottomInnerPadding,
            onCopyId = copyId,
            onRefresh = vm::probeAll,
            onAddHost = { editingHost = null; showAddHost = true },
            onShareConnect = { showShareDialog = true },
            onOpenHostShare = { RemoteDesktopLauncher.launchHostShareMode(context) },
            onHostClick = { navigator.push(Route.HostDetail(it.alias)) },
            onOpenTerminal = { navigator.push(Route.Terminal(it.alias)) },
            onOpenSftp = { navigator.push(Route.Sftp(it.alias)) },
            onOpenRemote = onOpenRemote,
        )

        UiMode.Material -> HostPagerMaterial(
            deviceId = state.deviceId,
            hosts = sortedHosts,
            runtime = state.runtime,
            isProbing = state.isProbing,
            bottomInnerPadding = bottomInnerPadding,
            onCopyId = copyId,
            onRefresh = vm::probeAll,
            onAddHost = { editingHost = null; showAddHost = true },
            onShareConnect = { showShareDialog = true },
            onOpenHostShare = { RemoteDesktopLauncher.launchHostShareMode(context) },
            onHostClick = { navigator.push(Route.HostDetail(it.alias)) },
            onOpenTerminal = { navigator.push(Route.Terminal(it.alias)) },
            onOpenSftp = { navigator.push(Route.Sftp(it.alias)) },
            onOpenRemote = onOpenRemote,
        )
    }

    if (state.busyMessage.isNotBlank()) {
        AlertDialog(
            onDismissRequest = {},
            title = { androidx.compose.material3.Text("请稍候") },
            text = {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                    CircularProgressIndicator(modifier = Modifier.size(28.dp), strokeWidth = 3.dp)
                    androidx.compose.material3.Text(state.busyMessage)
                }
            },
            confirmButton = {},
        )
    }

    if (showAddHost) {
        AddEditHostDialog(
            initial = editingHost,
            onDismiss = { showAddHost = false },
            onSave = { host, oldAlias ->
                showAddHost = false
                vm.saveHost(host, oldAlias)
            },
            onShareShortcut = { code, alias ->
                showAddHost = false
                vm.connectShare(code, alias, "", openRemoteDesktop = false)
            }
        )
    }

    if (showShareDialog) {
        ShareConnectDialog(
            onDismiss = { showShareDialog = false },
            onConnectShare = { code, alias, pw, openRd ->
                showShareDialog = false
                vm.connectShare(code, alias, pw, openRemoteDesktop = openRd) { target ->
                    RemoteDesktopLauncher.launch(context, target)
                }
            },
            onDirectRustDesk = { rdId, pw, forceRelay ->
                showShareDialog = false
                RemoteDesktopLauncher.launchDirectId(context, rdId, pw, forceRelay = forceRelay)
            }
        )
    }
}

@Composable
private fun HostPagerMiuix(
    deviceId: String,
    hosts: List<SshHost>,
    runtime: Map<String, HostRuntimeState>,
    isProbing: Boolean,
    bottomInnerPadding: Dp,
    onCopyId: () -> Unit,
    onRefresh: () -> Unit,
    onAddHost: () -> Unit,
    onShareConnect: () -> Unit,
    onOpenHostShare: () -> Unit,
    onHostClick: (SshHost) -> Unit,
    onOpenTerminal: (SshHost) -> Unit,
    onOpenSftp: (SshHost) -> Unit,
    onOpenRemote: (SshHost) -> Unit,
) {
    val scrollBehavior = MiuixScrollBehavior()
    val enableBlur = LocalEnableBlur.current
    val backdrop = rememberBlurBackdrop(enableBlur)
    val cs = MiuixTheme.colorScheme

    Scaffold(
        topBar = {
            GlassTopAppBar(
                expandable = !shouldShowSplitPane(),
                titleAlpha = LocalRailTitleAlpha.current,
                centerObstructionStart = LocalRailCenterObstructionStart.current(),
                contentModifier = Modifier.miuixPageTopBarInsets(),
                defaultWindowInsetsPadding = false,
                backdrop = backdrop,
                progressiveBlur = true,
                title = "码境工具箱",
                actions = {
                    GlassIconButton(onClick = onRefresh) {
                        Icon(Icons.Rounded.Refresh, contentDescription = "刷新", tint = cs.onBackground)
                    }
                    GlassIconButton(onClick = onShareConnect) {
                        Icon(Icons.Rounded.DesktopWindows, contentDescription = "远程连接", tint = cs.onBackground)
                    }
                    GlassIconButton(onClick = onAddHost) {
                        Icon(Icons.Rounded.Add, contentDescription = "添加主机", tint = cs.onBackground)
                    }
                },
                scrollBehavior = scrollBehavior,
            )
        },
        popupHost = {},
        contentWindowInsets = miuixPageHorizontalInsets(),
    ) { innerPadding ->
        Box(modifier = if (backdrop != null) Modifier.layerBackdrop(backdrop) else Modifier) {
            LazyColumn(
                modifier = Modifier
                    .focusRestorer()
                    .fillMaxHeight()
                    .scrollEndHaptic()
                    .overScrollTopAppBar(scrollBehavior)
                    .nestedScroll(scrollBehavior.nestedScrollConnection)
                    .padding(horizontal = 12.dp),
                contentPadding = innerPadding,
                overscrollEffect = null,
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                item {
                    Spacer(Modifier.height(4.dp))
                    // Hero Status Card (KernelSU HomeMiuix style)
                    Card(modifier = Modifier.fillMaxWidth()) {
                        Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.SpaceBetween,
                            ) {
                                Column {
                                    Text("本机用户 ID", fontSize = 13.sp, color = cs.onSurfaceVariantSummary)
                                    Text(
                                        text = deviceId.ifBlank { "生成中…" },
                                        fontSize = 24.sp,
                                        fontWeight = FontWeight.Bold,
                                        fontFamily = FontFamily.Monospace,
                                        color = cs.onSurface,
                                    )
                                }
                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    FilledTonalButton(
                                        onClick = onCopyId,
                                        colors = androidx.compose.material3.ButtonDefaults.filledTonalButtonColors(
                                            containerColor = cs.primary.copy(alpha = 0.12f),
                                            contentColor = cs.primary,
                                        ),
                                    ) {
                                        Icon(Icons.Rounded.ContentCopy, null, Modifier.size(16.dp))
                                        Spacer(Modifier.width(4.dp))
                                        androidx.compose.material3.Text("复制", maxLines = 1)
                                    }
                                }
                            }
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                Button(
                                    onClick = onShareConnect,
                                    modifier = Modifier.weight(1f),
                                    shape = RoundedCornerShape(14.dp),
                                    colors = androidx.compose.material3.ButtonDefaults.buttonColors(
                                        containerColor = cs.primary,
                                        contentColor = cs.onPrimary,
                                    ),
                                ) {
                                    Icon(Icons.Rounded.DesktopWindows, null, Modifier.size(18.dp))
                                    Spacer(Modifier.width(6.dp))
                                    androidx.compose.material3.Text("远程控电脑", maxLines = 1)
                                }
                                FilledTonalButton(
                                    onClick = onOpenHostShare,
                                    modifier = Modifier.weight(1f),
                                    shape = RoundedCornerShape(14.dp),
                                    colors = androidx.compose.material3.ButtonDefaults.filledTonalButtonColors(
                                        containerColor = cs.primary.copy(alpha = 0.12f),
                                        contentColor = cs.primary,
                                    ),
                                ) {
                                    Icon(Icons.Rounded.ScreenShare, null, Modifier.size(18.dp))
                                    Spacer(Modifier.width(6.dp))
                                    androidx.compose.material3.Text("共享屏幕", maxLines = 1)
                                }
                            }
                        }
                    }
                }

                if (isProbing) {
                    item {
                        LinearProgressIndicator(modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(4.dp)))
                    }
                }

                if (hosts.isEmpty()) {
                    item {
                        Card(modifier = Modifier.fillMaxWidth()) {
                            Column(
                                modifier = Modifier.fillMaxWidth().padding(24.dp),
                                horizontalAlignment = Alignment.CenterHorizontally,
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Icon(Icons.Rounded.Computer, null, Modifier.size(40.dp), tint = cs.primary)
                                Text("还没有 SSH 主机", fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = cs.onSurface)
                                Text(
                                    "可点右上角「+」粘贴 ssh 命令添加，或在「设置 → 主机云同步」从电脑端一键拉取全部服务器与密钥。",
                                    fontSize = 13.sp,
                                    color = cs.onSurfaceVariantSummary,
                                )
                            }
                        }
                    }
                } else {
                    items(hosts, key = { it.alias }) { host ->
                        HostCardMiuix(
                            host = host,
                            rt = runtime[host.alias],
                            onClick = { onHostClick(host) },
                            onRemote = { onOpenRemote(host) },
                            onTerminal = { onOpenTerminal(host) },
                            onSftp = { onOpenSftp(host) },
                        )
                    }
                }

                item { Spacer(Modifier.height(bottomInnerPadding + 20.dp)) }
            }
        }
    }
}

@Composable
private fun HostCardMiuix(
    host: SshHost,
    rt: HostRuntimeState?,
    onClick: () -> Unit,
    onRemote: () -> Unit,
    onTerminal: () -> Unit,
    onSftp: () -> Unit,
) {
    val cs = MiuixTheme.colorScheme
    val dotColor = when (rt?.online) {
        true -> Color(0xFF2E7D32)
        false -> Color(0xFFC62828)
        null -> cs.onSurfaceVariantSummary.copy(alpha = 0.45f)
    }

    Card(modifier = Modifier.fillMaxWidth().clickable(onClick = onClick)) {
        Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                Box(Modifier.size(9.dp).clip(CircleShape).background(dotColor))
                Spacer(Modifier.width(8.dp))
                Text(
                    text = host.alias,
                    fontSize = 16.sp,
                    fontWeight = FontWeight.Bold,
                    color = cs.onSurface,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                if (host.isShare) {
                    StatusTag("共享", backgroundColor = cs.primaryContainer, contentColor = cs.onPrimaryContainer)
                    Spacer(Modifier.width(6.dp))
                }
                if (host.proxyJump.isNotBlank()) {
                    StatusTag("跳板:${host.proxyJump}", backgroundColor = cs.secondaryContainer, contentColor = cs.onSecondaryContainer)
                    Spacer(Modifier.width(6.dp))
                }
                if (rt?.online == true && rt.latencyMs >= 0) {
                    Text("${rt.latencyMs}ms", fontSize = 12.sp, color = cs.onSurfaceVariantSummary)
                }
            }

            if (rt != null && rt.gpus.isNotEmpty()) {
                val gpuTitle = if (rt.gpus.size > 1) "${rt.gpus.size}× ${rt.primaryGpuModel}" else rt.primaryGpuModel
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Icon(Icons.Rounded.Memory, null, Modifier.size(14.dp), tint = cs.primary)
                    Text(gpuTitle, fontSize = 12.sp, color = cs.onSurfaceVariantSummary, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                val vramRatio = if (rt.totalVramMb > 0) rt.usedVramMb.toFloat() / rt.totalVramMb else 0f
                val utilRatio = rt.avgGpuUtil / 100f
                DualMetricRow("显存", "${rt.usedVramMb / 1024}G / ${rt.totalVramMb / 1024}G", vramRatio, cs.primary)
                DualMetricRow("GPU", "${rt.avgGpuUtil}%", utilRatio, Color(0xFF00897B))
            } else if (rt?.online == false && rt.error.isNotBlank()) {
                Text(rt.error, fontSize = 12.sp, color = Color(0xFFD32F2F), maxLines = 1, overflow = TextOverflow.Ellipsis)
            } else {
                Text(
                    "${host.user}@${host.host}:${host.port}",
                    fontSize = 12.sp,
                    color = cs.onSurfaceVariantSummary,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth().padding(top = 2.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                FilledTonalButton(onClick = onRemote, modifier = Modifier.weight(1f), shape = RoundedCornerShape(12.dp)) {
                    Icon(Icons.Rounded.DesktopWindows, null, Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    androidx.compose.material3.Text("桌面", fontSize = 12.sp)
                }
                FilledTonalButton(onClick = onTerminal, modifier = Modifier.weight(1f), shape = RoundedCornerShape(12.dp)) {
                    Icon(Icons.Rounded.Terminal, null, Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    androidx.compose.material3.Text("终端", fontSize = 12.sp)
                }
                FilledTonalButton(onClick = onSftp, modifier = Modifier.weight(1f), shape = RoundedCornerShape(12.dp)) {
                    Icon(Icons.Rounded.Folder, null, Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    androidx.compose.material3.Text("文件", fontSize = 12.sp)
                }
            }
        }
    }
}

@Composable
private fun DualMetricRow(label: String, valueText: String, ratio: Float, barColor: Color) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(label, fontSize = 11.sp, modifier = Modifier.width(30.dp))
        LinearProgressIndicator(
            progress = { ratio.coerceIn(0f, 1f) },
            modifier = Modifier.weight(1f).height(6.dp).clip(RoundedCornerShape(3.dp)),
            color = barColor,
        )
        Text(valueText, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun HostPagerMaterial(
    deviceId: String,
    hosts: List<SshHost>,
    runtime: Map<String, HostRuntimeState>,
    isProbing: Boolean,
    bottomInnerPadding: Dp,
    onCopyId: () -> Unit,
    onRefresh: () -> Unit,
    onAddHost: () -> Unit,
    onShareConnect: () -> Unit,
    onOpenHostShare: () -> Unit,
    onHostClick: (SshHost) -> Unit,
    onOpenTerminal: (SshHost) -> Unit,
    onOpenSftp: (SshHost) -> Unit,
    onOpenRemote: (SshHost) -> Unit,
) {
    ExpressiveScaffold(
        topBar = {
            TopAppBar(
                title = { androidx.compose.material3.Text("码境工具箱") },
                actions = {
                    IconButton(onClick = onRefresh) { Icon(Icons.Rounded.Refresh, "刷新") }
                    IconButton(onClick = onShareConnect) { Icon(Icons.Rounded.DesktopWindows, "远程连接") }
                    IconButton(onClick = onAddHost) { Icon(Icons.Rounded.Add, "添加主机") }
                }
            )
        }
    ) { innerPadding ->
        LazyColumn(
            modifier = Modifier.fillMaxSize().padding(horizontal = 16.dp),
            contentPadding = innerPadding,
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            item {
                TonalCard(modifier = Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                            Column {
                                androidx.compose.material3.Text("本机用户 ID", style = MaterialTheme.typography.labelMedium)
                                androidx.compose.material3.Text(
                                    deviceId.ifBlank { "生成中…" },
                                    style = MaterialTheme.typography.headlineSmall,
                                    fontFamily = FontFamily.Monospace,
                                    fontWeight = FontWeight.Bold,
                                )
                            }
                            FilledTonalButton(onClick = onCopyId) { androidx.compose.material3.Text("复制") }
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(onClick = onShareConnect, modifier = Modifier.weight(1f)) { androidx.compose.material3.Text("远程控电脑") }
                            OutlinedButton(onClick = onOpenHostShare, modifier = Modifier.weight(1f)) { androidx.compose.material3.Text("共享本机屏幕") }
                        }
                    }
                }
            }
            if (isProbing) item { LinearProgressIndicator(Modifier.fillMaxWidth()) }
            items(hosts, key = { it.alias }) { host ->
                val rt = runtime[host.alias]
                TonalCard(modifier = Modifier.fillMaxWidth().clickable { onHostClick(host) }) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                            androidx.compose.material3.Text(host.alias, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                            androidx.compose.material3.Text(
                                when (rt?.online) {
                                    true -> "在线 ${rt.latencyMs}ms"
                                    false -> "离线"
                                    null -> "未检测"
                                },
                                style = MaterialTheme.typography.labelSmall,
                            )
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            FilledTonalButton(onClick = { onOpenRemote(host) }, modifier = Modifier.weight(1f)) { androidx.compose.material3.Text("桌面") }
                            FilledTonalButton(onClick = { onOpenTerminal(host) }, modifier = Modifier.weight(1f)) { androidx.compose.material3.Text("终端") }
                            FilledTonalButton(onClick = { onOpenSftp(host) }, modifier = Modifier.weight(1f)) { androidx.compose.material3.Text("文件") }
                        }
                    }
                }
            }
            item { Spacer(Modifier.height(bottomInnerPadding + 16.dp)) }
        }
    }
}

@Composable
fun AddEditHostDialog(
    initial: SshHost?,
    onDismiss: () -> Unit,
    onSave: (SshHost, String?) -> Unit,
    onShareShortcut: (String, String) -> Unit,
) {
    var cmdPaste by remember { mutableStateOf("") }
    var alias by remember { mutableStateOf(initial?.alias.orEmpty()) }
    var host by remember { mutableStateOf(initial?.host.orEmpty()) }
    var port by remember { mutableStateOf((initial?.port ?: 22).toString()) }
    var user by remember { mutableStateOf(initial?.user ?: "root") }
    var password by remember { mutableStateOf(initial?.password.orEmpty()) }
    var extraAddrs by remember { mutableStateOf(initial?.extraAddrs?.joinToString(", ").orEmpty()) }
    var proxyJump by remember { mutableStateOf(initial?.proxyJump.orEmpty()) }
    var shareCode by remember { mutableStateOf("") }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { androidx.compose.material3.Text(if (initial == null) "添加 SSH 主机" else "编辑主机 ${initial.alias}") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (initial == null) {
                    OutlinedTextField(
                        value = cmdPaste,
                        onValueChange = { txt ->
                            cmdPaste = txt
                            val parsed = SshManager.parseSshCommand(txt)
                            if (parsed != null) {
                                if (parsed.isShare) {
                                    shareCode = parsed.shareCode
                                } else {
                                    shareCode = ""
                                    host = parsed.host
                                    port = parsed.port.toString()
                                    user = parsed.user
                                    if (alias.isBlank()) alias = parsed.host.replace('.', '-')
                                }
                            }
                        },
                        label = { androidx.compose.material3.Text("粘贴命令（如 ssh -p 22 root@1.2.3.4）") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                OutlinedTextField(
                    value = alias,
                    onValueChange = { alias = it },
                    label = { androidx.compose.material3.Text("主机备注 / 别名") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                if (shareCode.isBlank()) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(
                            value = host,
                            onValueChange = { host = it },
                            label = { androidx.compose.material3.Text("IP 或域名") },
                            singleLine = true,
                            modifier = Modifier.weight(2f),
                        )
                        OutlinedTextField(
                            value = port,
                            onValueChange = { port = it.filter(Char::isDigit) },
                            label = { androidx.compose.material3.Text("端口") },
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(
                            value = user,
                            onValueChange = { user = it },
                            label = { androidx.compose.material3.Text("用户名") },
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                        OutlinedTextField(
                            value = password,
                            onValueChange = { password = it },
                            label = { androidx.compose.material3.Text("密码（选填）") },
                            visualTransformation = PasswordVisualTransformation(),
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                    }
                    OutlinedTextField(
                        value = extraAddrs,
                        onValueChange = { extraAddrs = it },
                        label = { androidx.compose.material3.Text("备用地址（逗号分隔，内网优先）") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = proxyJump,
                        onValueChange = { proxyJump = it },
                        label = { androidx.compose.material3.Text("跳板机别名（选填）") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                } else {
                    androidx.compose.material3.Text("已识别码境共享设备：$shareCode（连接后免密保存）")
                }
            }
        },
        confirmButton = {
            Button(
                enabled = alias.isNotBlank() && (shareCode.isNotBlank() || host.isNotBlank()),
                onClick = {
                    if (shareCode.isNotBlank()) {
                        onShareShortcut(shareCode, alias.trim())
                    } else {
                        val extras = extraAddrs.split(',', ';').map { it.trim() }.filter { it.isNotBlank() }
                        onSave(
                            SshHost(
                                alias = alias.trim(),
                                host = host.trim(),
                                port = port.toIntOrNull() ?: 22,
                                user = user.trim().ifBlank { "root" },
                                password = password,
                                extraAddrs = extras,
                                proxyJump = proxyJump.trim(),
                            ),
                            initial?.alias,
                        )
                    }
                }
            ) { androidx.compose.material3.Text("保存") }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { androidx.compose.material3.Text("取消") }
        }
    )
}

@Composable
fun ShareConnectDialog(
    onDismiss: () -> Unit,
    onConnectShare: (code: String, alias: String, password: String, openRemoteDesktop: Boolean) -> Unit,
    onDirectRustDesk: (idOrIp: String, password: String, forceRelay: Boolean) -> Unit,
) {
    var tab by remember { mutableStateOf(0) } // 0 = 码境共享设备, 1 = RustDesk ID 直连
    var alias by remember { mutableStateOf("") }
    var code by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var forceRelay by remember { mutableStateOf(false) }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { androidx.compose.material3.Text("远程连接") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (tab == 0) Button(onClick = { tab = 0 }, modifier = Modifier.weight(1f)) { androidx.compose.material3.Text("码境共享") }
                    else OutlinedButton(onClick = { tab = 0 }, modifier = Modifier.weight(1f)) { androidx.compose.material3.Text("码境共享") }

                    if (tab == 1) Button(onClick = { tab = 1 }, modifier = Modifier.weight(1f)) { androidx.compose.material3.Text("ID 直连") }
                    else OutlinedButton(onClick = { tab = 1 }, modifier = Modifier.weight(1f)) { androidx.compose.material3.Text("ID 直连") }
                }

                if (tab == 0) {
                    OutlinedTextField(
                        value = alias,
                        onValueChange = { alias = it },
                        label = { androidx.compose.material3.Text("被控备注（如 office-pc）") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = code,
                        onValueChange = { code = it },
                        label = { androidx.compose.material3.Text("对方 9 位用户 ID 或码境用户名") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = password,
                        onValueChange = { password = it },
                        label = { androidx.compose.material3.Text("临时/长期密码（不填则对端弹窗允许）") },
                        visualTransformation = PasswordVisualTransformation(),
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                } else {
                    OutlinedTextField(
                        value = code,
                        onValueChange = { code = it },
                        label = { androidx.compose.material3.Text("RustDesk ID 或局域网 IP:21118") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = password,
                        onValueChange = { password = it },
                        label = { androidx.compose.material3.Text("访问密码（选填）") },
                        visualTransformation = PasswordVisualTransformation(),
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        androidx.compose.material3.Checkbox(checked = forceRelay, onCheckedChange = { forceRelay = it })
                        androidx.compose.material3.Text("强制走 todesk.zuicat.cn 中转")
                    }
                }
            }
        },
        confirmButton = {
            if (tab == 0) {
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    OutlinedButton(
                        enabled = code.isNotBlank(),
                        onClick = { onConnectShare(code.trim(), alias.trim(), password, false) }
                    ) { androidx.compose.material3.Text("仅连 SSH") }
                    Button(
                        enabled = code.isNotBlank(),
                        onClick = { onConnectShare(code.trim(), alias.trim(), password, true) }
                    ) { androidx.compose.material3.Text("远程桌面") }
                }
            } else {
                Button(
                    enabled = code.isNotBlank(),
                    onClick = { onDirectRustDesk(code.trim(), password, forceRelay) }
                ) { androidx.compose.material3.Text("连接桌面") }
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { androidx.compose.material3.Text("取消") }
        }
    )
}
