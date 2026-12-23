package cn.zuicat.majing.ui.component

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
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
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import cn.zuicat.majing.ui.theme.Bad
import cn.zuicat.majing.ui.theme.Good
import cn.zuicat.majing.ui.theme.Warm
import cn.zuicat.majing.ui.util.LocalPageBackdrop
import coil3.compose.AsyncImage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import top.yukonga.miuix.kmp.basic.ButtonDefaults
import top.yukonga.miuix.kmp.basic.Icon
import top.yukonga.miuix.kmp.basic.IconButton
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.basic.TextButton
import top.yukonga.miuix.kmp.glass.GlassDialog
import top.yukonga.miuix.kmp.glass.GlassTextField
import top.yukonga.miuix.kmp.theme.MiuixTheme

// ---------------- 提示条：出错要让用户看得到；日常成功的操作不弹 ----------------

object Notice {
    class Msg(val text: String, val good: Boolean)

    var current by mutableStateOf<Msg?>(null)
        private set

    fun error(text: String) { current = Msg(text, false) }
    fun good(text: String) { current = Msg(text, true) }
    fun error(e: Throwable) = error(e.message?.takeIf { it.isNotBlank() } ?: "没成功，请重试。")
    fun clear() { current = null }
}

@Composable
fun BoxScope.NoticeHost() {
    val now = Notice.current
    var shown by remember { mutableStateOf(now) }
    if (now != null) shown = now
    LaunchedEffect(now) {
        if (now != null) {
            delay(if (now.good) 2_600 else 5_000)
            if (Notice.current === now) Notice.clear()
        }
    }
    AnimatedVisibility(
        visible = now != null,
        modifier = Modifier.align(Alignment.TopCenter).statusBarsPadding().padding(horizontal = 20.dp, vertical = 10.dp),
        enter = slideInVertically { -it } + fadeIn(),
        exit = slideOutVertically { -it } + fadeOut(),
    ) {
        val m = shown ?: return@AnimatedVisibility
        Row(
            Modifier.widthIn(max = 460.dp).clip(RoundedCornerShape(18.dp)).background(if (m.good) Good else Bad)
                .clickable { Notice.clear() }.padding(horizontal = 18.dp, vertical = 12.dp)
                .semantics { liveRegion = LiveRegionMode.Polite },
        ) { Text(m.text, color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.Medium) }
    }
}

/** 跑一件事，出错就弹提示条。 */
fun CoroutineScope.attempt(done: () -> Unit = {}, block: suspend () -> Unit) = launch {
    try {
        block()
    } catch (e: kotlinx.coroutines.CancellationException) {
        throw e
    } catch (e: Exception) {
        Notice.error(e)
    } finally {
        done()
    }
}

// ---------------- 弹窗：右上角用叉关，底下只放要做的事 ----------------

/** [data] 不为空就显示；关掉时还留着最后的内容，让收起动画演完。 */
@Composable
fun <T : Any> AppDialog(data: T?, title: (T) -> String, onClose: () -> Unit, closable: Boolean = true, content: @Composable ColumnScope.(T) -> Unit) {
    var last by remember { mutableStateOf(data) }
    if (data != null) last = data
    val d = last ?: return
    GlassDialog(
        show = data != null,
        backdrop = LocalPageBackdrop.current,
        onDismissRequest = { if (closable && data != null) onClose() },
        insideMargin = DpSize(20.dp, 18.dp),
    ) {
        Column(Modifier.fillMaxWidth()) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(bottom = 12.dp)) {
                Text(title(d), Modifier.weight(1f), fontSize = 19.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (closable) IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, "关闭", Modifier.size(22.dp), tint = MiuixTheme.colorScheme.onSurfaceVariantActions) }
            }
            Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) { content(d) }
        }
    }
}

@Composable
fun PrimaryButton(text: String, enabled: Boolean = true, danger: Boolean = false, modifier: Modifier = Modifier, onClick: () -> Unit) {
    TextButton(
        text = text, onClick = onClick, enabled = enabled, modifier = modifier.fillMaxWidth(),
        colors = if (danger) ButtonDefaults.textButtonColors(color = Bad, textColor = Color.White) else ButtonDefaults.textButtonColorsPrimary(),
    )
}

@Composable
fun PlainButton(text: String, enabled: Boolean = true, danger: Boolean = false, modifier: Modifier = Modifier, onClick: () -> Unit) {
    TextButton(
        text = text, onClick = onClick, enabled = enabled, modifier = modifier.fillMaxWidth(),
        colors = if (danger) ButtonDefaults.textButtonColors(textColor = Bad) else ButtonDefaults.textButtonColors(),
    )
}

@Composable
fun ErrorText(text: String) {
    if (text.isNotEmpty()) Text(text, color = Bad, fontSize = 13.5.sp, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
}

@Composable
fun Field(
    label: String, value: String, onChange: (String) -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true,
    type: KeyboardType = KeyboardType.Text, action: ImeAction = ImeAction.Next, onDone: (() -> Unit)? = null, trailing: (@Composable () -> Unit)? = null,
    transform: VisualTransformation = VisualTransformation.None,
) {
    GlassTextField(
        value = value, onValueChange = onChange, modifier = modifier.fillMaxWidth(), label = label, useLabelAsPlaceholder = false, enabled = enabled, singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = type, imeAction = action, autoCorrectEnabled = false),
        keyboardActions = if (onDone != null) KeyboardActions(onAny = { onDone() }) else KeyboardActions.Default,
        trailingIcon = trailing, visualTransformation = transform,
    )
}

@Composable
fun PasswordField(label: String, value: String, onChange: (String) -> Unit, enabled: Boolean = true, visible: Boolean = false, action: ImeAction = ImeAction.Done, onDone: (() -> Unit)? = null) {
    var show by remember { mutableStateOf(visible) }
    Field(
        label, value, onChange, enabled = enabled, type = KeyboardType.Password, action = action, onDone = onDone,
        transform = if (show) VisualTransformation.None else PasswordVisualTransformation(),
        trailing = {
            IconButton(onClick = { show = !show }, modifier = Modifier.padding(end = 6.dp)) {
                Icon(if (show) Icons.Rounded.Visibility else Icons.Rounded.VisibilityOff, if (show) "隐藏密码" else "显示密码", Modifier.size(20.dp), tint = MiuixTheme.colorScheme.onSurfaceVariantActions)
            }
        },
    )
}

/** 弹窗里的一行操作。 */
@Composable
fun ActionRow(icon: ImageVector, text: String, danger: Boolean = false, onClick: () -> Unit) {
    val color = if (danger) Bad else MiuixTheme.colorScheme.onSurface
    Row(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).clickable(onClick = onClick).padding(horizontal = 10.dp, vertical = 13.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Icon(icon, null, Modifier.size(22.dp), tint = color)
        Text(text, color = color, fontSize = 16.sp, fontWeight = FontWeight.Medium)
    }
}

// ---------------- 小零件 ----------------

@Composable
fun Meter(ratio: Float, modifier: Modifier = Modifier, height: Dp = 6.dp, alert: Boolean = false) {
    val v by animateFloatAsState(ratio.coerceIn(0f, 1f), tween(500), label = "meter")
    val hot = when { alert && ratio >= 0.97f -> Bad; alert && ratio >= 0.9f -> Warm; else -> MiuixTheme.colorScheme.primary }
    Box(modifier.height(height).clip(CircleShape).background(MiuixTheme.colorScheme.onSurface.copy(alpha = 0.08f))) {
        if (v > 0.001f) Box(Modifier.fillMaxHeight().fillMaxWidth(v).clip(CircleShape).background(hot))
    }
}

@Composable
fun Avatar(url: String, size: Dp) {
    Box(Modifier.size(size).clip(CircleShape).background(MiuixTheme.colorScheme.primary.copy(alpha = 0.14f)), contentAlignment = Alignment.Center) {
        Icon(Icons.Rounded.Person, null, Modifier.size(size * 0.62f), tint = MiuixTheme.colorScheme.primary)
        if (url.isNotBlank()) AsyncImage(url, null, Modifier.size(size).clip(CircleShape), contentScale = androidx.compose.ui.layout.ContentScale.Crop)
    }
}

fun gb(bytes: Long): String = (bytes / 1073741824.0).let { if (it >= 1000) "%.1f TB".format(it / 1024) else if (it >= 100) "%.0f GB".format(it) else "%.1f GB".format(it) }

fun fileSize(n: Long): String = when {
    n < 1024 -> "$n B"
    n < 1024 * 1024 -> "%.1f KB".format(n / 1024.0)
    n < 1L shl 30 -> "%.1f MB".format(n / 1048576.0)
    else -> "%.2f GB".format(n / 1073741824.0)
}

/** 几选一。 */
@Composable
fun Segment(items: List<String>, selected: Int, onSelect: (Int) -> Unit) {
    val c = MiuixTheme.colorScheme
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(c.onSurface.copy(alpha = 0.06f)).padding(4.dp)) {
        items.forEachIndexed { i, t ->
            val on = i == selected
            Box(
                Modifier.weight(1f).clip(RoundedCornerShape(11.dp)).background(if (on) c.primary else Color.Transparent)
                    .selectable(on, role = androidx.compose.ui.semantics.Role.Tab) { onSelect(i) }.padding(vertical = 9.dp),
                contentAlignment = Alignment.Center,
            ) { Text(t, fontSize = 14.5.sp, fontWeight = FontWeight.Medium, color = if (on) c.onPrimary else c.onSurface) }
        }
    }
}
