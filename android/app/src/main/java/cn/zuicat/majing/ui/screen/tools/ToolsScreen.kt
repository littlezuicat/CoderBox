package cn.zuicat.majing.ui.screen.tools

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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Cancel
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.HelpOutline
import androidx.compose.material.icons.rounded.OndemandVideo
import androidx.compose.material.icons.rounded.OpenInNew
import androidx.compose.material.icons.rounded.Public
import androidx.compose.material.icons.rounded.QrCode2
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material.icons.rounded.Slideshow
import androidx.compose.material.icons.rounded.SwapHoriz
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.focusRestorer
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import cn.zuicat.majing.data.model.CheckState
import cn.zuicat.majing.data.model.OnlineToolItem
import cn.zuicat.majing.ui.LocalUiMode
import cn.zuicat.majing.ui.UiMode
import cn.zuicat.majing.ui.component.bottombar.LocalRailCenterObstructionStart
import cn.zuicat.majing.ui.component.bottombar.LocalRailTitleAlpha
import cn.zuicat.majing.ui.component.bottombar.miuixPageHorizontalInsets
import cn.zuicat.majing.ui.component.bottombar.miuixPageTopBarInsets
import cn.zuicat.majing.ui.component.material.ExpressiveScaffold
import cn.zuicat.majing.ui.component.material.TonalCard
import cn.zuicat.majing.ui.navigation3.LocalNavigator
import cn.zuicat.majing.ui.navigation3.Navigator
import cn.zuicat.majing.ui.navigation3.Route
import cn.zuicat.majing.ui.theme.LocalEnableBlur
import cn.zuicat.majing.ui.util.overScrollTopAppBar
import cn.zuicat.majing.ui.util.rememberBlurBackdrop
import cn.zuicat.majing.ui.util.shouldShowSplitPane
import cn.zuicat.majing.ui.viewmodel.SECURITY_GROUPS
import cn.zuicat.majing.ui.viewmodel.SecurityViewModel
import cn.zuicat.majing.ui.webui.OnlineWebActivity
import top.yukonga.miuix.kmp.basic.Card
import top.yukonga.miuix.kmp.basic.MiuixScrollBehavior
import top.yukonga.miuix.kmp.basic.Scaffold
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.blur.layerBackdrop
import top.yukonga.miuix.kmp.glass.GlassTopAppBar
import top.yukonga.miuix.kmp.preference.ArrowPreference
import top.yukonga.miuix.kmp.theme.MiuixTheme
import top.yukonga.miuix.kmp.utils.scrollEndHaptic

private val ONLINE_TOOLS = listOf(
    OnlineToolItem("聚合收款码", "www.zuicat.cn/agg", "把微信、支付宝等多个收款码合成一个二维码，生成可打印底牌。", "https://www.zuicat.cn/agg/", 0),
    OnlineToolItem("视频下载器", "peanutdl.com", "B站、抖音视频下载（第三方站点 PeanutDL）。", "https://peanutdl.com/zh/tools", 1),
    OnlineToolItem("CoderLand 码境", "code.zuicat.cn", "面向 C、C++、Python 与 Java 学习者的编程闯关练习平台。", "https://code.zuicat.cn/", 2),
    OnlineToolItem("网页版 PPT 转图片", "www.zuicat.cn/ppt", "手机或无 Office 电脑可用：上传后由服务器排版出图。", "https://www.zuicat.cn/ppt/", 3),
    OnlineToolItem("网页版格式转换", "www.zuicat.cn/converter", "手机上临时转换音视频、图片格式。", "https://www.zuicat.cn/converter/", 4),
    OnlineToolItem("网页版文件快传", "www.zuicat.cn/file", "手机和电脑之间互传，凭取件码下载。", "https://www.zuicat.cn/file/", 5),
)

private fun toolIcon(idx: Int): ImageVector = when (idx) {
    0 -> Icons.Rounded.QrCode2
    1 -> Icons.Rounded.OndemandVideo
    2 -> Icons.Rounded.Code
    3 -> Icons.Rounded.Slideshow
    4 -> Icons.Rounded.SwapHoriz
    else -> Icons.Rounded.Send
}

private fun toolColor(idx: Int): Color = when (idx) {
    0 -> Color(0xFF1976D2)
    1 -> Color(0xFFD32F2F)
    2 -> Color(0xFF2E7D32)
    3 -> Color(0xFFED6C02)
    4 -> Color(0xFF0288D1)
    else -> Color(0xFF7B1FA2)
}

@Composable
fun ToolsPager(
    navigator: Navigator,
    bottomInnerPadding: Dp,
    isCurrentPage: Boolean,
) {
    val context = LocalContext.current
    val openTool: (OnlineToolItem) -> Unit = { item ->
        OnlineWebActivity.start(context, item.url, item.title)
    }

    when (LocalUiMode.current) {
        UiMode.Miuix -> ToolsPagerMiuix(
            bottomInnerPadding = bottomInnerPadding,
            onOpenSecurity = { navigator.push(Route.Security) },
            onOpenTool = openTool,
        )

        UiMode.Material -> ToolsPagerMaterial(
            bottomInnerPadding = bottomInnerPadding,
            onOpenSecurity = { navigator.push(Route.Security) },
            onOpenTool = openTool,
        )
    }
}

@Composable
private fun ToolsPagerMiuix(
    bottomInnerPadding: Dp,
    onOpenSecurity: () -> Unit,
    onOpenTool: (OnlineToolItem) -> Unit,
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
                title = "工具箱",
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
                    Card(modifier = Modifier.fillMaxWidth()) {
                        ArrowPreference(
                            title = "设备安全检测（Claude 19 项体检）",
                            summary = "检测国内/CF/Claude 三出口 IP、IP 质量评分、DNS/WebRTC 泄露与服务可用性",
                            startAction = {
                                Icon(Icons.Rounded.Shield, null, tint = cs.primary, modifier = Modifier.padding(end = 12.dp))
                            },
                            onClick = onOpenSecurity,
                        )
                    }
                }

                item {
                    Text(
                        "在线工具",
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Medium,
                        color = cs.onSurfaceVariantSummary,
                        modifier = Modifier.padding(start = 6.dp, top = 4.dp),
                    )
                }

                items(ONLINE_TOOLS, key = { it.title }) { tool ->
                    Card(modifier = Modifier.fillMaxWidth().clickable { onOpenTool(tool) }) {
                        Row(
                            modifier = Modifier.fillMaxWidth().padding(14.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(12.dp),
                        ) {
                            Icon(toolIcon(tool.accentIndex), null, tint = toolColor(tool.accentIndex), modifier = Modifier.size(28.dp))
                            Column(modifier = Modifier.weight(1f)) {
                                Text(tool.title, fontWeight = FontWeight.Bold, fontSize = 15.sp, color = cs.onSurface)
                                Text(tool.hostLabel, fontSize = 11.sp, color = cs.onSurfaceVariantSummary)
                                Spacer(Modifier.height(2.dp))
                                Text(tool.description, fontSize = 12.5.sp, color = cs.onSurfaceVariantSummary)
                            }
                            Icon(Icons.Rounded.OpenInNew, null, tint = cs.onSurfaceVariantSummary, modifier = Modifier.size(18.dp))
                        }
                    }
                }

                item { Spacer(Modifier.height(bottomInnerPadding + 20.dp)) }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ToolsPagerMaterial(
    bottomInnerPadding: Dp,
    onOpenSecurity: () -> Unit,
    onOpenTool: (OnlineToolItem) -> Unit,
) {
    ExpressiveScaffold(
        topBar = { TopAppBar(title = { androidx.compose.material3.Text("工具箱") }) }
    ) { innerPadding ->
        LazyColumn(
            modifier = Modifier.fillMaxSize().padding(horizontal = 16.dp),
            contentPadding = innerPadding,
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            item {
                TonalCard(modifier = Modifier.fillMaxWidth().clickable(onClick = onOpenSecurity)) {
                    Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Icon(Icons.Rounded.Shield, null, tint = MaterialTheme.colorScheme.primary)
                        Column(Modifier.weight(1f)) {
                            androidx.compose.material3.Text("设备安全检测", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                            androidx.compose.material3.Text("Claude 三出口 IP、风险评分、DNS/WebRTC 泄露体检", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
            items(ONLINE_TOOLS, key = { it.title }) { tool ->
                TonalCard(modifier = Modifier.fillMaxWidth().clickable { onOpenTool(tool) }) {
                    Row(Modifier.padding(14.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Icon(toolIcon(tool.accentIndex), null, tint = toolColor(tool.accentIndex))
                        Column(Modifier.weight(1f)) {
                            androidx.compose.material3.Text(tool.title, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
                            androidx.compose.material3.Text(tool.description, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
            item { Spacer(Modifier.height(bottomInnerPadding + 16.dp)) }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SecurityScreen() {
    val navigator = LocalNavigator.current
    val vm = viewModel<SecurityViewModel>()
    val state by vm.uiState.collectAsStateWithLifecycle()

    androidx.compose.material3.Scaffold(
        topBar = {
            TopAppBar(
                title = { androidx.compose.material3.Text("设备安全检测") },
                navigationIcon = {
                    IconButton(onClick = { navigator.pop() }) {
                        Icon(Icons.AutoMirrored.Rounded.ArrowBack, "返回")
                    }
                },
                actions = {
                    IconButton(onClick = vm::runChecks, enabled = !state.isRunning) {
                        Icon(Icons.Rounded.Refresh, "重新检测")
                    }
                }
            )
        }
    ) { padding ->
        LazyColumn(
            modifier = Modifier.fillMaxSize().padding(padding).padding(horizontal = 14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            item {
                Spacer(Modifier.height(4.dp))
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
                            Column {
                                Text("Claude 环境 19 项体检", fontWeight = FontWeight.Bold, fontSize = 16.sp)
                                Text(
                                    if (state.isRunning) "检测中 (${state.completedCount}/19)…"
                                    else if (state.lastCheckedAt > 0L) "通过 ${state.passCount} · 注意 ${state.warnCount} · 异常 ${state.failCount}"
                                    else "点击下方按钮开始检测当前手机网络环境",
                                    fontSize = 12.5.sp,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                            Button(onClick = vm::runChecks, enabled = !state.isRunning, shape = RoundedCornerShape(12.dp)) {
                                androidx.compose.material3.Text(if (state.isRunning) "检测中…" else "开始检测")
                            }
                        }
                        if (state.isRunning) {
                            LinearProgressIndicator(
                                progress = { state.completedCount / 19f },
                                modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(4.dp)),
                            )
                        }
                    }
                }
            }

            items(SECURITY_GROUPS, key = { it.key }) { group ->
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text(group.title, fontWeight = FontWeight.Bold, fontSize = 14.sp)
                        group.ids.forEach { id ->
                            val item = state.items[id] ?: return@forEach
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                when (item.state) {
                                    CheckState.RUNNING -> CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                                    CheckState.PASS -> Icon(Icons.Rounded.CheckCircle, null, Modifier.size(20.dp), tint = Color(0xFF2E7D32))
                                    CheckState.WARN -> Icon(Icons.Rounded.WarningAmber, null, Modifier.size(20.dp), tint = Color(0xFFED6C02))
                                    CheckState.FAIL -> Icon(Icons.Rounded.Cancel, null, Modifier.size(20.dp), tint = Color(0xFFD32F2F))
                                    CheckState.INFO -> Icon(Icons.Rounded.Public, null, Modifier.size(20.dp), tint = MaterialTheme.colorScheme.primary)
                                    else -> Icon(Icons.Rounded.HelpOutline, null, Modifier.size(20.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                                Column(Modifier.weight(1f)) {
                                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                        Text(item.label, fontSize = 13.5.sp, fontWeight = FontWeight.Medium)
                                        Text(
                                            item.text.ifBlank { "待检测" },
                                            fontSize = 12.5.sp,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        )
                                    }
                                    if (item.sub.isNotBlank()) {
                                        Text(item.sub, fontSize = 11.5.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                }
                            }
                        }
                    }
                }
            }

            item { Spacer(Modifier.height(24.dp)) }
        }
    }
}
