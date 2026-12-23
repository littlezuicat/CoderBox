package cn.zuicat.majing.ui.screen

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import cn.zuicat.majing.core.HostMonitor
import cn.zuicat.majing.core.HostShare
import cn.zuicat.majing.core.SshManager
import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.data.repository.HostRepository
import cn.zuicat.majing.ui.component.AppDialog
import cn.zuicat.majing.ui.component.ErrorText
import cn.zuicat.majing.ui.component.Field
import cn.zuicat.majing.ui.component.Notice
import cn.zuicat.majing.ui.component.PasswordField
import cn.zuicat.majing.ui.component.PrimaryButton
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import top.yukonga.miuix.kmp.basic.InfiniteProgressIndicator
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.theme.MiuixTheme

private val aliasOk = Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

/** 列表里没用过的名字。别名在电脑上要能直接 ssh，只能用英文数字。 */
fun freeAlias(want: String, taken: Set<String>): String {
    val base = want.replace(Regex("[^A-Za-z0-9._-]"), "-").trim('.', '-', '_').take(56).ifBlank { "host" }
    if (base !in taken) return base
    var n = 2
    while ("$base-$n" in taken) n++
    return "$base-$n"
}

/** 添加（alias 为空）或编辑主机。 */
@Composable
fun HostDialog(host: SshHost?, onClose: () -> Unit) {
    AppDialog(host, { if (it.alias.isEmpty()) "添加主机" else "编辑主机" }, onClose) { h ->
        val old = h.alias.isNotEmpty()
        var name by remember { mutableStateOf(if (old) h.title else "") }
        var addr by remember { mutableStateOf(h.host) }
        var port by remember { mutableStateOf(h.port.toString()) }
        var user by remember { mutableStateOf(h.user) }
        var pw by remember { mutableStateOf(h.password) }
        var extra by remember { mutableStateOf(h.extraAddrs.joinToString("，")) }
        var err by remember { mutableStateOf("") }
        val save = {
            val a = addr.trim()
            val p = port.toIntOrNull()
            val more = extra.split(',', '，', ' ', '\n').map { it.trim() }.filter { it.isNotEmpty() }
            val all = HostRepository.getAll()
            err = when {
                a.isEmpty() || a.startsWith("-") || a.any { it.isWhitespace() } -> "地址不对。"
                p == null || p !in 1..65535 -> "端口不对。"
                user.isBlank() || user.trim().startsWith("-") || user.trim().any { it.isWhitespace() } -> "用户名不对。"
                !old && all.any { it.host.equals(a, true) && it.port == p && it.user == user.trim() } -> "这台主机已经在列表里了。"
                else -> ""
            }
            if (err.isEmpty()) {
                val n = name.trim()
                val taken = all.map { it.alias }.toSet()
                val alias = if (old) h.alias else freeAlias(if (aliasOk.matches(n)) n else a, taken)
                HostRepository.saveHost(h.copy(alias = alias, note = if (n == alias) "" else n, host = a, port = p!!, user = user.trim(), password = pw, extraAddrs = more))
                HostMonitor.refresh(alias)
                onClose()
            }
        }
        Field("名称", name, { name = it.take(64) })
        if (!h.isShare) {
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Field("地址", addr, { v ->
                    err = ""
                    // 直接粘贴 ssh -p 22 root@1.2.3.4 也行
                    val c = if (v.trim().startsWith("ssh ")) SshManager.parseSshCommand(v.trim()) else null
                    if (c != null) { addr = c.host; port = c.port.toString(); user = c.user } else addr = v
                }, Modifier.weight(1f), type = KeyboardType.Uri)
                Field("端口", port, { v -> port = v.filter { it.isDigit() }.take(5); err = "" }, Modifier.weight(0.42f), type = KeyboardType.Number)
            }
            Field("用户名", user, { user = it; err = "" })
            PasswordField("密码", pw, { pw = it }, visible = old, action = if (old && extra.isNotEmpty()) ImeAction.Next else ImeAction.Done, onDone = if (old && extra.isNotEmpty()) null else save)
            if (h.extraAddrs.isNotEmpty()) Field("其他地址", extra, { extra = it }, action = ImeAction.Done, onDone = save)
        }
        ErrorText(err)
        PrimaryButton("保存", h.isShare || addr.isNotBlank(), onClick = save)
    }
}

/** 用码境设备 ID 连别人（或自己）共享中的电脑。没填密码就等对方点「允许」。 */
@Composable
fun ConnectByIdDialog(show: Boolean, onClose: () -> Unit) {
    var job by remember { mutableStateOf<Job?>(null) }
    var wait by remember { mutableStateOf<SshManager.ShareWait?>(null) }
    val scope = rememberCoroutineScope()
    val stop = { wait?.cancel(); job?.cancel(); wait = null; job = null }
    AppDialog(if (show) Unit else null, { "用设备 ID 连接" }, { stop(); onClose() }) {
        var id by remember { mutableStateOf("") }
        var pw by remember { mutableStateOf("") }
        var name by remember { mutableStateOf("") }
        var err by remember { mutableStateOf("") }
        val busy = wait != null
        val go = {
            if (!busy && id.isNotBlank()) {
                err = ""
                val w = SshManager.ShareWait()
                wait = w
                job = scope.launch {
                    try {
                        val code = id.filterNot { it.isWhitespace() }
                        val all = HostRepository.getAll()
                        val had = all.firstOrNull { it.isShare && it.user.equals(code, true) }
                        val alias = had?.alias ?: freeAlias(name.trim().takeIf { aliasOk.matches(it) } ?: code, all.map { it.alias }.toSet())
                        val h = SshManager.connectShare(code, alias, pw, w)
                        val n = name.trim().ifEmpty { had?.note.orEmpty() }
                        HostRepository.saveHost(h.copy(note = if (n == alias) "" else n))
                        HostMonitor.refresh(alias)
                        wait = null
                        onClose()
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        err = e.message.orEmpty()
                    } finally {
                        if (wait === w) wait = null
                    }
                }
            }
            Unit
        }
        Field("码境设备 ID 或用户名", id, { id = it; err = "" }, enabled = !busy)
        Field("临时密码（没有就等对方允许）", pw, { v -> pw = v.trim().take(32); err = "" }, enabled = !busy, type = KeyboardType.Number)
        Field("名称", name, { name = it.take(64) }, enabled = !busy, action = ImeAction.Done, onDone = go)
        ErrorText(err)
        if (busy) Row(Modifier.fillMaxWidth().padding(vertical = 12.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp, Alignment.CenterHorizontally)) {
            InfiniteProgressIndicator()
            Text(if (pw.isEmpty()) "等对方点「允许」" else "连接中", fontSize = 15.sp, color = MiuixTheme.colorScheme.onSurfaceVariantSummary)
        } else PrimaryButton("连接", id.isNotBlank(), onClick = go)
    }
}

@Composable
fun ShareDialog(host: SshHost?, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    AppDialog(host, { "分享 ${it.title}" }, onClose) { h ->
        var to by remember { mutableStateOf("") }
        var busy by remember { mutableStateOf(false) }
        var err by remember { mutableStateOf("") }
        val go = {
            if (!busy && to.isNotBlank()) {
                busy = true
                err = ""
                scope.launch {
                    try {
                        Notice.good("已分享给 ${HostShare.send(h, to)}")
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
            Unit
        }
        Field("对方的用户名或码境设备 ID", to, { to = it; err = "" }, enabled = !busy, action = ImeAction.Send, onDone = go)
        Text(if (h.password.isEmpty()) "这台主机没存密码，对方收到后要自己填。" else "对方会拿到这台主机的地址和密码。", fontSize = 13.5.sp, color = MiuixTheme.colorScheme.onSurfaceVariantSummary)
        ErrorText(err)
        PrimaryButton(if (busy) "稍等…" else "分享", !busy && to.isNotBlank(), onClick = go)
    }
}

@Composable
fun ConfirmDialog(title: String?, text: String, act: String, onClose: () -> Unit, danger: Boolean = true, onYes: () -> Unit) {
    AppDialog(title, { it }, onClose) {
        if (text.isNotEmpty()) Text(text, fontSize = 15.sp, color = MiuixTheme.colorScheme.onSurfaceVariantSummary)
        PrimaryButton(act, danger = danger) { onYes(); onClose() }
    }
}
