package cn.zuicat.majing.core

import android.os.Build
import cn.zuicat.majing.BuildConfig
import cn.zuicat.majing.data.model.AccountProfile
import cn.zuicat.majing.majingApp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.Base64
import java.util.zip.GZIPOutputStream

/**
 * 1:1 port of PC toolbox/py/majing/core/account.py for code.zuicat.cn (CoderLand).
 */
object AccountClient {
    const val BASE = "https://code.zuicat.cn"
    private const val COOKIE = "coderland_session"
    private val JSON_MEDIA = "application/json; charset=utf-8".toMediaType()

    private fun tokenFile(): File = File(File(majingApp.filesDir, "majing").apply { mkdirs() }, "account.bin")

    fun loadToken(): String? = KeystoreCrypto.readProtected(tokenFile())?.toString(Charsets.UTF_8)?.takeIf { it.isNotBlank() }

    private fun saveToken(token: String) {
        KeystoreCrypto.writeProtected(tokenFile(), token.toByteArray(Charsets.UTF_8))
    }

    private fun forgetToken() {
        runCatching { tokenFile().delete() }
    }

    private fun baseHeaders(): Map<String, String> = mapOf(
        "User-Agent" to "MajingToolbox-Android/${BuildConfig.VERSION_NAME}",
        "Accept" to "application/json",
        "Origin" to BASE,
    )

    private fun fetchProfileInternal(token: String): Pair<AccountProfile, String>? {
        val reqBuilder = Request.Builder()
            .url("$BASE/api/auth/me")
            .header("Cookie", "$COOKIE=$token")
        baseHeaders().forEach { (k, v) -> reqBuilder.header(k, v) }
        majingApp.okhttpClient.newCall(reqBuilder.build()).execute().use { resp ->
            if (resp.code == 401) return null
            if (!resp.isSuccessful) throw RuntimeException("HTTP ${resp.code}")
            val body = resp.body?.string().orEmpty()
            val u = JSONObject(body).optJSONObject("user") ?: return null
            val avatarRaw = u.optString("avatar_url", "")
            val avatar = if (avatarRaw.startsWith("/")) BASE + avatarRaw else avatarRaw
            val profile = AccountProfile(
                bound = true,
                name = u.optString("display_name").ifBlank { u.optString("username") },
                username = u.optString("username"),
                avatar = avatar,
            )
            return profile to u.optString("csrf_token", "")
        }
    }

    suspend fun status(): AccountProfile = withContext(Dispatchers.IO) {
        val tok = loadToken() ?: return@withContext AccountProfile(bound = false)
        try {
            val res = fetchProfileInternal(tok)
            if (res == null) {
                forgetToken()
                AccountProfile(bound = false, expired = true)
            } else {
                res.first
            }
        } catch (_: Exception) {
            AccountProfile(bound = true, offline = true)
        }
    }

    suspend fun detail(): Result<AccountProfile> = withContext(Dispatchers.IO) {
        val res = callJson("GET", "/api/profile/me")
        if (!res.optBoolean("ok")) {
            return@withContext Result.failure(RuntimeException(res.optString("error", "获取资料失败")))
        }
        val a = res.optJSONObject("account") ?: JSONObject()
        val avatarRaw = a.optString("avatar_url", "")
        val avatar = if (avatarRaw.startsWith("/")) BASE + avatarRaw else avatarRaw
        val username = a.optString("username").ifBlank { a.optString("email") }
        Result.success(
            AccountProfile(
                bound = true,
                name = a.optString("display_name").ifBlank { username },
                username = username,
                avatar = avatar,
                bio = a.optString("profile_bio", ""),
                email = a.optString("contact_email_masked", ""),
                hasEmail = a.optBoolean("has_contact_email", false),
                emailVerified = !a.optString("email_verified_at", "").isNullOrBlank() && a.optString("email_verified_at") != "null",
            )
        )
    }

    data class DeviceAuthStart(
        val deviceCode: String,
        val userCode: String,
        val verificationUrl: String,
        val expiresIn: Int,
    )

    suspend fun startLogin(): Result<DeviceAuthStart> = withContext(Dispatchers.IO) {
        try {
            val deviceName = "码境工具箱 · ${Build.MODEL}"
            val payload = JSONObject().put("name", deviceName).toString()
            val reqBuilder = Request.Builder()
                .url("$BASE/api/auth/device/start")
                .post(payload.toRequestBody(JSON_MEDIA))
            baseHeaders().forEach { (k, v) -> reqBuilder.header(k, v) }
            majingApp.okhttpClient.newCall(reqBuilder.build()).execute().use { resp ->
                val j = runCatching { JSONObject(resp.body?.string().orEmpty()) }.getOrDefault(JSONObject())
                val dc = j.optString("device_code")
                if (!resp.isSuccessful || dc.isBlank()) {
                    return@withContext Result.failure(
                        RuntimeException(j.optString("error").ifBlank { "服务器暂不支持授权登录 (${resp.code})" })
                    )
                }
                Result.success(
                    DeviceAuthStart(
                        deviceCode = dc,
                        userCode = j.optString("user_code"),
                        verificationUrl = j.optString("verification_url"),
                        expiresIn = j.optInt("expires_in", 600),
                    )
                )
            }
        } catch (e: Exception) {
            Result.failure(RuntimeException("连不上码境服务器，请检查网络：${e.message}"))
        }
    }

    sealed interface PollResult {
        data object Pending : PollResult
        data object Denied : PollResult
        data object Expired : PollResult
        data class Ok(val profile: AccountProfile) : PollResult
        data class Error(val message: String) : PollResult
    }

    suspend fun pollLogin(deviceCode: String): PollResult = withContext(Dispatchers.IO) {
        try {
            val payload = JSONObject().put("device_code", deviceCode).toString()
            val reqBuilder = Request.Builder()
                .url("$BASE/api/auth/device/poll")
                .post(payload.toRequestBody(JSON_MEDIA))
            baseHeaders().forEach { (k, v) -> reqBuilder.header(k, v) }
            majingApp.okhttpClient.newCall(reqBuilder.build()).execute().use { resp ->
                if (resp.code == 429) return@withContext PollResult.Pending
                val j = runCatching { JSONObject(resp.body?.string().orEmpty()) }.getOrDefault(JSONObject())
                val st = j.optString("status")
                val tok = j.optString("token")
                if (st == "ok" && tok.isNotBlank()) {
                    val p = runCatching { fetchProfileInternal(tok) }.getOrNull()
                        ?: return@withContext PollResult.Error("授权成功，但读取账号信息失败，请重试")
                    saveToken(tok)
                    return@withContext PollResult.Ok(p.first)
                }
                when (st) {
                    "pending" -> PollResult.Pending
                    "denied" -> PollResult.Denied
                    "expired" -> PollResult.Expired
                    else -> PollResult.Error(j.optString("error").ifBlank { "授权失败" })
                }
            }
        } catch (_: Exception) {
            PollResult.Pending
        }
    }

    suspend fun unbind(): Unit = withContext(Dispatchers.IO) {
        val tok = loadToken()
        if (tok != null) {
            runCatching {
                val p = fetchProfileInternal(tok)
                if (p != null) {
                    val reqBuilder = Request.Builder()
                        .url("$BASE/api/auth/logout")
                        .post("{}".toRequestBody(JSON_MEDIA))
                        .header("Cookie", "$COOKIE=$tok")
                        .header("X-CSRF-Token", p.second)
                    baseHeaders().forEach { (k, v) -> reqBuilder.header(k, v) }
                    majingApp.okhttpClient.newCall(reqBuilder.build()).execute().close()
                }
            }
        }
        forgetToken()
    }

    suspend fun callJson(method: String, path: String, body: JSONObject? = null): JSONObject = withContext(Dispatchers.IO) {
        val tok = loadToken() ?: return@withContext JSONObject().put("ok", false).put("code", "unbound").put("error", "还没有登录码境账号")
        try {
            val reqBuilder = Request.Builder()
                .url(BASE + path)
                .header("Cookie", "$COOKIE=$tok")
            baseHeaders().forEach { (k, v) -> reqBuilder.header(k, v) }
            if (method != "GET") {
                val p = fetchProfileInternal(tok)
                if (p == null) {
                    forgetToken()
                    return@withContext JSONObject().put("ok", false).put("code", "expired").put("error", "码境登录已过期，请重新登录")
                }
                reqBuilder.header("X-CSRF-Token", p.second)
                reqBuilder.method(method, (body ?: JSONObject()).toString().toRequestBody(JSON_MEDIA))
            } else {
                reqBuilder.get()
            }
            majingApp.okhttpClient.newCall(reqBuilder.build()).execute().use { resp ->
                val j = runCatching { JSONObject(resp.body?.string().orEmpty()) }.getOrDefault(JSONObject())
                if (resp.code == 401) {
                    forgetToken()
                    return@withContext JSONObject().put("ok", false).put("code", "expired").put("error", "码境登录已过期，请重新登录")
                }
                if (resp.isSuccessful) {
                    j.put("ok", true)
                } else {
                    j.put("ok", false)
                    if (!j.has("error")) j.put("error", "操作失败 (${resp.code})")
                }
                j
            }
        } catch (e: Exception) {
            JSONObject().put("ok", false).put("code", "network").put("error", "连不上码境服务器：${e.message}")
        }
    }

    suspend fun setUsername(name: String): JSONObject = callJson("POST", "/api/auth/username", JSONObject().put("username", name.trim()))
    suspend fun setBio(bio: String): JSONObject = callJson("POST", "/api/profile/bio", JSONObject().put("bio", bio.trim()))
    suspend fun sendEmailCode(email: String): JSONObject = callJson("POST", "/api/auth/email/send", JSONObject().put("email", email.trim()))
    suspend fun verifyEmailCode(code: String): JSONObject = callJson("POST", "/api/auth/email/verify", JSONObject().put("code", code.trim()))

    suspend fun notifyExperiment(payload: JSONObject): JSONObject = callJson("POST", "/api/notify/experiment", payload)

    suspend fun uploadDiagnosticLog(rawLog: String, note: String = ""): JSONObject {
        val redacted = rawLog
            .replace(Regex("(?i)(password|token|secret|key)\\s*[:=]\\s*\\S+"), "$1=***")
            .replace(Regex("-----BEGIN [^-]+-----[\\s\\S]*?-----END [^-]+-----"), "[REDACTED PRIVATE KEY]")
        val gzOut = ByteArrayOutputStream()
        GZIPOutputStream(gzOut).use { it.write(redacted.takeLast(1_500_000).toByteArray(Charsets.UTF_8)) }
        val b64 = Base64.getEncoder().encodeToString(gzOut.toByteArray())
        val body = JSONObject()
            .put("version", "android-${BuildConfig.VERSION_NAME}")
            .put("level", "info")
            .put("note", note)
            .put("log_gz_b64", b64)
        return callJson("POST", "/api/toolbox/log", body)
    }
}
