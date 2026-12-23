package cn.zuicat.majing.core

import android.os.Build
import cn.zuicat.majing.BuildConfig
import cn.zuicat.majing.data.model.Account
import cn.zuicat.majing.data.repository.HostRepository
import cn.zuicat.majing.majingApp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException
import java.net.URLDecoder
import java.util.Base64
import java.util.concurrent.TimeUnit
import java.util.zip.GZIPOutputStream

/** 接口报的错。code：network 连不上、expired 登录失效、其余是服务器给的。 */
class ApiException(val code: String, message: String) : IOException(message)

enum class Provider(val id: String, val label: String) { CODERLAND("coderland", "码境"), GITHUB("github", "GitHub"), GOOGLE("google", "Google") }

/** 工具箱账号，和电脑版 account.py 是同一个服务。 */
object AccountClient {
    private const val API = "https://www.zuicat.cn/toolbox/api/account"
    private const val CODERLAND = "https://code.zuicat.cn"
    private const val COOKIE = "coderland_session"
    private const val NET = "连不上账号服务器，请检查网络。"
    private val JSON = "application/json; charset=utf-8".toMediaType()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    @Volatile private var token: String? = null
    @Volatile private var tokenRead = false

    private val _account = MutableStateFlow(Account())
    val account = _account.asStateFlow()

    private fun tokenFile() = File(File(majingApp.filesDir, "majing").apply { mkdirs() }, "account.bin")

    @Synchronized
    fun loadToken(): String? {
        if (!tokenRead) {
            // 1.0 存的是码境的凭证（不是 tb_ 开头），新账号服务不认，当成没登录
            token = KeystoreCrypto.readProtected(tokenFile())?.toString(Charsets.UTF_8)?.takeIf { it.startsWith("tb_") }
            tokenRead = true
        }
        return token
    }

    @Synchronized
    private fun saveToken(t: String) {
        KeystoreCrypto.writeProtected(tokenFile(), t.toByteArray())
        token = t
        tokenRead = true
    }

    @Synchronized
    private fun forget(t: String?) {
        if (t != null && t != token) return
        tokenFile().delete()
        token = null
        tokenRead = true
    }

    private fun http(path: String, body: JSONObject?, tok: String?, timeoutSec: Long = 20): JSONObject {
        val req = Request.Builder().url(API + path).header("Accept", "application/json")
        if (tok != null) req.header("Authorization", "Bearer $tok")
        if (body != null) req.post(body.toString().toRequestBody(JSON))
        val (code, text) = try {
            majingApp.okhttpClient.newBuilder().readTimeout(timeoutSec, TimeUnit.SECONDS).build().newCall(req.build()).execute().use { it.code to it.body.string() }
        } catch (e: IOException) {
            AppLog.add("账号接口 $path 连不上", e)
            throw ApiException("network", NET)
        }
        val j = runCatching { JSONObject(text) }.getOrNull()
        if (code in 200..299 && j?.optBoolean("ok") == true) return j
        if (code in 502..504 || j == null) throw ApiException("network", j?.optString("error").orEmpty().ifBlank { "账号服务暂时不可用（$code），过一会儿再试。" })
        throw ApiException(j.optString("code").ifBlank { "error" }, j.optString("error").ifBlank { "操作失败（$code）。" })
    }

    /** 带登录凭证调用；失效了顺手清掉本机凭证。连不上不算退出。 */
    suspend fun call(path: String, body: JSONObject? = null, timeoutSec: Long = 20): JSONObject = withContext(Dispatchers.IO) {
        val tok = loadToken() ?: throw ApiException("unbound", "还没有登录。")
        try {
            http(path, body, tok, timeoutSec)
        } catch (e: ApiException) {
            if (e.code == "expired" && path != "/oauth/finish") expire(tok)
            throw e
        }
    }

    /** 别的接口（同步、分享）发现凭证失效时也调它。 */
    fun expire(tok: String) {
        if (tok != token) return
        forget(tok)
        _account.value = Account(expired = true)
        HostRepository.onAccountChanged()
    }

    private fun me() = JSONObject().put("device", Build.MODEL).put("device_id", DeviceIdentity.getDeviceId())

    private fun view(u: JSONObject): Account {
        val links = u.optJSONObject("links") ?: JSONObject()
        return Account(
            bound = true,
            username = u.optString("username"),
            avatar = u.optString("avatar_url").takeIf { it != "null" }.orEmpty(),
            bio = u.optString("bio").takeIf { it != "null" }.orEmpty(),
            hasPassword = u.optBoolean("has_password"),
            needOld = u.optBoolean("need_old"),
            links = links.keys().asSequence().mapNotNull { k -> linkText(links.opt(k))?.let { k to it } }.toMap(),
        )
    }

    private fun linkText(v: Any?): String? = when (v) {
        null, JSONObject.NULL, false, "" -> null
        true -> "已绑定"
        is JSONObject -> listOf("name", "username", "masked", "target", "label").firstNotNullOfOrNull { k -> v.optString(k).takeIf { it.isNotBlank() && it != "null" } } ?: "已绑定"
        else -> v.toString()
    }

    /** 登录成功：存凭证，马上开始同步，并向中转登记这台手机的公钥。 */
    private fun enter(r: JSONObject): List<String> {
        val t = r.optString("token")
        if (t.isNotBlank()) saveToken(t)
        _account.value = view(r.optJSONObject("user") ?: JSONObject())
        AppLog.add("已登录")
        HostRepository.onAccountChanged()
        scope.launch {
            runCatching { SshManager.bindRelayKey() }.onFailure { AppLog.add("向中转登记密钥没成功", it) }
            runCatching { refresh() }
        }
        val sk = r.optJSONArray("skipped") ?: JSONArray()
        return (0 until sk.length()).map { sk.optString(it) }
    }

    suspend fun refresh(): Account {
        val tok = loadToken()
        if (tok == null) {
            if (_account.value.bound) _account.value = Account()
            return _account.value
        }
        try {
            _account.value = view(call("/me", timeoutSec = 12).getJSONObject("user"))
        } catch (e: ApiException) {
            if (e.code != "expired" && e.code != "unbound") _account.value = _account.value.copy(bound = true, offline = true)
        }
        return _account.value
    }

    suspend fun providers(): Set<String> = withContext(Dispatchers.IO) {
        val r = http("/providers", null, null, 10)
        r.keys().asSequence().filter { r.opt(it) == true && it != "ok" }.toSet()
    }

    private suspend fun open(path: String, body: JSONObject, timeoutSec: Long = 20): List<String> = withContext(Dispatchers.IO) { enter(http(path, body, null, timeoutSec)) }

    suspend fun login(name: String, password: String) = open("/login", me().put("username", name.trim()).put("password", password))
    suspend fun register(name: String, password: String) = open("/register", me().put("username", name.trim()).put("password", password))
    suspend fun codeLogin(kind: String, target: String, code: String) = open("/code/login", me().put("kind", kind).put("target", target).put("code", code), 30)

    /** 返回多少秒后能重发。 */
    suspend fun codeSend(kind: String, target: String): Int = withContext(Dispatchers.IO) {
        http("/code/send", me().put("kind", kind).put("target", target), null, 30).optInt("resend_in", 60)
    }

    private suspend fun change(path: String, body: JSONObject, timeoutSec: Long = 20) {
        _account.value = view(call(path, body, timeoutSec).getJSONObject("user"))
    }

    suspend fun setUsername(name: String) = change("/profile", JSONObject().put("username", name.trim()))
    suspend fun setPassword(old: String, new: String) = change("/password", JSONObject().put("old", old).put("password", new))
    suspend fun bindCode(kind: String, target: String, code: String) = change("/bind", me().put("kind", kind).put("target", target).put("code", code), 30)
    suspend fun unlink(kind: String) = change("/unlink", JSONObject().put("kind", kind))
    suspend fun setAvatar(jpeg: ByteArray) = change("/avatar", JSONObject().put("image", "data:image/jpeg;base64," + Base64.getEncoder().encodeToString(jpeg)), 40)

    suspend fun logout() = withContext(Dispatchers.IO) {
        val tok = loadToken()
        SshManager.unbindRelayKey()
        if (tok != null) runCatching { http("/logout", JSONObject(), tok, 10) }       // 没通知到也没关系，本地凭证照删
        forget(null)
        _account.value = Account()
        AppLog.add("已退出登录")
        HostRepository.onAccountChanged()
    }

    // ---------------- 浏览器授权 ----------------

    /**
     * 去浏览器授权。[bind] 为 true 时绑到当前账号。[openUrl] 打开网页，[onCode] 给出要核对的授权码（只有码境有）。
     * 一直等到有结果；协程取消就不等了。返回没带过来的手机/邮箱种类。
     */
    suspend fun web(p: Provider, bind: Boolean, openUrl: (String) -> Unit, onCode: (String) -> Unit): List<String> = withContext(Dispatchers.IO) {
        if (p == Provider.CODERLAND) coderland(bind, openUrl, onCode) else oauth(p, bind, openUrl)
    }

    private suspend fun finish(path: String, body: JSONObject, bind: Boolean): List<String> =
        if (bind) { change(path, body, 40); emptyList() } else open(path, body, 40)

    private fun cl(path: String, body: JSONObject?, cookie: String? = null, csrf: String? = null): Pair<Int, JSONObject> {
        val b = Request.Builder().url(CODERLAND + path).header("Origin", CODERLAND).header("Accept", "application/json")
        if (cookie != null) b.header("Cookie", "$COOKIE=$cookie")
        if (csrf != null) b.header("X-CSRF-Token", csrf)
        if (body != null) b.post(body.toString().toRequestBody(JSON))
        return majingApp.okhttpClient.newCall(b.build()).execute().use { it.code to (runCatching { JSONObject(it.body.string()) }.getOrNull() ?: JSONObject()) }
    }

    private suspend fun coderland(bind: Boolean, openUrl: (String) -> Unit, onCode: (String) -> Unit): List<String> {
        val (code, st) = try {
            cl("/api/auth/device/start", JSONObject().put("name", "码境工具箱 · ${Build.MODEL}"))
        } catch (e: IOException) {
            throw ApiException("network", "连不上码境，请检查网络。")
        }
        val dc = st.optString("device_code")
        if (dc.isBlank()) throw ApiException("error", st.optString("error").ifBlank { "码境暂时不能授权（$code）。" })
        onCode(st.optString("user_code"))
        openUrl(st.optString("verification_url"))
        val end = System.currentTimeMillis() + st.optInt("expires_in", 600) * 1000L
        while (System.currentTimeMillis() < end) {
            delay(2_500)
            val (c, r) = try { cl("/api/auth/device/poll", JSONObject().put("device_code", dc)) } catch (_: IOException) { continue }
            if (c == 429) continue
            when (r.optString("status")) {
                "pending" -> Unit
                "ok" -> {
                    val t = r.optString("token")
                    try {
                        return finish("/coderland", me().put("token", t), bind)
                    } finally {
                        dropCoderland(t)
                    }
                }
                "denied" -> throw ApiException("denied", "你在网页上取消了授权。")
                "expired" -> break
                else -> throw ApiException("error", r.optString("error").ifBlank { "授权失败，请重试。" })
            }
        }
        throw ApiException("timeout", "等太久了，请重新来一次。")
    }

    /** 码境的凭证换完就用不着了，让它作废。 */
    private fun dropCoderland(t: String) {
        scope.launch {
            runCatching {
                val u = cl("/api/auth/me", null, t).second.optJSONObject("user") ?: return@launch
                cl("/api/auth/logout", JSONObject(), t, u.optString("csrf_token"))
            }
        }
    }

    /** GitHub / Google：浏览器最后跳回手机自己的一个临时端口，一次性的凭据只有这台手机收得到。 */
    private suspend fun oauth(p: Provider, bind: Boolean, openUrl: (String) -> Unit): List<String> {
        ServerSocket(0, 4, InetAddress.getByName("127.0.0.1")).use { srv ->
            srv.soTimeout = 500
            val body = me().put("provider", p.id).put("port", srv.localPort)
            val st = if (bind) call("/oauth/start", body) else http("/oauth/start", body, null)
            openUrl(st.getString("url"))
            val end = System.currentTimeMillis() + st.optInt("expires_in", 600) * 1000L
            while (System.currentTimeMillis() < end) {
                currentCoroutineContext().ensureActive()
                val c = try { srv.accept() } catch (_: SocketTimeoutException) { continue }
                c.use { s ->
                    val q = readQuery(s)
                    val grant = q["grant"]
                    if (q["error"] != null) {
                        val denied = q["error"] == "denied"
                        answer(s, if (denied) "已取消。" else "没成功，回到工具箱再试一次。")
                        throw if (denied) ApiException("denied", "你在网页上取消了授权。") else ApiException("error", "没能从 ${p.label} 取到账号信息，请重试。")
                    }
                    if (grant == null) {
                        answer(s, null)
                        return@use
                    }
                    try {
                        val r = finish("/oauth/finish", me().put("ticket", st.getString("ticket")).put("grant", grant), bind)
                        answer(s, if (bind) "绑好了。" else "登录好了。")
                        return r
                    } catch (e: Exception) {
                        if (e !is CancellationException) answer(s, "没成功，回到工具箱看原因。")
                        throw e
                    }
                }
            }
        }
        throw ApiException("timeout", "等太久了，请重新来一次。")
    }

    internal fun parseQuery(requestLine: String): Map<String, String> {
        val p = requestLine.trim().split(" ")
        if (p.size != 3 || p[0] != "GET" || !p[1].startsWith("/?")) return emptyMap()
        return p[1].substring(2).split('&').mapNotNull { kv ->
            val i = kv.indexOf('=')
            if (i <= 0) null else kv.take(i) to runCatching { URLDecoder.decode(kv.substring(i + 1), "UTF-8") }.getOrDefault("")
        }.toMap()
    }

    private fun readQuery(s: Socket): Map<String, String> = runCatching {
        s.soTimeout = 5_000
        val out = ByteArrayOutputStream()
        val buf = ByteArray(4096)
        while (out.size() < 32_768 && "\r\n\r\n" !in out.toString("ISO-8859-1")) {
            val n = s.getInputStream().read(buf)
            if (n < 0) break
            out.write(buf, 0, n)
        }
        parseQuery(out.toString("ISO-8859-1").substringBefore("\r\n"))
    }.getOrDefault(emptyMap())

    private fun answer(s: Socket, text: String?) {
        val html = if (text == null) "" else """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>码境工具箱</title>
<style>body{margin:0;min-height:100vh;display:grid;place-content:center;justify-items:center;gap:20px;font:600 18px/1.7 system-ui,sans-serif;background:#f5f6fa;color:#2b2d3a}a{padding:10px 26px;border-radius:14px;background:#3482ff;color:#fff;text-decoration:none;font-size:16px}@media(prefers-color-scheme:dark){body{background:#2e303d;color:#e6e6ef}}</style>
<div>$text</div><a href="majing://back">回到工具箱</a><script>location.href='majing://back'</script></html>"""
        val raw = html.toByteArray()
        runCatching {
            s.getOutputStream().apply {
                write("HTTP/1.1 ${if (text == null) "404 Not Found" else "200 OK"}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: ${raw.size}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n".toByteArray())
                write(raw)
                flush()
            }
        }
    }

    // ---------------- 上传日志 ----------------

    suspend fun uploadLog() = withContext(Dispatchers.IO) {
        val head = "# 码境工具箱日志 android-${BuildConfig.VERSION_NAME} · Android ${Build.VERSION.RELEASE} · ${Build.MANUFACTURER} ${Build.MODEL}\n"
        var body = AppLog.scrub(AppLog.read())
        if (body.isBlank()) throw ApiException("empty", "还没有日志可上传。")
        var b64: String
        while (true) {
            val out = ByteArrayOutputStream()
            GZIPOutputStream(out).use { it.write((head + body).toByteArray()) }
            b64 = Base64.getEncoder().encodeToString(out.toByteArray())
            if (b64.length <= 190_000 || body.length < 20_000) break
            body = body.drop((body.length * 0.35).toInt())
        }
        call("/log", JSONObject().put("version", "android-${BuildConfig.VERSION_NAME}").put("level", "info").put("chars", body.length).put("note", head.trim()).put("log_gz_b64", b64), 60)
        Unit
    }
}
