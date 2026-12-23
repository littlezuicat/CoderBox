package cn.zuicat.majing.ui.screen

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.runtime.Composable
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import cn.zuicat.majing.core.HostMonitor
import cn.zuicat.majing.core.SshManager
import cn.zuicat.majing.data.model.GpuCard
import cn.zuicat.majing.data.model.HostState
import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.ui.component.Meter
import cn.zuicat.majing.ui.component.PlainButton
import cn.zuicat.majing.ui.component.PrimaryButton
import cn.zuicat.majing.ui.component.gb
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import top.yukonga.miuix.kmp.basic.Card
import top.yukonga.miuix.kmp.basic.InfiniteProgressIndicator
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.theme.MiuixTheme

@Composable
fun MonitorPage(host: SshHost, s: HostState, padding: PaddingValues, onEdit: () -> Unit) {
    val st = s.stats
    if (s.online != true || st == null) {
        Offline(host, s, padding, onEdit)
        return
    }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = padding, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        items(st.gpus, key = { it.index }) { GpuPanel(it) }
        item(key = "sys") {
            Card(Modifier.fillMaxWidth(), insideMargin = PaddingValues(18.dp)) {
                Text(st.os, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(bottom = 14.dp))
                Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    Line("CPU", "${st.cpuPct}%", st.cpuPct / 100f, false)
                    if (st.memTotal > 0) Line("内存", "${gb(st.memUsed).removeSuffix(" GB")} / ${gb(st.memTotal)}", st.memRatio, true)
                    st.disks.forEach { d -> Line(if (d.mount == "/") "硬盘" else d.mount, "${gb(d.used)} / ${gb(d.total)}", d.ratio, true) }
                }
            }
        }
    }
}

@Composable
private fun Line(name: String, value: String, ratio: Float, alert: Boolean) {
    Column(verticalArrangement = Arrangement.spacedBy(7.dp)) {
        Row {
            Text(name, Modifier.weight(1f), fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(value, fontSize = 14.sp, color = MiuixTheme.colorScheme.onSurfaceVariantSummary, maxLines = 1)
        }
        Meter(ratio, Modifier.fillMaxWidth(), alert = alert)
    }
}

@Composable
private fun GpuPanel(g: GpuCard) {
    val c = MiuixTheme.colorScheme
    Card(Modifier.fillMaxWidth(), insideMargin = PaddingValues(18.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(bottom = 12.dp)) {
            Text("GPU ${g.index}", Modifier.weight(1f), fontSize = 16.sp, fontWeight = FontWeight.SemiBold)
            Text(listOfNotNull(gpuSummary(listOf(g)), g.temp.takeIf { it > 0 }?.let { "$it°C" }).joinToString(" · "), fontSize = 13.5.sp, color = c.onSurfaceVariantSummary, maxLines = 1)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(22.dp)) {
            Big("负载", "${g.util}", "%", g.util / 100f, false, Modifier.weight(1f))
            Big("显存", mem(g.memUsedMb), " / ${mem(g.memTotalMb)} GB", g.memRatio, true, Modifier.weight(1f))
        }
    }
}

/** 显存：不到 10 GB 留一位小数。 */
private fun mem(mb: Int): String = (mb / 1024.0).let { if (it < 9.95 && mb % 1024 != 0) "%.1f".format(it) else "%.0f".format(it) }

@Composable
private fun Big(name: String, value: String, unit: String, ratio: Float, alert: Boolean, modifier: Modifier) {
    val c = MiuixTheme.colorScheme
    Column(modifier) {
        Text(name, fontSize = 13.sp, color = c.onSurfaceVariantSummary)
        Row(Modifier.padding(top = 2.dp, bottom = 9.dp)) {
            Text(value, Modifier.alignByBaseline(), fontSize = 32.sp, fontWeight = FontWeight.Bold, maxLines = 1)
            Text(unit, Modifier.alignByBaseline(), fontSize = 14.sp, color = c.onSurfaceVariantSummary, maxLines = 1)
        }
        Meter(ratio, Modifier.fillMaxWidth(), height = 7.dp, alert = alert)
    }
}

@Composable
private fun Offline(host: SshHost, s: HostState, padding: PaddingValues, onEdit: () -> Unit) {
    val scope = rememberCoroutineScope()
    Box(Modifier.fillMaxSize().padding(padding), contentAlignment = Alignment.Center) {
        if (s.online != false || s.checking) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                InfiniteProgressIndicator()
                Text("连接中", fontSize = 15.sp, color = MiuixTheme.colorScheme.onSurfaceVariantSummary)
            }
            return@Box
        }
        Column(Modifier.fillMaxWidth().padding(horizontal = 26.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(if (s.hostKeyChanged) "主机的公钥变了" else "没连上", fontSize = 19.sp, fontWeight = FontWeight.SemiBold)
            Text(s.error, fontSize = 14.sp, textAlign = TextAlign.Center, color = MiuixTheme.colorScheme.onSurfaceVariantSummary, modifier = Modifier.padding(bottom = 8.dp))
            if (s.hostKeyChanged) PrimaryButton("是我重装的，信任新公钥", danger = true) {
                scope.launch {
                    withContext(Dispatchers.IO) { SshManager.trustNewHostKey(host) }
                    HostMonitor.refresh(host.alias)
                }
            } else PrimaryButton("重试") { HostMonitor.refresh(host.alias) }
            PlainButton("编辑主机", onClick = onEdit)
        }
    }
}
