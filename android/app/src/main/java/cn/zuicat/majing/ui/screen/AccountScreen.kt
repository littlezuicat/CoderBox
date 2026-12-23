package cn.zuicat.majing.ui.screen

import android.content.Context
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import cn.zuicat.majing.core.AccountClient
import cn.zuicat.majing.core.Provider
import cn.zuicat.majing.ui.component.AppDialog
import cn.zuicat.majing.ui.component.Avatar
import cn.zuicat.majing.ui.component.ErrorText
import cn.zuicat.majing.ui.component.Field
import cn.zuicat.majing.ui.component.PasswordField
import cn.zuicat.majing.ui.component.PlainButton
import cn.zuicat.majing.ui.component.PrimaryButton
import cn.zuicat.majing.ui.component.attempt
import cn.zuicat.majing.ui.navigation3.LocalNavigator
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import top.yukonga.miuix.kmp.basic.Card
import top.yukonga.miuix.kmp.basic.Scaffold
import top.yukonga.miuix.kmp.glass.GlassTopAppBar
import top.yukonga.miuix.kmp.preference.ArrowPreference
import java.io.ByteArrayOutputStream

/** 选的照片裁成正方形、缩到 256，存成 jpg。 */
private fun squareJpeg(ctx: Context, uri: Uri): ByteArray {
    val b = ImageDecoder.decodeBitmap(ImageDecoder.createSource(ctx.contentResolver, uri)) { d, info, _ ->
        d.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
        val m = minOf(info.size.width, info.size.height)
        if (m > 512) d.setTargetSize(info.size.width * 512 / m, info.size.height * 512 / m)
    }
    val n = minOf(b.width, b.height)
    val s = Bitmap.createScaledBitmap(Bitmap.createBitmap(b, (b.width - n) / 2, (b.height - n) / 2, n, n), 256, 256, true)
    return ByteArrayOutputStream().also { s.compress(Bitmap.CompressFormat.JPEG, 88, it) }.toByteArray()
}

@Composable
fun AccountScreen() {
    val nav = LocalNavigator.current
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val a by AccountClient.account.collectAsStateWithLifecycle()
    LaunchedEffect(a.bound) { if (!a.bound) nav.pop() }

    var naming by remember { mutableStateOf(false) }
    var password by remember { mutableStateOf(false) }
    var code by remember { mutableStateOf<String?>(null) }
    var web by remember { mutableStateOf<Provider?>(null) }
    var unlink by remember { mutableStateOf<Pair<String, String>?>(null) }
    var out by remember { mutableStateOf(false) }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) scope.attempt { AccountClient.setAvatar(withContext(Dispatchers.IO) { squareJpeg(ctx, uri) }) }
    }

    Scaffold(popupHost = {}, topBar = { GlassTopAppBar(title = "我的账号", expandable = false, navigationIcon = { BackButton { nav.pop() } }) }) { inner ->
        Column(
            Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(top = inner.calculateTopPadding() + 8.dp, start = 14.dp, end = 14.dp, bottom = 20.dp).navigationBarsPadding(),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Box(Modifier.fillMaxWidth().padding(vertical = 10.dp), contentAlignment = Alignment.Center) {
                Box(Modifier.clip(CircleShape).clickable(onClickLabel = "换头像") { pick.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) }) { Avatar(a.avatar, 88.dp) }
            }
            Card(Modifier.fillMaxWidth()) {
                ArrowPreference(title = "用户名", summary = a.username, onClick = { naming = true })
                ArrowPreference(title = "密码", summary = if (a.hasPassword) "已设置" else "没设置", onClick = { password = true })
            }
            Card(Modifier.fillMaxWidth()) {
                listOf("phone" to "手机", "email" to "邮箱").forEach { (k, name) ->
                    ArrowPreference(title = name, summary = a.links[k] ?: "没绑定", onClick = { if (k in a.links) unlink = k to name else code = k })
                }
                Provider.entries.forEach { p ->
                    ArrowPreference(title = if (p == Provider.CODERLAND) "码境账号" else p.label, summary = a.links[p.id]?.ifEmpty { "已绑定" } ?: "没绑定", onClick = { if (p.id in a.links) unlink = p.id to (if (p == Provider.CODERLAND) "码境账号" else p.label) else web = p })
                }
            }
            PlainButton("退出登录", danger = true) { out = true }
        }
    }

    TextDialog(if (naming) "改用户名" else null, { naming = false }) { busy, run ->
        var v by remember { mutableStateOf(a.username) }
        val go = { run { AccountClient.setUsername(v) } }
        Field("用户名", v, { n -> v = n.filterNot { it.isWhitespace() }.take(32) }, enabled = !busy, action = ImeAction.Done, onDone = go)
        PrimaryButton("保存", !busy && v.isNotEmpty() && v != a.username, onClick = go)
    }
    TextDialog(if (password) (if (a.hasPassword) "改密码" else "设置密码") else null, { password = false }) { busy, run ->
        var old by remember { mutableStateOf("") }
        var new by remember { mutableStateOf("") }
        val ok = new.length >= 8 && (!a.needOld || old.isNotEmpty())
        val go = { if (ok) run { AccountClient.setPassword(old, new) } }
        if (a.needOld) PasswordField("现在的密码", old, { old = it }, enabled = !busy, action = ImeAction.Next)
        PasswordField("新密码，至少 8 位", new, { new = it }, enabled = !busy, onDone = go)
        PrimaryButton("保存", !busy && ok, onClick = go)
    }
    AppDialog(code, { if (it == "phone") "绑定手机" else "绑定邮箱" }, { code = null }) { k ->
        CodeForm(k, "绑定", scope) { t, c -> AccountClient.bindCode(k, t, c); code = null }
    }
    BindWeb(web, scope) { web = null }
    ConfirmDialog(unlink?.let { "解绑${if (it.first in setOf("phone", "email", "coderland")) it.second else " ${it.second}"}" }, "解绑后就不能再用它登录。", "解绑", { unlink = null }) {
        unlink?.let { (k, _) -> scope.attempt { AccountClient.unlink(k) } }
    }
    ConfirmDialog(if (out) "退出登录" else null, "这台手机上的主机会留着，不再同步。", "退出", { out = false }) { scope.attempt { AccountClient.logout() } }
}

@Composable
private fun BindWeb(p: Provider?, scope: CoroutineScope, onClose: () -> Unit) {
    val ctx = LocalContext.current
    var job by remember { mutableStateOf<Job?>(null) }
    var code by remember { mutableStateOf("") }
    val stop = { job?.cancel(); onClose() }
    AppDialog(p, { "绑定 ${it.label}" }, stop) { q -> WebWait(q, code, stop) }
    LaunchedEffect(p) {
        if (p == null) return@LaunchedEffect
        code = ""
        job = scope.attempt(onClose) { AccountClient.web(p, true, { scope.launch { openWeb(ctx, it) } }, { code = it }) }
    }
}

/** 填点东西、提交、成功就关的弹窗；出错写在弹窗里。 */
@Composable
private fun TextDialog(title: String?, onClose: () -> Unit, content: @Composable (busy: Boolean, run: (suspend () -> Unit) -> Unit) -> Unit) {
    val scope = rememberCoroutineScope()
    AppDialog(title, { it }, onClose) {
        var busy by remember { mutableStateOf(false) }
        var err by remember { mutableStateOf("") }
        content(busy) { block ->
            if (!busy) {
                busy = true
                err = ""
                scope.launch {
                    try {
                        block()
                        onClose()
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        err = e.message.orEmpty()
                    } finally {
                        busy = false
                    }
                }
            }
        }
        ErrorText(err)
    }
}
