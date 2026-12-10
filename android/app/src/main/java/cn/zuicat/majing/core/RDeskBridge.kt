package cn.zuicat.majing.core

import cn.zuicat.majing.majingApp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.io.InputStream
import java.io.OutputStream
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.ServerSocket
import java.net.Socket
import java.nio.ByteBuffer
import java.security.SecureRandom
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/**
 * 1:1 port of PC `rdesk.py` + `sshhosts.open_remote_desktop`:
 *  - AliDNS direct UDP A query for `todesk.zuicat.cn` (avoiding Clash Fake-IP 198.18.x.x)
 *  - Public exit IP detection via `http://<srv>:21117/myip`
 *  - Reverse LAN Direct Bridge (`RevBridge`) for cross-router/campus Symmetric NAT zero-relay direct stream
 *  - `__MAJING_RDESK_PREP__` handshake over SSH (supports PC MajingToolbox share, Windows OpenSSH loopback bridge, & Linux RustDesk)
 */
object RDeskBridge {
    const val SERVER_DOMAIN = "todesk.zuicat.cn"
    const val SERVER_FALLBACK_IP = "82.157.113.47"
    const val SERVER_KEY = "a3XCxhoRzH6kK6lXtD6gjES6xLYHENECSK7s5ES3JL0="
    const val DIRECT_PORT = 21118
    const val RELAY_PORT = 21117

    data class RemoteSessionTarget(
        val displayTitle: String,
        val targetIdOrIp: String,
        val password: String,
        val serverIp: String,
        val serverKey: String,
        val forceRelay: Boolean,
        val modeLabel: String, // "反向内网直连" / "局域网直连" / "P2P/中转"
    )

    @Volatile private var dnsCacheIp: String = ""
    @Volatile private var dnsCacheTs: Long = 0L
    @Volatile private var pubCacheIp: String = ""
    @Volatile private var pubCacheTs: Long = 0L
    @Volatile private var activeBridge: RevBridge? = null

    private fun isValidPublicIpv4(ip: String): Boolean {
        val m = Regex("""^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$""").matchEntire(ip.trim()) ?: return false
        val p = (1..4).map { m.groupValues[it].toIntOrNull() ?: return false }
        if (p.any { it !in 0..255 }) return false
        if (p[0] == 10 || p[0] == 127 || p[0] == 0) return false
        if (p[0] == 172 && p[1] in 16..31) return false
        if (p[0] == 192 && p[1] == 168) return false
        if (p[0] == 169 && p[1] == 254) return false
        if (p[0] == 198 && (p[1] == 18 || p[1] == 19)) return false // Clash Fake-IP
        return true
    }

    private fun dnsADirect(domain: String, dnsServer: String = "223.5.5.5", timeoutMs: Int = 1500): String {
        val tid = SecureRandom().nextInt(65535)
        val labels = domain.trim('.').split('.')
        val qnameLen = labels.sumOf { 1 + it.length } + 1
        val pkt = ByteBuffer.allocate(12 + qnameLen + 4)
        pkt.putShort(tid.toShort())
        pkt.putShort(0x0100.toShort())
        pkt.putShort(1)
        pkt.putShort(0)
        pkt.putShort(0)
        pkt.putShort(0)
        for (lb in labels) {
            pkt.put(lb.length.toByte())
            pkt.put(lb.toByteArray(Charsets.US_ASCII))
        }
        pkt.put(0)
        pkt.putShort(1) // A
        pkt.putShort(1) // IN
        val sendBytes = pkt.array()
        DatagramSocket().use { sock ->
            sock.soTimeout = timeoutMs
            sock.send(DatagramPacket(sendBytes, sendBytes.size, InetAddress.getByName(dnsServer), 53))
            val recvBuf = ByteArray(512)
            val recvPkt = DatagramPacket(recvBuf, recvBuf.size)
            sock.receive(recvPkt)
            val len = recvPkt.length
            if (len < 12) return ""
            val rxTid = ((recvBuf[0].toInt() and 0xFF) shl 8) or (recvBuf[1].toInt() and 0xFF)
            if (rxTid != tid) return ""
            val qd = ((recvBuf[4].toInt() and 0xFF) shl 8) or (recvBuf[5].toInt() and 0xFF)
            val an = ((recvBuf[6].toInt() and 0xFF) shl 8) or (recvBuf[7].toInt() and 0xFF)
            var pos = 12
            repeat(qd) {
                while (pos < len && recvBuf[pos].toInt() != 0) {
                    if ((recvBuf[pos].toInt() and 0xC0) == 0xC0) { pos += 2; return@repeat }
                    pos += (recvBuf[pos].toInt() and 0xFF) + 1
                }
                pos += 5
            }
            repeat(an) {
                if (pos >= len) return@repeat
                if ((recvBuf[pos].toInt() and 0xC0) == 0xC0) {
                    pos += 2
                } else {
                    while (pos < len && recvBuf[pos].toInt() != 0) pos += (recvBuf[pos].toInt() and 0xFF) + 1
                    pos += 1
                }
                if (pos + 10 > len) return@repeat
                val rtype = ((recvBuf[pos].toInt() and 0xFF) shl 8) or (recvBuf[pos + 1].toInt() and 0xFF)
                val rclass = ((recvBuf[pos + 2].toInt() and 0xFF) shl 8) or (recvBuf[pos + 3].toInt() and 0xFF)
                val rdlen = ((recvBuf[pos + 8].toInt() and 0xFF) shl 8) or (recvBuf[pos + 9].toInt() and 0xFF)
                pos += 10
                if (rtype == 1 && rclass == 1 && rdlen == 4 && pos + 4 <= len) {
                    val ip = "${recvBuf[pos].toInt() and 0xFF}.${recvBuf[pos + 1].toInt() and 0xFF}.${recvBuf[pos + 2].toInt() and 0xFF}.${recvBuf[pos + 3].toInt() and 0xFF}"
                    if (isValidPublicIpv4(ip)) return ip
                }
                pos += rdlen
            }
        }
        return ""
    }

    fun resolveServerIp(force: Boolean = false): String {
        val now = System.currentTimeMillis()
        if (!force && dnsCacheIp.isNotBlank() && now - dnsCacheTs < 600_000L) return dnsCacheIp
        var ip = ""
        for (dns in listOf("223.5.5.5", "119.29.29.29")) {
            ip = runCatching { dnsADirect(SERVER_DOMAIN, dns, 1200) }.getOrDefault("")
            if (ip.isNotBlank()) break
        }
        if (ip.isBlank()) {
            ip = runCatching {
                val cand = InetAddress.getByName(SERVER_DOMAIN).hostAddress.orEmpty()
                if (isValidPublicIpv4(cand)) cand else ""
            }.getOrDefault("")
        }
        ip = ip.ifBlank { SERVER_FALLBACK_IP }
        dnsCacheIp = ip
        dnsCacheTs = now
        return ip
    }

    fun detectPublicIp(): String {
        val now = System.currentTimeMillis()
        if (pubCacheIp.isNotBlank() && now - pubCacheTs < 180_000L) return pubCacheIp
        val srv = resolveServerIp()
        val ip = runCatching {
            val req = Request.Builder().url("http://$srv:$RELAY_PORT/myip").get().build()
            majingApp.okhttpClient.newCall(req).execute().use { r ->
                r.body?.string()?.trim().orEmpty()
            }
        }.getOrDefault("")
        if (isValidPublicIpv4(ip)) {
            pubCacheIp = ip
            pubCacheTs = now
            return ip
        }
        return pubCacheIp
    }

    fun localLanIpv4s(): List<String> {
        val out = mutableListOf<String>()
        runCatching {
            val ifs = NetworkInterface.getNetworkInterfaces() ?: return@runCatching
            while (ifs.hasMoreElements()) {
                val nif = ifs.nextElement()
                if (!nif.isUp || nif.isLoopback) continue
                val n = nif.name.lowercase()
                if (n.contains("tun") || n.contains("rmnet") || n.contains("dummy")) continue
                val addrs = nif.inetAddresses
                while (addrs.hasMoreElements()) {
                    val a = addrs.nextElement()
                    if (a is Inet4Address && !a.isLoopbackAddress && !a.isLinkLocalAddress) {
                        val s = a.hostAddress.orEmpty()
                        if (!s.startsWith("198.18.") && !s.startsWith("198.19.")) out.add(s)
                    }
                }
            }
        }
        return out.distinct().take(4)
    }

    /**
     * Reverse LAN Direct Bridge (matches PC `rdesk.RevBridge` wire protocol: 32-byte ASCII hex token handshake).
     */
    class RevBridge {
        private val tokenBytes = ByteArray(16).also { SecureRandom().nextBytes(it) }
        val token: String = tokenBytes.joinToString("") { "%02x".format(it) } // 32 ASCII bytes
        private val lanServer = ServerSocket(0)
        private val localServer = ServerSocket(0, 8, InetAddress.getByName("127.0.0.1"))
        val lanPort: Int = lanServer.localPort
        val localPort: Int = localServer.localPort
        val target: String = "127.0.0.1:$localPort"

        @Volatile private var closed = false
        @Volatile var peerIp: String = ""
        private val readyLatch = CountDownLatch(1)
        private val peerQueue = java.util.concurrent.LinkedBlockingQueue<Socket>()

        init {
            thread(isDaemon = true, name = "RevBridge-LAN") {
                try {
                    while (!closed) {
                        val s = lanServer.accept()
                        thread(isDaemon = true) { handleIncomingPeer(s) }
                    }
                } catch (_: Exception) {
                }
            }
            thread(isDaemon = true, name = "RevBridge-Local") {
                try {
                    while (!closed) {
                        val localSock = localServer.accept()
                        val peerSock = peerQueue.poll(5, TimeUnit.SECONDS)
                        if (peerSock == null) {
                            runCatching { localSock.close() }
                            continue
                        }
                        splice(localSock, peerSock)
                    }
                } catch (_: Exception) {
                }
            }
        }

        private fun handleIncomingPeer(s: Socket) {
            try {
                s.soTimeout = 5_000
                s.tcpNoDelay = true
                val ins = s.getInputStream()
                val buf = ByteArray(token.length)
                var read = 0
                while (read < buf.size) {
                    val n = ins.read(buf, read, buf.size - read)
                    if (n <= 0) { s.close(); return }
                    read += n
                }
                if (String(buf, Charsets.US_ASCII) != token) {
                    s.close()
                    return
                }
                s.soTimeout = 0
                peerIp = s.inetAddress.hostAddress.orEmpty()
                peerQueue.offer(s)
                readyLatch.countDown()
            } catch (_: Exception) {
                runCatching { s.close() }
            }
        }

        fun waitReady(timeoutMs: Long = 1500): Boolean = readyLatch.await(timeoutMs, TimeUnit.MILLISECONDS)

        private fun splice(a: Socket, b: Socket) {
            a.tcpNoDelay = true
            b.tcpNoDelay = true
            fun pipe(src: InputStream, dst: OutputStream) {
                try {
                    val buf = ByteArray(32768)
                    while (true) {
                        val n = src.read(buf)
                        if (n <= 0) break
                        dst.write(buf, 0, n)
                        dst.flush()
                    }
                } catch (_: Exception) {
                } finally {
                    runCatching { a.close() }
                    runCatching { b.close() }
                }
            }
            thread(isDaemon = true) { pipe(a.getInputStream(), b.getOutputStream()) }
            thread(isDaemon = true) { pipe(b.getInputStream(), a.getOutputStream()) }
        }

        fun close() {
            closed = true
            runCatching { lanServer.close() }
            runCatching { localServer.close() }
            while (true) {
                val s = peerQueue.poll() ?: break
                runCatching { s.close() }
            }
        }
    }

    fun stopActiveBridge() {
        activeBridge?.close()
        activeBridge = null
    }

    private fun probeDirectPort(lanIps: List<String>, port: Int): String? {
        for (ip in lanIps) {
            if (ip.isBlank()) continue
            val ok = runCatching {
                Socket().use { s ->
                    s.connect(InetSocketAddress(ip, port), 550)
                    true
                }
            }.getOrDefault(false)
            if (ok) return "$ip:$port"
        }
        return null
    }

    /**
     * Prepares a remote desktop session for an SSH host alias (1:1 matching PC `open_remote_desktop`).
     */
    suspend fun prepareForHost(alias: String, forceRelay: Boolean = false): Result<RemoteSessionTarget> = withContext(Dispatchers.IO) {
        runCatching {
            stopActiveBridge()
            val serverIp = resolveServerIp()
            val myPub = detectPublicIp()
            val myLanIps = localLanIpv4s()
            val bridge = if (!forceRelay && myLanIps.isNotEmpty()) runCatching { RevBridge() }.getOrNull() else null

            val prepArg = JSONObject()
                .put("caller_ip", myPub)
                .put("caller_lan_ips", JSONArray(if (bridge != null) myLanIps else emptyList<String>()))
                .put("rev_port", bridge?.lanPort ?: 0)
                .put("rev_token", bridge?.token ?: "")
                .toString()

            val execRes = SshManager.exec(alias, "__MAJING_RDESK_PREP__ $prepArg", timeoutMs = 20_000).getOrThrow()
            val raw = execRes.stdout.trim()

            // Path 1: MajingToolbox ShareServer native JSON response
            if (raw.startsWith("{")) {
                val d = JSONObject(raw)
                if (!d.optBoolean("ok", false)) {
                    bridge?.close()
                    throw IllegalStateException(d.optString("error").ifBlank { "对端远程桌面未能就绪" })
                }
                val rdId = d.optString("rd_id")
                val rdPw = d.optString("rd_pw")
                val directPort = d.optInt("direct_port", DIRECT_PORT)
                val lanArr = d.optJSONArray("lan_ips")
                val lanIps = buildList {
                    if (lanArr != null) for (i in 0 until lanArr.length()) add(lanArr.optString(i))
                }
                val revReady = bridge != null && d.optBoolean("rev_started", false) && bridge.waitReady(1500)
                if (revReady && bridge != null) {
                    activeBridge = bridge
                    return@runCatching RemoteSessionTarget(
                        displayTitle = alias,
                        targetIdOrIp = bridge.target,
                        password = rdPw,
                        serverIp = serverIp,
                        serverKey = SERVER_KEY,
                        forceRelay = false,
                        modeLabel = "反向内网直连 (${bridge.peerIp})",
                    )
                }
                bridge?.close()
                val directTarget = if (!forceRelay) probeDirectPort(lanIps, directPort) else null
                if (directTarget != null) {
                    return@runCatching RemoteSessionTarget(
                        displayTitle = alias,
                        targetIdOrIp = directTarget,
                        password = rdPw,
                        serverIp = serverIp,
                        serverKey = SERVER_KEY,
                        forceRelay = false,
                        modeLabel = "局域网直连 ($directTarget)",
                    )
                }
                return@runCatching RemoteSessionTarget(
                    displayTitle = alias,
                    targetIdOrIp = rdId,
                    password = rdPw,
                    serverIp = serverIp,
                    serverKey = SERVER_KEY,
                    forceRelay = forceRelay,
                    modeLabel = if (forceRelay) "中转模式" else "公网 P2P / 中转",
                )
            }

            // Path 2: Windows OpenSSH host -> query Session-1 MajingToolbox local loopback RPC bridge
            val dlr = '$'
            val psBody = prepArg.replace("'", "''")
            val psCmd = "powershell -NoProfile -Command \"${dlr}p = Join-Path ${dlr}env:LOCALAPPDATA 'MajingToolbox\\rdesk_local.json'; if (Test-Path ${dlr}p) { ${dlr}j = Get-Content ${dlr}p -Raw | ConvertFrom-Json; Invoke-RestMethod -Uri ('http://127.0.0.1:' + ${dlr}j.port + '/prep') -Method Post -Headers @{ 'X-Majing-Token' = ${dlr}j.token } -ContentType 'application/json' -Body '$psBody' -TimeoutSec 25 | ConvertTo-Json -Compress }\""
            val winProbe = SshManager.exec(
                alias,
                psCmd,
                timeoutMs = 26_000
            ).getOrNull()?.stdout?.trim().orEmpty()
            if (winProbe.startsWith("{")) {
                val d = JSONObject(winProbe)
                if (d.optBoolean("ok", false)) {
                    val rdId = d.optString("rd_id")
                    val rdPw = d.optString("rd_pw")
                    val directPort = d.optInt("direct_port", DIRECT_PORT)
                    val lanArr = d.optJSONArray("lan_ips")
                    val lanIps = buildList {
                        if (lanArr != null) for (i in 0 until lanArr.length()) add(lanArr.optString(i))
                    }
                    val revReady = bridge != null && d.optBoolean("rev_started", false) && bridge.waitReady(1500)
                    if (revReady && bridge != null) {
                        activeBridge = bridge
                        return@runCatching RemoteSessionTarget(alias, bridge.target, rdPw, serverIp, SERVER_KEY, false, "反向内网直连")
                    }
                    bridge?.close()
                    val directTarget = if (!forceRelay) probeDirectPort(lanIps, directPort) else null
                    return@runCatching RemoteSessionTarget(
                        displayTitle = alias,
                        targetIdOrIp = directTarget ?: rdId,
                        password = rdPw,
                        serverIp = serverIp,
                        serverKey = SERVER_KEY,
                        forceRelay = forceRelay,
                        modeLabel = if (directTarget != null) "局域网直连" else "公网 P2P / 中转",
                    )
                }
            }

            // Path 3: Linux workstation with RustDesk installed -> read ID & inject one-time password over SSH
            bridge?.close()
            val oneTimePw = ByteArray(9).also { SecureRandom().nextBytes(it) }
                .joinToString("") { "%02x".format(it) }.take(12)
            val linuxCmd = """
                ID=$(rustdesk --get-id 2>/dev/null | tr -cd '0-9')
                if [ -n "${'$'}ID" ]; then
                  rustdesk --password '$oneTimePw' >/dev/null 2>&1 || sudo -n rustdesk --password '$oneTimePw' >/dev/null 2>&1 || true
                  IPS=$(hostname -I 2>/dev/null | tr ' ' ',')
                  echo "MAJING_RD:${'$'}ID:${'$'}IPS"
                fi
            """.trimIndent()
            val lRes = SshManager.exec(alias, linuxCmd, timeoutMs = 12_000).getOrNull()?.stdout.orEmpty()
            val marker = Regex("""MAJING_RD:(\d{6,}):(.*)""").find(lRes)
            if (marker != null) {
                val rdId = marker.groupValues[1]
                val lanIps = marker.groupValues[2].split(',').map { it.trim() }.filter { it.isNotBlank() && !it.startsWith("127.") }
                val directTarget = if (!forceRelay) probeDirectPort(lanIps, DIRECT_PORT) else null
                return@runCatching RemoteSessionTarget(
                    displayTitle = alias,
                    targetIdOrIp = directTarget ?: rdId,
                    password = oneTimePw,
                    serverIp = serverIp,
                    serverKey = SERVER_KEY,
                    forceRelay = forceRelay,
                    modeLabel = if (directTarget != null) "局域网直连" else "公网 P2P / 中转",
                )
            }

            throw IllegalStateException("对端主机未运行码境工具箱或未安装 RustDesk，请先在电脑端启动码境工具箱")
        }
    }
}
