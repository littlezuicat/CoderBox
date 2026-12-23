package cn.zuicat.majing.ui.screen

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import cn.zuicat.majing.core.AccountClient
import cn.zuicat.majing.core.HostMonitor
import cn.zuicat.majing.data.model.GpuCard
import cn.zuicat.majing.data.model.HostState
import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.data.repository.HostRepository
import cn.zuicat.majing.ui.component.Avatar
import cn.zuicat.majing.ui.component.Meter
import cn.zuicat.majing.ui.component.PlainButton
import cn.zuicat.majing.ui.component.PrimaryButton
import cn.zuicat.majing.ui.component.miuix.GlassMenuButton
import cn.zuicat.majing.ui.component.miuix.GlassMenuItem
import cn.zuicat.majing.ui.navigation3.LocalNavigator
import cn.zuicat.majing.ui.navigation3.Route
import cn.zuicat.majing.ui.theme.Bad
import cn.zuicat.majing.ui.theme.Good
import cn.zuicat.majing.ui.util.rememberBlurBackdrop
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import top.yukonga.miuix.kmp.basic.Card
import top.yukonga.miuix.kmp.basic.MiuixScrollBehavior
import top.yukonga.miuix.kmp.basic.PullToRefresh
import top.yukonga.miuix.kmp.basic.Scaffold
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.blur.layerBackdrop
import top.yukonga.miuix.kmp.glass.GlassIconButton
import top.yukonga.miuix.kmp.glass.GlassTopAppBar
import top.yukonga.miuix.kmp.theme.MiuixTheme

@Composable
fun HomeScreen() {
    val nav = LocalNavigator.current
    val hosts by HostRepository.hosts.collectAsStateWithLifecycle()
    val states by HostMonitor.states.collectAsStateWithLifecycle()
    val account by AccountClient.account.collectAsStateWithLifecycle()
    var adding by rememberSaveable { mutableStateOf(false) }
    var byId by rememberSaveable { mutableStateOf(false) }
    var login by rememberSaveable { mutableStateOf(false) }
    var refreshing by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val scroll = MiuixScrollBehavior()
    val backdrop = rememberBlurBackdrop(true)

    Scaffold(
        popupHost = {},
        topBar = {
            GlassTopAppBar(
                title = "主机", backdrop = backdrop, progressiveBlur = true, scrollBehavior = scroll,
                actions = {
                    GlassMenuButton(Icons.Rounded.Add, "添加") { dismiss ->
                        GlassMenuItem("添加主机") { dismiss(); adding = true }
                        GlassMenuItem("用设备 ID 连接") { dismiss(); if (account.bound) byId = true else login = true }
                    }
                    Box(Modifier.width(8.dp))
                    GlassIconButton(onClick = { nav.push(Route.Settings) }) { Avatar(account.avatar, 32.dp) }
                },
            )
        },
    ) { inner ->
        Box(if (backdrop != null) Modifier.layerBackdrop(backdrop) else Modifier) {
            PullToRefresh(
                isRefreshing = refreshing,
                onRefresh = {
                    refreshing = true
                    HostMonitor.refresh()
                    HostRepository.triggerAutoSync()
                    scope.launch { delay(900); refreshing = false }
                },
                contentPadding = PaddingValues(top = inner.calculateTopPadding()),
                refreshTexts = listOf("下拉刷新", "松开刷新", "正在刷新", "好了"),
            ) {
                val bottom = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding()
                LazyColumn(
                    state = rememberLazyListState(),
                    modifier = Modifier.fillMaxSize().nestedScroll(scroll.nestedScrollConnection),
                    contentPadding = PaddingValues(start = 14.dp, end = 14.dp, top = inner.calculateTopPadding() + 6.dp, bottom = bottom + 20.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    if (hosts.isEmpty()) item {
                        Column(Modifier.fillMaxWidth().padding(top = 120.dp, start = 40.dp, end = 40.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            Text("还没有主机", fontSize = 17.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(bottom = 8.dp))
                            if (!account.bound) PrimaryButton("登录") { login = true }
                            if (account.bound) PrimaryButton("添加主机") { adding = true } else PlainButton("添加主机") { adding = true }
                        }
                    }
                    items(hosts, key = { it.alias }) { h -> HostCard(h, states[h.alias] ?: HostState(), Modifier.animateItem()) { nav.push(Route.Host(h.alias)) } }
                }
            }
        }
    }
    HostDialog(if (adding) SshHost(alias = "", host = "") else null) { adding = false }
    ConnectByIdDialog(byId) { byId = false }
    LoginDialog(login) { login = false }
    LaunchedEffect(Unit) { HostMonitor.focus.value = null }
}

/** 几张什么卡：都一样写“2 × RTX 4090”，不一样只写张数。 */
fun gpuSummary(g: List<GpuCard>): String {
    val names = g.map { it.name.removePrefix("NVIDIA ").removePrefix("GeForce ").removePrefix("Tesla ").replace(Regex("-(PCI[Ee]|SXM\\d?|SXM).*"), "").trim() }.distinct()
    return when {
        g.isEmpty() -> ""
        names.size == 1 && g.size == 1 -> names[0]
        names.size == 1 -> "${g.size} × ${names[0]}"
        else -> "${g.size} 张显卡"
    }
}

@Composable
private fun HostCard(h: SshHost, s: HostState, modifier: Modifier, onClick: () -> Unit) {
    val c = MiuixTheme.colorScheme
    val gpus = if (s.online == true) s.stats?.gpus.orEmpty() else emptyList()
    Card(modifier = modifier.fillMaxWidth(), onClick = onClick, insideMargin = PaddingValues(horizontal = 16.dp, vertical = 14.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Box(Modifier.size(9.dp).clip(CircleShape).background(when (s.online) { true -> Good; false -> Bad; null -> c.onSurface.copy(alpha = 0.22f) }))
            Text(h.title, Modifier.weight(1f), fontSize = 17.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(
                when {
                    s.online == true -> gpuSummary(gpus).ifEmpty { s.stats?.os.orEmpty() }
                    s.hostKeyChanged -> "公钥变了"
                    s.online == false -> "离线"
                    else -> "连接中"
                },
                fontSize = 13.5.sp, color = c.onSurfaceVariantSummary, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
        if (gpus.isNotEmpty()) Column(Modifier.padding(top = 12.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.width(24.dp))
                Text("负载", Modifier.weight(1f), fontSize = 11.5.sp, color = c.onSurfaceVariantSummary)
                Box(Modifier.width(18.dp))
                Text("显存", Modifier.weight(1f), fontSize = 11.5.sp, color = c.onSurfaceVariantSummary)
            }
            gpus.forEach { g ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("${g.index}", Modifier.width(24.dp), fontSize = 13.sp, fontWeight = FontWeight.Medium, color = c.onSurfaceVariantSummary)
                    MeterPct(g.util / 100f, Modifier.weight(1f))
                    Box(Modifier.width(18.dp))
                    MeterPct(g.memRatio, Modifier.weight(1f), alert = true)
                }
            }
        }
    }
}

@Composable
private fun MeterPct(v: Float, modifier: Modifier, alert: Boolean = false) {
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        Meter(v, Modifier.weight(1f), alert = alert)
        Text("${(v * 100 + 0.5f).toInt()}%", Modifier.width(40.dp), fontSize = 12.5.sp, textAlign = TextAlign.End, maxLines = 1)
    }
}
