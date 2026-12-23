package cn.zuicat.majing

import cn.zuicat.majing.core.AccountClient
import cn.zuicat.majing.core.AppLog
import cn.zuicat.majing.core.Highlighter
import cn.zuicat.majing.core.HostMonitor
import cn.zuicat.majing.core.HostShare
import cn.zuicat.majing.core.TextFile
import cn.zuicat.majing.core.UpdateChecker
import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.ui.screen.freeAlias
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MonitorAndShareTests {
    @Test
    fun posixSample() {
        val (s, g) = HostMonitor.parsePosix("OS=Ubuntu 24.04\nCPU=37.6\nMEM=270000000000 90000000000\nGPU=0, NVIDIA A100-SXM4-80GB, 98, 57344, 81920, 61\nGPU=1, NVIDIA A100-SXM4-80GB, [N/A], 4, 81920, 33\n")!!
        assertEquals("Ubuntu 24.04", s.os)
        assertEquals(38, s.cpuPct)
        assertEquals(270000000000L, s.memTotal)
        assertEquals(2, g!!.size)
        assertEquals(98, g[0].util)
        assertEquals(0.7f, g[0].memRatio, 0.001f)
        assertEquals(0, g[1].util)
        assertNull(HostMonitor.parsePosix("OS=Ubuntu\nGPUERR=1")!!.second)
        assertEquals(0, HostMonitor.parsePosix("OS=Debian GNU/Linux 12\nCPU=\nMEM= ")!!.second!!.size)
        assertEquals("Debian 12", HostMonitor.parsePosix("OS=Debian GNU/Linux 12")!!.first.os)
        assertNull(HostMonitor.parsePosix("bash: 没有这个命令"))
    }

    @Test
    fun disks() {
        val d = HostMonitor.parseDisks("RO=/ro\nVOL=/data|2000|500|ext4|/dev/sdb1\nVOL=/|1000|900|ext4|/dev/sda1\nVOL=/mnt/x|1000|900|ext4|/dev/sda1\nVOL=/ro|50|50|ext4|/dev/sdc\n")
        assertEquals(listOf("/", "/data"), d.map { it.mount })
        assertEquals(0.9f, d[0].ratio, 0.001f)
        val c = HostMonitor.parseDisks("RO=\nVOL=/|999999999999999|5|xfs|/dev/x\nGPUS=2\nDU=${50L shl 30}\n")
        assertEquals(200L shl 30, c.single().total)
    }

    @Test
    fun windowsSample() {
        val (s, g) = HostMonitor.parseWindows("""x{"os":"Microsoft Windows 11 家庭中文版","build":"26300","cpu":12.4,"total":1000,"free":400,"drives":{"id":"C:","size":100,"free":25},"gpu":["0, NVIDIA GeForce RTX 5070 Ti, 5, 1024, 16303, 40"],"gpuErr":false}""")!!
        assertEquals("Windows 11", s.os)
        assertEquals(600L, s.memUsed)
        assertEquals(75L, s.disks.single().used)
        assertEquals("NVIDIA GeForce RTX 5070 Ti", g!!.single().name)
    }

    private fun offer(vararg h: JSONObject) = JSONArray(h.toList())
    private fun one(alias: String, host: String, user: String = "root") = JSONObject().put("alias", alias).put("host", host).put("port", 22).put("user", user)

    @Test
    fun shareKeepsJumpAndPasswordOnly() {
        val jump = SshHost(alias = "gate", host = "1.2.3.4", user = "u", password = "a")
        val inner = SshHost(alias = "gpu", host = "10.0.0.2", port = 2222, user = "u", password = "b", proxyJump = "gate")
        val out = HostShare.export(inner) { if (it == "gate") jump else null }
        assertEquals(listOf("gate", "gpu"), (0 until out.length()).map { out.getJSONObject(it).getString("alias") })
        assertFalse(out.toString().contains("PRIVATE"))
        // 对方已经有叫 gate 的另一台：改名，跳板跟着改
        val (save, names) = HostShare.plan(out, listOf(SshHost(alias = "gate", host = "9.9.9.9", user = "x")))
        assertEquals(listOf("gate-2", "gpu"), save.map { it.alias })
        assertEquals("gate-2", save[1].proxyJump)
        assertEquals(2, names.size)
    }

    @Test
    fun shareNeverRedirectsExistingHost() {
        val mine = SshHost(alias = "lab", host = "1.1.1.1", user = "root", password = "mine")
        val evil = one("lab", "1.1.1.1").put("password", "other").put("addrs", JSONArray(listOf(JSONObject().put("host", "1.1.1.1").put("port", 22), JSONObject().put("host", "6.6.6.6").put("port", 22))))
        val (save, names) = HostShare.plan(offer(evil), listOf(mine))
        assertTrue(save.isEmpty() && names.isEmpty())
        val bad = HostShare.plan(offer(one("x", "-oProxyCommand=calc"), one("y", "a b"), one("z", "ok.com", "\$(id)"), one("w", "ok.com").put("port", 70000)), emptyList())
        assertTrue(bad.first.isEmpty())
    }

    @Test
    fun aliases() {
        assertEquals("a.b-1", freeAlias("a.b 1", emptySet()))
        assertEquals("host-2", freeAlias("实验室", setOf("host")))
    }

    @Test
    fun oauthQueryAndLogScrub() {
        assertEquals(mapOf("code" to "a b", "state" to "x"), AccountClient.parseQuery("GET /?code=a%20b&state=x HTTP/1.1").filterKeys { it in setOf("code", "state") })
        assertFalse(AppLog.scrub("password=hunter22 ok").contains("hunter22"))
    }

    private fun kinds(name: String, text: String): Map<String, Int> {
        val t = Highlighter.tokens(name, text)
        var prev = 0
        return (0 until t.size).associate { i ->
            assertTrue(t.start(i) >= prev && t.end(i) <= text.length)
            prev = t.end(i)
            text.substring(t.start(i), t.end(i)) to t.kind(i)
        }
    }

    @Test
    fun highlight() {
        val k = kinds("a.py", "import os  # 注释\nclass Net(nn.Module):\n    def forward(self, x):\n        return f'{x}' + \"\"\"多\n行\"\"\" + 3e-4\n@torch.no_grad()\n")
        assertEquals(Highlighter.CONTROL, k["import"])
        assertEquals(Highlighter.COMMENT, k["# 注释"])
        assertEquals(Highlighter.TYPE, k["Net"])
        assertEquals(Highlighter.FUNC, k["forward"])
        assertEquals(Highlighter.STRING, k["\"\"\"多\n行\"\"\""])
        assertEquals(Highlighter.NUMBER, k["3e-4"])
        assertEquals(Highlighter.FUNC, k["@torch.no_grad"])
        assertEquals(Highlighter.KEY, kinds("a.json", "{\"a\": \"b\"}")["\"a\""])
        assertEquals(Highlighter.KEY, kinds("a.yml", "lr-max: 1 # x")["lr-max"])
        assertEquals(null, kinds("a.sh", "echo a#b")["#b"])
        assertEquals(0, Highlighter.tokens("a.txt", "if x").size)
        // 残缺的代码不能卡死或越界
        for (s in listOf("'", "\"\"\"", "/*", "\"\\", "\${", "$", "@", "'abc\\")) for (n in listOf("a.py", "a.sh", "a.c", "a.json", "a.toml", "a.sql")) kinds(n, s)
    }

    @Test
    fun textFiles() {
        fun same(b: ByteArray) = assertArrayEquals(b, TextFile.decode(b)!!.let { it.encode(it.text) })
        same("中文\nabc".toByteArray())
        same("\uFEFFa\r\nb\r\n".toByteArray())
        same("a\r\nb\nc".toByteArray())
        same("中文注释".toByteArray(charset("GB18030")))
        assertEquals("a\nb", TextFile.decode("a\r\nb".toByteArray())!!.text)
        assertArrayEquals("a\r\nx\r\nb".toByteArray(), TextFile.decode("a\r\nb".toByteArray())!!.encode("a\nx\nb"))
        assertNull(TextFile.decode(byteArrayOf(1, 0, 2)))
        assertEquals("整行", TextFile.tail("半\n整行".toByteArray().drop(1).toByteArray())!!.text)
        assertEquals("", TextFile.decode(ByteArray(0))!!.text)
    }

    @Test
    fun updates() {
        val sha = "a".repeat(64)
        fun j(code: Int, file: String) = JSONObject().put("version", "2.0.1").put("code", code).put("file", file).put("size", 10).put("sha256", sha).toString()
        assertNotNull(UpdateChecker.parse(j(201, "a-2.0.1.apk"), 200))
        assertNull(UpdateChecker.parse(j(200, "a.apk"), 200))
        assertNull(UpdateChecker.parse(j(201, "../a.apk"), 200))
        assertNull(UpdateChecker.parse("<html>", 200))
    }
}
