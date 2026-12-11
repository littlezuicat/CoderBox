package cn.zuicat.majing.ui.screen.hosts

import android.annotation.SuppressLint
import android.util.Base64
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.webkit.WebViewAssetLoader
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import cn.zuicat.majing.ui.navigation3.LocalNavigator
import cn.zuicat.majing.ui.viewmodel.TerminalViewModel
import kotlinx.coroutines.CompletableDeferred
import org.json.JSONObject

private const val TERMINAL_ORIGIN = "https://appassets.androidplatform.net"
private const val BRIDGE_NAME = "MajingTerminal"
private val shortcutKeys = listOf("Esc", "Tab", "Ctrl", "←", "↓", "↑", "→")

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TerminalScreen(alias: String) {
    val navigator = LocalNavigator.current
    val vm = viewModel<TerminalViewModel>()
    val state by vm.uiState.collectAsStateWithLifecycle()
    val bridge = remember(alias) { TerminalBridge(vm, alias) }
    val supported = remember { WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER) }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text(alias, fontSize = 16.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(
                            when {
                                !supported -> "请更新 Android System WebView"
                                state.connecting -> "连接中…"
                                state.connected -> "SSH 已连接"
                                state.error.isNotBlank() -> state.error
                                else -> "SSH 已断开"
                            },
                            fontSize = 12.sp,
                            color = if (state.error.isNotBlank()) MaterialTheme.colorScheme.error
                            else MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = 2,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                },
                navigationIcon = {
                    IconButton(onClick = { navigator.pop() }) {
                        Icon(Icons.AutoMirrored.Rounded.ArrowBack, "返回")
                    }
                },
                actions = {
                    IconButton(onClick = bridge::reconnect, enabled = bridge.ready && !state.connecting) {
                        Icon(Icons.Rounded.Refresh, "重连")
                    }
                },
            )
        },
    ) { padding ->
        Column(
            Modifier.fillMaxSize()
                .padding(padding)
                .consumeWindowInsets(padding)
                .imePadding()
                .background(Color(0xFF101318)),
        ) {
            if (supported) {
                AndroidView(
                    modifier = Modifier.fillMaxWidth().weight(1f),
                    factory = { context -> bridge.attach(WebView(context)) },
                    onRelease = bridge::release,
                    update = {},
                )
                Row(
                    Modifier.fillMaxWidth()
                        .background(Color(0xFF1A1F29))
                        .horizontalScroll(rememberScrollState())
                        .padding(horizontal = 4.dp),
                ) {
                    for (key in shortcutKeys) {
                        TextButton(
                            onClick = { bridge.key(key) },
                            enabled = state.connected,
                            modifier = Modifier.width(48.dp),
                            contentPadding = PaddingValues(),
                        ) {
                            val selected = key == "Ctrl" && bridge.ctrl
                            val color = when {
                                selected -> Color(0xFF80CAFF)
                                state.connected -> Color(0xFFDCE4F2)
                                else -> Color(0xFF8B94A2)
                            }
                            Text(key, color = color)
                        }
                    }
                }
            }
        }
    }
}

private class TerminalBridge(private val vm: TerminalViewModel, private val alias: String) {
    var ready by mutableStateOf(false)
        private set
    var ctrl by mutableStateOf(false)
        private set
    private var view: WebView? = null
    private var writeId = 0
    private var pendingWrite: CompletableDeferred<Unit>? = null

    @SuppressLint("SetJavaScriptEnabled")
    fun attach(webView: WebView): WebView {
        view = webView
        val loader = WebViewAssetLoader.Builder()
            .addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(webView.context))
            .build()
        webView.setBackgroundColor(android.graphics.Color.rgb(16, 19, 24))
        webView.settings.apply {
            javaScriptEnabled = true
            allowFileAccess = false
            allowContentAccess = false
        }
        webView.webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse =
                loader.shouldInterceptRequest(request.url) ?: WebResourceResponse(null, null, null)

            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
        }
        WebViewCompat.addWebMessageListener(webView, BRIDGE_NAME, setOf(TERMINAL_ORIGIN)) { _, message, _, mainFrame, _ ->
            if (mainFrame) message.data?.let(::receive)
        }
        webView.loadUrl("$TERMINAL_ORIGIN/assets/terminal/index.html")
        return webView
    }

    private fun receive(raw: String) {
        val message = JSONObject(raw)
        when (message.getString("type")) {
            "ready", "resize" -> {
                val size = message.getJSONArray("data")
                vm.resize(size.getInt(0), size.getInt(1))
                if (!ready && message.getString("type") == "ready") {
                    ready = true
                    vm.connect(alias, ::display)
                }
            }
            "input" -> vm.send(message.getString("data").toByteArray())
            "binary" -> vm.send(Base64.decode(message.getString("data"), Base64.DEFAULT))
            "written" -> if (message.getInt("data") == writeId) pendingWrite?.complete(Unit)
            "ctrl" -> ctrl = message.getBoolean("data")
        }
    }

    private suspend fun display(bytes: ByteArray) {
        val webView = view ?: return
        val written = CompletableDeferred<Unit>()
        val encoded = Base64.encodeToString(bytes, Base64.NO_WRAP)
        pendingWrite = written
        try {
            webView.evaluateJavascript("window.majingTerminal.write('$encoded', ${++writeId})", null)
            written.await()
        } finally {
            pendingWrite = null
        }
    }

    fun key(key: String) {
        view?.evaluateJavascript("window.majingTerminal.key(${JSONObject.quote(key)})", null)
    }

    fun reconnect() {
        view?.evaluateJavascript("window.majingTerminal.reset()", null)
        vm.connect(alias, ::display)
    }

    fun release(webView: WebView) {
        ready = false
        vm.disconnect()
        view = null
        WebViewCompat.removeWebMessageListener(webView, BRIDGE_NAME)
        webView.destroy()
    }
}
