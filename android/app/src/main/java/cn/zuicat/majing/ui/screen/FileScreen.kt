package cn.zuicat.majing.ui.screen

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.rememberTransformableState
import androidx.compose.foundation.gestures.transformable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Undo
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigationevent.NavigationEventInfo
import androidx.navigationevent.compose.NavigationBackHandler
import androidx.navigationevent.compose.rememberNavigationEventState
import cn.zuicat.majing.core.SshManager
import cn.zuicat.majing.core.TextFile
import cn.zuicat.majing.data.repository.Settings
import cn.zuicat.majing.ui.component.AppDialog
import cn.zuicat.majing.ui.component.CodeEdit
import cn.zuicat.majing.ui.component.Notice
import cn.zuicat.majing.ui.component.PlainButton
import cn.zuicat.majing.ui.component.PrimaryButton
import cn.zuicat.majing.ui.component.attempt
import cn.zuicat.majing.ui.navigation3.LocalNavigator
import cn.zuicat.majing.ui.theme.isInDarkTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import top.yukonga.miuix.kmp.basic.ButtonDefaults
import top.yukonga.miuix.kmp.basic.Icon
import top.yukonga.miuix.kmp.basic.IconButton
import top.yukonga.miuix.kmp.basic.InfiniteProgressIndicator
import top.yukonga.miuix.kmp.basic.Scaffold
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.basic.TextButton
import top.yukonga.miuix.kmp.glass.GlassTopAppBar
import top.yukonga.miuix.kmp.theme.MiuixTheme
import java.io.IOException

private const val EDIT_LIMIT = 512 * 1024L
private const val IMAGE_LIMIT = 30L * 1024 * 1024

private sealed interface Opened {
    class Code(val file: TextFile, val path: String, val tail: Boolean) : Opened
    class Picture(val bitmap: Bitmap) : Opened
    class Failed(val why: String) : Opened
}

private fun picture(data: ByteArray): Bitmap? {
    val o = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(data, 0, data.size, o)
    if (o.outWidth <= 0) return null
    var n = 1
    while (o.outWidth / n > 4096 || o.outHeight / n > 4096) n *= 2
    return BitmapFactory.decodeByteArray(data, 0, data.size, BitmapFactory.Options().apply { inSampleSize = n })
}

/** 打开一个文件：图片直接看，文字和代码能改；太大的只看末尾，不能改。 */
@Composable
fun FileScreen(alias: String, path: String) {
    val nav = LocalNavigator.current
    val scope = rememberCoroutineScope()
    val name = path.substringAfterLast('/')
    val size by Settings.codeSize.collectAsStateWithLifecycle()
    var round by remember { mutableIntStateOf(0) }
    var opened by remember { mutableStateOf<Opened?>(null) }
    var dirty by remember { mutableStateOf(false) }
    var saving by remember { mutableStateOf(false) }
    var leaving by remember { mutableStateOf(false) }
    var conflict by remember { mutableStateOf(false) }
    var edit by remember { mutableStateOf<CodeEdit?>(null) }
    var original by remember { mutableStateOf(ByteArray(0)) }

    LaunchedEffect(round) {
        opened = null
        dirty = false
        val image = isImage(name)
        opened = SshManager.readFile(alias, path, if (image) IMAGE_LIMIT else EDIT_LIMIT, if (image) 0 else 256 * 1024).fold({ f ->
            withContext(Dispatchers.Default) {
                if (image) picture(f.bytes)?.let { Opened.Picture(it) } ?: Opened.Failed("这张图片打不开。")
                else {
                    original = f.bytes
                    val t = if (f.tailOnly) TextFile.tail(f.bytes) else TextFile.decode(f.bytes)
                    if (t == null) Opened.Failed("这不是文字文件，打不开。") else Opened.Code(t, f.path, f.tailOnly)
                }
            }
        }, { Opened.Failed(plainError(it).message ?: "打不开这个文件。") })
    }

    fun save(force: Boolean = false, then: () -> Unit = {}) {
        val o = opened as? Opened.Code ?: return
        val e = edit ?: return
        if (saving) return
        saving = true
        val text = e.text.toString()
        scope.attempt({ saving = false }) {
            val data = o.file.encode(text) ?: throw IOException("有字符没法用原来的编码（${o.file.charset}）保存。")
            if (force) SshManager.readFile(alias, o.path, EDIT_LIMIT * 4, 0).onSuccess { original = it.bytes }
            try {
                SshManager.writeFile(alias, o.path, data, original).getOrThrow()
            } catch (x: SshManager.SaveConflict) {
                conflict = true
                return@attempt
            } catch (x: Exception) {
                throw plainError(x)
            }
            original = data
            dirty = e.text.toString() != text
            then()
        }
    }

    val back = { if (dirty) leaving = true else nav.pop() }
    NavigationBackHandler(rememberNavigationEventState(NavigationEventInfo.None), isBackEnabled = dirty, onBackCompleted = { leaving = true })

    Scaffold(
        popupHost = {},
        topBar = {
            GlassTopAppBar(
                title = name, expandable = false,
                navigationIcon = { BackButton(back) },
                actions = {
                    if (dirty) {
                        IconButton(onClick = { edit?.onTextContextMenuItem(android.R.id.undo) }) { Icon(Icons.AutoMirrored.Rounded.Undo, "撤销", Modifier.size(22.dp)) }
                        Box(Modifier.width(4.dp))
                        TextButton(if (saving) "保存中" else "保存", { save() }, enabled = !saving, colors = ButtonDefaults.textButtonColorsPrimary())
                    }
                },
            )
        },
    ) { inner ->
        Box(Modifier.fillMaxSize().padding(top = inner.calculateTopPadding()).imePadding(), contentAlignment = Alignment.Center) {
            when (val o = opened) {
                null -> InfiniteProgressIndicator()
                is Opened.Failed -> Column(Modifier.padding(40.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    Text(o.why, textAlign = TextAlign.Center, color = MiuixTheme.colorScheme.onSurfaceVariantSummary)
                    PrimaryButton("重试") { round++ }
                }
                is Opened.Picture -> Picture(o.bitmap)
                is Opened.Code -> {
                    val dark = isInDarkTheme()
                    val color = if (dark) 0xFFD4D4D4.toInt() else 0xFF1F1F1F.toInt()
                    Column(Modifier.fillMaxSize()) {
                        if (o.tail) Text("文件太大，只显示末尾，不能改", Modifier.padding(horizontal = 18.dp, vertical = 6.dp), fontSize = 13.sp, color = MiuixTheme.colorScheme.onSurfaceVariantSummary)
                        AndroidView(
                            modifier = Modifier.fillMaxSize().navigationBarsPadding().clipToBounds(),
                            factory = { ctx ->
                                CodeEdit(ctx, name).apply {
                                    style(dark, size, color)
                                    open(o.file.text, !o.tail)
                                    if (o.tail) toEnd()
                                    onEdit = { dirty = text.length != o.file.text.length || dirty || text.toString() != o.file.text }
                                    edit = this
                                }
                            },
                            update = { it.style(dark, size, color) },
                            onRelease = { it.close(); if (edit === it) edit = null },
                        )
                    }
                }
            }
        }
    }
    AppDialog(if (leaving) Unit else null, { "改动还没保存" }, { leaving = false }) {
        PrimaryButton("保存") { leaving = false; save { nav.pop() } }
        PrimaryButton("不保存", danger = true) { leaving = false; dirty = false; nav.pop() }
    }
    AppDialog(if (conflict) Unit else null, { "文件被改过了" }, { conflict = false }) {
        Text("$name 在服务器上和你打开时不一样了。", fontSize = 15.sp, color = MiuixTheme.colorScheme.onSurfaceVariantSummary)
        PrimaryButton("用我的覆盖", danger = true) { conflict = false; save(force = true) }
        PlainButton("放弃我的，重新打开") { conflict = false; round++ }
    }
}

@Composable
private fun Picture(b: Bitmap) {
    var zoom by remember { mutableFloatStateOf(1f) }
    var at by remember { mutableStateOf(Offset.Zero) }
    val st = rememberTransformableState { z, pan, _ ->
        zoom = (zoom * z).coerceIn(1f, 12f)
        at = if (zoom == 1f) Offset.Zero else at + pan
    }
    Image(
        b.asImageBitmap(), null,
        Modifier.fillMaxSize().clipToBounds().transformable(st)
            .pointerInput(Unit) { detectTapGestures(onDoubleTap = { if (zoom > 1f) { zoom = 1f; at = Offset.Zero } else zoom = 3f }) }
            .graphicsLayer { scaleX = zoom; scaleY = zoom; translationX = at.x; translationY = at.y },
    )
}
