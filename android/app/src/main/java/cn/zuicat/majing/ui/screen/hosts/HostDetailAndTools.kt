package cn.zuicat.majing.ui.screen.hosts

import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.InsertDriveFile
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.CreateNewFolder
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.DesktopWindows
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material.icons.rounded.Upload
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import cn.zuicat.majing.data.model.SftpEntry
import cn.zuicat.majing.majingApp
import cn.zuicat.majing.ui.navigation3.LocalNavigator
import cn.zuicat.majing.ui.navigation3.Route
import cn.zuicat.majing.ui.remote.RemoteDesktopLauncher
import cn.zuicat.majing.ui.viewmodel.HostViewModel
import cn.zuicat.majing.ui.viewmodel.SftpViewModel
import cn.zuicat.majing.ui.viewmodel.TerminalViewModel
import top.yukonga.miuix.kmp.basic.Card

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HostDetailScreen(alias: String) {
    val navigator = LocalNavigator.current
    val context = LocalContext.current
    val vm = viewModel<HostViewModel>(viewModelStoreOwner = majingApp)
    val state by vm.uiState.collectAsStateWithLifecycle()
    val host = state.hosts.find { it.alias == alias }
    val rt = state.runtime[alias]

    var showEdit by remember { mutableStateOf(false) }
    var showDeleteConfirm by remember { mutableStateOf(false) }

    LaunchedEffect(alias) {
        if (rt == null) vm.probeOne(alias)
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(alias, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                navigationIcon = {
                    IconButton(onClick = { navigator.pop() }) {
                        Icon(Icons.AutoMirrored.Rounded.ArrowBack, "返回")
                    }
                },
                actions = {
                    IconButton(onClick = { vm.probeOne(alias) }) { Icon(Icons.Rounded.Refresh, "刷新") }
                    if (host != null) {
                        IconButton(onClick = { showEdit = true }) { Icon(Icons.Rounded.Edit, "编辑") }
                        IconButton(onClick = { showDeleteConfirm = true }) { Icon(Icons.Rounded.Delete, "删除") }
                    }
                }
            )
        }
    ) { padding ->
        if (host == null) {
            Box(Modifier.fillMaxSize().padding(padding), contentAlignment = Alignment.Center) {
                Text("主机不存在或已删除")
            }
            return@Scaffold
        }
        LazyColumn(
            modifier = Modifier.fillMaxSize().padding(padding).padding(horizontal = 14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            item {
                Spacer(Modifier.height(4.dp))
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text("快捷操控", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            Button(
                                onClick = {
                                    vm.prepareRemoteDesktop(alias) { target ->
                                        RemoteDesktopLauncher.launch(context, target)
                                    }
                                },
                                modifier = Modifier.weight(1f),
                                shape = RoundedCornerShape(14.dp),
                            ) {
                                Icon(Icons.Rounded.DesktopWindows, null, Modifier.size(18.dp))
                                Spacer(Modifier.width(6.dp))
                                Text("远程桌面")
                            }
                            OutlinedButton(
                                onClick = {
                                    vm.prepareRemoteDesktop(alias, forceRelay = true) { target ->
                                        RemoteDesktopLauncher.launch(context, target)
                                    }
                                },
                                shape = RoundedCornerShape(14.dp),
                            ) {
                                Text("中转桌面")
                            }
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            FilledTonalButton(
                                onClick = { navigator.push(Route.Terminal(alias)) },
                                modifier = Modifier.weight(1f),
                                shape = RoundedCornerShape(14.dp),
                            ) {
                                Icon(Icons.Rounded.Terminal, null, Modifier.size(18.dp))
                                Spacer(Modifier.width(6.dp))
                                Text("SSH 终端")
                            }
                            FilledTonalButton(
                                onClick = { navigator.push(Route.Sftp(alias)) },
                                modifier = Modifier.weight(1f),
                                shape = RoundedCornerShape(14.dp),
                            ) {
                                Icon(Icons.Rounded.Folder, null, Modifier.size(18.dp))
                                Spacer(Modifier.width(6.dp))
                                Text("SFTP 文件")
                            }
                        }
                    }
                }
            }

            item {
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text("连接信息", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                        Text("主地址：${host.user}@${host.host}:${host.port}", fontSize = 13.sp, fontFamily = FontFamily.Monospace)
                        if (host.extraAddrs.isNotEmpty()) {
                            Text("备用地址：${host.extraAddrs.joinToString(", ")}", fontSize = 13.sp)
                        }
                        if (host.proxyJump.isNotBlank()) {
                            Text("跳板机：${host.proxyJump}", fontSize = 13.sp)
                        }
                        rt?.sysInfo?.let { s ->
                            Spacer(Modifier.height(4.dp))
                            Text(
                                "系统：${s.os} · CPU ${s.cpuPct}% · 内存 ${"%.1f".format(s.memUsedGb)}/${"%.1f".format(s.memTotalGb)}G · 磁盘 ${s.diskUsedGb.toInt()}/${s.diskTotalGb.toInt()}G",
                                fontSize = 12.sp,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                }
            }

            if (rt != null && rt.gpus.isNotEmpty()) {
                item {
                    Card(modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            Text("GPU 实时状态（${rt.gpus.size} 卡）", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                            rt.gpus.forEach { g ->
                                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                        Text("GPU ${g.index} · ${g.name}", fontSize = 13.sp, fontWeight = FontWeight.Medium)
                                        Text("${g.tempC}°C", fontSize = 12.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                    val memRatio = if (g.memTotalMb > 0) g.memUsedMb.toFloat() / g.memTotalMb else 0f
                                    LinearProgressIndicator(
                                        progress = { memRatio.coerceIn(0f, 1f) },
                                        modifier = Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(3.dp)),
                                    )
                                    Text(
                                        "显存 ${g.memUsedMb} / ${g.memTotalMb} MB · 利用率 ${g.utilPct}%",
                                        fontSize = 12.sp,
                                        fontFamily = FontFamily.Monospace,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                            }
                        }
                    }
                }
            }

            item { Spacer(Modifier.height(24.dp)) }
        }
    }

    if (showEdit && host != null) {
        AddEditHostDialog(
            initial = host,
            onDismiss = { showEdit = false },
            onSave = { updated, old ->
                showEdit = false
                vm.saveHost(updated, old)
                if (updated.alias != alias) navigator.replace(Route.HostDetail(updated.alias))
            },
            onShareShortcut = { _, _ -> showEdit = false },
        )
    }

    if (showDeleteConfirm) {
        AlertDialog(
            onDismissRequest = { showDeleteConfirm = false },
            title = { Text("删除主机 $alias？") },
            text = { Text("仅从本地列表移除（若已开启主机云同步，将在下次同步时同步删除）。") },
            confirmButton = {
                Button(onClick = {
                    showDeleteConfirm = false
                    vm.deleteHost(alias)
                    navigator.pop()
                }) { Text("删除") }
            },
            dismissButton = {
                TextButton(onClick = { showDeleteConfirm = false }) { Text("取消") }
            }
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TerminalScreen(alias: String) {
    val navigator = LocalNavigator.current
    val vm = viewModel<TerminalViewModel>()
    val state by vm.uiState.collectAsStateWithLifecycle()
    val listState = rememberLazyListState()
    var cmdInput by remember { mutableStateOf("") }

    LaunchedEffect(alias) { vm.connect(alias) }
    DisposableEffect(Unit) { onDispose { vm.disconnect() } }
    LaunchedEffect(state.outputLines.size) {
        if (state.outputLines.isNotEmpty()) {
            listState.animateScrollToItem(state.outputLines.lastIndex)
        }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text(alias, fontSize = 16.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(
                            when {
                                state.connecting -> "连接中…"
                                state.connected -> "SSH 已连接"
                                else -> "未连接"
                            },
                            fontSize = 11.sp,
                            color = if (state.connected) Color(0xFF4CAF50) else MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                },
                navigationIcon = {
                    IconButton(onClick = { navigator.pop() }) {
                        Icon(Icons.AutoMirrored.Rounded.ArrowBack, "返回")
                    }
                },
                actions = {
                    IconButton(onClick = { vm.connect(alias) }) {
                        Icon(Icons.Rounded.Refresh, "重连")
                    }
                }
            )
        }
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .imePadding()
                .background(Color(0xFF101318))
        ) {
            LazyColumn(
                state = listState,
                modifier = Modifier.weight(1f).fillMaxWidth().padding(horizontal = 10.dp, vertical = 6.dp),
            ) {
                items(state.outputLines) { line ->
                    Text(
                        text = line.removePrefix("\u200B"),
                        color = Color(0xFFE6EDF3),
                        fontFamily = FontFamily.Monospace,
                        fontSize = 12.5.sp,
                        lineHeight = 17.sp,
                    )
                }
            }

            // Quick terminal shortcut keys bar
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(Color(0xFF1A1F29))
                    .horizontalScroll(rememberScrollState())
                    .padding(horizontal = 8.dp, vertical = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                val keys = listOf(
                    "Ctrl+C" to "\u0003",
                    "Ctrl+D" to "\u0004",
                    "Tab" to "\t",
                    "Esc" to "\u001B",
                    "↑" to "\u001B[A",
                    "↓" to "\u001B[B",
                    "nvidia-smi" to "nvidia-smi\n",
                    "ls -la" to "ls -la\n",
                    "clear" to "clear\n",
                )
                keys.forEach { (label, raw) ->
                    Surface(
                        color = Color(0xFF283142),
                        shape = RoundedCornerShape(8.dp),
                        modifier = Modifier.clickable { vm.sendRaw(raw) },
                    ) {
                        Text(
                            label,
                            color = Color(0xFFDCE4F2),
                            fontSize = 12.sp,
                            fontFamily = FontFamily.Monospace,
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                        )
                    }
                }
            }

            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(Color(0xFF161B22))
                    .padding(8.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                OutlinedTextField(
                    value = cmdInput,
                    onValueChange = { cmdInput = it },
                    placeholder = { Text("输入命令后回车发送", fontSize = 13.sp) },
                    singleLine = true,
                    modifier = Modifier.weight(1f),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                    keyboardActions = KeyboardActions(onSend = {
                        vm.sendLine(cmdInput)
                        cmdInput = ""
                    })
                )
                IconButton(onClick = {
                    vm.sendLine(cmdInput)
                    cmdInput = ""
                }) {
                    Icon(Icons.AutoMirrored.Rounded.Send, "发送", tint = Color(0xFF5DB7FD))
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SftpScreen(alias: String, initialPath: String = "") {
    val navigator = LocalNavigator.current
    val context = LocalContext.current
    val vm = viewModel<SftpViewModel>()
    val state by vm.uiState.collectAsStateWithLifecycle()

    var showMkdir by remember { mutableStateOf(false) }
    var newDirName by remember { mutableStateOf("") }
    var selectedEntry by remember { mutableStateOf<SftpEntry?>(null) }

    val uploadLauncher = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri != null) vm.uploadUri(context, uri)
    }

    LaunchedEffect(alias, initialPath) { vm.load(alias, initialPath) }
    LaunchedEffect(state.toastMessage) {
        if (state.toastMessage.isNotBlank()) {
            Toast.makeText(context, state.toastMessage, Toast.LENGTH_SHORT).show()
            vm.clearToast()
        }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text("$alias · SFTP", fontSize = 16.sp)
                        Text(
                            state.currentPath.ifBlank { "/" },
                            fontSize = 11.sp,
                            fontFamily = FontFamily.Monospace,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                },
                navigationIcon = {
                    IconButton(onClick = { navigator.pop() }) {
                        Icon(Icons.AutoMirrored.Rounded.ArrowBack, "返回")
                    }
                },
                actions = {
                    IconButton(onClick = { uploadLauncher.launch("*/*") }) { Icon(Icons.Rounded.Upload, "上传文件") }
                    IconButton(onClick = { showMkdir = true }) { Icon(Icons.Rounded.CreateNewFolder, "新建目录") }
                    IconButton(onClick = { vm.load(alias, state.currentPath) }) { Icon(Icons.Rounded.Refresh, "刷新") }
                }
            )
        }
    ) { padding ->
        Column(Modifier.fillMaxSize().padding(padding)) {
            if (state.loading) LinearProgressIndicator(Modifier.fillMaxWidth())
            if (state.error.isNotBlank()) {
                Text(state.error, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(16.dp))
            }
            LazyColumn(
                modifier = Modifier.fillMaxSize().padding(horizontal = 12.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (state.currentPath.isNotBlank() && state.currentPath != "/") {
                    item {
                        Card(modifier = Modifier.fillMaxWidth().clickable { vm.goUp() }) {
                            Row(Modifier.padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
                                Icon(Icons.Rounded.Folder, null, tint = MaterialTheme.colorScheme.primary)
                                Spacer(Modifier.width(12.dp))
                                Text(".. （返回上一级）", fontWeight = FontWeight.Medium)
                            }
                        }
                    }
                }
                items(state.entries, key = { it.path }) { entry ->
                    Card(
                        modifier = Modifier.fillMaxWidth().clickable {
                            if (entry.isDir) vm.load(alias, entry.path) else selectedEntry = entry
                        }
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth().padding(14.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(
                                if (entry.isDir) Icons.Rounded.Folder else Icons.AutoMirrored.Rounded.InsertDriveFile,
                                contentDescription = null,
                                tint = if (entry.isDir) Color(0xFF42A5F5) else MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            Spacer(Modifier.width(12.dp))
                            Column(Modifier.weight(1f)) {
                                Text(entry.name, fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                Text(
                                    "${entry.permissions} · ${if (entry.isDir) "目录" else fmtSize(entry.size)}",
                                    fontSize = 11.sp,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                            if (!entry.isDir) {
                                IconButton(onClick = { vm.download(entry) }) {
                                    Icon(Icons.Rounded.Download, "下载", Modifier.size(20.dp))
                                }
                            }
                        }
                    }
                }
                item { Spacer(Modifier.height(20.dp)) }
            }
        }
    }

    selectedEntry?.let { entry ->
        AlertDialog(
            onDismissRequest = { selectedEntry = null },
            title = { Text(entry.name, maxLines = 2, overflow = TextOverflow.Ellipsis) },
            text = { Text("路径：${entry.path}\n大小：${fmtSize(entry.size)}\n权限：${entry.permissions}") },
            confirmButton = {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = {
                        selectedEntry = null
                        vm.previewText(entry)
                    }) { Text("查看文本") }
                    Button(onClick = {
                        selectedEntry = null
                        vm.download(entry)
                    }) { Text("下载") }
                }
            },
            dismissButton = {
                TextButton(onClick = {
                    selectedEntry = null
                    vm.deleteEntry(entry)
                }) { Text("删除", color = MaterialTheme.colorScheme.error) }
            }
        )
    }

    if (state.previewContent != null) {
        AlertDialog(
            onDismissRequest = vm::closePreview,
            title = { Text(state.previewTitle, maxLines = 1, overflow = TextOverflow.Ellipsis) },
            text = {
                Box(Modifier.height(380.dp).verticalScroll(rememberScrollState())) {
                    Text(state.previewContent.orEmpty(), fontFamily = FontFamily.Monospace, fontSize = 11.5.sp)
                }
            },
            confirmButton = { TextButton(onClick = vm::closePreview) { Text("关闭") } },
        )
    }

    if (showMkdir) {
        AlertDialog(
            onDismissRequest = { showMkdir = false },
            title = { Text("新建目录") },
            text = {
                OutlinedTextField(
                    value = newDirName,
                    onValueChange = { newDirName = it },
                    label = { Text("目录名") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
            },
            confirmButton = {
                Button(enabled = newDirName.isNotBlank(), onClick = {
                    vm.mkdir(newDirName)
                    newDirName = ""
                    showMkdir = false
                }) { Text("创建") }
            },
            dismissButton = { TextButton(onClick = { showMkdir = false }) { Text("取消") } }
        )
    }
}

private fun fmtSize(bytes: Long): String = when {
    bytes < 1024 -> "$bytes B"
    bytes < 1024 * 1024 -> "${"%.1f".format(bytes / 1024.0)} KB"
    bytes < 1024L * 1024 * 1024 -> "${"%.1f".format(bytes / (1024.0 * 1024.0))} MB"
    else -> "${"%.2f".format(bytes / (1024.0 * 1024.0 * 1024.0))} GB"
}
