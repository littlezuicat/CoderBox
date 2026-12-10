package cn.zuicat.majing.ui.screen.settings

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.widget.Toast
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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.TextButton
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
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import cn.zuicat.majing.BuildConfig
import cn.zuicat.majing.R
import cn.zuicat.majing.majingApp
import cn.zuicat.majing.ui.LocalUiMode
import cn.zuicat.majing.ui.UiMode
import cn.zuicat.majing.ui.component.bottombar.LocalRailCenterObstructionStart
import cn.zuicat.majing.ui.component.bottombar.LocalRailTitleAlpha
import cn.zuicat.majing.ui.component.bottombar.miuixPageHorizontalInsets
import cn.zuicat.majing.ui.component.bottombar.miuixPageTopBarInsets
import cn.zuicat.majing.ui.component.material.ExpressiveScaffold
import cn.zuicat.majing.ui.component.material.SegmentedColumn
import cn.zuicat.majing.ui.component.material.SegmentedDropdownItem
import cn.zuicat.majing.ui.component.material.SegmentedListItem
import cn.zuicat.majing.ui.component.material.SegmentedSwitchItem
import cn.zuicat.majing.ui.navigation3.Navigator
import cn.zuicat.majing.ui.navigation3.Route
import cn.zuicat.majing.ui.remote.RemoteDesktopLauncher
import cn.zuicat.majing.ui.theme.LocalEnableBlur
import cn.zuicat.majing.ui.util.LocalPageBackdrop
import cn.zuicat.majing.ui.util.overScrollTopAppBar
import cn.zuicat.majing.ui.util.rememberBlurBackdrop
import cn.zuicat.majing.ui.util.shouldShowSplitPane
import cn.zuicat.majing.ui.viewmodel.SettingsViewModel
import coil3.compose.AsyncImage
import top.yukonga.miuix.kmp.basic.Card
import top.yukonga.miuix.kmp.basic.MiuixScrollBehavior
import top.yukonga.miuix.kmp.basic.Scaffold
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.blur.layerBackdrop
import top.yukonga.miuix.kmp.glass.GlassDropdownPreference
import top.yukonga.miuix.kmp.glass.GlassTopAppBar
import top.yukonga.miuix.kmp.preference.ArrowPreference
import top.yukonga.miuix.kmp.preference.SwitchPreference
import top.yukonga.miuix.kmp.theme.MiuixTheme
import top.yukonga.miuix.kmp.utils.scrollEndHaptic
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

@Composable
fun SettingPager(
    navigator: Navigator,
    bottomInnerPadding: Dp,
    isCurrentPage: Boolean,
) {
    val context = LocalContext.current
    val vm = viewModel<SettingsViewModel>(viewModelStoreOwner = majingApp)
    val uiState by vm.uiState.collectAsStateWithLifecycle()
    val loginWaitCode by vm.loginWaitCode.collectAsStateWithLifecycle()
    val toast by vm.toast.collectAsStateWithLifecycle()

    var showSyncDialog by remember { mutableStateOf(false) }
    var showKeyDialog by remember { mutableStateOf(false) }
    var showUnbindConfirm by remember { mutableStateOf(false) }

    LaunchedEffect(toast) {
        if (toast.isNotBlank()) {
            Toast.makeText(context, toast, Toast.LENGTH_SHORT).show()
            vm.clearToast()
        }
    }

    val copyText: (String, String) -> Unit = { label, text ->
        val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        cm.setPrimaryClip(ClipData.newPlainText(label, text))
        Toast.makeText(context, "已复制 $label", Toast.LENGTH_SHORT).show()
    }

    val startLogin = {
        vm.startAccountLogin { url ->
            runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) }
        }
    }

    val onSetUiModeIdx: (Int) -> Unit = { idx ->
        vm.setUiMode(if (idx == 1) UiMode.Material else UiMode.Miuix)
    }

    when (LocalUiMode.current) {
        UiMode.Miuix -> SettingPagerMiuix(
            uiState = uiState,
            bottomInnerPadding = bottomInnerPadding,
            onSetUiModeIndex = onSetUiModeIdx,
            onOpenTheme = { navigator.push(Route.ColorPalette) },
            onOpenAbout = { navigator.push(Route.About) },
            onAccountClick = { if (uiState.accountBound) showUnbindConfirm = true else startLogin() },
            onHostSyncClick = { showSyncDialog = true },
            onCopyDeviceId = { if (uiState.deviceId.isNotBlank()) copyText("本机用户 ID", uiState.deviceId) },
            onSshKeyClick = { showKeyDialog = true },
            onOpenHostShare = { RemoteDesktopLauncher.launchHostShareMode(context) },
            onSetExpNotify = vm::setExpNotifyLocal,
        )

        UiMode.Material -> SettingPagerMaterial(
            uiState = uiState,
            bottomInnerPadding = bottomInnerPadding,
            onSetUiModeIndex = onSetUiModeIdx,
            onOpenTheme = { navigator.push(Route.ColorPalette) },
            onOpenAbout = { navigator.push(Route.About) },
            onAccountClick = { if (uiState.accountBound) showUnbindConfirm = true else startLogin() },
            onHostSyncClick = { showSyncDialog = true },
            onCopyDeviceId = { if (uiState.deviceId.isNotBlank()) copyText("本机用户 ID", uiState.deviceId) },
            onSshKeyClick = { showKeyDialog = true },
            onOpenHostShare = { RemoteDesktopLauncher.launchHostShareMode(context) },
            onSetExpNotify = vm::setExpNotifyLocal,
        )
    }

    if (loginWaitCode != null) {
        AlertDialog(
            onDismissRequest = vm::cancelAccountLogin,
            title = { androidx.compose.material3.Text("等待码境网页授权") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    androidx.compose.material3.Text("请确认浏览器页面上的授权码与下方一致并点击「授权」：")
                    androidx.compose.material3.Text(
                        loginWaitCode.orEmpty(),
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.ExtraBold,
                        fontSize = 28.sp,
                    )
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                        androidx.compose.material3.Text("正在轮询授权结果…")
                    }
                }
            },
            confirmButton = {},
            dismissButton = { TextButton(onClick = vm::cancelAccountLogin) { androidx.compose.material3.Text("取消") } }
        )
    }

    if (showUnbindConfirm) {
        AlertDialog(
            onDismissRequest = { showUnbindConfirm = false },
            title = { androidx.compose.material3.Text("码境账号") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    androidx.compose.material3.Text("当前账号：${uiState.accountName} (@${uiState.accountUsername})")
                    if (uiState.accountEmail.isNotBlank()) {
                        androidx.compose.material3.Text("绑定邮箱：${uiState.accountEmail} (${if (uiState.accountEmailVerified) "已验证" else "未验证"})")
                    }
                }
            },
            confirmButton = {
                Button(onClick = {
                    showUnbindConfirm = false
                    vm.unbindAccount()
                }) { androidx.compose.material3.Text("解除绑定") }
            },
            dismissButton = {
                TextButton(onClick = { showUnbindConfirm = false }) { androidx.compose.material3.Text("关闭") }
            }
        )
    }

    if (showSyncDialog) {
        HostSyncDialog(
            uiState = uiState,
            onDismiss = { showSyncDialog = false },
            onEnable = vm::enableHostSync,
            onSyncNow = vm::syncHostsNow,
            onDisable = vm::disableHostSync,
        )
    }

    if (showKeyDialog) {
        val (pubKey, fp) = remember { vm.getUniversalPublicKey() }
        AlertDialog(
            onDismissRequest = { showKeyDialog = false },
            title = { androidx.compose.material3.Text("通用 Ed25519 密钥") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    androidx.compose.material3.Text("指纹：$fp", fontSize = 12.sp, fontFamily = FontFamily.Monospace)
                    androidx.compose.material3.Text(pubKey, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                    androidx.compose.material3.Text("提示：开启「主机云同步」后，将自动与电脑端 claude_toolbox_ed25519 密钥保持一致。", fontSize = 12.sp)
                }
            },
            confirmButton = {
                Button(onClick = { copyText("SSH 公钥", pubKey) }) { androidx.compose.material3.Text("复制公钥") }
            },
            dismissButton = {
                TextButton(onClick = { showKeyDialog = false }) { androidx.compose.material3.Text("关闭") }
            }
        )
    }
}

@Composable
private fun SettingPagerMiuix(
    uiState: SettingsUiState,
    bottomInnerPadding: Dp,
    onSetUiModeIndex: (Int) -> Unit,
    onOpenTheme: () -> Unit,
    onOpenAbout: () -> Unit,
    onAccountClick: () -> Unit,
    onHostSyncClick: () -> Unit,
    onCopyDeviceId: () -> Unit,
    onSshKeyClick: () -> Unit,
    onOpenHostShare: () -> Unit,
    onSetExpNotify: (Boolean) -> Unit,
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
                title = stringResource(R.string.settings),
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
            ) {
                item {
                    // Card 1: 码境账号 + 主机云同步
                    Card(modifier = Modifier.padding(top = 12.dp).fillMaxWidth()) {
                        ArrowPreference(
                            title = if (uiState.accountBound) uiState.accountName.ifBlank { "已绑定码境账号" } else "登录码境账号",
                            summary = if (uiState.accountBound) {
                                "@${uiState.accountUsername} · 点击查看或解绑"
                            } else {
                                "用于连接共享设备、PC ↔ 手机主机加密同步与实验邮件通知"
                            },
                            startAction = if (uiState.accountAvatar.isNotBlank()) {
                                {
                                    AsyncImage(
                                        model = uiState.accountAvatar,
                                        contentDescription = null,
                                        modifier = Modifier.padding(end = 12.dp).size(36.dp).clip(CircleShape),
                                    )
                                }
                            } else null,
                            onClick = onAccountClick,
                        )
                        val syncSub = when {
                            uiState.syncBusy -> "同步中…"
                            uiState.syncEnabled -> {
                                val t = if (uiState.syncLastOk > 0L) {
                                    SimpleDateFormat("MM-dd HH:mm", Locale.getDefault()).format(Date(uiState.syncLastOk * 1000L))
                                } else "刚刚"
                                "已开启端到端加密同步 · 上次：$t"
                            }
                            else -> "端到端加密同步电脑端 SSH 主机列表、密码与通用密钥"
                        }
                        ArrowPreference(
                            title = "主机云同步（PC ↔ 手机）",
                            summary = syncSub,
                            onClick = onHostSyncClick,
                        )
                    }

                    // Card 2: 外观与主题（完整保留 KernelSU Miuix / Material 3 双模式 + ColorPaletteScreen）
                    Card(modifier = Modifier.padding(top = 12.dp).fillMaxWidth()) {
                        GlassDropdownPreference(
                            backdrop = LocalPageBackdrop.current,
                            title = stringResource(R.string.settings_ui_mode),
                            summary = stringResource(R.string.settings_ui_mode_summary),
                            items = UiMode.entries.map { it.name },
                            selectedIndex = if (uiState.uiMode == UiMode.Material.value) 1 else 0,
                            onSelectedIndexChange = onSetUiModeIndex,
                        )
                        ArrowPreference(
                            title = stringResource(R.string.settings_theme),
                            summary = stringResource(R.string.settings_theme_summary),
                            onClick = onOpenTheme,
                        )
                    }

                    // Card 3: 本机 ID / SSH 密钥 / 共享手机屏幕
                    Card(modifier = Modifier.padding(top = 12.dp).fillMaxWidth()) {
                        ArrowPreference(
                            title = "本机 9 位用户 ID",
                            summary = uiState.deviceId.ifBlank { "生成中…" } + "（点击复制）",
                            onClick = onCopyDeviceId,
                        )
                        ArrowPreference(
                            title = "通用 SSH 密钥（Ed25519）",
                            summary = "查看公钥指纹并复制，与 PC 端通用密钥互通",
                            onClick = onSshKeyClick,
                        )
                        ArrowPreference(
                            title = "共享手机屏幕（被控模式）",
                            summary = "通过内置 RustDesk 开启手机端录屏与无障碍被控",
                            onClick = onOpenHostShare,
                        )
                    }

                    // Card 4: 通知与关于
                    Card(modifier = Modifier.padding(top = 12.dp).fillMaxWidth()) {
                        SwitchPreference(
                            title = "实验结束本地通知",
                            summary = "扫描发现已订阅的训练任务结束时发出通知",
                            checked = uiState.expNotifyLocal,
                            onCheckedChange = onSetExpNotify,
                        )
                        ArrowPreference(
                            title = "关于码境工具箱",
                            summary = "v${BuildConfig.VERSION_NAME} · 基于 KernelSU UI 与 RustDesk 1.5.5",
                            onClick = onOpenAbout,
                        )
                    }

                    Spacer(Modifier.height(bottomInnerPadding + 20.dp))
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SettingPagerMaterial(
    uiState: SettingsUiState,
    bottomInnerPadding: Dp,
    onSetUiModeIndex: (Int) -> Unit,
    onOpenTheme: () -> Unit,
    onOpenAbout: () -> Unit,
    onAccountClick: () -> Unit,
    onHostSyncClick: () -> Unit,
    onCopyDeviceId: () -> Unit,
    onSshKeyClick: () -> Unit,
    onOpenHostShare: () -> Unit,
    onSetExpNotify: (Boolean) -> Unit,
) {
    ExpressiveScaffold(
        topBar = { TopAppBar(title = { androidx.compose.material3.Text(stringResource(R.string.settings)) }) }
    ) { innerPadding ->
        LazyColumn(
            modifier = Modifier.fillMaxSize().padding(horizontal = 16.dp),
            contentPadding = innerPadding,
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            item {
                SegmentedColumn(
                    content = listOf(
                        {
                            SegmentedListItem(
                                headlineContent = { androidx.compose.material3.Text(if (uiState.accountBound) uiState.accountName else "登录码境账号") },
                                supportingContent = { androidx.compose.material3.Text(if (uiState.accountBound) "@${uiState.accountUsername}" else "共享设备与主机云同步必需") },
                                onClick = onAccountClick,
                            )
                        },
                        {
                            SegmentedListItem(
                                headlineContent = { androidx.compose.material3.Text("主机云同步（PC ↔ 手机）") },
                                supportingContent = { androidx.compose.material3.Text(if (uiState.syncEnabled) "已开启端到端加密同步" else "未开启") },
                                onClick = onHostSyncClick,
                            )
                        }
                    )
                )
            }
            item {
                SegmentedColumn(
                    content = listOf(
                        {
                            SegmentedDropdownItem(
                                title = stringResource(R.string.settings_ui_mode),
                                summary = stringResource(R.string.settings_ui_mode_summary),
                                items = UiMode.entries.map { it.name },
                                selectedIndex = if (uiState.uiMode == UiMode.Material.value) 1 else 0,
                                onItemSelected = onSetUiModeIndex,
                            )
                        },
                        {
                            SegmentedListItem(
                                headlineContent = { androidx.compose.material3.Text(stringResource(R.string.settings_theme)) },
                                supportingContent = { androidx.compose.material3.Text(stringResource(R.string.settings_theme_summary)) },
                                onClick = onOpenTheme,
                            )
                        }
                    )
                )
            }
            item {
                SegmentedColumn(
                    content = listOf(
                        {
                            SegmentedListItem(
                                headlineContent = { androidx.compose.material3.Text("本机用户 ID：${uiState.deviceId}") },
                                supportingContent = { androidx.compose.material3.Text("点击复制") },
                                onClick = onCopyDeviceId,
                            )
                        },
                        {
                            SegmentedListItem(
                                headlineContent = { androidx.compose.material3.Text("通用 SSH 密钥（Ed25519）") },
                                onClick = onSshKeyClick,
                            )
                        },
                        {
                            SegmentedListItem(
                                headlineContent = { androidx.compose.material3.Text("共享手机屏幕（被控模式）") },
                                onClick = onOpenHostShare,
                            )
                        },
                        {
                            SegmentedSwitchItem(
                                title = "实验结束本地通知",
                                checked = uiState.expNotifyLocal,
                                onCheckedChange = onSetExpNotify,
                            )
                        },
                        {
                            SegmentedListItem(
                                headlineContent = { androidx.compose.material3.Text("关于码境工具箱") },
                                supportingContent = { androidx.compose.material3.Text("v${BuildConfig.VERSION_NAME}") },
                                onClick = onOpenAbout,
                            )
                        }
                    )
                )
            }
            item { Spacer(Modifier.height(bottomInnerPadding + 16.dp)) }
        }
    }
}

@Composable
private fun HostSyncDialog(
    uiState: SettingsUiState,
    onDismiss: () -> Unit,
    onEnable: (String) -> Unit,
    onSyncNow: () -> Unit,
    onDisable: () -> Unit,
) {
    var password by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { androidx.compose.material3.Text("主机云同步（PC ↔ 手机）") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                androidx.compose.material3.Text(
                    "采用 Argon2id + AES-256-GCM 端到端加密，服务器仅保存密文，与电脑端「设置 → 主机云同步」100% 互通。",
                    fontSize = 12.5.sp,
                )
                if (!uiState.accountBound) {
                    androidx.compose.material3.Text("请先在设置页登录码境账号。")
                } else if (uiState.syncEnabled) {
                    androidx.compose.material3.Text("状态：已开启（密钥已由 Android Keystore 加密保存，日常同步无需口令）")
                    if (uiState.syncMessage.isNotBlank()) {
                        androidx.compose.material3.Text(uiState.syncMessage, fontSize = 12.sp)
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(onClick = onSyncNow, enabled = !uiState.syncBusy) {
                            androidx.compose.material3.Text(if (uiState.syncBusy) "同步中…" else "立即同步")
                        }
                        OutlinedButton(onClick = onDisable, enabled = !uiState.syncBusy) {
                            androidx.compose.material3.Text("关闭同步")
                        }
                    }
                } else {
                    OutlinedTextField(
                        value = password,
                        onValueChange = { password = it },
                        label = { androidx.compose.material3.Text("同步口令（与电脑端保持一致，至少 4 位）") },
                        visualTransformation = PasswordVisualTransformation(),
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        },
        confirmButton = {
            if (uiState.accountBound && !uiState.syncEnabled) {
                Button(
                    enabled = !uiState.syncBusy && password.length >= 4,
                    onClick = { onEnable(password) },
                ) { androidx.compose.material3.Text(if (uiState.syncBusy) "正在解密/同步…" else "开启并同步") }
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { androidx.compose.material3.Text("关闭") }
        }
    )
}
