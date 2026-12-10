package cn.zuicat.majing.ui.screen.about

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import cn.zuicat.majing.BuildConfig
import cn.zuicat.majing.ui.navigation3.LocalNavigator
import top.yukonga.miuix.kmp.basic.Card
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.preference.ArrowPreference

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AboutScreen() {
    val navigator = LocalNavigator.current
    val uriHandler = LocalUriHandler.current

    Scaffold(
        topBar = {
            TopAppBar(
                title = { androidx.compose.material3.Text("关于码境工具箱") },
                navigationIcon = {
                    IconButton(onClick = { navigator.pop() }) {
                        Icon(Icons.AutoMirrored.Rounded.ArrowBack, "返回")
                    }
                }
            )
        }
    ) { padding ->
        Column(
            modifier = Modifier.fillMaxSize().padding(padding).padding(horizontal = 16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Spacer(Modifier.height(4.dp))
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("码境工具箱 Android", fontWeight = FontWeight.Bold, fontSize = 20.sp)
                    Text(
                        "版本 v${BuildConfig.VERSION_NAME} · 内置远控渲染：${if (BuildConfig.RUSTDESK_EMBEDDED) "已集成 RustDesk 1.5.5" else "待打包"}",
                        fontSize = 13.sp,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Text(
                        "集成 SSH 终端 / SFTP / GPU 看板 / 深度学习实验监控 / 一键免密远程桌面 / Claude 设备安全体检 / 端到端加密跨端主机同步。",
                        fontSize = 13.sp,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            Card(modifier = Modifier.fillMaxWidth()) {
                ArrowPreference(
                    title = "码境官网",
                    summary = "https://www.zuicat.cn",
                    onClick = { uriHandler.openUri("https://www.zuicat.cn/") },
                )
                ArrowPreference(
                    title = "开源仓库（GPL-3.0）",
                    summary = "https://github.com/littlezuicat/CoderBox",
                    onClick = { uriHandler.openUri("https://github.com/littlezuicat/CoderBox") },
                )
                ArrowPreference(
                    title = "界面框架致谢：KernelSU Manager（GPL-3.0）",
                    summary = "沿用 Miuix 液态玻璃 / Material 3 双主题与调色板架构",
                    onClick = { uriHandler.openUri("https://github.com/tiann/KernelSU") },
                )
                ArrowPreference(
                    title = "远程桌面内核致谢：RustDesk 1.5.5（AGPL-3.0）",
                    summary = "提供内置硬件解码、触控/鼠标操控与自建中控协议",
                    onClick = { uriHandler.openUri("https://github.com/rustdesk/rustdesk") },
                )
            }
        }
    }
}
