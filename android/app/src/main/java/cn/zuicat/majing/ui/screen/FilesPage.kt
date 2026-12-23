package cn.zuicat.majing.ui.screen

import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.InsertDriveFile
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.DriveFileRenameOutline
import androidx.compose.material.icons.rounded.FileDownload
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.MoreHoriz
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.navigationevent.NavigationEventInfo
import androidx.navigationevent.compose.NavigationBackHandler
import androidx.navigationevent.compose.rememberNavigationEventState
import cn.zuicat.majing.core.SshManager
import cn.zuicat.majing.data.model.SftpEntry
import cn.zuicat.majing.ui.component.ActionRow
import cn.zuicat.majing.ui.component.AppDialog
import cn.zuicat.majing.ui.component.ErrorText
import cn.zuicat.majing.ui.component.Field
import cn.zuicat.majing.ui.component.Meter
import cn.zuicat.majing.ui.component.Notice
import cn.zuicat.majing.ui.component.PrimaryButton
import cn.zuicat.majing.ui.component.attempt
import cn.zuicat.majing.ui.component.fileSize
import cn.zuicat.majing.ui.navigation3.LocalNavigator
import cn.zuicat.majing.ui.navigation3.Route
import com.jcraft.jsch.ChannelSftp
import com.jcraft.jsch.SftpException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import top.yukonga.miuix.kmp.basic.Card
import top.yukonga.miuix.kmp.basic.Icon
import top.yukonga.miuix.kmp.basic.IconButton
import top.yukonga.miuix.kmp.basic.InfiniteProgressIndicator
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.theme.MiuixTheme
import java.io.File
import java.io.IOException

val imageTypes = setOf("png", "jpg", "jpeg", "gif", "webp", "bmp")
fun isImage(name: String) = name.substringAfterLast('.', "").lowercase() in imageTypes

/** 把 SFTP 的英文报错换成能看懂的。 */
fun plainError(e: Throwable): Throwable = if (e !is SftpException) e else IOException(
    when (e.id) {
        ChannelSftp.SSH_FX_PERMISSION_DENIED -> "没有权限。"
        ChannelSftp.SSH_FX_NO_SUCH_FILE -> "文件或文件夹不存在了。"
        ChannelSftp.SSH_FX_NO_CONNECTION, ChannelSftp.SSH_FX_CONNECTION_LOST -> "连接断了，请重试。"
        else -> "没成功：${e.message.orEmpty()}"
    }, e,
)

/** 一台主机的文件页：在哪个文件夹、正在传什么。 */
class FilesState(val alias: String) {
    enum class Ask { Upload, NewFile, NewDir }
    data class Transfer(val text: String, val got: Long, val total: Long?)

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    var path by mutableStateOf("")
        private set
    var entries by mutableStateOf<List<SftpEntry>>(emptyList())
        private set
    var loading by mutableStateOf(false)
        private set
    var error by mutableStateOf("")
        private set
    var transfer by mutableStateOf<Transfer?>(null)
        private set
    var ask by mutableStateOf<Ask?>(null)
    var home = ""
        private set
    private var job: Job? = null
    private var moving: Job? = null

    fun load(to: String = path) {
        job?.cancel()
        loading = true
        job = scope.launch {
            val r = SshManager.sftpLs(alias, to)
            r.onSuccess { (real, list) ->
                path = real
                if (home.isEmpty()) home = real
                entries = list
                error = ""
            }.onFailure {
                val m = plainError(it).message ?: "读不了这个文件夹。"
                if (path.isEmpty()) error = m else Notice.error(m)
            }
            loading = false
        }
    }

    val canUp get() = path.isNotEmpty() && path != "/" && path != home
    fun up() = load(path.trimEnd('/').substringBeforeLast('/').ifEmpty { "/" })
    fun child(name: String) = path.trimEnd('/') + "/" + name

    fun act(block: suspend () -> Unit) = scope.attempt { try { block() } catch (e: SftpException) { throw plainError(e) } finally { load() } }

    fun cancel() { moving?.cancel() }

    private fun move(text: String, block: suspend () -> Unit) {
        if (transfer != null) return Notice.error("上一个文件还没传完。")
        transfer = Transfer(text, 0, null)
        moving = scope.attempt({ transfer = null }) { try { withContext(Dispatchers.IO) { block() } } catch (e: SftpException) { throw plainError(e) } }
    }

    private fun progress(got: Long, total: Long?) { transfer = transfer?.copy(got = got, total = total) }

    fun download(ctx: Context, e: SftpEntry, uri: Uri) = move("下载 ${e.name}") {
        val part = File.createTempFile("sftp-", ".part", ctx.cacheDir)
        var saved = false
        try {
            SshManager.sftpDownload(alias, e.path, part, ::progress)
            (ctx.contentResolver.openOutputStream(uri, "wt") ?: throw IOException("写不进选的位置。")).use { o -> part.inputStream().use { it.copyTo(o) } }
            saved = true
            Notice.good("已下载 ${e.name}")
        } finally {
            part.delete()
            if (!saved) runCatching { DocumentsContract.deleteDocument(ctx.contentResolver, uri) }
        }
    }

    fun upload(ctx: Context, uris: List<Pair<Uri, String>>, dir: String) = move("上传") {
        uris.forEachIndexed { i, (uri, name) ->
            val total = ctx.contentResolver.query(uri, arrayOf(OpenableColumns.SIZE), null, null, null)?.use { if (it.moveToFirst() && !it.isNull(0)) it.getLong(0).takeIf { n -> n >= 0 } else null }
            transfer = Transfer((if (uris.size > 1) "${i + 1}/${uris.size} " else "") + "上传 $name", 0, total)
            SshManager.sftpUpload(alias, { ctx.contentResolver.openInputStream(uri) ?: throw IOException("打不开选的文件。") }, dir.trimEnd('/') + "/" + name, total, ::progress)
        }
        withContext(Dispatchers.Main) { if (path == dir) load() }
    }
}

fun nameOf(ctx: Context, uri: Uri): String =
    ctx.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null }
        ?.takeIf { it.isNotBlank() && it != "." && it != ".." && '/' !in it && '\u0000' !in it } ?: "upload-${System.currentTimeMillis()}"

private fun badName(n: String) = n.isBlank() || n == "." || n == ".." || '/' in n || '\u0000' in n

@Composable
fun FilesPage(s: FilesState, active: Boolean, top: Dp, bottom: Dp) {
    val nav = LocalNavigator.current
    val ctx = LocalContext.current
    val c = MiuixTheme.colorScheme
    var menu by remember { mutableStateOf<SftpEntry?>(null) }
    var rename by remember { mutableStateOf<SftpEntry?>(null) }
    var delete by remember { mutableStateOf<SftpEntry?>(null) }
    var saving by remember { mutableStateOf<SftpEntry?>(null) }
    var replace by remember { mutableStateOf<List<Pair<Uri, String>>?>(null) }
    LaunchedEffect(s) { if (s.path.isEmpty()) s.load("") }
    NavigationBackHandler(rememberNavigationEventState(NavigationEventInfo.None), isBackEnabled = active && s.canUp && nav.current() is Route.Host, onBackCompleted = { s.up() })

    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        val list = uris.map { it to nameOf(ctx, it) }
        val have = s.entries.map { it.name }.toSet()
        if (list.isNotEmpty()) if (list.any { it.second in have }) replace = list else s.upload(ctx, list, s.path)
    }
    val save = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/octet-stream")) { uri ->
        val e = saving
        saving = null
        if (uri != null && e != null) s.download(ctx, e, uri)
    }
    LaunchedEffect(s.ask) { if (s.ask == FilesState.Ask.Upload) { s.ask = null; pick.launch(arrayOf("*/*")) } }

    Column(Modifier.fillMaxSize().padding(top = top)) {
        Crumbs(s)
        s.transfer?.let { t ->
            Card(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 4.dp), insideMargin = PaddingValues(start = 16.dp, end = 6.dp, top = 4.dp, bottom = 8.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(t.text, Modifier.weight(1f), fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.MiddleEllipsis)
                    Text(if (t.total != null && t.total > 0) "${t.got * 100 / t.total}%" else fileSize(t.got), fontSize = 13.sp, color = c.onSurfaceVariantSummary)
                    IconButton(onClick = { s.cancel() }) { Icon(Icons.Rounded.Close, "停止传输", Modifier.size(18.dp), tint = c.onSurfaceVariantActions) }
                }
                if (t.total != null && t.total > 0) Meter(t.got.toFloat() / t.total, Modifier.fillMaxWidth().padding(end = 10.dp), 4.dp)
            }
        }
        if (s.path.isEmpty()) {
            Box(Modifier.fillMaxSize().padding(bottom = bottom, start = 40.dp, end = 40.dp), contentAlignment = Alignment.Center) {
                if (s.error.isEmpty()) InfiniteProgressIndicator() else Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    Text(s.error, textAlign = TextAlign.Center, color = c.onSurfaceVariantSummary)
                    if (!s.loading) PrimaryButton("重试") { s.load("") }
                }
            }
            return@Column
        }
        androidx.compose.runtime.key(s.path) {
            LazyColumn(Modifier.fillMaxSize(), state = rememberLazyListState(), contentPadding = PaddingValues(start = 8.dp, end = 8.dp, bottom = bottom)) {
                if (s.entries.isEmpty()) item { Text("空文件夹", Modifier.fillMaxWidth().padding(top = 60.dp), textAlign = TextAlign.Center, color = c.onSurfaceVariantSummary) }
                items(s.entries, key = { it.name }) { e ->
                    Row(
                        Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp))
                            .combinedClickable(onLongClick = { menu = e }) { if (e.isDir) s.load(e.path) else nav.push(Route.File(s.alias, e.path)) }
                            .padding(start = 10.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        Icon(
                            when { e.isDir -> Icons.Rounded.Folder; isImage(e.name) -> Icons.Rounded.Image; else -> Icons.AutoMirrored.Rounded.InsertDriveFile }, null, Modifier.size(23.dp),
                            tint = if (e.isDir) c.primary else c.onSurfaceVariantActions,
                        )
                        Text(e.name, Modifier.weight(1f).padding(vertical = 13.dp), fontSize = 15.5.sp, maxLines = 1, overflow = TextOverflow.MiddleEllipsis)
                        if (!e.isDir) Text(fileSize(e.size), fontSize = 12.5.sp, color = c.onSurfaceVariantSummary)
                        IconButton(onClick = { menu = e }) { Icon(Icons.Rounded.MoreHoriz, "${e.name} 的操作", Modifier.size(20.dp), tint = c.onSurfaceVariantActions) }
                    }
                }
            }
        }
    }

    AppDialog(menu, { it.name }, { menu = null }) { e ->
        Column {
            if (!e.isDir) ActionRow(Icons.Rounded.FileDownload, "下载") { menu = null; saving = e; save.launch(e.name) }
            ActionRow(Icons.Rounded.DriveFileRenameOutline, "重命名") { menu = null; rename = e }
            ActionRow(Icons.Rounded.Delete, "删除", danger = true) { menu = null; delete = e }
        }
    }
    ConfirmDialog(delete?.let { "删除 ${it.name}" }, if (delete?.isDir == true) "里面的东西会一起删掉，不能恢复。" else "删掉不能恢复。", "删除", { delete = null }) {
        val e = delete
        if (e != null) s.act { SshManager.sftpDelete(s.alias, e.path, e.isDir && !e.isSymlink).getOrThrow() }
    }
    val had = s.entries.map { it.name }.toSet()
    NameDialog(rename?.let { "重命名" }, rename?.name.orEmpty(), "改名", had, { rename = null }) { n ->
        val e = rename
        if (e != null && n != e.name) s.act { SshManager.sftpRename(s.alias, e.path, s.child(n)).getOrThrow() }
    }
    val making = s.ask.takeIf { it != FilesState.Ask.Upload }
    NameDialog(making?.let { if (it == FilesState.Ask.NewDir) "新建文件夹" else "新建文件" }, "", "新建", had, { s.ask = null }) { n ->
        val p = s.child(n)
        if (making == FilesState.Ask.NewDir) s.act { SshManager.sftpMkdir(s.alias, p).getOrThrow() }
        else s.act { SshManager.writeFile(s.alias, p, ByteArray(0), null).getOrThrow(); nav.push(Route.File(s.alias, p)) }
    }
    AppDialog(replace, { "已经有同名文件" }, { replace = null }) { list ->
        Text(list.map { it.second }.filter { it in had }.joinToString("、"), fontSize = 15.sp, color = c.onSurfaceVariantSummary)
        PrimaryButton("覆盖", danger = true) { replace = null; s.upload(ctx, list, s.path) }
        if (list.any { it.second !in had }) cn.zuicat.majing.ui.component.PlainButton("只传没有重名的") { replace = null; s.upload(ctx, list.filter { it.second !in had }, s.path) }
    }
}

@Composable
private fun NameDialog(title: String?, initial: String, act: String, taken: Set<String>, onClose: () -> Unit, onOk: (String) -> Unit) {
    AppDialog(title, { it }, onClose) {
        var v by remember { mutableStateOf(initial) }
        val n = v.trim()
        val clash = n != initial && n in taken
        val ok = { if (!badName(n) && !clash) { onOk(n); onClose() } }
        Field("名称", v, { v = it }, action = ImeAction.Done, onDone = ok)
        ErrorText(if (clash) "已经有同名的了。" else if (n.isNotEmpty() && badName(n)) "名称里不能有 /。" else "")
        PrimaryButton(act, !badName(n) && !clash, onClick = ok)
    }
}

@Composable
private fun Crumbs(s: FilesState) {
    val scroll = rememberScrollState()
    LaunchedEffect(s.path) { scroll.animateScrollTo(Int.MAX_VALUE) }
    Row(Modifier.fillMaxWidth().horizontalScroll(scroll).padding(horizontal = 14.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        if (s.path.isEmpty()) return@Row
        val parts = s.path.split('/').filter { it.isNotEmpty() }
        val all = listOf("/" to "/") + parts.mapIndexed { i, p -> p to "/" + parts.take(i + 1).joinToString("/") }
        all.forEachIndexed { i, (name, to) ->
            val last = i == all.lastIndex
            if (i > 1) Text("/", fontSize = 14.sp, color = MiuixTheme.colorScheme.onSurfaceVariantActions)
            Text(
                name, fontSize = 14.sp, fontWeight = if (last) FontWeight.SemiBold else FontWeight.Normal, maxLines = 1,
                color = if (last) MiuixTheme.colorScheme.onSurface else MiuixTheme.colorScheme.onSurfaceVariantSummary,
                modifier = Modifier.clip(RoundedCornerShape(8.dp)).clickable(enabled = !last) { s.load(to) }.padding(horizontal = 6.dp, vertical = 7.dp),
            )
        }
    }
}
