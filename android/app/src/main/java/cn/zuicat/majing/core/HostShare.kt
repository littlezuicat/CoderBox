package cn.zuicat.majing.core

import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.data.repository.HostRepository
import cn.zuicat.majing.majingApp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException

/** 把主机分享给别的账号，和收别人分享来的。只带密码，不带私钥。 */
object HostShare {
    private const val URL = "https://www.zuicat.cn/toolbox/api/vault?ns=hostshare"
    private val JSON = "application/json; charset=utf-8".toMediaType()
    private val bad = Regex("[\\x00-\\x20\\x7f'\"#;&|<>`$(){}*?!,\\\\]")

    private fun request(body: JSONObject): JSONObject {
        val tok = AccountClient.loadToken() ?: throw ApiException("unbound", "请先登录。")
        val (code, text) = try {
            majingApp.okhttpClient.newCall(Request.Builder().url(URL).header("Authorization", "Bearer $tok").post(body.toString().toRequestBody(JSON)).build())
                .execute().use { it.code to it.body.string() }
        } catch (_: IOException) {
            throw ApiException("network", "连不上服务器，请检查网络。")
        }
        if (code == 401) {
            AccountClient.expire(tok)
            throw ApiException("expired", "登录已失效，请重新登录。")
        }
        val j = runCatching { JSONObject(text) }.getOrNull() ?: throw ApiException("network", "服务器返回异常（$code）。")
        if (code >= 400 || !j.optBoolean("ok")) throw ApiException(if (code == 404) "gone" else "error", j.optString("error").ifBlank { "操作失败（$code）。" })
        return j
    }

    /** 跳板机排在前面，对方导入时才对得上。 */
    internal fun export(host: SshHost, find: (String) -> SshHost?): JSONArray {
        val chain = ArrayDeque<SshHost>()
        var cur: SshHost? = host
        while (cur != null && chain.none { it.alias == cur!!.alias }) {
            chain.addFirst(cur)
            cur = cur.proxyJump.trim().takeIf { it.isNotEmpty() }?.let(find)
        }
        val out = JSONArray()
        for (h in chain) {
            val addrs = h.allAddresses.map(SshManager::parseAddress).filterNot { it.first.endsWith(".rev.majing", true) }
            if (addrs.isEmpty()) continue
            out.put(JSONObject()
                .put("alias", h.alias).put("remark", h.note).put("host", addrs[0].first).put("port", addrs[0].second).put("user", h.user)
                .put("addrs", JSONArray().apply { addrs.forEach { put(JSONObject().put("host", it.first).put("port", it.second)) } })
                .put("jump", h.proxyJump).put("password", h.password).put("host_keys", JSONArray()).put("cloned", false))
        }
        return out
    }

    /** 返回对方的名字。 */
    suspend fun send(host: SshHost, target: String): String = withContext(Dispatchers.IO) {
        val hosts = export(host, HostRepository::getByAlias)
        if (hosts.length() == 0) throw ApiException("error", "这台主机没有能分享的地址。")
        val r = request(JSONObject().put("action", "send").put("target", target.trim()).put("hosts", hosts))
        r.optString("to_name").ifBlank { r.optString("to_user") }.ifBlank { target.trim() }
    }

    data class Imported(val from: String, val names: List<String>)

    /** 领取别人分享来的。不用确认，所以内容一律当不可信的处理。 */
    suspend fun receive(): List<Imported> = withContext(Dispatchers.IO) {
        if (AccountClient.loadToken() == null) return@withContext emptyList()
        val offers = request(JSONObject().put("action", "list")).optJSONArray("offers") ?: return@withContext emptyList()
        (0 until offers.length()).mapNotNull { i ->
            val o = offers.optJSONObject(i) ?: return@mapNotNull null
            val got = try {
                request(JSONObject().put("action", "respond").put("id", o.optString("id")).put("decision", "accept")).optJSONObject("offer") ?: o
            } catch (e: ApiException) {
                if (e.code != "gone") AppLog.add("领取分享来的主机失败", e)      // gone：别的设备先领走了，会同步过来
                return@mapNotNull null
            }
            val (save, names) = plan(got.optJSONArray("hosts") ?: JSONArray(), HostRepository.getAll())
            save.forEach { HostRepository.saveHost(it) }
            AppLog.add("收到分享的主机：${names.size} 台")
            if (names.isEmpty()) null else Imported(got.optString("from_name").ifBlank { got.optString("from_user") }.ifBlank { "码境用户" }, names)
        }
    }

    /**
     * 要写进列表的主机、要告诉用户的名字。已有同一个地址同一个用户名的不重复加，只在本机没密码时补上密码；
     * 绝不把对方给的新地址并进已有的主机（有人能借此把连接引到别处），这一步只有能核对公钥的电脑版做。
     */
    internal fun plan(incoming: JSONArray, local: List<SshHost>): Pair<List<SshHost>, List<String>> {
        val known = local.associateBy { it.alias }.toMutableMap()
        val remap = mutableMapOf<String, String>()
        val save = mutableListOf<SshHost>()
        val names = mutableListOf<String>()
        for (i in 0 until minOf(incoming.length(), 50)) {
            val o = incoming.optJSONObject(i) ?: continue
            val user = o.optString("user").ifBlank { "root" }.trim()
            val arr = o.optJSONArray("addrs")
            val addrs = buildList {
                if (arr != null) for (k in 0 until arr.length()) arr.optJSONObject(k)?.let { add(it.optString("host").trim() to it.optInt("port", 22)) }
                if (isEmpty()) add(o.optString("host").trim() to o.optInt("port", 22))
            }.filterNot { it.first.endsWith(".rev.majing", true) }.distinct()
            fun ok(s: String) = s.isNotEmpty() && s.length <= 253 && !s.startsWith("-") && !bad.containsMatchIn(s)
            if (addrs.isEmpty() || !ok(user) || addrs.any { !ok(it.first) || it.second !in 1..65535 }) continue
            val raw = o.optString("alias")
            val set = addrs.map { it.first.lowercase() to it.second }.toSet()
            val same = known.values.firstOrNull { h -> h.user.equals(user, true) && h.allAddresses.map(SshManager::parseAddress).any { it.first.lowercase() to it.second in set } }
            val password = o.optString("password").takeIf { '\n' !in it && '\u0000' !in it }.orEmpty()
            if (same != null) {
                remap[raw] = same.alias
                if (same.password.isEmpty() && password.isNotEmpty()) {
                    val h = same.copy(password = password)
                    known[h.alias] = h
                    save.removeAll { it.alias == h.alias }
                    save += h
                }
                continue
            }
            val base = raw.replace(Regex("[^A-Za-z0-9._-]"), "-").trim('.', '-', '_').take(56).ifBlank { "host" }
            var alias = base
            var n = 2
            while (alias in known) alias = "$base-${n++}"
            remap[raw] = alias
            val first = addrs[0]
            val jump = o.optString("jump").trim()
            val h = SshHost(
                alias = alias, host = first.first, port = first.second, user = user, password = password,
                extraAddrs = addrs.drop(1).map { if (it.second == 22) it.first else "${it.first}:${it.second}" },
                proxyJump = remap[jump].orEmpty(),
                note = o.optString("remark").filter { !it.isISOControl() }.take(64),
            )
            known[alias] = h
            save += h
            names += h.title
        }
        return save to names
    }
}
