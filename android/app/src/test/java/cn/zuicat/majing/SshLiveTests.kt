package cn.zuicat.majing

import cn.zuicat.majing.core.DeviceIdentity
import cn.zuicat.majing.core.HostMonitor
import cn.zuicat.majing.core.SshEnv
import cn.zuicat.majing.core.SshException
import cn.zuicat.majing.core.SshFail
import cn.zuicat.majing.core.SshManager
import cn.zuicat.majing.data.model.SshHost
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.nio.file.Files

/** 对着临时 sshd 真跑一遍，平时跳过。先跑 android/tools/test_sshd.sh，再设环境变量 MAJING_SSH_TEST="地址 端口 用户 密码"。 */
class SshLiveTests {
    private val conf = System.getenv("MAJING_SSH_TEST")?.split(' ')?.takeIf { it.size == 4 }
    private val hosts = mutableMapOf<String, SshHost>()
    private val dir = Files.createTempDirectory("majing-ssh").toFile()

    @Before
    fun setUp() {
        assumeTrue(conf != null)
        val (h, p, u, w) = conf!!
        hosts["t"] = SshHost(alias = "t", host = h, port = p.toInt(), user = u, password = w)
        hosts["inner"] = SshHost(alias = "inner", host = "127.0.0.1", port = p.toInt(), user = u, password = w, proxyJump = "t")
        hosts["bad"] = hosts.getValue("t").copy(alias = "bad", password = "wrong")
        DeviceIdentity.configureJschCrypto()
        val keys = DeviceIdentity.generateEd25519KeyPair("majing-test")
        SshManager.dropAll()
        SshManager.env = object : SshEnv {
            override fun host(alias: String) = hosts[alias]
            override fun keyPair() = keys
            override fun token(): String? = null
            override fun dir() = dir
        }
    }

    private suspend fun sh(cmd: String, alias: String = "t") = SshManager.exec(alias, cmd).getOrThrow()

    private fun waitFor(what: String, sec: Int = 15, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + sec * 1000
        while (!ok()) { assertTrue("等不到：$what", System.currentTimeMillis() < end); Thread.sleep(100) }
    }

    @Test
    fun loginKeyAndHostKey() = runBlocking {
        assertEquals("hi\n", sh("echo hi").stdout)
        waitFor("配好密钥") { File(dir, "key_ready").let { it.isFile && " ok" in it.readText() } }
        assertEquals("1", sh("grep -c majing-test ~/.ssh/authorized_keys").stdout.trim().let { if (it.toInt() >= 1) "1" else it })
        // 只剩密钥也能登录
        SshManager.dropAll()
        hosts["t"] = hosts.getValue("t").copy(password = "")
        assertEquals("ok\n", sh("echo ok").stdout)
        // 经跳板
        assertEquals("in\n", sh("echo in", "inner").stdout)
        // 公钥变了：拦住，信任后能连
        SshManager.dropAll()
        val f = File(dir, "known_hosts")
        val other = DeviceIdentity.generateEd25519KeyPair("x").second.split(' ')[1]
        f.writeText(f.readLines().joinToString("") { l -> l.split(' ').let { "${it[0]} ssh-ed25519 $other\n" } })
        dir.resolve("again").mkdirs()
        val env = SshManager.env
        val copy = dir.resolve("again").also { f.copyTo(File(it, "known_hosts")) }
        SshManager.env = object : SshEnv by env { override fun dir() = copy }
        val e = SshManager.exec("t", "echo no").exceptionOrNull() as SshException
        assertEquals(SshFail.HOST_KEY, e.kind)
        SshManager.trustNewHostKey(hosts.getValue("t"))
        assertEquals("yes\n", sh("echo yes").stdout)
    }

    @Test
    fun wrongPassword() = runBlocking {
        assertEquals(SshFail.AUTH, (SshManager.exec("bad", "id").exceptionOrNull() as SshException).kind)
    }

    @Test
    fun files() = runBlocking {
        val (home, _) = SshManager.sftpLs("t", "").getOrThrow()
        val base = "$home/t [1]*?-${System.nanoTime()}"
        SshManager.sftpMkdir("t", base).getOrThrow()
        val f = "$base/中文 'a'.py"
        val one = "print(1)\n".toByteArray()
        SshManager.writeFile("t", f, ByteArray(0), null).getOrThrow()
        assertTrue(SshManager.writeFile("t", f, one, null).isFailure)
        SshManager.writeFile("t", f, one, ByteArray(0)).getOrThrow()
        sh("chmod 750 \"$f\"")
        val two = ByteArray(300_000) { (it % 97 + 32).toByte() }
        SshManager.writeFile("t", f, two, one).getOrThrow()
        assertEquals("750 300000", sh("stat -c '%a %s' \"$f\"").stdout.trim())
        assertTrue(SshManager.writeFile("t", f, one, one).exceptionOrNull() is SshManager.SaveConflict)
        val r = SshManager.readFile("t", f, 512 * 1024).getOrThrow()
        assertArrayEquals(two, r.bytes)
        val tail = SshManager.readFile("t", f, 1000, 500).getOrThrow()
        assertTrue(tail.tailOnly && tail.bytes.size == 500 && tail.bytes.contentEquals(two.copyOfRange(two.size - 500, two.size)))
        // 传输，覆盖已有的
        val big = ByteArray(5_000_000) { (it * 31).toByte() }
        SshManager.sftpUpload("t", { big.inputStream() }, f, big.size.toLong()) { _, _ -> }
        assertEquals("750", sh("stat -c %a \"$f\"").stdout.trim())
        val part = File(dir, "d.part")
        SshManager.sftpDownload("t", f, part) { _, _ -> }
        assertArrayEquals(big, part.readBytes())
        assertEquals(listOf("中文 'a'.py"), SshManager.sftpLs("t", base).getOrThrow().second.map { it.name })
        SshManager.sftpMkdir("t", "$base/x").getOrThrow()
        assertTrue(SshManager.sftpRename("t", f, "$base/x").isFailure)
        SshManager.sftpRename("t", f, "$base/x/b").getOrThrow()
        // 指向外面的链接：删文件夹只删链接本身
        sh("mkdir -p ~/keep && touch ~/keep/me && ln -s ~/keep \"$base/link\"")
        SshManager.sftpDelete("t", base, true).getOrThrow()
        assertEquals("me", sh("ls ~/keep; ls -d \"$base\"").stdout.trim())
        assertTrue(SshManager.readFile("t", "/etc/shadow", 1000).isFailure)
    }

    @Test
    fun terminal() = runBlocking {
        val s = SshManager.openShell("t", 91, 27)
        val got = StringBuffer()
        val t = Thread { runCatching { val b = ByteArray(4096); while (true) { val n = s.input.read(b); if (n < 0) break; got.append(String(b, 0, n)) } } }.apply { start() }
        s.write("stty size; echo 你好\n".toByteArray())
        waitFor("终端输出") { "27 91" in got && "你好" in got.lines().last { it.isNotBlank() || true }.let { got.toString() } }
        s.resize(120, 40)
        s.write("stty size\n".toByteArray())
        waitFor("改大小") { "40 120" in got }
        s.write("exit\n".toByteArray())
        t.join(8000)
        assertTrue(!t.isAlive)
        s.close()
    }

    @Test
    fun sample() = runBlocking {
        val out = sh(SshManager.shell(HostMonitor.POSIX)).stdout
        println(out)
        val (s, _) = HostMonitor.parsePosix(out)!!
        assertTrue(s.os.startsWith("Ubuntu") && s.memTotal > 1L shl 30 && s.memUsed in 1..s.memTotal)
        val d = SshManager.exec("t", SshManager.shell(HostMonitor.DISK), 45_000).getOrThrow().stdout
        println(d)
        assertNotNull(HostMonitor.parseDisks(d).firstOrNull { it.mount == "/" })
    }
}
