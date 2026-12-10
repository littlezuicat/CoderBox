package cn.zuicat.majing.ui.viewmodel

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import cn.zuicat.majing.core.DevSecEngine
import cn.zuicat.majing.data.model.CheckState
import cn.zuicat.majing.data.model.DevSecItem
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class SecurityGroupDef(
    val key: String,
    val title: String,
    val ids: List<String>,
)

val SECURITY_GROUPS = listOf(
    SecurityGroupDef("exit", "出口 IP", listOf("cn", "cf", "claude")),
    SecurityGroupDef("quality", "IP 质量（Claude 出口）", listOf("trust", "region", "kind", "vpn", "proxy", "tor", "crawler", "abuse")),
    SecurityGroupDef("leak", "泄露检测", listOf("dns", "webrtc")),
    SecurityGroupDef("avail", "服务可用性", listOf("site_claude", "site_anthropic", "status")),
    SecurityGroupDef("env", "设备环境", listOf("tz", "lang", "cookie")),
)

private val INITIAL_LABELS = mapOf(
    "cn" to "国内出口", "cf" to "Cloudflare 出口", "claude" to "Claude 出口",
    "trust" to "信任评分", "region" to "所在地区", "kind" to "IP 类型",
    "vpn" to "VPN", "proxy" to "代理", "tor" to "Tor", "crawler" to "爬虫标记", "abuse" to "滥用记录",
    "dns" to "DNS 泄露", "webrtc" to "WebRTC / STUN 泄露",
    "site_claude" to "claude.ai", "site_anthropic" to "anthropic.com", "status" to "Claude 服务状态",
    "tz" to "系统时区", "lang" to "系统语言", "cookie" to "本地网络隔离",
)

data class SecurityUiState(
    val items: Map<String, DevSecItem> = INITIAL_LABELS.mapValues { (k, v) -> DevSecItem(k, v) },
    val isRunning: Boolean = false,
    val lastCheckedAt: Long = 0L,
) {
    val completedCount: Int get() = items.values.count { it.state != CheckState.IDLE && it.state != CheckState.RUNNING }
    val passCount: Int get() = items.values.count { it.state == CheckState.PASS }
    val warnCount: Int get() = items.values.count { it.state == CheckState.WARN }
    val failCount: Int get() = items.values.count { it.state == CheckState.FAIL }
}

class SecurityViewModel : ViewModel() {

    private val _uiState = MutableStateFlow(SecurityUiState())
    val uiState: StateFlow<SecurityUiState> = _uiState.asStateFlow()

    fun runChecks() {
        if (_uiState.value.isRunning) return
        viewModelScope.launch {
            _uiState.update { cur ->
                cur.copy(
                    isRunning = true,
                    items = INITIAL_LABELS.mapValues { (k, v) -> DevSecItem(k, v, CheckState.RUNNING, "检测中…") }
                )
            }
            DevSecEngine.runAllChecks { item ->
                _uiState.update { cur ->
                    cur.copy(items = cur.items + (item.id to item))
                }
            }
            _uiState.update { it.copy(isRunning = false, lastCheckedAt = System.currentTimeMillis()) }
        }
    }
}
