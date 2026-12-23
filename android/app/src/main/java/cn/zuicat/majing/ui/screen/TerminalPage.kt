package cn.zuicat.majing.ui.screen

import android.annotation.SuppressLint
import android.content.Context
import android.content.MutableContextWrapper
import android.util.Base64
import android.view.ViewGroup
import android.view.inputmethod.InputMethodManager
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Close
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.webkit.WebViewAssetLoader
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import cn.zuicat.majing.core.AppLog
import cn.zuicat.majing.core.SshManager
import cn.zuicat.majing.data.repository.Settings
import cn.zuicat.majing.majingApp
import cn.zuicat.majing.ui.component.AppDialog
import cn.zuicat.majing.ui.component.Field
import cn.zuicat.majing.ui.component.PrimaryButton
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.runInterruptible
import kotlinx.coroutines.withContext
import org.json.JSONObject
import top.yukonga.miuix.kmp.basic.Icon
import top.yukonga.miuix.kmp.basic.IconButton
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.theme.MiuixTheme

private const val ORIGIN = "https://appassets.androidplatform.net"
private const val BRIDGE = "MajingTerminal"
private val Ground = Color(0xFF101318)
private val Key = Color(0xFF1F2530)
private val KeyText = Color(0xFFDCE4F2)

/** 一个终端：网页里的 xterm.js 加一条自己的 SSH 连接。不跟着界面走，切页、返回首页都不断。 */
class TerminalSession(private val alias: String) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    var connecting by mutableStateOf(false)
        private set
    var connected by mutableStateOf(false)
        private set
    var error by mutableStateOf("")
        private set
    var ctrl by mutableStateOf(false)
        private set
    private var ready = false
    private var cols = 80
    private var rows = 24
    private var writeId = 0
    private var pending: CompletableDeferred<Unit>? = null
    private var job: Job? = null
    private var queue: Channel<(SshManager.ShellHandle) -> Unit>? = null
    private val holder = MutableContextWrapper(majingApp)
    private var view: WebView? = null

    fun view(context: Context): WebView {
        holder.baseContext = context
        val v = view ?: create().also { view = it }
        (v.parent as? ViewGroup)?.removeView(v)
        return v
    }

    fun detach() {
        (view?.parent as? ViewGroup)?.removeView(view)
        holder.baseContext = majingApp
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun create(): WebView {
        val v = WebView(holder)
        val loader = WebViewAssetLoader.Builder().addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(majingApp)).build()
        v.setBackgroundColor(android.graphics.Color.rgb(16, 19, 24))
        v.settings.apply {
            javaScriptEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            textZoom = 100
        }
        v.webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse =
                loader.shouldInterceptRequest(request.url) ?: WebResourceResponse(null, null, null)

            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
        }
        WebViewCompat.addWebMessageListener(v, BRIDGE, setOf(ORIGIN)) { _, message, _, main, _ -> if (main) message.data?.let(::receive) }
        v.loadUrl("$ORIGIN/assets/terminal/index.html")
        return v
    }

    private fun receive(raw: String) {
        val m = JSONObject(raw)
        when (val type = m.getString("type")) {
            "ready", "resize" -> {
                val a = m.getJSONArray("data")
                cols = a.getInt(0).coerceIn(2, 512)
                rows = a.getInt(1).coerceIn(2, 256)
                val (w, h) = cols to rows
                queue?.trySend { it.resize(w, h) }
                if (type == "ready" && !ready) {
                    ready = true
                    fontSize(Settings.codeSize.value)
                    connect()
                }
            }
            "input" -> send(m.getString("data").toByteArray())
            "binary" -> send(Base64.decode(m.getString("data"), Base64.DEFAULT))
            "written" -> if (m.getInt("data") == writeId) pending?.complete(Unit)
            "ctrl" -> ctrl = m.getBoolean("data")
        }
    }

    private fun js(code: String) = view?.evaluateJavascript("window.majingTerminal.$code", null)

    fun fontSize(n: Int) { if (ready) js("fontSize($n)") }
    fun key(k: String) = js("key(${JSONObject.quote(k)})")

    /** 只填到命令行里，不回车。 */
    fun fill(text: String) = js("type(${JSONObject.quote(text)})")

    private fun send(bytes: ByteArray) { if (connected) queue?.trySend { it.write(bytes) } }

    /** 等网页写完再读下一段，刷屏的输出不会把内存撑爆。 */
    private suspend fun display(bytes: ByteArray) {
        val done = CompletableDeferred<Unit>()
        pending = done
        js("write('${Base64.encodeToString(bytes, Base64.NO_WRAP)}', ${++writeId})")
        done.await()
    }

    fun connect() {
        if (connecting || connected || !ready) return
        val before = job
        val q = Channel<(SshManager.ShellHandle) -> Unit>(Channel.UNLIMITED)
        queue = q
        connecting = true
        error = ""
        js("reset()")
        job = scope.launch {
            try {
                before?.cancelAndJoin()
                val shell = SshManager.openShell(alias, cols, rows)
                try {
                    connecting = false
                    connected = true
                    val (w, h) = cols to rows
                    q.trySend { it.resize(w, h) }
                    coroutineScope {
                        val writer = launch(Dispatchers.IO) { for (f in q) runCatching { f(shell) } }
                        val buf = ByteArray(16 * 1024)
                        while (true) {
                            val n = runInterruptible(Dispatchers.IO) { shell.input.read(buf) }
                            if (n < 0) break
                            display(buf.copyOf(n))
                        }
                        writer.cancel()
                    }
                } finally {
                    withContext(NonCancellable + Dispatchers.IO) { shell.close() }
                }
                error = "已断开"
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                AppLog.add("终端 $alias 断开", e)
                error = e.message?.takeIf { it.isNotBlank() } ?: "已断开"
            } finally {
                connecting = false
                connected = false
                ctrl = false
                q.close()
            }
        }
    }

    fun close() {
        scope.cancel()
        queue?.close()
        view?.let {
            (it.parent as? ViewGroup)?.removeView(it)
            WebViewCompat.removeWebMessageListener(it, BRIDGE)
            it.destroy()
        }
        view = null
    }
}

@Composable
fun TerminalPage(alias: String, visible: Boolean, modifier: Modifier, bottom: Dp) {
    if (!remember { WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER) }) {
        Box(modifier.fillMaxSize(), contentAlignment = Alignment.Center) { Text("系统 WebView 太旧，更新后才能用终端") }
        return
    }
    val t = remember(alias) { Sessions.terminal(alias) }
    val size by Settings.codeSize.collectAsStateWithLifecycle()
    val commands by Settings.commands.collectAsStateWithLifecycle()
    var manage by remember { mutableStateOf(false) }
    LaunchedEffect(size) { t.fontSize(size) }
    Column(modifier.fillMaxSize().background(Ground).imePadding()) {
        Box(Modifier.fillMaxWidth().weight(1f)) {
            AndroidView(
                modifier = Modifier.fillMaxSize(),
                factory = { t.view(it) },
                onRelease = { t.detach() },
                update = { v ->
                    if (!visible) (v.context.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(v.windowToken, 0)
                },
            )
            if (!t.connected) Row(
                Modifier.align(Alignment.BottomCenter).padding(14.dp).clip(RoundedCornerShape(16.dp)).background(Key).padding(start = 16.dp, end = 8.dp, top = 6.dp, bottom = 6.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(if (t.connecting || t.error.isEmpty()) "连接中" else t.error, Modifier.weight(1f, fill = false).padding(vertical = 8.dp), color = KeyText, fontSize = 13.5.sp)
                if (!t.connecting && t.error.isNotEmpty()) Text(
                    "重连", color = Color(0xFF80CAFF), fontSize = 14.sp, fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.clip(RoundedCornerShape(10.dp)).clickable { t.connect() }.padding(horizontal = 12.dp, vertical = 8.dp),
                )
            }
        }
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(start = 10.dp, end = 10.dp, top = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            commands.forEach { Pill(it, enabled = t.connected) { t.fill(it) } }
            Box(Modifier.size(34.dp).clip(RoundedCornerShape(11.dp)).background(Key).clickable { manage = true }, contentAlignment = Alignment.Center) {
                Icon(Icons.Rounded.Add, "常用命令", Modifier.size(19.dp), tint = KeyText)
            }
        }
        Row(Modifier.fillMaxWidth().padding(start = 10.dp, end = 10.dp, top = 6.dp, bottom = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            listOf("Esc", "Tab", "Ctrl", "←", "↑", "↓", "→").forEach { k -> Pill(k, Modifier.weight(1f), t.connected, k == "Ctrl" && t.ctrl) { t.key(k) } }
        }
        Box(Modifier.height(bottom))
    }
    AppDialog(if (manage) Unit else null, { "常用命令" }, { manage = false }) {
        var text by remember { mutableStateOf("") }
        val add = {
            val v = text.trim()
            if (v.isNotEmpty()) {
                Settings.setCommands(commands.filter { it != v } + v)
                text = ""
            }
        }
        Column {
            commands.forEach { c ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(c, Modifier.weight(1f), fontFamily = FontFamily.Monospace, fontSize = 14.5.sp)
                    IconButton(onClick = { Settings.setCommands(commands - c) }) { Icon(Icons.Rounded.Close, "删除 $c", Modifier.size(18.dp), tint = MiuixTheme.colorScheme.onSurfaceVariantActions) }
                }
            }
        }
        Field("命令", text, { text = it.replace("\n", " ").take(500) }, action = ImeAction.Done, onDone = add)
        PrimaryButton("添加", text.isNotBlank(), onClick = add)
    }
}

@Composable
private fun Pill(text: String, modifier: Modifier = Modifier, enabled: Boolean = true, on: Boolean = false, onClick: () -> Unit) {
    Box(
        modifier.height(34.dp).clip(RoundedCornerShape(11.dp)).background(if (on) Color(0xFF80CAFF) else Key).clickable(enabled = enabled, onClick = onClick).padding(horizontal = 10.dp),
        contentAlignment = Alignment.Center,
    ) { Text(text, fontSize = 13.sp, fontFamily = FontFamily.Monospace, maxLines = 1, color = if (on) Ground else KeyText.copy(alpha = if (enabled) 1f else 0.45f)) }
}
