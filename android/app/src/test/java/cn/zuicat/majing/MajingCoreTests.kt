package cn.zuicat.majing

import cn.zuicat.majing.core.AutoHostSyncState
import cn.zuicat.majing.core.DeviceIdentity
import cn.zuicat.majing.core.HostSyncCrypto
import cn.zuicat.majing.core.SshManager
import cn.zuicat.majing.core.exchangeAutoHostVault
import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.data.repository.LocalHostsStore
import cn.zuicat.majing.data.repository.isHostDeleted
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MajingCoreTests {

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
