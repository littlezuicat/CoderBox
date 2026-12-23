package cn.zuicat.majing.core

import android.util.Log
import cn.zuicat.majing.majingApp
import java.io.File
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter

/** 本机日志，只留最近约 1 MB，用户点「上传日志」才发出去。别把密码、凭证写进来。 */
object AppLog {
    private const val MAX = 512 * 1024L
    private val stamp = DateTimeFormatter.ofPattern("MM-dd HH:mm:ss.SSS")
    private val secret = Regex("""(?i)\b(password|passwd|pwd|token|secret|api[_-]?key|authorization|cookie|csrf)\b(["']?\s*[:=]\s*["']?)([^\s"',;}]{3,})""")
    private val pem = Regex("-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", RegexOption.DOT_MATCHES_ALL)

    fun scrub(text: String): String = text.replace(pem, "[私钥已抹去]").replace(secret) { it.groupValues[1] + it.groupValues[2] + "***" }

    private fun file() = File(File(majingApp.filesDir, "majing").apply { mkdirs() }, "app.log")

    @Synchronized
    fun add(text: String, error: Throwable? = null) {
        runCatching {
            Log.i("Majing", text, error)
            val f = file()
            if (f.length() > MAX) f.renameTo(File(f.parentFile, "app.log.1"))
            f.appendText("${LocalDateTime.now().format(stamp)} ${scrub(text)}${error?.let { " | ${it.javaClass.simpleName}: ${scrub(it.message.orEmpty())}" }.orEmpty()}\n")
        }
    }

    @Synchronized
    fun read(): String {
        val f = file()
        return listOf(File(f.parentFile, "app.log.1"), f).filter { it.isFile }.joinToString("") { it.readText() }
    }
}
