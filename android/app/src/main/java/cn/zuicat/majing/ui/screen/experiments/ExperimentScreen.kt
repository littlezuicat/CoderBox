package cn.zuicat.majing.ui.screen.experiments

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
fun ExperimentPager(navigator: Navigator, bottomInnerPadding: Dp, isCurrentPage: Boolean) {
    Box(Modifier.fillMaxSize().padding(bottom = bottomInnerPadding), contentAlignment = Alignment.Center) {
        Text("实验监控")
    }
}

@Composable
fun ExperimentDetailScreen(expId: String) {
    Box(Modifier.fillMaxSize().padding(16.dp), contentAlignment = Alignment.Center) {
        Text("实验详情: $expId")
    }
}
