package cn.zuicat.majing.ui.screen

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import cn.zuicat.majing.BuildConfig
import cn.zuicat.majing.core.AccountClient
import cn.zuicat.majing.core.UpdateChecker
import cn.zuicat.majing.data.repository.HostRepository
import cn.zuicat.majing.data.repository.Settings
import cn.zuicat.majing.ui.component.Avatar
import cn.zuicat.majing.ui.component.Notice
import cn.zuicat.majing.ui.component.attempt
import cn.zuicat.majing.ui.navigation3.LocalNavigator
import cn.zuicat.majing.ui.navigation3.Route
import cn.zuicat.majing.ui.util.LocalPageBackdrop
import top.yukonga.miuix.kmp.basic.Card
import top.yukonga.miuix.kmp.basic.Scaffold
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.glass.GlassDropdownPreference
import top.yukonga.miuix.kmp.glass.GlassTopAppBar
import top.yukonga.miuix.kmp.preference.ArrowPreference
import top.yukonga.miuix.kmp.theme.MiuixTheme

@Composable
fun SettingsScreen() {
    val nav = LocalNavigator.current
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val account by AccountClient.account.collectAsStateWithLifecycle()
    val sync by HostRepository.syncStatusFlow.collectAsStateWithLifecycle()
    val theme by Settings.theme.collectAsStateWithLifecycle()
    val size by Settings.codeSize.collectAsStateWithLifecycle()
    val release by UpdateChecker.release.collectAsStateWithLifecycle()
    val progress by UpdateChecker.progress.collectAsStateWithLifecycle()
    var login by remember { mutableStateOf(false) }
    var sending by remember { mutableStateOf(false) }
    val page = LocalPageBackdrop.current

    Scaffold(popupHost = {}, topBar = { GlassTopAppBar(title = "设置", expandable = false, navigationIcon = { BackButton { nav.pop() } }) }) { inner ->
        Column(
            Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(top = inner.calculateTopPadding() + 8.dp, start = 14.dp, end = 14.dp, bottom = 20.dp).navigationBarsPadding(),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Card(Modifier.fillMaxWidth(), insideMargin = PaddingValues(18.dp), onClick = { if (account.bound) nav.push(Route.Account) else login = true }) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                    Avatar(account.avatar, 54.dp)
                    Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        Text(if (account.bound) account.username else "登录", fontSize = 19.sp, fontWeight = FontWeight.SemiBold)
                        Text(
                            when {
                                account.expired -> "登录过期了"
                                !account.bound -> "主机跟着账号同步"
                                sync.error.isNotEmpty() -> "主机没同步上"
                                sync.busy -> "正在同步主机"
                                else -> "主机已同步"
                            },
                            fontSize = 13.5.sp, color = MiuixTheme.colorScheme.onSurfaceVariantSummary,
                        )
                    }
                }
            }
            Card(Modifier.fillMaxWidth()) {
                GlassDropdownPreference(backdrop = page, title = "界面主题", items = listOf("跟随系统", "浅色", "深色"), selectedIndex = theme, onSelectedIndexChange = Settings::setTheme)
                GlassDropdownPreference(
                    backdrop = page, title = "代码字号", items = Settings.codeSizes.map { "$it" },
                    selectedIndex = size - Settings.codeSizes.first, onSelectedIndexChange = { Settings.setCodeSize(it + Settings.codeSizes.first) },
                )
            }
            Card(Modifier.fillMaxWidth()) {
                ArrowPreference(title = "上传日志", summary = if (sending) "上传中" else null, onClick = {
                    if (!account.bound) login = true
                    else if (!sending) {
                        sending = true
                        scope.attempt({ sending = false }) { AccountClient.uploadLog(); Notice.good("日志已上传") }
                    }
                })
                val r = release
                val p = progress
                ArrowPreference(
                    title = "版本 ${BuildConfig.VERSION_NAME}",
                    summary = when { p != null -> "正在下载 ${(p * 100).toInt()}%"; r != null -> "有新版本 ${r.version}"; else -> null },
                    onClick = { if (r != null) scope.attempt { UpdateChecker.install(ctx, r) } },
                )
            }
        }
    }
    LoginDialog(login) { login = false }
}
