package cn.zuicat.majing.core

import cn.zuicat.majing.data.model.SftpEntry
import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.data.repository.HostRepository
import com.jcraft.jsch.ChannelExec
import com.jcraft.jsch.ChannelSftp
import com.jcraft.jsch.ChannelShell
import com.jcraft.jsch.JSch
import com.jcraft.jsch.JSchException
import com.jcraft.jsch.Session
import com.jcraft.jsch.SftpException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.InputStream
import java.io.OutputStream
import java.net.Inet4Address
import java.net.InetAddress
import java.util.Properties
import java.util.UUID
import java.util.Vector
import java.util.concurrent.ConcurrentHashMap

/**
 * Pure Kotlin/JVM SSH & SFTP engine (built on mwiede/jsch + BouncyCastle Ed25519).
 * Supports:
 *  - Universal Ed25519 key (claude_toolbox_ed25519) & password auth
 *  - Multi-address LAN-first connection ordering (RFC1918 first with 2s timeout, then public)
 *  - ProxyJump multi-hop tunneling
 *  - Majing Share Relay (`code.zuicat.cn:41764` with `\x00cl2\x00` approval & `\x00cl2p\x00` password)
 *  - Interactive PTY shell (`xterm-256color`) and SFTP file transfer
 */
object SshManager {
    const val SHARE_RELAY_HOST = "code.zuicat.cn"
    const val SHARE_RELAY_PORT = 41764

    data class ExecResult(
        val exitCode: Int,
        val stdout: String,
        val stderr: String,
    )

    data class ConnectedSession(
        val session: Session,
        val jumpSessions: List<Session>,
        val activeAddress: String,
        val latencyMs: Int,
    ) {
        val isAlive: Boolean get() = session.isConnected && jumpSessions.all { it.isConnected }
        fun close() {
            runCatching { session.disconnect() }
            jumpSessions.reversed().forEach { runCatching { it.disconnect() } }
        }
    }

    private val pool = ConcurrentHashMap<String, ConnectedSession>()

    private fun createJschWithKey(): JSch {
        DeviceIdentity.configureJschCrypto()
        val jsch = JSch()
        runCatching {
            val (privPem, pubLine) = DeviceIdentity.ensureUniversalSshKey()
            jsch.addIdentity(
                "claude_toolbox_ed25519",
                privPem.toByteArray(Charsets.UTF_8),
                pubLine.toByteArray(Charsets.UTF_8),
                null
            )
        }
        return jsch
    }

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
        val raw = host.allAddresses.map { parseHostPort(it, host.port) }
        val priv = raw.filter { isPrivateIp(it.first) }
        val pub = raw.filterNot { isPrivateIp(it.first) }
        return priv + pub
    }

    fun dropPool(alias: String) {
        pool.remove(alias)?.close()
    }

    fun dropAll() {
        val keys = pool.keys.toList()
        keys.forEach { pool.remove(it)?.close() }
    }

    private fun connectSingle(
        jsch: JSch,
        user: String,
        host: String,
        port: Int,
        password: String,
        timeoutMs: Int,
    ): Session {
        val session = jsch.getSession(user.ifBlank { "root" }, host, port)
        if (password.isNotEmpty()) {
            session.setPassword(password)
        }
        val cfg = Properties().apply {
            put("StrictHostKeyChecking", "no")
            put("PreferredAuthentications", "publickey,password,keyboard-interactive")
            put("MaxAuthTries", "4")
        }
        session.setConfig(cfg)
        session.serverAliveInterval = 20_000
        session.serverAliveCountMax = 3
        session.connect(timeoutMs)
        return session
    }

    private fun openFreshSession(
        host: SshHost,
        visited: MutableSet<String> = mutableSetOf(),
    ): ConnectedSession {
        require(visited.add(host.alias)) { "检测到循环跳板机配置：${host.alias}" }
        val jsch = createJschWithKey()

        // If ProxyJump is set, establish jump tunnel first
        val jumpChain = mutableListOf<Session>()
        var forwardLocalPort = -1
        if (host.proxyJump.isNotBlank()) {
            val jumpAlias = host.proxyJump.trim()
            val jumpHost = HostRepository.getByAlias(jumpAlias)
                ?: throw IllegalStateException("找不到跳板机主机：$jumpAlias")
            val jumpConn = openFreshSession(jumpHost, visited)
            jumpChain.addAll(jumpConn.jumpSessions)
            jumpChain.add(jumpConn.session)
            val addrs = orderedAddresses(host)
            val target = addrs.firstOrNull() ?: throw IllegalStateException("主机 ${host.alias} 未配置地址")
            forwardLocalPort = jumpConn.session.setPortForwardingL(0, target.first, target.second)
            val t0 = System.currentTimeMillis()
            val s = try {
                connectSingle(jsch, host.user, "127.0.0.1", forwardLocalPort, host.password, timeoutMs = 10_000)
            } catch (e: Exception) {
                jumpChain.reversed().forEach { runCatching { it.disconnect() } }
                throw e
            }
            val ms = (System.currentTimeMillis() - t0).toInt()
            return ConnectedSession(s, jumpChain, "${target.first}:${target.second} (经 $jumpAlias)", ms)
        }

        // Direct connection: LAN-first with short 2.2s timeout, fallback to public addresses
        val addrs = orderedAddresses(host)
        if (addrs.isEmpty()) throw IllegalStateException("主机 ${host.alias} 未配置地址")
        var lastError: Exception? = null
        for ((h, p) in addrs) {
            val timeout = if (isPrivateIp(h)) 2_200 else 8_000
            val attempts = if (isPrivateIp(h)) 2 else 1
            for (attempt in 1..attempts) {
                val t0 = System.currentTimeMillis()
                try {
                    val s = connectSingle(jsch, host.user, h, p, host.password, timeout)
                    val ms = (System.currentTimeMillis() - t0).toInt()
                    return ConnectedSession(s, emptyList(), "$h:$p", ms)
                } catch (e: Exception) {
                    lastError = e
                    val elapsed = System.currentTimeMillis() - t0
                    // Fast retry only on quick banner drop (<1s), not timeout
                    if (elapsed > 1500) break
                }
            }
        }
        throw lastError ?: IllegalStateException("无法连接主机 ${host.alias}")
    }

    fun getOrConnect(alias: String): ConnectedSession {
        val existing = pool[alias]
        if (existing != null && existing.isAlive) return existing
        pool.remove(alias)?.close()
        val host = HostRepository.getByAlias(alias) ?: throw IllegalStateException("找不到主机：$alias")
        val conn = openFreshSession(host)
        pool[alias] = conn
        return conn
    }

    suspend fun testHost(host: SshHost): Result<Pair<String, Int>> = withContext(Dispatchers.IO) {
        runCatching {
            val conn = openFreshSession(host)
            val res = conn.activeAddress to conn.latencyMs
            conn.close()
            res
        }
    }

    suspend fun exec(alias: String, command: String, timeoutMs: Int = 15_000): Result<ExecResult> = withContext(Dispatchers.IO) {
        runCatching {
            var lastErr: Exception? = null
            for (attempt in 0..1) {
                try {
                    val conn = getOrConnect(alias)
                    val ch = conn.session.openChannel("exec") as ChannelExec
                    ch.setCommand(command)
                    val outBuf = ByteArrayOutputStream()
                    val errBuf = ByteArrayOutputStream()
                    ch.outputStream = outBuf
                    ch.setErrStream(errBuf)
                    ch.connect(minOf(timeoutMs, 10_000))
                    val deadline = System.currentTimeMillis() + timeoutMs
                    while (!ch.isClosed && System.currentTimeMillis() < deadline) {
                        Thread.sleep(35)
                    }
                    val code = if (ch.isClosed) ch.exitStatus else -1
                    ch.disconnect()
                    return@runCatching ExecResult(
                        exitCode = code,
                        stdout = outBuf.toString(Charsets.UTF_8.name()),
                        stderr = errBuf.toString(Charsets.UTF_8.name()),
                    )
                } catch (e: Exception) {
                    lastErr = e
                    dropPool(alias)
                }
            }
            throw lastErr ?: IllegalStateException("执行命令失败")
        }
    }

    /**
     * Connects to a Majing Share Device via `code.zuicat.cn:41764` (`tb-relay`),
     * triggering the remote PC's approval dialog (or verifying temp/permanent password),
     * binding our universal public key, and saving the host locally.
     */
    suspend fun connectShare(
        codeOrUsername: String,
        alias: String = "",
        password: String = "",
    ): Result<SshHost> = withContext(Dispatchers.IO) {
        runCatching {
            val code = codeOrUsername.trim()
            require(code.isNotBlank()) { "请输入对方的用户 ID 或码境用户名" }
            val tok = AccountClient.loadToken()
                ?: throw IllegalStateException("连接共享设备前请先在设置中登录码境账号")
            val authPw = if (password.isNotBlank()) {
                "\u0000cl2p\u0000$tok\u0000${password.trim()}"
            } else {
                "\u0000cl2\u0000$tok"
            }
            val jsch = createJschWithKey()
            val session = jsch.getSession(code, SHARE_RELAY_HOST, SHARE_RELAY_PORT)
            session.setPassword(authPw)
            val cfg = Properties().apply {
                put("StrictHostKeyChecking", "no")
                put("PreferredAuthentications", "password,publickey,keyboard-interactive")
            }
            session.setConfig(cfg)
            // 75s timeout to allow remote user to click "允许连接" on approval popup
            session.connect(75_000)
            try {
                // Bind universal public key so future connections are passwordless
                val (_, pubLine) = DeviceIdentity.ensureUniversalSshKey()
                runCatching {
                    val ch = session.openChannel("exec") as ChannelExec
                    ch.setCommand("__MAJING_BINDKEY__ $pubLine")
                    ch.connect(5_000)
                    val end = System.currentTimeMillis() + 5_000
                    while (!ch.isClosed && System.currentTimeMillis() < end) Thread.sleep(30)
                    ch.disconnect()
                }
            } finally {
                session.disconnect()
            }

            val finalAlias = alias.trim().ifBlank { "share-$code" }
            val saved = SshHost(
                alias = finalAlias,
                host = SHARE_RELAY_HOST,
                port = SHARE_RELAY_PORT,
                user = code,
                password = "",
                note = "共享设备 ($code)",
                isShare = true,
                shareCode = code,
            )
            HostRepository.saveHost(saved)
            saved
        }
    }

    /**
     * Opens an interactive PTY shell session (`xterm-256color`) on the target host.
     */
    class ShellHandle(
        private val conn: ConnectedSession,
        private val channel: ChannelShell,
        val input: InputStream,
        val output: OutputStream,
    ) {
        val isOpen: Boolean get() = !channel.isClosed && channel.isConnected
        fun resize(cols: Int, rows: Int) {
            channel.setPtySize(cols, rows, 0, 0)
        }
        fun write(bytes: ByteArray) {
            output.write(bytes)
            output.flush()
        }
        fun close() {
            runCatching { channel.disconnect() }
            conn.close()
        }
    }

    suspend fun openShell(alias: String, cols: Int = 80, rows: Int = 24): Result<ShellHandle> {
        var opened: ConnectedSession? = null
        try {
            return withContext(Dispatchers.IO) {
                runCatching {
                    val host = HostRepository.getByAlias(alias) ?: error("找不到主机：$alias")
                    val conn = openFreshSession(host).also { opened = it }
                    try {
                        val ch = conn.session.openChannel("shell") as ChannelShell
                        ch.setPty(true)
                        ch.setPtyType("xterm-256color", cols, rows, 0, 0)
                        ch.setEnv("LANG", "C.UTF-8")
                        val inStream = ch.inputStream
                        val outStream = ch.outputStream
                        ch.connect(10_000)
                        ShellHandle(conn, ch, inStream, outStream)
                    } catch (e: Exception) {
                        conn.close()
                        throw e
                    }
                }
            }
        } catch (e: CancellationException) {
            withContext(NonCancellable + Dispatchers.IO) { opened?.close() }
            throw e
        }
    }

    // ---------------- SFTP operations ----------------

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

    suspend fun sftpReadText(alias: String, remotePath: String, maxBytes: Int = 512 * 1024): Result<String> = withContext(Dispatchers.IO) {
        runCatching {
            withSftp(alias) { sftp ->
                sftp.get(sftpLiteral(remotePath)).use { ins ->
                    val out = ByteArrayOutputStream()
                    val buf = ByteArray(16384)
                    var total = 0
                    while (total < maxBytes) {
                        val n = ins.read(buf, 0, minOf(buf.size, maxBytes - total))
                        if (n <= 0) break
                        out.write(buf, 0, n)
                        total += n
                    }
                    out.toString(Charsets.UTF_8.name())
                }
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
        runCatching { withSftp(alias) { it.mkdir(sftpLiteral(remotePath)) } }
    }

    suspend fun sftpDelete(alias: String, remotePath: String, isDir: Boolean): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            withSftp(alias) { sftp ->
                if (isDir) sftp.rmdir(sftpLiteral(remotePath)) else sftp.rm(sftpLiteral(remotePath))
            }
        }
    }

    suspend fun sftpRename(alias: String, oldPath: String, newPath: String): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching { withSftp(alias) { it.rename(sftpLiteral(oldPath), sftpLiteral(newPath)) } }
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
