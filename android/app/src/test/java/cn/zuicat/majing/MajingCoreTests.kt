package cn.zuicat.majing

import cn.zuicat.majing.core.AutoHostSyncState
import cn.zuicat.majing.core.DeviceIdentity
import cn.zuicat.majing.core.DevSecEngine
import cn.zuicat.majing.core.HostSyncCrypto
import cn.zuicat.majing.core.HostVaultState
import cn.zuicat.majing.core.LogProg
import cn.zuicat.majing.core.SshManager
import cn.zuicat.majing.core.exchangeAutoHostVault
import cn.zuicat.majing.core.exchangeHostVault
import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.data.repository.LocalHostsStore
import cn.zuicat.majing.data.repository.isHostDeleted
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.HexFormat

class MajingCoreTests {

    @Test
    fun testHostVaultRetryFetchesAndMergesLatestRevision() {
        val key = ByteArray(32) { it.toByte() }
        val config = HostVaultState(key, JSONObject().put("kdf", "argon2id"), 3, "alice", 0)
        fun remote(rev: Int, host: String) = JSONObject()
            .put("user", "alice")
            .put("exists", true)
            .put("rev", rev)
            .put("wrap", JSONObject().put("test_revision", rev))
            .put("blob", HostSyncCrypto.sealBlob(key, JSONObject().put("host", host).toString()))

        var fetched = 0
        val hosts = linkedSetOf("phone")
        val uploadedRevisions = mutableListOf<Int>()
        val updated = exchangeHostVault(
            state = config,
            firstSnapshot = remote(4, "desktop"),
            allowCreate = false,
            fetchSnapshot = {
                fetched++
                remote(5, "workstation")
            },
            mergeSnapshot = { hosts += it.getString("host") },
            buildSnapshot = { JSONObject().put("hosts", hosts.joinToString(",")) },
            upload = { request ->
                val rev = request.getInt("base_rev")
                uploadedRevisions.add(rev)
                assertEquals(rev, request.getJSONObject("wrap").getInt("test_revision"))
                val payload = JSONObject(HostSyncCrypto.unsealBlob(key, request.getJSONObject("blob")))
                val expected = if (rev == 4) "phone,desktop" else "phone,desktop,workstation"
                assertEquals(expected, payload.getString("hosts"))
                if (rev == 4) 409 to JSONObject() else 200 to JSONObject().put("rev", 6)
            },
        )
        assertEquals(listOf(4, 5), uploadedRevisions)
        assertEquals(1, fetched)
        assertEquals(6, updated.rev)
        assertEquals(5, updated.wrap.getInt("test_revision"))
        assertTrue(updated.lastOk > 0)
    }

    @Test
    fun testHostVaultSyncRejectsDifferentAccountAndMissingSnapshot() {
        val original = HostVaultState(ByteArray(32), JSONObject(), 7, "alice", 0)
        for (user in listOf("bob", "alice")) {
            val remote = JSONObject().put("exists", false).put("user", user)
            val failure = assertThrows(IllegalStateException::class.java) {
                exchangeHostVault(
                    state = original,
                    firstSnapshot = remote,
                    allowCreate = false,
                    fetchSnapshot = { throw AssertionError("Unexpected refresh") },
                    mergeSnapshot = { throw AssertionError("Unexpected merge") },
                    buildSnapshot = { throw AssertionError("Unexpected local export") },
                    upload = { throw AssertionError("Unexpected upload") },
                )
            }
            val expected = if (user == "bob") "属于另一码境账号" else "没有云端主机快照"
            assertTrue(failure.message.orEmpty().contains(expected))
        }
    }

    @Test
    fun testAutoHostSyncSkipsPutWhenUnchangedAndRetries409() {
        val key = ByteArray(32) { (it + 7).toByte() }
        val keyB64 = java.util.Base64.getEncoder().encodeToString(key)
        fun remote(rev: Int, hosts: String, user: String = "alice") = JSONObject()
            .put("user", user)
            .put("exists", true)
            .put("rev", rev)
            .put("sync_key", keyB64)
            .put("blob", HostSyncCrypto.sealBlob(key, JSONObject().put("hosts", hosts).toString()))

        // Case 1: pull-only when remote updated and local matches after merge -> no PUT
        val local1 = linkedSetOf("a")
        var uploads1 = 0
        val out1 = exchangeAutoHostVault(
            state = AutoHostSyncState(user = "alice", rev = 1),
            fetchSnapshot = { remote(2, "a,b") },
            mergeSnapshot = {
                val before = local1.toSet()
                local1.addAll(it.getString("hosts").split(","))
                local1 != before
            },
            buildSnapshot = { JSONObject().put("hosts", local1.sorted().joinToString(",")) },
            canonicalHash = { it.getString("hosts") },
            upload = { uploads1++; 200 to JSONObject().put("rev", 3) },
        )
        assertTrue(out1.remoteChanged)
        assertFalse(out1.uploaded)
        assertEquals(0, uploads1)
        assertEquals(2, out1.state.rev)

        // Case 2: local has extra host -> PUT gets 409 once, fetches latest rev, merges and succeeds
        val local2 = linkedSetOf("phone")
        val revsUploaded = mutableListOf<Int>()
        var fetches = 0
        val out2 = exchangeAutoHostVault(
            state = AutoHostSyncState(user = "alice", rev = 2),
            fetchSnapshot = {
                fetches++
                if (fetches == 1) remote(3, "win") else remote(4, "win,mac")
            },
            mergeSnapshot = {
                val before = local2.toSet()
                local2.addAll(it.getString("hosts").split(","))
                local2 != before
            },
            buildSnapshot = { JSONObject().put("hosts", local2.sorted().joinToString(",")) },
            canonicalHash = { it.getString("hosts") },
            upload = { req ->
                val baseRev = req.getInt("base_rev")
                revsUploaded.add(baseRev)
                if (baseRev == 3) 409 to JSONObject().put("rev", 4)
                else 200 to JSONObject().put("rev", 5).put("user", "alice")
            },
        )
        assertEquals(listOf(3, 4), revsUploaded)
        assertTrue(out2.remoteChanged)
        assertTrue(out2.uploaded)
        assertEquals(5, out2.state.rev)
        assertEquals(setOf("mac", "phone", "win"), local2)
    }

    @Test
    fun testStunBindingParsesIpv4AndIpv6() {
        val hex = HexFormat.of()
        val tx = hex.parseHex("000102030405060708090a0b")
        val ipv4 = hex.parseHex("0101000c2112a442000102030405060708090a0b0001000800010050cb007107")
        val ipv6 = hex.parseHex("010100182112a442000102030405060708090a0b00200014000221500113a9fa000102030405060708090a0a")
        assertEquals("203.0.113.7", DevSecEngine.decodeStunBinding(ipv4, ipv4.size, tx)?.hostAddress)
        assertEquals("20010db8000000000000000000000001", hex.formatHex(DevSecEngine.decodeStunBinding(ipv6, ipv6.size, tx)?.address))
        assertNull(DevSecEngine.decodeStunBinding(ipv6, ipv6.size - 1, tx))
        assertNull(DevSecEngine.decodeStunBinding(ipv6, ipv6.size, ByteArray(12)))
    }

    @Test
    fun testHostDeletionAndRecreationInTheSameSecond() {
        val host = SshHost(alias = "worker", host = "192.0.2.1", updatedAt = 100)
        val beforeDelete = LocalHostsStore(hosts = listOf(host))
        val deletion = beforeDelete.nextRevision(host.alias, now = 100)
        assertEquals(101L, deletion)
        assertTrue(isHostDeleted(host, deletion))
        assertTrue(isHostDeleted(host, host.updatedAt))
        assertFalse(isHostDeleted(host.copy(updatedAt = 0), 0L))

        val afterDelete = LocalHostsStore(deleted = mapOf(host.alias to deletion))
        val restored = host.copy(updatedAt = afterDelete.nextRevision(host.alias, now = 100))
        assertEquals(102L, restored.updatedAt)
        assertFalse(isHostDeleted(restored, deletion))
    }

    @Test
    fun testHostSyncCryptoRoundTrip() {
        val syncKey = HostSyncCrypto.randomKey32()
        val wrap = HostSyncCrypto.makeWrap("test-passphrase-2026", syncKey)
        val unwrapped = HostSyncCrypto.openWrap("test-passphrase-2026", wrap)
        assertEquals(syncKey.toList(), unwrapped.toList())

        val payload = """{"schema":"majing-hosts-v1","hosts":[{"alias":"worker","host":"192.168.1.105","port":22}]}"""
        val blob = HostSyncCrypto.sealBlob(unwrapped, payload)
        val plain = HostSyncCrypto.unsealBlob(syncKey, blob)
        assertEquals(payload, plain)
    }

    @Test
    fun testHostSyncCryptoMatchesPythonHostSyncPy() {
        // Exact vector generated by toolbox/py/majing/core/hostsync.py (Argon2id t=3, m=64MiB, p=4 + AES-256-GCM)
        val wrap = JSONObject("""{"kdf":"argon2id","t":3,"m":64,"p":4,"salt":"HyF/hWWG0CVAC784SnLmxQ==","nonce":"NbGPGpCuErIec4VV","ct":"3jW/dXU5RP5WbfLhsjzcLoRt3JIzNathDAZU/giabCvkF50WbBMqGA2RUx3LhOZd"}""")
        val blob = JSONObject("""{"v":1,"nonce":"e30u+sWiFgiBiX8N","ct":"yGbnavSzeMNSAlheBatoNTeWzy3iOYSKBTTCX5Vkx7pDnRP1qmjHcJFz5NdeB2nLzNcbmEKFun8ifrhGzmu8wAHFC/87Pq6yJX7J3LCeyX7aNmHJFXUSDOuD4kLTEVypwycF2D0NoZViPHbtqf+GB9ptmnYpHqE="}""")
        val expectedMk = ByteArray(32) { it.toByte() }
        val unwrapped = HostSyncCrypto.openWrap("MajingTestSync!2026", wrap)
        assertEquals(expectedMk.toList(), unwrapped.toList())

        val decrypted = JSONObject(HostSyncCrypto.unsealBlob(unwrapped, blob))
        assertEquals("majing-hosts-v1", decrypted.getString("schema"))
        assertEquals("lab-a100", decrypted.getJSONArray("hosts").getJSONObject(0).getString("alias"))
        assertEquals("10.0.0.8", decrypted.getJSONArray("hosts").getJSONObject(0).getString("host"))
    }

    @Test
    fun testDeviceIdFormulaMatchesPython() {
        // 32 sequential bytes 0..31 -> OpenSSH wire blob -> SHA256[:8] big-endian % 900_000_000 + 100_000_000
        // Verified directly against Python hashlib+struct: 802689601
        val wire = DeviceIdentity.buildEd25519WireBlob(ByteArray(32) { it.toByte() })
        val id = DeviceIdentity.deriveDeviceIdFromPublicBlob(wire)
        assertEquals("802689601", id)

        // Verify BouncyCastle OpenSSH Ed25519 keygen + mwiede:jsch reload & sign roundtrip
        DeviceIdentity.configureJschCrypto()
        val (privPem, pubLine) = DeviceIdentity.generateEd25519KeyPair("majing-test")
        assertTrue(privPem.contains("BEGIN OPENSSH PRIVATE KEY"))
        assertTrue(pubLine.startsWith("ssh-ed25519 "))
        val jsch = com.jcraft.jsch.JSch()
        val kp = com.jcraft.jsch.KeyPair.load(jsch, privPem.toByteArray(Charsets.UTF_8), pubLine.toByteArray(Charsets.UTF_8))
        val sig = kp.getSignature("hello-majing".toByteArray(Charsets.UTF_8))
        assertTrue(sig != null && sig.isNotEmpty())
        kp.dispose()
        val derived = DeviceIdentity.deriveDeviceIdFromPublicBlob(DeviceIdentity.publicBlobFromAuthorizedLine(pubLine))
        assertEquals(9, derived.length)
    }

    @Test
    fun testLogProgParsers() {
        // 1. BasicSR / iter ratio + eta
        val bsLog = """
            2026-12-10 10:00:00 INFO: [epoch:  1, iter:   1,000, lr:(1.000e-04,)] [eta: 1 day, 02:30:00] l_pix: 0.0234
            2026-12-10 10:05:00 INFO: [epoch:  2, iter:  50,000, lr:(1.000e-04,)] [eta: 05:00:00] l_pix: 0.0112 PSNR: 31.42 SSIM: 0.9621
        """.trimIndent()
        val a1 = LogProg.analyze("total_iter: 100000", bsLog, cmd = "python train.py -opt options/dehaze_net.yml")
        assertNotNull(a1.frac)
        assertEquals(0.5f, a1.frac!!, 0.02f)
        assertEquals("31.42", a1.metrics["PSNR"])
        assertEquals("0.9621", a1.metrics["SSIM"])
        assertEquals("dehaze_net", LogProg.guessName("python train.py -opt options/dehaze_net.yml"))

        // 2. mmcv Epoch [3][250/500]
        val mmLog = "Epoch [3][250/500] loss: 0.412"
        val a2 = LogProg.analyze("--epochs 10", mmLog, cmd = "python train.py --epochs 10")
        assertNotNull(a2.frac)
        assertTrue(a2.frac!! in 0.2f..0.3f)

        // 3. tqdm bar
        val tqLog = "Epoch 4/20: 50%|█████     | 100/200 [00:30<00:30, 3.33it/s]"
        val a3 = LogProg.analyze("", tqLog)
        assertNotNull(a3.frac)
        assertTrue(a3.frac!! in 0.15f..0.25f)
    }

    @Test
    fun testSshCommandParser() {
        val p1 = SshManager.parseSshCommand("ssh -p 22222 zuicat@ssh.zuicat.cn")
        assertNotNull(p1)
        assertEquals(false, p1!!.isShare)
        assertEquals("zuicat", p1.user)
        assertEquals("ssh.zuicat.cn", p1.host)
        assertEquals(22222, p1.port)

        val p2 = SshManager.parseSshCommand("coderland -ssh 482910374")
        assertNotNull(p2)
        assertEquals(true, p2!!.isShare)
        assertEquals("482910374", p2.shareCode)
    }
}
