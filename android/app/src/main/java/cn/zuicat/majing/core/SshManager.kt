package cn.zuicat.majing.core

import cn.zuicat.majing.data.model.SftpEntry
import cn.zuicat.majing.data.model.SshHost
import com.jcraft.jsch.ChannelExec
import com.jcraft.jsch.ChannelSftp
import com.jcraft.jsch.ChannelShell
import com.jcraft.jsch.JSch
import com.jcraft.jsch.JSchException
import com.jcraft.jsch.Session
import com.jcraft.jsch.SftpATTRS
import com.jcraft.jsch.SftpException
import com.jcraft.jsch.UserInfo
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.ConnectException
import java.net.NoRouteToHostException
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import java.util.Properties
import java.util.UUID
import java.util.Vector
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicInteger

/** 连接失败的种类：界面靠它决定要不要自动重试、要不要让用户确认公钥。 */
enum class SshFail { AUTH, HOST_KEY, NETWORK, LOGIN, OTHER }

class SshException(val kind: SshFail, message: String, cause: Throwable? = null) : IOException(message, cause)

/**
 * SSH / SFTP / 终端（mwiede jsch + BouncyCastle）。
 * 内网地址优先，跳板走已有的连接；第一次用密码连上后，自动给主机配上这台手机自己的密钥。
 */
object SshManager {
    const val RELAY_HOST = "code.zuicat.cn"      // 共享中转，和电脑版 sharetunnel.CFG 一致
    const val RELAY_PORT = 41764

    @Volatile
    var env: SshEnv = AndroidSshEnv

    data class ExecResult(val exitCode: Int, val stdout: String, val stderr: String)

    class Conn(val session: Session, private val jump: Session?, private val forward: Int) {
        val isAlive: Boolean get() = session.isConnected && (jump == null || jump.isConnected)
        fun close() {
            runCatching { session.disconnect() }
            jump?.let { j -> runCatching { j.delPortForwardingL(forward) } }
        }
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val pool = ConcurrentHashMap<String, Conn>()
    private val locks = ConcurrentHashMap<String, Any>()
    private val lastGood = ConcurrentHashMap<String, String>()
    private val settingKey = ConcurrentHashMap.newKeySet<String>()
    private val transfers = AtomicInteger()
    val transferring: Boolean get() = transfers.get() > 0

    private var filesDir: File? = null
    private var known: KnownHosts? = null
    private var ready: KeyReady? = null

    @Synchronized
    private fun stores(): Pair<KnownHosts, KeyReady> {
        val d = env.dir()
        if (d != filesDir) {
            filesDir = d
            known = KnownHosts(File(d, "known_hosts"))
            ready = KeyReady(File(d, "key_ready"))
        }
        return known!! to ready!!
    }

    fun parseAddress(address: String) = parseHostPort(address)

    private fun parseHostPort(spec: String, defaultPort: Int = 22): Pair<String, Int> {
        val s = spec.trim()
        if (s.startsWith("[")) {
            val idx = s.indexOf("]:")
            if (idx > 0) {
                val h = s.substring(1, idx)
                val p = s.substring(idx + 2).toIntOrNull() ?: defaultPort
                return h to p
            }
            return s.trim('[', ']') to defaultPort
        }
        val colon = s.lastIndexOf(':')
        if (colon > 0 && s.indexOf(':') == colon) {
            val p = s.substring(colon + 1).toIntOrNull()
            if (p != null) return s.substring(0, colon) to p
        }
        return s to defaultPort
    }

    private fun isPrivateIp(host: String): Boolean {
        val m = Regex("""^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$""").matchEntire(host.trim()) ?: return false
        val a = m.groupValues[1].toIntOrNull() ?: return false
        val b = m.groupValues[2].toIntOrNull() ?: return false
        return a == 10 || (a == 172 && b in 16..31) || (a == 192 && b == 168) || (a == 100 && b in 64..127)
    }

    fun orderedAddresses(host: SshHost): List<Pair<String, Int>> {
        // *.rev.majing 是电脑版自动发现的设备用的内部地址，手机上走不通
        val raw = host.allAddresses.map { parseHostPort(it) }.filterNot { it.first.lowercase().endsWith(".rev.majing") }
        val (inner, outer) = raw.partition { isPrivateIp(it.first) }
        val good = lastGood[host.alias]
        return (inner + outer).sortedByDescending { "${it.first}:${it.second}" == good }
    }

    fun dropPool(alias: String) {
        pool.remove(alias)?.close()
    }

    fun dropAll() {
        pool.keys.toList().forEach { dropPool(it) }
    }

    /** 主机公钥变了、用户确认是自己重装的：忘掉旧的，下次连重新记。 */
    fun trustNewHostKey(host: SshHost) {
        stores().first.forget(host.allAddresses.map { parseHostPort(it) }.map { "${it.first}:${it.second}" })
        dropPool(host.alias)
    }

    private class Prompt(private val password: String) : UserInfo {
        val notes = StringBuilder()
        override fun getPassphrase(): String? = null
        override fun getPassword(): String = password
        override fun promptPassword(message: String?) = password.isNotEmpty()
        override fun promptPassphrase(message: String?) = false
        override fun promptYesNo(message: String?) = false
        override fun showMessage(message: String?) {
            notes.append(message.orEmpty())
        }
    }

    /** [auth] 是 jsch 的认证顺序。[id] 是记公钥用的地址：经跳板时实际连的是本机转发端口，不能拿它来记。 */
    private fun login(user: String, host: String, port: Int, password: String, auth: String, timeoutMs: Int, id: String = "$host:$port"): Session {
        DeviceIdentity.configureJschCrypto()
        val jsch = JSch()
        if ("publickey" in auth) {
            val (priv, pub) = env.keyPair()
            jsch.addIdentity("majing", priv.toByteArray(), pub.toByteArray(), null)
        }
        val checker = stores().first.Checker(id)
        jsch.hostKeyRepository = checker
        val prompt = Prompt(password)
        val session = jsch.getSession(user.ifBlank { "root" }, host, port)
        if (password.isNotEmpty()) session.setPassword(password)
        session.userInfo = prompt
        session.setConfig(Properties().apply {
            put("StrictHostKeyChecking", "no")          // 只管“没见过的直接记下”；变了由 Checker 拦
            put("PreferredAuthentications", auth)
            put("MaxAuthTries", "4")
        })
        session.serverAliveInterval = 20_000
        session.serverAliveCountMax = 3
        try {
            session.connect(timeoutMs)
        } catch (e: Exception) {
            runCatching { session.disconnect() }
            throw explain(e, id, checker.changed, prompt.notes.toString().trim())
        }
        if (checker.changed) {                          // 保险：jsch 没拦也不放行
            runCatching { session.disconnect() }
            throw hostKeyError(id)
        }
        return session
    }

    private fun hostKeyError(id: String) = SshException(SshFail.HOST_KEY, "主机的公钥和上次不一样，可能重装过系统，也可能有人冒充（$id）。")

    private fun explain(e: Exception, id: String, changed: Boolean, note: String): SshException {
        if (e is SshException) return e
        if (changed) return hostKeyError(id)
        val chain = generateSequence<Throwable>(e) { it.cause }.take(6).toList()
        val msg = chain.joinToString(" ") { it.message.orEmpty() }.lowercase()
        return when {
            "auth fail" in msg || "auth cancel" in msg || "too many authentication" in msg ->
                SshException(SshFail.AUTH, note.takeIf { it.any { c -> c.code > 0x2E80 } && it.length < 200 } ?: "密码或密钥不对。", e)
            chain.any { it is UnknownHostException } || "unknownhost" in msg -> SshException(SshFail.NETWORK, "找不到这个地址（$id）。", e)
            chain.any { it is SocketTimeoutException } || "timeout" in msg || "timed out" in msg -> SshException(SshFail.NETWORK, "连接超时（$id）。", e)
            chain.any { it is ConnectException || it is NoRouteToHostException } || "refused" in msg -> SshException(SshFail.NETWORK, "对方拒绝了连接（$id）。", e)
            else -> SshException(SshFail.NETWORK, "连接中断了（$id）：${e.message.orEmpty()}", e)
        }
    }

    private fun isRelay(host: SshHost) = host.host.equals(RELAY_HOST, true) && host.port == RELAY_PORT

    private fun openFresh(host: SshHost, visited: Set<String> = emptySet()): Conn {
        if (host.alias in visited) throw SshException(SshFail.OTHER, "跳板设置绕成圈了：${host.alias}")
        if (isRelay(host)) return Conn(openRelay(host), null, 0)
        val (_, ready) = stores()
        val pub = env.keyPair().second
        val rid = ready.id(host, pub)
        // 知道密钥能用就先用密钥；不知道时先用密码，少给对方 sshd 记一次失败登录（攒多了会被拉黑）
        val auth = when {
            host.password.isEmpty() -> "publickey"
            ready.get(rid) == "ok" -> "publickey,password,keyboard-interactive"
            ready.get(rid) == "no" -> "password,keyboard-interactive"
            else -> "password,keyboard-interactive,publickey"
        }
        val addrs = orderedAddresses(host)
        if (addrs.isEmpty()) throw SshException(SshFail.OTHER, "这台主机没有手机能用的地址。")
        // 跳板不在列表里：多半是另一台电脑把它自己设成了跳板，直接连试试
        val jump = host.proxyJump.trim().takeIf { it.isNotEmpty() }?.let { env.host(it) }
        val conn = if (jump != null) {
            val via = try {
                getOrConnect(jump.alias, visited + host.alias).session
            } catch (e: SshException) {
                throw SshException(if (e.kind == SshFail.HOST_KEY) SshFail.OTHER else e.kind, "跳板 ${jump.title} 连不上：${e.message}", e)
            }
            firstReachable(host, addrs) { h, p ->
                val port = via.setPortForwardingL("127.0.0.1", 0, h, p)
                try {
                    Conn(login(host.user, "127.0.0.1", port, host.password, auth, 10_000, "$h:$p"), via, port)
                } catch (e: Exception) {
                    runCatching { via.delPortForwardingL(port) }
                    throw e
                }
            }
        } else {
            firstReachable(host, addrs) { h, p ->
                Conn(login(host.user, h, p, host.password, auth, if (isPrivateIp(h)) 2_500 else 8_000), null, 0)
            }
        }
        if (host.password.isEmpty()) ready.set(rid, "ok")
        else if (ready.get(rid) == null) setupKeyLater(host.alias, rid)
        return conn
    }

    private fun firstReachable(host: SshHost, addrs: List<Pair<String, Int>>, open: (String, Int) -> Conn): Conn {
        var last: SshException? = null
        for ((h, p) in addrs) {
            for (attempt in 0..1) {
                val t0 = System.nanoTime()
                try {
                    return open(h, p).also { lastGood[host.alias] = "$h:$p" }
                } catch (e: SshException) {
                    // 换个地址也一样的错误直接报；公钥变了、密码不对都优先显示给用户
                    if (e.kind == SshFail.AUTH || e.kind == SshFail.HOST_KEY) throw e
                    last = e
                    if ((System.nanoTime() - t0) / 1_000_000 > 1_000) break      // 握手被瞬间掐断才再试一次，超时不重试
                    Thread.sleep(300)
                }
            }
        }
        throw last ?: SshException(SshFail.NETWORK, "连不上。")
    }

    fun getOrConnect(alias: String, visited: Set<String> = emptySet()): Conn {
        pool[alias]?.let { if (it.isAlive) return it }
        synchronized(locks.getOrPut(alias) { Any() }) {
            pool[alias]?.let { if (it.isAlive) return it }
            dropPool(alias)
            val host = env.host(alias) ?: throw SshException(SshFail.OTHER, "找不到主机：$alias")
            return openFresh(host, visited).also { pool[alias] = it }
        }
    }

    private fun run(s: Session, command: String, timeoutMs: Int): ExecResult {
        val ch = s.openChannel("exec") as ChannelExec
        try {
            ch.setCommand(command)
            val out = ByteArrayOutputStream()
            val err = ByteArrayOutputStream()
            ch.outputStream = out
            ch.setErrStream(err)
            ch.connect(minOf(timeoutMs, 10_000))
            val end = System.currentTimeMillis() + timeoutMs
            while (!ch.isClosed) {
                if (System.currentTimeMillis() > end) throw SocketTimeoutException("命令超时")
                Thread.sleep(25)
            }
            return ExecResult(ch.exitStatus, out.toString("UTF-8"), err.toString("UTF-8"))
        } finally {
            runCatching { ch.disconnect() }
        }
    }

    suspend fun exec(alias: String, command: String, timeoutMs: Int = 15_000): Result<ExecResult> = withContext(Dispatchers.IO) {
        runCatching {
            val pooled = pool[alias]?.isAlive == true
            try {
                run(getOrConnect(alias).session, command, timeoutMs)
            } catch (e: Exception) {
                // 旧连接可能早断了（切过网络）：换一条再来一次。刚连的就失败，重来也没用
                if (!pooled || e is SshException) throw e
                if (!transferring) dropPool(alias)
                run(getOrConnect(alias).session, command, timeoutMs)
            }
        }
    }

    // ---------------- 给主机配这台手机的密钥 ----------------

    private fun ps(script: String): String = "powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " +
        java.util.Base64.getEncoder().encodeToString(("\$ErrorActionPreference='Stop'; \$ProgressPreference='SilentlyContinue'; $script").toByteArray(Charsets.UTF_16LE))

    fun powershell(script: String) = ps(script)

    fun shell(script: String) = "sh -c '" + script.replace("'", "'\"'\"'") + "'"

    fun isWindows(s: Session): Boolean = "MARK_POSIX" !in run(s, "uname -s && echo MARK_POSIX", 8_000).stdout

    private fun installKey(s: Session, pub: String) {
        if (isWindows(s)) {
            val r = run(s, ps("\$k='$pub'; \$d=Join-Path \$env:USERPROFILE '.ssh'; New-Item -ItemType Directory -Force \$d | Out-Null; \$fs=@(Join-Path \$d 'authorized_keys'); " +
                "\$a='C:\\ProgramData\\ssh\\administrators_authorized_keys'; if(([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) -and (Test-Path (Split-Path \$a))){ \$fs+=\$a }; " +
                "foreach(\$f in \$fs){ if(-not (Test-Path \$f) -or -not (Select-String -Path \$f -SimpleMatch -Pattern \$k -Quiet)){ Add-Content -Path \$f -Value \$k -Encoding ascii }; " +
                "if(\$f -eq \$a){ icacls \$f /inheritance:r /grant '*S-1-5-32-544:F' /grant 'SYSTEM:F' | Out-Null } }"), 40_000)
            if (r.exitCode != 0) throw IOException("写入 authorized_keys 失败：${r.stderr.take(200)}")
            return
        }
        // 和电脑版 sshkeys.py 一样：先写默认位置，sshd 另外指定了家目录下的文件也补一份（Featurize 之类的云平台）
        val r = run(s, shell("""
            umask 077; H=${'$'}(cd ~ && pwd); U=${'$'}(id -un)
            add() { d=${'$'}(dirname "${'$'}1"); [ -d "${'$'}d" ] || { mkdir -p "${'$'}d" && chmod 700 "${'$'}d"; }; touch "${'$'}1" && chmod 600 "${'$'}1" || return 1
              if [ -s "${'$'}1" ] && [ -n "${'$'}(tail -c1 "${'$'}1")" ]; then echo >> "${'$'}1"; fi
              grep -qxF "$pub" "${'$'}1" || echo "$pub" >> "${'$'}1"; }
            add "${'$'}H/.ssh/authorized_keys" || exit 1
            L=${'$'}( (cat /etc/ssh/sshd_config.d/*.conf /etc/ssh/sshd_config 2>/dev/null) | grep -iE "^[[:space:]]*AuthorizedKeysFile[[:space:]]" | head -n1 | sed -E "s/^[[:space:]]*[A-Za-z]+[[:space:]]+//" )
            for f in ${'$'}L; do f=${'$'}(printf %s "${'$'}f" | sed "s|%h|${'$'}H|g; s|%u|${'$'}U|g; s|%%|%|g"); case "${'$'}f" in /*) ;; *) f="${'$'}H/${'$'}f";; esac
              case "${'$'}f" in "${'$'}H"/*) add "${'$'}f";; esac; done; exit 0
        """.trimIndent()), 20_000)
        if (r.exitCode != 0) throw IOException("写入 authorized_keys 失败：${r.stderr.take(200)}")
    }

    private fun setupKeyLater(alias: String, rid: String) {
        if (!settingKey.add(alias)) return
        scope.launch {
            try {
                runCatching { setupKey(alias, rid) }
            } finally {
                settingKey.remove(alias)
            }
        }
    }

    /** 写进公钥，再只用密钥登录一次验证。登不上就记下来，以后老老实实用密码。 */
    internal fun setupKey(alias: String, rid: String): Boolean {
        val host = env.host(alias) ?: return false
        val pub = env.keyPair().second
        installKey(getOrConnect(alias).session, pub)
        val (h, p) = orderedAddresses(host).first()
        val jump = host.proxyJump.trim().takeIf { it.isNotEmpty() }?.let { env.host(it) }
        val ok = try {
            if (jump == null) {
                login(host.user, h, p, "", "publickey", 8_000).disconnect()
            } else {
                val via = getOrConnect(jump.alias).session
                val port = via.setPortForwardingL("127.0.0.1", 0, h, p)
                try {
                    login(host.user, "127.0.0.1", port, "", "publickey", 8_000, "$h:$p").disconnect()
                } finally {
                    runCatching { via.delPortForwardingL(port) }
                }
            }
            true
        } catch (e: SshException) {
            if (e.kind != SshFail.AUTH) throw e         // 网络问题不算数，下次再配
            false
        }
        stores().second.set(rid, if (ok) "ok" else "no")
        return ok
    }

    // ---------------- 用设备 ID 连共享中的电脑 ----------------

    private fun relayToken() = env.token() ?: throw SshException(SshFail.LOGIN, "连别人的电脑要先登录。")

    /** 向中转登记“这台手机的公钥属于当前账号”，以后凭密钥就能连。 */
    fun bindRelayKey() {
        val tok = relayToken()
        val s = login("_bindkey", RELAY_HOST, RELAY_PORT, "", "publickey", 10_000)
        try {
            val r = run(s, "bind $tok", 12_000)
            if (r.exitCode != 0) throw if ("invalid_token" in r.stderr) SshException(SshFail.LOGIN, "登录已失效，请重新登录。") else IOException("向中转登记密钥失败：${r.stderr.take(120)}")
        } finally {
            s.disconnect()
        }
    }

    fun unbindRelayKey() {
        runCatching {
            val s = login("_unbindkey", RELAY_HOST, RELAY_PORT, "", "publickey", 6_000)
            try { run(s, "unbind", 6_000) } finally { s.disconnect() }
        }
    }

    private fun openRelay(host: SshHost): Session {
        val tok = relayToken()
        return try {
            login(host.user, RELAY_HOST, RELAY_PORT, "\u0000cl2c\u0000$tok", "publickey,password", 12_000)
        } catch (e: SshException) {
            if (e.kind != SshFail.AUTH) throw e
            throw SshException(SshFail.NETWORK, "对方不在线，或共享已经结束。", e)
        }
    }

    /** 等待对方点「允许」时用它取消：关掉正在等的连接，对方那边的弹窗也会跟着关。 */
    class ShareWait {
        @Volatile internal var session: Session? = null
        @Volatile var cancelled = false
            private set

        fun cancel() {
            cancelled = true
            session?.let { s -> Thread { runCatching { s.disconnect() } }.start() }
        }
    }

    suspend fun connectShare(id: String, alias: String, password: String, wait: ShareWait): SshHost = withContext(Dispatchers.IO) {
        val code = id.trim()
        if (!Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,31}").matches(code)) throw SshException(SshFail.OTHER, "码境设备 ID 或用户名格式不对。")
        val tok = relayToken()
        DeviceIdentity.configureJschCrypto()
        val jsch = JSch()
        val checker = stores().first.Checker("$RELAY_HOST:$RELAY_PORT")
        jsch.hostKeyRepository = checker
        val prompt = Prompt("")
        val s = jsch.getSession(code, RELAY_HOST, RELAY_PORT)
        s.setPassword(if (password.isBlank()) "\u0000cl2\u0000$tok" else "\u0000cl2p\u0000$tok\u0000${password.trim()}")
        s.userInfo = prompt
        s.setConfig(Properties().apply {
            put("StrictHostKeyChecking", "no")
            put("PreferredAuthentications", "password")
            put("MaxAuthTries", "1")
        })
        wait.session = s
        val t0 = System.nanoTime()
        try {
            s.connect(75_000)
        } catch (e: Exception) {
            if (wait.cancelled) throw CancellationException("已取消")
            val x = explain(e, "$RELAY_HOST:$RELAY_PORT", checker.changed, prompt.notes.toString().trim())
            if (x.kind != SshFail.AUTH) throw x
            val waited = (System.nanoTime() - t0) / 1_000_000_000 >= 55
            throw SshException(SshFail.AUTH, when {
                "限流" in prompt.notes || "秒后再试" in prompt.notes -> prompt.notes.toString().trim()
                password.isNotBlank() -> "密码不对，或对方没在共享。连续输错 5 次，密码就不能用了。"
                waited -> "对方没有在 60 秒内点「允许」。"
                else -> "对方没有在共享、拒绝了连接，或码境设备 ID 不对。"
            }, e)
        }
        try {
            bindRelayKey()
            runCatching { installKey(s, env.keyPair().second) }
        } finally {
            s.disconnect()
        }
        SshHost(alias = alias, host = RELAY_HOST, port = RELAY_PORT, user = code, isShare = true, shareCode = code)
    }

    // ---------------- 终端 ----------------

    class ShellHandle(private val conn: Conn, private val channel: ChannelShell, val input: InputStream, private val output: OutputStream) {
        fun resize(cols: Int, rows: Int) = channel.setPtySize(cols, rows, 0, 0)
        fun write(bytes: ByteArray) {
            output.write(bytes)
            output.flush()
        }

        fun close() {
            runCatching { channel.disconnect() }
            conn.close()
        }
    }

    /** 终端单独一条连接：查状态那条断了重连时，不会把正开着的终端带走。 */
    suspend fun openShell(alias: String, cols: Int, rows: Int): ShellHandle {
        var opened: Conn? = null
        try {
            return withContext(Dispatchers.IO) {
                val host = env.host(alias) ?: throw SshException(SshFail.OTHER, "找不到主机：$alias")
                val conn = openFresh(host).also { opened = it }
                try {
                    val ch = conn.session.openChannel("shell") as ChannelShell
                    ch.setPty(true)
                    ch.setPtyType("xterm-256color", cols, rows, 0, 0)
                    val input = ch.inputStream
                    val output = ch.outputStream
                    ch.connect(10_000)
                    ShellHandle(conn, ch, input, output)
                } catch (e: Exception) {
                    conn.close()
                    throw e
                }
            }
        } catch (e: CancellationException) {
            withContext(NonCancellable + Dispatchers.IO) { opened?.close() }
            throw e
        }
    }

    // ---------------- 文件 ----------------

    private inline fun <T> withSftp(alias: String, block: (ChannelSftp) -> T): T {
        val conn = getOrConnect(alias)
        val ch = conn.session.openChannel("sftp") as ChannelSftp
        return try {
            ch.connect(10_000)
            block(ch)
        } finally {
            runCatching { ch.disconnect() }
        }
    }

    suspend fun sftpLs(alias: String, path: String = ""): Result<Pair<String, List<SftpEntry>>> = withContext(Dispatchers.IO) {
        runCatching {
            withSftp(alias) { sftp ->
                val target = if (path.isBlank()) sftp.pwd() else path.trimEnd('/').ifEmpty { "/" }
                sftp.cd(sftpLiteral(target))
                @Suppress("UNCHECKED_CAST")
                val entries = sftp.ls(".") as Vector<ChannelSftp.LsEntry>
                val list = entries
                    .filter { it.filename != "." && it.filename != ".." }
                    .map { e ->
                        val full = if (target == "/") "/${e.filename}" else "$target/${e.filename}"
                        SftpEntry(
                            name = e.filename,
                            path = full,
                            isDir = e.attrs.isDir,
                            size = e.attrs.size,
                            mtimeSec = e.attrs.mTime.toLong(),
                            permissions = e.attrs.permissionsString,
                            isSymlink = e.attrs.isLink,
                        )
                    }
                    .sortedWith(compareByDescending<SftpEntry> { it.isDir }.thenBy { it.name.lowercase() })
                target to list
            }
        }
    }

    class RemoteFile(val path: String, val bytes: ByteArray, val size: Long, val tailOnly: Boolean)

    private fun ChannelSftp.readAll(path: String): ByteArray = get(sftpLiteral(path)).use { it.readBytes() }

    /** 读整个文件；超过 [limit] 字节的只读末尾 [tail] 字节（看日志够用），标成 tailOnly，不让改。 */
    suspend fun readFile(alias: String, remotePath: String, limit: Long, tail: Long = 256 * 1024): Result<RemoteFile> = withContext(Dispatchers.IO) {
        runCatching {
            withSftp(alias) { sftp ->
                val real = runCatching { sftp.realpath(sftpLiteral(remotePath)) }.getOrDefault(remotePath)
                val attrs = sftp.stat(sftpLiteral(real))
                if (attrs.isDir) throw IOException("这是文件夹。")
                val size = attrs.size
                if (size <= limit) {
                    // /proc 下的文件大小写着 0，照样能读；边读边看着别超
                    val out = ByteArrayOutputStream()
                    sftp.get(sftpLiteral(real)).use { ins ->
                        val buf = ByteArray(32 * 1024)
                        while (out.size() <= limit) {
                            val n = ins.read(buf)
                            if (n < 0) break
                            out.write(buf, 0, n)
                        }
                    }
                    RemoteFile(real, out.toByteArray(), size, out.size() > limit)
                } else {
                    if (tail <= 0) throw IOException("文件太大（${size / 1024 / 1024} MB）。")
                    val bytes = sftp.get(sftpLiteral(real), null, size - tail).use { it.readNBytesCompat(tail.toInt()) }
                    RemoteFile(real, bytes, size, true)
                }
            }
        }
    }

    private fun InputStream.readNBytesCompat(max: Int): ByteArray {
        val out = ByteArrayOutputStream()
        val buf = ByteArray(32 * 1024)
        while (out.size() < max) {
            val n = read(buf, 0, minOf(buf.size, max - out.size()))
            if (n < 0) break
            out.write(buf, 0, n)
        }
        return out.toByteArray()
    }

    class SaveConflict : IOException("这个文件在服务器上被改过了，和你打开时的不一样。")
    private class NeedInplace(message: String) : Exception(message)

    private fun ChannelSftp.putVerified(path: String, data: ByteArray): SftpATTRS {
        put(data.inputStream(), sftpLiteral(path), ChannelSftp.OVERWRITE)
        val st = stat(sftpLiteral(path))
        if (st.size != data.size.toLong()) throw IOException("只写进去 ${st.size} / ${data.size} 字节，服务器磁盘可能满了。")
        return st
    }

    /**
     * 安全地写一个远程文件，规则同电脑版 sshfs._safe_write：先写同目录的临时文件，核对大小再换上去，保留权限和所有者；
     * 换不了的（别人的文件、挂载进容器的单个文件）才原地覆盖，写坏了马上写回旧内容。[original] 是打开时的内容，对不上就不覆盖。
     */
    suspend fun writeFile(alias: String, path: String, data: ByteArray, original: ByteArray?): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            withSftp(alias) { sftp ->
                val lit = sftpLiteral(path)
                val st = try { sftp.stat(lit) } catch (e: SftpException) { if (e.id == ChannelSftp.SSH_FX_NO_SUCH_FILE) null else throw e }
                if (st?.isDir == true) throw IOException("这是文件夹。")
                val old = if (st != null) sftp.readAll(path) else null
                if (original != null && old != null && !old.contentEquals(original)) throw SaveConflict()
                if (original == null && old != null) throw IOException("已经有同名文件了。")
                val tmp = path.substringBeforeLast('/', "") + "/." + path.substringAfterLast('/').take(200) + ".mj-" + UUID.randomUUID().toString().take(8) + ".tmp"
                val tmpLit = sftpLiteral(tmp)
                try {
                    if (st != null && !st.isReg) throw NeedInplace("不是普通文件")
                    try {
                        val now = try {
                            sftp.putVerified(tmp, data)
                        } catch (e: SftpException) {
                            if (e.id == ChannelSftp.SSH_FX_PERMISSION_DENIED) throw NeedInplace("目录不可写") else throw e
                        }
                        if (st != null) {
                            try {
                                if (now.uId != st.uId || now.gId != st.gId) {
                                    sftp.chgrp(st.gId, tmpLit)
                                    if (now.uId != st.uId) sftp.chown(st.uId, tmpLit)
                                }
                                sftp.chmod(st.permissions and 0xFFF, tmpLit)
                            } catch (e: SftpException) {
                                throw NeedInplace("还原不了权限")
                            }
                        }
                        try {
                            sftp.rename(tmpLit, lit)
                        } catch (e: SftpException) {
                            throw NeedInplace("替换不了")
                        }
                    } catch (e: Exception) {
                        runCatching { sftp.rm(tmpLit) }
                        throw e
                    }
                } catch (e: NeedInplace) {
                    try {
                        sftp.putVerified(path, data)
                    } catch (w: Exception) {
                        val denied = (w as? SftpException)?.id == ChannelSftp.SSH_FX_PERMISSION_DENIED
                        if (denied) throw IOException("没有权限改这个文件。", w)
                        if (old != null && runCatching { sftp.putVerified(path, old) }.isFailure) {
                            val dir = File(env.dir(), "save-backup").apply { mkdirs() }
                            File(dir, "${System.currentTimeMillis()}-${path.substringAfterLast('/')}").writeBytes(old)
                            throw IOException("没写成，原内容也没能写回去，已在手机上留了一份备份。", w)
                        }
                        throw w
                    }
                }
                Unit
            }
        }
    }

    suspend fun sftpDownload(
        alias: String,
        remotePath: String,
        partial: File,
        progress: (Long, Long?) -> Unit,
    ) = withContext(Dispatchers.IO) {
        val path = sftpLiteral(remotePath)
        var expected: Pair<Long, Int>? = null
        withSftpRetry(alias) { sftp ->
            coroutineContext.ensureActive()
            val attrs = sftp.stat(path)
            val version = attrs.size to attrs.mTime
            check(expected == null || expected == version) { "远程文件在传输期间发生变化，请重新下载" }
            expected = version
            val offset = partial.length()
            if (offset < attrs.size) {
                sftp.get(path, null, offset).use { source ->
                    partial.outputStreamForAppend().use { destination ->
                        source.copyTransfer(destination, offset, attrs.size) {
                            coroutineContext.ensureActive()
                            progress(it, attrs.size)
                        }
                    }
                }
            }
            check(partial.length() == attrs.size) { "下载的数据长度与远程文件不符" }
        }
    }

    suspend fun sftpUpload(
        alias: String,
        source: () -> InputStream,
        remotePath: String,
        total: Long?,
        progress: (Long, Long?) -> Unit,
    ) = withContext(Dispatchers.IO) {
        val name = remotePath.substringBeforeLast('/') + "/.majing-${UUID.randomUUID()}.part"
        val temporary = sftpLiteral(name)
        val destination = sftpLiteral(remotePath)
        var transferred = false
        var started = false
        try {
            withSftpRetry(alias) { sftp ->
                coroutineContext.ensureActive()
                val offset = if (started) sftpSizeOrMissing(sftp, temporary) ?: 0 else 0
                val mode = if (offset == 0L) ChannelSftp.OVERWRITE else ChannelSftp.APPEND
                started = true
                val length = source().use { input ->
                    input.skipTransferOffset(offset)
                    sftp.put(temporary, mode).use { output ->
                        input.copyTransfer(output, offset, total) {
                            coroutineContext.ensureActive()
                            progress(it, total)
                        }
                    }
                }
                check((total == null || length == total) && sftp.stat(temporary).size == length) {
                    "上传的数据长度与所选文件不符"
                }
                coroutineContext.ensureActive()
                // 覆盖已有的文件时权限照旧，脚本不会丢掉可执行
                runCatching { sftp.chmod(sftp.stat(destination).permissions and 0xFFF, temporary) }
                sftp.rename(temporary, destination)
                transferred = true
            }
        } finally {
            if (started && !transferred) {
                runCatching { withSftp(alias) { it.rm(temporary) } }
            }
        }
    }

    private inline fun withSftpRetry(alias: String, block: (ChannelSftp) -> Unit) {
        transfers.incrementAndGet()
        try {
            withSftpRetryOnce(alias, block)
        } finally {
            transfers.decrementAndGet()
        }
    }

    private inline fun withSftpRetryOnce(alias: String, block: (ChannelSftp) -> Unit) {
        try {
            withSftp(alias, block)
        } catch (e: Exception) {
            val status = (e as? SftpException)?.id
            val disconnected = pool[alias]?.isAlive == false
            if (!disconnected && e !is JSchException &&
                status != ChannelSftp.SSH_FX_NO_CONNECTION && status != ChannelSftp.SSH_FX_CONNECTION_LOST
            ) throw e
            withSftp(alias, block)
        }
    }

    private fun sftpSizeOrMissing(sftp: ChannelSftp, path: String): Long? = try {
        sftp.stat(path).size
    } catch (e: SftpException) {
        if (e.id == ChannelSftp.SSH_FX_NO_SUCH_FILE) null else throw e
    }

    private fun sftpLiteral(path: String) = buildString {
        for (char in path) {
            if (char == '*' || char == '?' || char == '\\') append('\\')
            append(char)
        }
    }

    private fun File.outputStreamForAppend() = java.io.FileOutputStream(this, true)

    private fun InputStream.skipTransferOffset(offset: Long) {
        var remaining = offset
        while (remaining > 0) {
            val skipped = skip(remaining)
            if (skipped > 0) remaining -= skipped
            else {
                check(read() != -1) { "所选文件在传输期间发生变化，请重新上传" }
                remaining--
            }
        }
    }

    private inline fun InputStream.copyTransfer(
        destination: OutputStream,
        offset: Long,
        total: Long?,
        progress: (Long) -> Unit,
    ): Long {
        val buffer = ByteArray(64 * 1024)
        var bytes = offset
        var lastUpdate = 0L
        while (true) {
            val count = read(buffer)
            if (count < 0) break
            destination.write(buffer, 0, count)
            bytes += count
            val now = System.nanoTime()
            if (now - lastUpdate >= 100_000_000L || bytes == total) {
                progress(bytes)
                lastUpdate = now
            }
        }
        progress(bytes)
        return bytes
    }

    suspend fun sftpMkdir(alias: String, remotePath: String): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching { withSftp(alias) { it.mkdir(remotePath) } }        // jsch 的 mkdir 不认转义，直接给原名
    }

    suspend fun sftpDelete(alias: String, remotePath: String, isDir: Boolean): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            withSftp(alias) { sftp ->
                if (isDir) sftp.removeTree(remotePath) else sftp.rm(sftpLiteral(remotePath))
            }
        }
    }

    /** 软链接只删链接本身，不进到它指向的地方。 */
    private fun ChannelSftp.removeTree(path: String) {
        @Suppress("UNCHECKED_CAST")
        val items = ls(sftpLiteral(path)) as Vector<ChannelSftp.LsEntry>
        for (e in items) {
            if (e.filename == "." || e.filename == "..") continue
            val full = "${path.trimEnd('/')}/${e.filename}"
            if (e.attrs.isDir && !e.attrs.isLink) removeTree(full) else rm(sftpLiteral(full))
        }
        rmdir(sftpLiteral(path))
    }

    suspend fun sftpRename(alias: String, oldPath: String, newPath: String): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            withSftp(alias) {
                // jsch 的改名会直接盖掉同名文件，先看一眼
                if (runCatching { it.lstat(sftpLiteral(newPath)) }.isSuccess) throw IOException("已经有同名的了。")
                it.rename(sftpLiteral(oldPath), sftpLiteral(newPath))
            }
        }
    }

    /**
     * Parses `ssh -p 2222 root@1.2.3.4` or `coderland -ssh <ID/username>` pasted by the user.
     */
    data class ParsedCommand(
        val isShare: Boolean = false,
        val shareCode: String = "",
        val user: String = "root",
        val host: String = "",
        val port: Int = 22,
    )

    fun parseSshCommand(input: String): ParsedCommand? {
        val trimmed = input.trim()
        val clMatch = Regex("""^coderland\s+-ssh\s+(\S+)""", RegexOption.IGNORE_CASE).find(trimmed)
        if (clMatch != null) {
            return ParsedCommand(isShare = true, shareCode = clMatch.groupValues[1])
        }
        val tokens = trimmed.split(Regex("\\s+"))
        if (tokens.isEmpty()) return null
        var port = 22
        var user = "root"
        var target = ""
        var i = if (tokens[0].equals("ssh", ignoreCase = true)) 1 else 0
        while (i < tokens.size) {
            val t = tokens[i]
            when {
                t == "-p" && i + 1 < tokens.size -> {
                    port = tokens[i + 1].toIntOrNull() ?: 22
                    i += 2
                }
                t.startsWith("-p") && t.length > 2 -> {
                    port = t.substring(2).toIntOrNull() ?: 22
                    i++
                }
                t == "-l" && i + 1 < tokens.size -> {
                    user = tokens[i + 1]
                    i += 2
                }
                t.startsWith("-") -> {
                    i += if (t in setOf("-i", "-J", "-o", "-F", "-L", "-R")) 2 else 1
                }
                else -> {
                    target = t
                    i++
                }
            }
        }
        if (target.isBlank()) return null
        val atIdx = target.indexOf('@')
        val hostPart = if (atIdx > 0) {
            user = target.substring(0, atIdx)
            target.substring(atIdx + 1)
        } else target
        val (h, p) = parseHostPort(hostPart, port)
        return ParsedCommand(user = user, host = h, port = p)
    }
}
