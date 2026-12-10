package cn.zuicat.majing.ui.screen.settings

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.Dp
import cn.zuicat.majing.ui.navigation3.Navigator
import top.yukonga.miuix.kmp.basic.Text

@Composable
fun SettingPager(navigator: Navigator, bottomInnerPadding: Dp, isCurrentPage: Boolean) {
    Box(Modifier.fillMaxSize().padding(bottom = bottomInnerPadding), contentAlignment = Alignment.Center) {
        Text("设置")
    }
}
