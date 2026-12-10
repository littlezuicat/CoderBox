package cn.zuicat.majing.ui.screen.experiments

import android.widget.Toast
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.NotificationsNone
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Science
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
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
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import cn.zuicat.majing.core.LogProg
import cn.zuicat.majing.data.model.ExperimentRecord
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
import cn.zuicat.majing.ui.navigation3.LocalNavigator
import cn.zuicat.majing.ui.navigation3.Navigator
import cn.zuicat.majing.ui.navigation3.Route
import cn.zuicat.majing.ui.theme.LocalEnableBlur
import cn.zuicat.majing.ui.util.overScrollTopAppBar
import cn.zuicat.majing.ui.util.rememberBlurBackdrop
import cn.zuicat.majing.ui.util.shouldShowSplitPane
import cn.zuicat.majing.ui.viewmodel.ExperimentViewModel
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
fun ExperimentPager(
    navigator: Navigator,
    bottomInnerPadding: Dp,
    isCurrentPage: Boolean,
) {
    val context = LocalContext.current
    val vm = viewModel<ExperimentViewModel>(viewModelStoreOwner = majingApp)
    val state by vm.uiState.collectAsStateWithLifecycle()

    LaunchedEffect(state.toastMessage) {
        if (state.toastMessage.isNotBlank()) {
            Toast.makeText(context, state.toastMessage, Toast.LENGTH_SHORT).show()
            vm.clearToast()
        }
    }

    val filtered = remember(state.experiments, state.showFinished) {
        state.experiments.filter { if (state.showFinished) it.status != "running" else it.status == "running" }
    }

    when (LocalUiMode.current) {
        UiMode.Miuix -> ExperimentPagerMiuix(
            experiments = filtered,
            isRefreshing = state.isRefreshing,
            showFinished = state.showFinished,
            bottomInnerPadding = bottomInnerPadding,
            onToggleTab = vm::setShowFinished,
            onRefresh = vm::refreshAll,
            onSubscribe = vm::toggleSubscribe,
            onClick = { navigator.push(Route.ExperimentDetail(it.id)) },
        )

        UiMode.Material -> ExperimentPagerMaterial(
            experiments = filtered,
            isRefreshing = state.isRefreshing,
            showFinished = state.showFinished,
            bottomInnerPadding = bottomInnerPadding,
            onToggleTab = vm::setShowFinished,
            onRefresh = vm::refreshAll,
            onSubscribe = vm::toggleSubscribe,
            onClick = { navigator.push(Route.ExperimentDetail(it.id)) },
        )
    }
}

@Composable
private fun ExperimentPagerMiuix(
    experiments: List<ExperimentRecord>,
    isRefreshing: Boolean,
    showFinished: Boolean,
    bottomInnerPadding: Dp,
    onToggleTab: (Boolean) -> Unit,
    onRefresh: () -> Unit,
    onSubscribe: (String) -> Unit,
    onClick: (ExperimentRecord) -> Unit,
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
                title = "实验监控",
                actions = {
                    GlassIconButton(onClick = onRefresh) {
                        Icon(Icons.Rounded.Refresh, contentDescription = "扫描", tint = cs.onBackground)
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
                    val activeBtnColors = androidx.compose.material3.ButtonDefaults.buttonColors(
                        containerColor = cs.primary,
                        contentColor = cs.onPrimary,
                    )
                    val idleBtnColors = androidx.compose.material3.ButtonDefaults.outlinedButtonColors(
                        contentColor = cs.onSurface,
                    )
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        if (!showFinished) Button(onClick = { onToggleTab(false) }, modifier = Modifier.weight(1f), shape = RoundedCornerShape(12.dp), colors = activeBtnColors) {
                            androidx.compose.material3.Text("运行中", maxLines = 1)
                        } else OutlinedButton(onClick = { onToggleTab(false) }, modifier = Modifier.weight(1f), shape = RoundedCornerShape(12.dp), colors = idleBtnColors) {
                            androidx.compose.material3.Text("运行中", maxLines = 1)
                        }
                        if (showFinished) Button(onClick = { onToggleTab(true) }, modifier = Modifier.weight(1f), shape = RoundedCornerShape(12.dp), colors = activeBtnColors) {
                            androidx.compose.material3.Text("已结束", maxLines = 1)
                        } else OutlinedButton(onClick = { onToggleTab(true) }, modifier = Modifier.weight(1f), shape = RoundedCornerShape(12.dp), colors = idleBtnColors) {
                            androidx.compose.material3.Text("已结束", maxLines = 1)
                        }
                    }
                }
                if (isRefreshing) {
                    item { LinearProgressIndicator(Modifier.fillMaxWidth().clip(RoundedCornerShape(4.dp))) }
                }
                if (experiments.isEmpty()) {
                    item {
                        Card(modifier = Modifier.fillMaxWidth()) {
                            Column(
                                modifier = Modifier.fillMaxWidth().padding(24.dp),
                                horizontalAlignment = Alignment.CenterHorizontally,
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Icon(Icons.Rounded.Science, null, Modifier.size(38.dp), tint = cs.primary)
                                Text(
                                    if (showFinished) "暂无已结束的实验" else "暂无运行中的训练任务",
                                    fontWeight = FontWeight.SemiBold,
                                    color = cs.onSurface,
                                )
                                Text(
                                    "点击右上角刷新按钮，自动经 SSH 扫描各台 Linux+NVIDIA 主机上的训练进程并解析日志进度与预计结束时间。",
                                    fontSize = 13.sp,
                                    color = cs.onSurfaceVariantSummary,
                                )
                            }
                        }
                    }
                } else {
                    items(experiments, key = { it.id }) { exp ->
                        ExperimentCard(exp = exp, onSubscribe = { onSubscribe(exp.id) }, onClick = { onClick(exp) })
                    }
                }
                item { Spacer(Modifier.height(bottomInnerPadding + 20.dp)) }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ExperimentPagerMaterial(
    experiments: List<ExperimentRecord>,
    isRefreshing: Boolean,
    showFinished: Boolean,
    bottomInnerPadding: Dp,
    onToggleTab: (Boolean) -> Unit,
    onRefresh: () -> Unit,
    onSubscribe: (String) -> Unit,
    onClick: (ExperimentRecord) -> Unit,
) {
    ExpressiveScaffold(
        topBar = {
            TopAppBar(
                title = { androidx.compose.material3.Text("实验监控") },
                actions = {
                    IconButton(onClick = onRefresh) { Icon(Icons.Rounded.Refresh, "扫描") }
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
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (!showFinished) Button(onClick = { onToggleTab(false) }, modifier = Modifier.weight(1f)) { androidx.compose.material3.Text("运行中") }
                    else OutlinedButton(onClick = { onToggleTab(false) }, modifier = Modifier.weight(1f)) { androidx.compose.material3.Text("运行中") }
                    if (showFinished) Button(onClick = { onToggleTab(true) }, modifier = Modifier.weight(1f)) { androidx.compose.material3.Text("已结束") }
                    else OutlinedButton(onClick = { onToggleTab(true) }, modifier = Modifier.weight(1f)) { androidx.compose.material3.Text("已结束") }
                }
            }
            if (isRefreshing) item { LinearProgressIndicator(Modifier.fillMaxWidth()) }
            items(experiments, key = { it.id }) { exp ->
                TonalCard(modifier = Modifier.fillMaxWidth().clickable { onClick(exp) }) {
                    ExperimentCardBody(exp, onSubscribe = { onSubscribe(exp.id) })
                }
            }
            item { Spacer(Modifier.height(bottomInnerPadding + 16.dp)) }
        }
    }
}

@Composable
private fun ExperimentCard(
    exp: ExperimentRecord,
    onSubscribe: () -> Unit,
    onClick: () -> Unit,
) {
    Card(modifier = Modifier.fillMaxWidth().clickable(onClick = onClick)) {
        ExperimentCardBody(exp, onSubscribe)
    }
}

@Composable
private fun ExperimentCardBody(
    exp: ExperimentRecord,
    onSubscribe: () -> Unit,
) {
    val cs = MiuixTheme.colorScheme
    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            StatusTag(exp.host, backgroundColor = cs.primaryContainer, contentColor = cs.onPrimaryContainer)
            Spacer(Modifier.width(8.dp))
            Text(
                exp.name.ifBlank { "训练任务" },
                fontWeight = FontWeight.Bold,
                fontSize = 15.sp,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            IconButton(onClick = onSubscribe, modifier = Modifier.size(32.dp)) {
                Icon(
                    if (exp.subscribed) Icons.Rounded.NotificationsActive else Icons.Rounded.NotificationsNone,
                    contentDescription = "订阅结束提醒",
                    tint = if (exp.subscribed) Color(0xFFF57C00) else cs.onSurfaceVariantSummary,
                    modifier = Modifier.size(20.dp),
                )
            }
        }

        if (exp.gpus.isNotEmpty()) {
            Text(
                "${exp.gpus.joinToString(", ")} · 利用率 ${exp.gpuUtilPct}% · 显存 ${exp.gpuMemUsedMb}/${exp.gpuMemTotalMb}MB",
                fontSize = 12.sp,
                color = cs.onSurfaceVariantSummary,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }

        if (exp.progress != null) {
            LinearProgressIndicator(
                progress = { exp.progress.coerceIn(0f, 1f) },
                modifier = Modifier.fillMaxWidth().height(7.dp).clip(RoundedCornerShape(4.dp)),
            )
        } else if (exp.status == "running") {
            LinearProgressIndicator(modifier = Modifier.fillMaxWidth().height(5.dp).clip(RoundedCornerShape(4.dp)))
        }

        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            val pctText = exp.progress?.let { "${(it * 100).toInt()}% · " }.orEmpty()
            Text(
                pctText + exp.progressText.ifBlank { exp.stage },
                fontSize = 12.sp,
                fontFamily = FontFamily.Monospace,
            )
            exp.etaSec?.let { eta ->
                Text("约剩 ${LogProg.fmtDur(eta)}", fontSize = 12.sp, color = cs.primary)
            }
        }

        if (exp.metrics.isNotEmpty()) {
            Text(
                exp.metrics.entries.joinToString(" · ") { "${it.key}: ${it.value}" },
                fontSize = 12.sp,
                fontFamily = FontFamily.Monospace,
                color = cs.onSurfaceVariantSummary,
            )
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ExperimentDetailScreen(expId: String) {
    val navigator = LocalNavigator.current
    val vm = viewModel<ExperimentViewModel>(viewModelStoreOwner = majingApp)
    val state by vm.uiState.collectAsStateWithLifecycle()
    val exp = state.experiments.find { it.id == expId }

    var logText by remember { mutableStateOf("点击右上角刷新拉取实时日志末尾…") }
    var loadingLog by remember { mutableStateOf(false) }

    val loadLog = {
        if (exp != null) {
            loadingLog = true
            vm.fetchLog(exp) { res ->
                loadingLog = false
                logText = res.getOrElse { "读取日志失败：${it.message}" }
            }
        }
    }

    LaunchedEffect(expId) { loadLog() }

    androidx.compose.material3.Scaffold(
        topBar = {
            TopAppBar(
                title = { androidx.compose.material3.Text(exp?.name ?: "实验详情", maxLines = 1, overflow = TextOverflow.Ellipsis) },
                navigationIcon = {
                    IconButton(onClick = { navigator.pop() }) {
                        Icon(Icons.AutoMirrored.Rounded.ArrowBack, "返回")
                    }
                },
                actions = {
                    if (exp != null) {
                        IconButton(onClick = { vm.toggleSubscribe(exp.id) }) {
                            Icon(
                                if (exp.subscribed) Icons.Rounded.NotificationsActive else Icons.Rounded.NotificationsNone,
                                contentDescription = "订阅"
                            )
                        }
                        IconButton(onClick = loadLog) { Icon(Icons.Rounded.Refresh, "刷新日志") }
                    }
                }
            )
        }
    ) { padding ->
        if (exp == null) {
            Box(Modifier.fillMaxSize().padding(padding), contentAlignment = Alignment.Center) {
                androidx.compose.material3.Text("未找到该实验记录")
            }
            return@Scaffold
        }
        Column(Modifier.fillMaxSize().padding(padding).padding(horizontal = 14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (loadingLog) LinearProgressIndicator(Modifier.fillMaxWidth())
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("主机：${exp.host} · 用户：${exp.user}", fontSize = 13.sp, fontWeight = FontWeight.Medium)
                    Text("目录：${exp.cwd}", fontSize = 12.sp, fontFamily = FontFamily.Monospace)
                    Text("命令：${exp.cmd}", fontSize = 12.sp, fontFamily = FontFamily.Monospace, maxLines = 4, overflow = TextOverflow.Ellipsis)
                    if (exp.logFile.isNotBlank()) {
                        Text("日志：${exp.logFile}", fontSize = 12.sp, fontFamily = FontFamily.Monospace)
                    }
                }
            }
            Card(modifier = Modifier.weight(1f).fillMaxWidth()) {
                Box(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp)) {
                    Text(logText, fontFamily = FontFamily.Monospace, fontSize = 11.5.sp, lineHeight = 16.sp)
                }
            }
            Spacer(Modifier.height(10.dp))
        }
    }
}
