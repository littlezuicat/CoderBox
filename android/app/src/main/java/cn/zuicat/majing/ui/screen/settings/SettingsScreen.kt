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
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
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
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import cn.zuicat.majing.BuildConfig
import cn.zuicat.majing.R
import cn.zuicat.majing.majingApp
import cn.zuicat.majing.ui.component.bottombar.LocalRailCenterObstructionStart
import cn.zuicat.majing.ui.component.bottombar.LocalRailTitleAlpha
import cn.zuicat.majing.ui.component.bottombar.miuixPageHorizontalInsets
import cn.zuicat.majing.ui.component.bottombar.miuixPageTopBarInsets
import cn.zuicat.majing.ui.component.dialog.AppDialog
import cn.zuicat.majing.ui.navigation3.Navigator
import cn.zuicat.majing.ui.navigation3.Route
import cn.zuicat.majing.ui.remote.RemoteDesktopLauncher
import cn.zuicat.majing.ui.theme.LocalEnableBlur
import cn.zuicat.majing.ui.util.overScrollTopAppBar
import cn.zuicat.majing.ui.util.rememberBlurBackdrop
import cn.zuicat.majing.ui.util.shouldShowSplitPane
import cn.zuicat.majing.ui.viewmodel.SettingsViewModel
import coil3.compose.AsyncImage
import top.yukonga.miuix.kmp.basic.ButtonDefaults
import top.yukonga.miuix.kmp.basic.Card
import top.yukonga.miuix.kmp.basic.InfiniteProgressIndicator
import top.yukonga.miuix.kmp.basic.MiuixScrollBehavior
import top.yukonga.miuix.kmp.basic.Scaffold
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.basic.TextButton
import top.yukonga.miuix.kmp.basic.TextField
import top.yukonga.miuix.kmp.blur.layerBackdrop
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
    val pendingLogin by vm.pendingLogin.collectAsStateWithLifecycle()
    val toast by vm.toast.collectAsStateWithLifecycle()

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

    val openVerification: (String) -> Unit = { url ->
        try {
            context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
        } catch (_: android.content.ActivityNotFoundException) {
            Toast.makeText(context, "找不到可打开授权网页的浏览器", Toast.LENGTH_SHORT).show()
        }
    }

    SettingPagerMiuix(
        uiState = uiState,
        bottomInnerPadding = bottomInnerPadding,
        onOpenTheme = { navigator.push(Route.ColorPalette) },
        onOpenAbout = { navigator.push(Route.About) },
        onAccountClick = { if (uiState.accountBound) showUnbindConfirm = true else vm.startAccountLogin(openVerification) },
        onHostSyncClick = { if (!uiState.accountBound) vm.startAccountLogin(openVerification) },
        onCopyDeviceId = { if (uiState.deviceId.isNotBlank()) copyText("本机用户 ID", uiState.deviceId) },
        onSshKeyClick = { showKeyDialog = true },
        onOpenHostShare = { RemoteDesktopLauncher.launchHostShareMode(context) },
        onSetExpNotify = vm::setExpNotifyLocal,
    )

    pendingLogin?.let { login ->
        AppDialog(
            onDismissRequest = vm::cancelAccountLogin,
            title = "等待码境网页授权",
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("请核对浏览器页面上的授权码，然后点击「授权」。")
                    Text(
                        login.userCode,
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.ExtraBold,
                        fontSize = 28.sp,
                    )
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        InfiniteProgressIndicator(Modifier.size(20.dp))
                        Text("等待授权结果…")
                    }
                }
            },
            confirmButton = {
                TextButton(
                    "打开授权页",
                    onClick = { openVerification(login.verificationUrl) },
                    colors = ButtonDefaults.textButtonColorsPrimary(),
                )
            },
            dismissButton = { TextButton("取消", onClick = vm::cancelAccountLogin) }
        )
    }

    if (showUnbindConfirm) {
        AppDialog(
            onDismissRequest = { showUnbindConfirm = false },
            title = "码境账号",
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("当前账号：${uiState.accountName} (@${uiState.accountUsername})")
                    if (uiState.accountEmail.isNotBlank()) {
                        Text("绑定邮箱：${uiState.accountEmail} (${if (uiState.accountEmailVerified) "已验证" else "未验证"})")
                    }
                }
            },
            confirmButton = {
                TextButton("解除绑定", onClick = {
                    showUnbindConfirm = false
                    vm.unbindAccount()
                }, colors = ButtonDefaults.textButtonColorsPrimary())
            },
            dismissButton = {
                TextButton("关闭", onClick = { showUnbindConfirm = false })
            }
        )
    }

    if (showKeyDialog) {
        val (pubKey, fp) = remember { vm.getUniversalPublicKey() }
        AppDialog(
            onDismissRequest = { showKeyDialog = false },
            title = "通用 Ed25519 密钥",
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("指纹：$fp", fontSize = 12.sp, fontFamily = FontFamily.Monospace)
                    Text(pubKey, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                    Text("登录码境账号后，Windows / macOS / Android 三端自动共用同一把通用密钥。", fontSize = 12.sp)
                }
            },
            confirmButton = {
                TextButton(
                    "复制公钥",
                    onClick = { copyText("SSH 公钥", pubKey) },
                    colors = ButtonDefaults.textButtonColorsPrimary(),
                )
            },
            dismissButton = {
                TextButton("关闭", onClick = { showKeyDialog = false })
            }
        )
    }
}

@Composable
private fun SettingPagerMiuix(
    uiState: SettingsUiState,
    bottomInnerPadding: Dp,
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
                            !uiState.accountBound -> "登录码境账号后，自动在 Windows / macOS / Android 三端同步 SSH 设备与通用密钥"
                            uiState.syncBusy -> "正在自动同步…"
                            uiState.syncMessage.isNotBlank() -> "自动同步暂未成功：${uiState.syncMessage}"
                            uiState.syncLastOk > 0L -> {
                                val t = SimpleDateFormat("MM-dd HH:mm", Locale.getDefault()).format(Date(uiState.syncLastOk * 1000L))
                                "已自动同步（${uiState.syncCount} 台 · $t）"
                            }
                            else -> "已开启三端自动同步（Windows / macOS / Android）"
                        }
                        ArrowPreference(
                            title = "SSH 设备自动云同步",
                            summary = syncSub,
                            onClick = onHostSyncClick,
                        )
                    }

                    // Card 2: 外观与主题
                    Card(modifier = Modifier.padding(top = 12.dp).fillMaxWidth()) {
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
