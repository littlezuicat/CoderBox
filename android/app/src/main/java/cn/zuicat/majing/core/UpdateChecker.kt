package cn.zuicat.majing.core

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.core.content.FileProvider
import cn.zuicat.majing.BuildConfig
import cn.zuicat.majing.majingApp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.security.MessageDigest

/**
 * 新版本：读 www.zuicat.cn/toolbox/android.json {version, code, file, size, sha256}，只在设置页的版本那里提示，不弹窗。
 * 安装包下完核对大小和 SHA-256；签名由系统核对，和已装的对不上就装不上。
 */
object UpdateChecker {
    private const val BASE = "https://www.zuicat.cn/toolbox/"

    data class Release(val version: String, val code: Int, val file: String, val size: Long, val sha256: String)

    private val _release = MutableStateFlow<Release?>(null)
    val release = _release.asStateFlow()

    /** 正在下载的进度，null 是没在下。 */
    private val _progress = MutableStateFlow<Float?>(null)
    val progress = _progress.asStateFlow()

    internal fun parse(text: String, current: Int): Release? {
        val j = runCatching { JSONObject(text) }.getOrNull() ?: return null
        val r = Release(j.optString("version"), j.optInt("code"), j.optString("file"), j.optLong("size"), j.optString("sha256").lowercase())
        val ok = r.code > current && Regex("[A-Za-z0-9._-]+\\.apk").matches(r.file) && r.size in 1..300_000_000 && Regex("[0-9a-f]{64}").matches(r.sha256)
        return if (ok) r else null
    }

    suspend fun run() {
        while (true) {
            runCatching { check() }.onFailure { if (it is kotlinx.coroutines.CancellationException) throw it }
            delay(30 * 60_000L)
        }
    }

    private suspend fun check() = withContext(Dispatchers.IO) {
        majingApp.okhttpClient.newCall(Request.Builder().url(BASE + "android.json").header("Cache-Control", "no-cache").build()).execute().use {
            if (it.isSuccessful) _release.value = parse(it.body.string(), BuildConfig.VERSION_CODE)
        }
    }

    suspend fun install(context: Context, r: Release) {
        if (_progress.value != null) return
        if (!context.packageManager.canRequestPackageInstalls()) {
            context.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${context.packageName}")))
            return
        }
        _progress.value = 0f
        try {
            val apk = withContext(Dispatchers.IO) { download(r) }
            val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", apk)
            context.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive").addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
        } finally {
            _progress.value = null
        }
    }

    private suspend fun download(r: Release): File {
        val dir = File(majingApp.cacheDir, "update").apply { mkdirs() }
        val out = File(dir, "${r.sha256.take(16)}.apk")
        fun hash(f: File) = f.inputStream().use { ins ->
            val md = MessageDigest.getInstance("SHA-256")
            val buf = ByteArray(1 shl 16)
            while (true) { val n = ins.read(buf); if (n < 0) break; md.update(buf, 0, n) }
            md.digest().joinToString("") { "%02x".format(it) }
        }
        if (out.length() == r.size && hash(out) == r.sha256) return out
        dir.listFiles()?.forEach { it.delete() }
        majingApp.okhttpClient.newCall(Request.Builder().url(BASE + r.file).build()).execute().use { resp ->
            if (!resp.isSuccessful) throw IOException("新版本没下载下来（${resp.code}）。")
            resp.body.byteStream().use { ins ->
                out.outputStream().use { o ->
                    val buf = ByteArray(1 shl 16)
                    var got = 0L
                    while (true) {
                        kotlin.coroutines.coroutineContext.ensureActive()
                        val n = ins.read(buf)
                        if (n < 0) break
                        got += n
                        if (got > r.size) break
                        o.write(buf, 0, n)
                        _progress.value = (got.toFloat() / r.size).coerceAtMost(1f)
                    }
                }
            }
        }
        if (out.length() != r.size || hash(out) != r.sha256) {
            out.delete()
            throw IOException("下载的安装包不完整，请重试。")
        }
        return out
    }
}
