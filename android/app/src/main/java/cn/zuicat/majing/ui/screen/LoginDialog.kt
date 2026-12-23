package cn.zuicat.majing.ui.screen

import android.content.Context
import android.net.Uri
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.background
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.addPathNodes
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import cn.zuicat.majing.core.AccountClient
import cn.zuicat.majing.core.Provider
import cn.zuicat.majing.ui.component.AppDialog
import cn.zuicat.majing.ui.component.ErrorText
import cn.zuicat.majing.ui.component.Field
import cn.zuicat.majing.ui.component.Notice
import cn.zuicat.majing.ui.component.PasswordField
import cn.zuicat.majing.ui.component.PlainButton
import cn.zuicat.majing.ui.component.PrimaryButton
import cn.zuicat.majing.ui.component.Segment
import cn.zuicat.majing.ui.theme.isInDarkTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import top.yukonga.miuix.kmp.basic.InfiniteProgressIndicator
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.basic.TextButton
import top.yukonga.miuix.kmp.theme.MiuixTheme
import androidx.compose.foundation.Image

fun openWeb(context: Context, url: String) {
    try {
        CustomTabsIntent.Builder().setShowTitle(true).build().launchUrl(context, Uri.parse(url))
    } catch (_: Exception) {
        Notice.error("没有能打开网页的浏览器。")
    }
}

/** 登录 / 注册：密码、手机、邮箱，或去浏览器用码境、GitHub、Google 授权。后五种没有账号会自动建一个。 */
@Composable
fun LoginDialog(show: Boolean, onClose: () -> Unit) {
    var reg by remember { mutableStateOf(false) }
    var web by remember { mutableStateOf<Provider?>(null) }
    val scope = rememberCoroutineScope()
    var job by remember { mutableStateOf<Job?>(null) }
    val done = { skipped: List<String> ->
        if (skipped.isNotEmpty()) Notice.error("码境上的${skipped.joinToString("和") { if (it == "phone") "手机号" else "邮箱" }}已经绑在别的账号上，没有带过来。")
        web = null
        onClose()
    }
    AppDialog(
        if (show) Unit else null,
        { web?.let { if (it == Provider.CODERLAND) "用码境登录" else "用 ${it.label} 登录" } ?: if (reg) "注册" else "登录" },
        { job?.cancel(); web = null; onClose() },
    ) {
        var way by remember { mutableIntStateOf(0) }
        var name by remember { mutableStateOf("") }
        var pw by remember { mutableStateOf("") }
        var err by remember { mutableStateOf("") }
        var busy by remember { mutableStateOf(false) }
        var code by remember { mutableStateOf("") }
        var can by remember { mutableStateOf(setOf("coderland", "phone", "email")) }
        val ctx = LocalContext.current
        LaunchedEffect(Unit) {
            reg = false
            runCatching { can = AccountClient.providers() }
        }

        val p = web
        if (p != null) {
            WebWait(p, code) { job?.cancel(); web = null }
            return@AppDialog
        }
        val ways = buildList { add(0 to "密码"); if ("phone" in can) add(1 to "手机"); if ("email" in can) add(2 to "邮箱") }
        if (!reg && ways.size > 1) Segment(ways.map { it.second }, ways.indexOfFirst { it.first == way }.coerceAtLeast(0)) { way = ways[it].first; err = "" }
        if (reg || way == 0) {
            val go = {
                if (!busy && name.isNotBlank() && if (reg) pw.length >= 8 else pw.isNotEmpty()) {
                    busy = true
                    err = ""
                    scope.launch {
                        try {
                            done(if (reg) AccountClient.register(name, pw) else AccountClient.login(name, pw))
                        } catch (e: CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            err = e.message.orEmpty()
                        } finally {
                            busy = false
                        }
                    }
                }
                Unit
            }
            Field(if (reg) "用户名" else "用户名、手机号或邮箱", name, { name = it; err = "" }, enabled = !busy)
            PasswordField(if (reg) "密码，至少 8 位" else "密码", pw, { pw = it; err = "" }, enabled = !busy, onDone = go)
            ErrorText(err)
            PrimaryButton(if (busy) "稍等…" else if (reg) "注册" else "登录", !busy && name.isNotBlank() && if (reg) pw.length >= 8 else pw.isNotEmpty(), onClick = go)
            Text(
                if (reg) "已有账号，去登录" else "注册账号", color = MiuixTheme.colorScheme.primary, fontSize = 14.sp, fontWeight = FontWeight.Medium,
                modifier = Modifier.align(Alignment.CenterHorizontally).clip(RoundedCornerShape(10.dp)).clickable { reg = !reg; err = ""; pw = "" }.padding(horizontal = 12.dp, vertical = 6.dp),
            )
        } else {
            val kind = if (way == 1) "phone" else "email"
            androidx.compose.runtime.key(kind) { CodeForm(kind, "登录", scope) { t, c -> done(AccountClient.codeLogin(kind, t, c)) } }
            ErrorText(err)
        }
        val list = Provider.entries.filter { it.id in can }
        Row(Modifier.fillMaxWidth().padding(top = 2.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            list.forEach { q ->
                ProviderButton(q, Modifier.weight(1f)) {
                    err = ""
                    code = ""
                    web = q
                    job = scope.launch {
                        try {
                            done(AccountClient.web(q, false, { scope.launch { openWeb(ctx, it) } }, { code = it }))
                        } catch (e: CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            web = null
                            err = e.message.orEmpty()
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun WebWait(p: Provider, code: String, onBack: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(vertical = 10.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        ProviderIcon(p, 40)
        if (code.isNotEmpty()) Text(code, fontSize = 26.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace, letterSpacing = 1.5.sp)
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            InfiniteProgressIndicator()
            Text(if (code.isNotEmpty()) "在网页上核对授权码" else "在浏览器里完成授权", fontSize = 14.sp, color = MiuixTheme.colorScheme.onSurfaceVariantSummary)
        }
    }
    PlainButton("换别的方式", onClick = onBack)
}

/** 手机号 / 邮箱 + 验证码，填满 6 位自动提交。登录和绑定共用。 */
@Composable
fun CodeForm(kind: String, act: String, scope: CoroutineScope, submit: suspend (String, String) -> Unit) {
    var target by remember { mutableStateOf("") }
    var sentTo by remember { mutableStateOf("") }
    var code by remember { mutableStateOf("") }
    var left by remember { mutableIntStateOf(0) }
    var busy by remember { mutableStateOf("") }
    var err by remember { mutableStateOf("") }
    LaunchedEffect(left) { if (left > 0) { delay(1000); left-- } }
    val ready = if (kind == "phone") Regex("(\\+86)?1\\d{10}").matches(target.replace(Regex("[\\s-]"), "")) else Regex("\\S+@\\S+\\.\\S+").matches(target.trim())
    val sent = sentTo.isNotEmpty() && sentTo == target
    fun run(what: String, block: suspend () -> Unit) {
        if (busy.isNotEmpty()) return
        busy = what
        err = ""
        scope.launch {
            try {
                block()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                err = e.message.orEmpty()
                if (what == "go") code = ""
            } finally {
                busy = ""
            }
        }
    }
    val send = { if (ready && !(sent && left > 0)) run("send") { val t = target; left = AccountClient.codeSend(kind, t.trim()); sentTo = t; code = "" } }
    val go = { c: String -> if (c.length == 6) run("go") { submit(sentTo.trim(), c) } }
    Field(
        if (kind == "phone") "手机号" else "邮箱", target, { target = it; err = "" }, enabled = busy != "go",
        type = if (kind == "phone") KeyboardType.Phone else KeyboardType.Email, action = ImeAction.Send, onDone = send,
        trailing = if (sent) ({ TextButton(if (left > 0) "$left 秒" else "重发", send, Modifier.padding(end = 8.dp), enabled = left == 0 && busy.isEmpty()) }) else null,
    )
    if (sent) Field("6 位验证码", code, { v -> code = v.filter { it.isDigit() }.take(6); err = ""; go(code) }, enabled = busy != "go", type = KeyboardType.NumberPassword, action = ImeAction.Done)
    ErrorText(err)
    PrimaryButton(when { busy == "send" -> "发送中…"; busy == "go" -> "稍等…"; sent -> act; else -> "发验证码" }, busy.isEmpty() && if (sent) code.length == 6 else ready) { if (sent) go(code) else send() }
}

@Composable
private fun ProviderButton(p: Provider, modifier: Modifier, onClick: () -> Unit) {
    Row(
        modifier.height(46.dp).clip(RoundedCornerShape(14.dp)).background(MiuixTheme.colorScheme.onSurface.copy(alpha = 0.06f)).clickable(onClick = onClick),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(7.dp, Alignment.CenterHorizontally),
    ) {
        ProviderIcon(p, 19)
        Text(p.label, fontSize = 13.5.sp, fontWeight = FontWeight.Medium, maxLines = 1)
    }
}

private fun vector(w: Float, h: Float, x: Float, y: Float, paths: List<Pair<Color, String>>) =
    ImageVector.Builder(defaultWidth = 24.dp, defaultHeight = (24 * h / w).dp, viewportWidth = w, viewportHeight = h).apply {
        addGroup(translationX = -x, translationY = -y)
        paths.forEach { (c, d) -> addPath(addPathNodes(d), fill = SolidColor(c)) }
        clearGroup()
    }.build()

private const val CL1 = "M787.7,638.27h-84.62c-9.48,0-18.79-5.55-23.77-14.1l-74.43-129.7c-4.95-8.57-5.21-19.2-.69-28.39,12.87-26.2,38.5-78.16,38.91-77.47l144.61,249.66Z"
private const val CL2 = "M569.5,361.66c-14.7,0-28.46,8.4-35.43,21.62l-105.03,199.26h-37.08c-9.62,0-18.62,5.49-23.19,14.14l-21.99,41.65h134.54c11.97,0,23.14-6.96,28.61-17.83l130.3-258.84h-70.74Z"
private const val CL3 = "M408.4,407.36c-11.14-18.68-35.83-24.54-54.88-12.41-11.16,7.11-22.96,18.92-33.22,38.37l-108,204.73h89.95c9.58,0,18.54-5.48,23.07-14.11l99.3-189.15-16.22-27.43Z"
private const val CL4 = "M501.66,415.78l-25.25-42.37c-4.49-7.28-12.44-11.67-21.16-11.67h-39.4l-.02-.03h-34.67c-14.06,0-27.23,8.03-33.9,20.68l-26.97,51.12c10.39-16.6,22.07-31.26,33.22-38.37,19.05-12.13,43.74-6.27,54.88,12.41l36.03,60.45-3.63-4.46,18.94,31.53,41.93-79.3Z"
private const val GH = "M12 1.27a11 11 0 00-3.48 21.46c.55.09.73-.28.73-.55v-1.84c-3.03.64-3.67-1.46-3.67-1.46-.55-1.29-1.28-1.65-1.28-1.65-.92-.65.1-.65.1-.65 1.1 0 1.73 1.1 1.73 1.1.92 1.65 2.57 1.2 3.21.92a2 2 0 01.64-1.47c-2.47-.27-5.04-1.19-5.04-5.5 0-1.1.46-2.1 1.2-2.84a3.76 3.76 0 010-2.93s.91-.28 3.11 1.1c1.8-.49 3.7-.49 5.5 0 2.1-1.38 3.02-1.1 3.02-1.1a3.76 3.76 0 01.1 2.93c.83.74 1.2 1.74 1.2 2.94 0 4.21-2.57 5.13-5.04 5.4.45.37.82.92.82 2.02v3.03c0 .27.1.64.73.55A11 11 0 0012 1.27"

@Composable
fun ProviderIcon(p: Provider, size: Int) {
    val dark = isInDarkTheme()
    val v = remember(p, dark) {
        val blue = Color(0xFF5DB7FD)
        val navy = if (dark) Color.White else Color(0xFF172B4C)
        when (p) {
            Provider.CODERLAND -> vector(580f, 296f, 210f, 345f, listOf(blue to CL1, navy to CL2, navy to CL3, blue to CL4))
            Provider.GITHUB -> vector(24f, 24f, 0f, 0f, listOf((if (dark) Color.White else Color(0xFF1B1F24)) to GH))
            Provider.GOOGLE -> vector(48f, 48f, 0f, 0f, listOf(
                Color(0xFFEA4335) to "M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z",
                Color(0xFF4285F4) to "M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z",
                Color(0xFFFBBC05) to "M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z",
                Color(0xFF34A853) to "M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z",
            ))
        }
    }
    // 码境的图形是扁的，放大一点才和别的一样重
    Box(Modifier.size(size.dp), contentAlignment = Alignment.Center) {
        Image(v, null, Modifier.size(if (p == Provider.CODERLAND) (size * 1.2f).dp else size.dp))
    }
}
