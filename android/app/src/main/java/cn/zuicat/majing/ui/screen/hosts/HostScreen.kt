package cn.zuicat.majing.ui.screen.hosts

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import cn.zuicat.majing.ui.navigation3.Navigator
import top.yukonga.miuix.kmp.basic.Text

@Composable
fun HostPager(navigator: Navigator, bottomInnerPadding: Dp, isCurrentPage: Boolean) {
    Box(Modifier.fillMaxSize().padding(bottom = bottomInnerPadding), contentAlignment = Alignment.Center) {
        Text("主机与远控")
    }
}

@Composable
fun HostDetailScreen(alias: String) {
    Box(Modifier.fillMaxSize().padding(16.dp), contentAlignment = Alignment.Center) {
        Text("主机详情: $alias")
    }
}

@Composable
fun TerminalScreen(alias: String) {
    Box(Modifier.fillMaxSize().padding(16.dp), contentAlignment = Alignment.Center) {
        Text("终端: $alias")
    }
}

@Composable
fun SftpScreen(alias: String, initialPath: String = "") {
    Box(Modifier.fillMaxSize().padding(16.dp), contentAlignment = Alignment.Center) {
        Text("SFTP: $alias $initialPath")
    }
}
