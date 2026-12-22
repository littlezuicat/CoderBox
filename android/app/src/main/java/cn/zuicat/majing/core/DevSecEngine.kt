package cn.zuicat.majing.core

import android.net.InetAddresses
import cn.zuicat.majing.data.model.CheckState
import cn.zuicat.majing.data.model.DevSecItem
import cn.zuicat.majing.majingApp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import okhttp3.Request
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.nio.ByteBuffer
import java.security.SecureRandom
import java.util.Locale
import java.util.TimeZone
import java.util.UUID

/**
 * 1:1 port of PC `devsec.py` + `security.tsx`:
 * 19 checks across 5 groups: Exit IPs (CN/CF/Claude), IP Quality (ip.net.coffee),
 * Leaks (DNS + STUN/WebRTC), Availability (claude.ai / anthropic.com / status), Device Env (TZ/Lang/Cookie).
 */
object DevSecEngine {
    private const val API = "https://ip.net.coffee"
    private const val UA = "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"
    private const val STUN_COOKIE = 0x2112A442

    private val RESTRICTED = mapOf(
        "CN" to "中国大陆", "HK" to "香港", "MO" to "澳门", "RU" to "俄罗斯",
        "KP" to "朝鲜", "IR" to "伊朗", "SY" to "叙利亚", "CU" to "古巴",
        "BY" to "白俄罗斯", "VE" to "委内瑞拉"
    )

    private val CC_LANG = mapOf(
        "CN" to listOf("zh"), "TW" to listOf("zh"), "HK" to listOf("zh", "en"),
        "JP" to listOf("ja"), "KR" to listOf("ko"), "SG" to listOf("en", "zh"),
        "US" to listOf("en"), "GB" to listOf("en"), "AU" to listOf("en"), "CA" to listOf("en", "fr"),
        "DE" to listOf("de"), "FR" to listOf("fr"), "NL" to listOf("nl"), "ES" to listOf("es"),
    )

    private fun httpGet(url: String): String {
        val req = Request.Builder()
            .url(url)
            .header("User-Agent", UA)
            .header("Cache-Control", "no-cache")
            .get()
            .build()
        majingApp.okhttpClient.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) throw RuntimeException("HTTP ${resp.code}")
            return resp.body?.string().orEmpty()
        }
    }

    private fun trace(url: String): Triple<String, String, Long> {
        val t0 = System.currentTimeMillis()
        val body = httpGet(url)
        val ms = System.currentTimeMillis() - t0
        val map = body.lines().mapNotNull {
            val idx = it.indexOf('=')
            if (idx > 0) it.substring(0, idx) to it.substring(idx + 1) else null
        }.toMap()
        return Triple(map["ip"].orEmpty(), map["loc"].orEmpty().uppercase(), ms)
    }

    private fun geoDesc(ip: String): String {
        return runCatching {
            val j = JSONObject(httpGet("$API/api/geoip/$ip"))
            listOf(j.optString("country"), j.optString("region"), j.optString("city"), j.optString("isp"))
                .filter { it.isNotBlank() && it != "null" }
                .joinToString(" ")
        }.getOrDefault("")
    }

    /** Returns null when no server returned a usable IPv4 or IPv6 mapping. */
    private fun probeStunPublicIps(): List<InetAddress>? {
        val found = linkedSetOf<InetAddress>()
        var receivedMapping = false
        val servers = listOf("stun.l.google.com" to 19302, "stun.cloudflare.com" to 3478)
        for ((host, port) in servers) {
            runCatching {
                val txId = ByteArray(12).also { SecureRandom().nextBytes(it) }
                val req = ByteBuffer.allocate(20)
                req.putShort(0x0001) // Binding Request
                req.putShort(0x0000)
                req.putInt(STUN_COOKIE)
                req.put(txId)
                DatagramSocket().use { sock ->
                    sock.soTimeout = 2500
                    val addr = InetAddress.getByName(host)
                    sock.connect(addr, port)
                    sock.send(DatagramPacket(req.array(), 20, addr, port))
                    val buf = ByteArray(512)
                    val pkt = DatagramPacket(buf, buf.size)
                    sock.receive(pkt)
                    val address = decodeStunBinding(buf, pkt.length, txId) ?: return@use
                    receivedMapping = true
                    if (isPublicStunAddress(address)) found.add(address)
                }
            }
        }
        return if (receivedMapping) found.toList() else null
    }

    internal fun decodeStunBinding(packet: ByteArray, length: Int, transactionId: ByteArray): InetAddress? {
        if (length !in 20..packet.size || transactionId.size != 12) return null
        val reply = ByteBuffer.wrap(packet, 0, length)
        if (reply.short.toInt() != 0x0101) return null
        val payloadSize = reply.short.toInt() and 0xFFFF
        if (payloadSize % 4 != 0 || payloadSize > length - 20 || reply.int != STUN_COOKIE) return null
        if (!packet.copyOfRange(8, 20).contentEquals(transactionId)) return null

        reply.position(20)
        reply.limit(20 + payloadSize)
        while (reply.remaining() >= 4) {
            val type = reply.short.toInt() and 0xFFFF
            val size = reply.short.toInt() and 0xFFFF
            val paddedSize = (size + 3) and 3.inv()
            if (paddedSize > reply.remaining()) return null
            val valueStart = reply.position()
            if ((type == 0x0020 || type == 0x0001) && size >= 4) {
                val addressSize = when (reply.get(valueStart + 1).toInt()) {
                    1 -> 4
                    2 -> 16
                    else -> 0
                }
                if (addressSize != 0 && size == addressSize + 4) {
                    val address = ByteArray(addressSize) { index ->
                        val byte = packet[valueStart + 4 + index].toInt()
                        // IPv4 uses the cookie. IPv6 also uses the transaction ID.
                        if (type == 0x0020) (byte xor packet[4 + index].toInt()).toByte() else byte.toByte()
                    }
                    return InetAddress.getByAddress(address)
                }
            }
            reply.position(valueStart + paddedSize)
        }
        return null
    }

    private fun isPublicStunAddress(address: InetAddress): Boolean {
        if (address.isAnyLocalAddress || address.isLoopbackAddress || address.isLinkLocalAddress ||
            address.isSiteLocalAddress || address.isMulticastAddress
        ) return false
        val bytes = address.address
        val first = bytes[0].toInt() and 0xFF
        if (bytes.size == 16) return first !in 0xFC..0xFD
        return first != 0 && (first != 100 || (bytes[1].toInt() and 0xFF) !in 64..127)
    }

    suspend fun runAllChecks(onUpdate: (DevSecItem) -> Unit) = withContext(Dispatchers.IO) {
        var claudeIp = ""
        var claudeCc = ""
        var claudeTz = ""

        // 1. Exit IPs
        coroutineScope {
            val dCn = async {
                runCatching {
                    val rx = Regex("""(\d+\.\d+\.\d+\.\d+)""")
                    val ip = listOf("https://2026.ip138.com/", "https://my.ip.cn/").firstNotNullOfOrNull { u ->
                        runCatching { rx.find(httpGet(u))?.groupValues?.get(1) }.getOrNull()
                    }.orEmpty()
                    val sub = if (ip.isNotBlank()) geoDesc(ip) else ""
                    onUpdate(DevSecItem("cn", "国内出口", if (ip.isNotBlank()) CheckState.PASS else CheckState.UNKNOWN, ip.ifBlank { "未获取到" }, sub))
                }
            }
            val dCf = async {
                runCatching {
                    val (ip, _, _) = trace("https://1.1.1.1/cdn-cgi/trace")
                    val sub = if (ip.isNotBlank()) geoDesc(ip) else ""
                    onUpdate(DevSecItem("cf", "Cloudflare 出口", if (ip.isNotBlank()) CheckState.PASS else CheckState.UNKNOWN, ip.ifBlank { "未获取到" }, sub))
                }.onFailure {
                    onUpdate(DevSecItem("cf", "Cloudflare 出口", CheckState.UNKNOWN, "连接失败"))
                }
            }
            val dCl = async {
                runCatching {
                    val (ip, loc, ms) = trace("https://claude.ai/cdn-cgi/trace")
                    claudeIp = ip
                    claudeCc = loc
                    val sub = if (ip.isNotBlank()) geoDesc(ip) else ""
                    onUpdate(DevSecItem("claude", "Claude 出口", if (ip.isNotBlank()) CheckState.PASS else CheckState.FAIL, ip.ifBlank { "未获取到" }, sub))
                    onUpdate(DevSecItem("site_claude", "claude.ai", CheckState.PASS, "可访问 · ${ms}ms"))
                }.onFailure {
                    onUpdate(DevSecItem("claude", "Claude 出口", CheckState.FAIL, "连不上 claude.ai"))
                    onUpdate(DevSecItem("site_claude", "claude.ai", CheckState.FAIL, "无法访问"))
                }
            }
            dCn.await(); dCf.await(); dCl.await()
        }

        // 2. IP Quality (Claude exit IP)
        if (claudeIp.isBlank()) {
            listOf("trust" to "信任评分", "region" to "所在地区", "kind" to "IP 类型", "vpn" to "VPN", "proxy" to "代理", "tor" to "Tor", "crawler" to "爬虫标记", "abuse" to "滥用记录")
                .forEach { (id, lbl) -> onUpdate(DevSecItem(id, lbl, CheckState.UNKNOWN, "无 Claude 出口 IP")) }
        } else {
            runCatching {
                val d = JSONObject(httpGet("$API/api/iprisk/$claudeIp"))
                val cc = d.optString("countryCode", claudeCc).uppercase()
                if (cc.isNotBlank()) claudeCc = cc
                claudeTz = d.optString("timezone", "")
                val restricted = RESTRICTED[claudeCc]
                val score = if (d.has("trust_score") && !d.isNull("trust_score")) d.optInt("trust_score", -1) else -1
                when {
                    restricted != null -> onUpdate(DevSecItem("trust", "信任评分", CheckState.FAIL, "0 分 · 不可访问地区 ($restricted)"))
                    score < 0 -> onUpdate(DevSecItem("trust", "信任评分", CheckState.UNKNOWN, "暂无评分"))
                    score >= 70 -> onUpdate(DevSecItem("trust", "信任评分", CheckState.PASS, "$score / 100"))
                    score >= 40 -> onUpdate(DevSecItem("trust", "信任评分", CheckState.WARN, "$score / 100 · 偏低"))
                    else -> onUpdate(DevSecItem("trust", "信任评分", CheckState.FAIL, "$score / 100 · 高风险"))
                }
                val regText = listOf(d.optString("country"), d.optString("city")).filter { it.isNotBlank() && it != "null" }.joinToString(" ").ifBlank { claudeCc }
                onUpdate(DevSecItem("region", "所在地区", if (restricted != null) CheckState.FAIL else CheckState.PASS, regText))

                val usage = d.optString("usage_type", d.optString("type", "")).ifBlank { "未知" }
                val isDc = usage.lowercase().let { it.contains("hosting") || it.contains("datacenter") || it.contains("business") }
                onUpdate(DevSecItem("kind", "IP 类型", if (isDc) CheckState.WARN else CheckState.PASS, usage))

                fun flagCheck(id: String, lbl: String, key: String, warnOnly: Boolean = false) {
                    val v = d.optBoolean(key, false)
                    val st = if (!v) CheckState.PASS else if (warnOnly) CheckState.WARN else CheckState.FAIL
                    onUpdate(DevSecItem(id, lbl, st, if (v) "检测到" else "未检测到"))
                }
                flagCheck("vpn", "VPN", "is_vpn", warnOnly = true)
                flagCheck("proxy", "代理", "is_proxy", warnOnly = true)
                flagCheck("tor", "Tor", "is_tor")
                flagCheck("crawler", "爬虫标记", "is_crawler", warnOnly = true)
                flagCheck("abuse", "滥用记录", "is_abuser")
            }.onFailure {
                onUpdate(DevSecItem("trust", "信任评分", CheckState.UNKNOWN, "IP 质量服务无响应"))
            }
        }

        // 3. Leaks (DNS + WebRTC/STUN) & Availability in parallel
        coroutineScope {
            val dDns = async {
                runCatching {
                    val token = UUID.randomUUID().toString().replace("-", "")
                    repeat(2) { i ->
                        runCatching { InetAddress.getByName("$token-${i + 1}.d.ip.net.coffee") }
                    }
                    delay(1800)
                    val j = JSONObject(httpGet("$API/api/dns/result/$token"))
                    val arr = j.optJSONArray("dns_servers")
                    val servers = buildList {
                        if (arr != null) for (i in 0 until arr.length()) add(arr.optString(i))
                    }
                    if (servers.isEmpty()) {
                        onUpdate(DevSecItem("dns", "DNS 泄露", CheckState.PASS, "未检测到泄露（代理/Fake-IP 接管）"))
                    } else {
                        val cnFound = servers.take(4).any { ip ->
                            runCatching { JSONObject(httpGet("$API/api/geoip/$ip")).optString("country_code").equals("CN", true) }.getOrDefault(false)
                        }
                        onUpdate(
                            DevSecItem(
                                "dns",
                                "DNS 泄露",
                                if (cnFound) CheckState.WARN else CheckState.PASS,
                                if (cnFound) "检测到国内 DNS 解析" else "解析出口正常 (${servers.size} 个)",
                                servers.take(3).joinToString(", ")
                            )
                        )
                    }
                }.onFailure {
                    onUpdate(DevSecItem("dns", "DNS 泄露", CheckState.UNKNOWN, "检测失败"))
                }
            }
            val dStun = async {
                val ips = probeStunPublicIps()
                val claudeAddress = runCatching { InetAddresses.parseNumericAddress(claudeIp) }.getOrNull()
                val leak = ips.orEmpty().any { it != claudeAddress }
                onUpdate(
                    DevSecItem(
                        "webrtc",
                        "WebRTC / STUN 泄露",
                        when {
                            ips == null -> CheckState.UNKNOWN
                            ips.isEmpty() -> CheckState.PASS
                            claudeAddress == null -> CheckState.UNKNOWN
                            leak -> CheckState.WARN
                            else -> CheckState.PASS
                        },
                        when {
                            ips == null -> "未取得有效的 STUN 映射"
                            ips.isEmpty() -> "未暴露公网 UDP 出口"
                            claudeAddress == null -> "已检测到公网 UDP 出口，无法比较 Claude 出口"
                            leak -> "暴露非代理出口 IP"
                            else -> "与代理出口一致"
                        },
                        ips.orEmpty().mapNotNull { it.hostAddress }.joinToString(", ")
                    )
                )
            }
            val dAnth = async {
                runCatching {
                    val (_, _, ms) = trace("https://api.anthropic.com/cdn-cgi/trace")
                    onUpdate(DevSecItem("site_anthropic", "api.anthropic.com", CheckState.PASS, "可访问 · ${ms}ms"))
                }.onFailure {
                    onUpdate(DevSecItem("site_anthropic", "api.anthropic.com", CheckState.FAIL, "无法访问"))
                }
            }
            val dStatus = async {
                runCatching {
                    val j = JSONObject(httpGet("$API/claude/status.json"))
                    val desc = j.optJSONObject("status")?.optString("description").orEmpty().ifBlank { "Operational" }
                    val ok = desc.contains("Operational", true) || desc.contains("正常")
                    onUpdate(DevSecItem("status", "Claude 服务状态", if (ok) CheckState.PASS else CheckState.WARN, desc))
                }.onFailure {
                    onUpdate(DevSecItem("status", "Claude 服务状态", CheckState.UNKNOWN, "获取失败"))
                }
            }
            dDns.await(); dStun.await(); dAnth.await(); dStatus.await()
        }

        // 4. Device Environment
        val sysTz = TimeZone.getDefault()
        val tzMatch = claudeTz.isBlank() || TimeZone.getTimeZone(claudeTz).rawOffset == sysTz.rawOffset
        onUpdate(
            DevSecItem(
                "tz",
                "系统时区",
                if (tzMatch) CheckState.PASS else CheckState.WARN,
                sysTz.id,
                if (claudeTz.isNotBlank() && !tzMatch) "出口时区为 $claudeTz" else "与出口地区一致"
            )
        )
        val lang = Locale.getDefault().language
        val expectedLangs = CC_LANG[claudeCc]
        val langOk = expectedLangs == null || lang in expectedLangs
        onUpdate(
            DevSecItem(
                "lang",
                "系统语言",
                if (langOk) CheckState.PASS else CheckState.INFO,
                Locale.getDefault().toLanguageTag(),
                if (!langOk) "出口地区常用语言：${expectedLangs?.joinToString("/")}" else ""
            )
        )
        onUpdate(DevSecItem("cookie", "本地网络隔离", CheckState.PASS, "应用沙盒独立会话"))
    }
}
