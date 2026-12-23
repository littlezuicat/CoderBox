package cn.zuicat.majing.core

import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.data.repository.HostRepository
import cn.zuicat.majing.majingApp
import com.jcraft.jsch.HostKey
import com.jcraft.jsch.HostKeyRepository
import com.jcraft.jsch.UserInfo
import java.io.File
import java.security.MessageDigest
import java.util.Base64

/** SSH 要从外面拿的东西。单独列出来，离线测试时好换掉。 */
interface SshEnv {
    fun host(alias: String): SshHost?
    fun keyPair(): Pair<String, String>
    fun token(): String?
    fun dir(): File
}

object AndroidSshEnv : SshEnv {
    override fun host(alias: String) = HostRepository.getByAlias(alias)
    override fun keyPair() = DeviceIdentity.ensureUniversalSshKey()
    override fun token() = AccountClient.loadToken()
    override fun dir() = File(majingApp.filesDir, "majing").apply { mkdirs() }
}

/** 主机公钥：第一次连记下来，以后变了就拦住（可能被冒充，也可能重装过系统），用户点了信任才换。 */
class KnownHosts(private val file: File) {
    private val map = linkedMapOf<String, Pair<String, String>>()

    init {
        runCatching {
            if (file.isFile) file.readLines().forEach { ln ->
                val p = ln.split(' ')
                if (p.size == 3) map[p[0]] = p[1] to p[2]
            }
        }
    }

    @Synchronized
    fun get(id: String): Pair<String, String>? = map[id]

    @Synchronized
    fun put(id: String, type: String, key: String) {
        if (map[id] == type to key) return
        map[id] = type to key
        save()
    }

    @Synchronized
    fun forget(ids: Collection<String>) {
        if (ids.count { map.remove(it) != null } > 0) save()
    }

    private fun save() {
        val tmp = File(file.parentFile, file.name + ".tmp")
        tmp.writeText(map.entries.joinToString("") { (k, v) -> "$k ${v.first} ${v.second}\n" })
        if (!tmp.renameTo(file)) file.writeText(tmp.readText())
    }

    /** 一条连接用一个，[changed] 说明这次是不是因为公钥变了才没连上。 */
    inner class Checker(private val id: String) : HostKeyRepository {
        var changed = false
            private set

        override fun check(host: String?, key: ByteArray): Int {
            val known = get(id) ?: return HostKeyRepository.NOT_INCLUDED
            if (known.second == Base64.getEncoder().encodeToString(key)) return HostKeyRepository.OK
            changed = true
            return HostKeyRepository.CHANGED
        }

        override fun add(hostkey: HostKey, ui: UserInfo?) = put(id, hostkey.type, hostkey.key)
        override fun remove(host: String?, type: String?) = Unit
        override fun remove(host: String?, type: String?, key: ByteArray?) = Unit
        override fun getKnownHostsRepositoryID() = "majing"
        override fun getHostKey(): Array<HostKey> = getHostKey(id, null)
        override fun getHostKey(host: String?, type: String?): Array<HostKey> {
            val k = get(id) ?: return emptyArray()
            if (type != null && type != k.first) return emptyArray()
            return arrayOf(HostKey(id, Base64.getDecoder().decode(k.second)))
        }
    }
}

/** 哪些主机已经配好这台手机的密钥。值："ok" 能用密钥登录；"no" 写进去也登不上，以后只用密码，不再反复试。 */
class KeyReady(private val file: File) {
    private val map = linkedMapOf<String, String>()

    init {
        runCatching {
            if (file.isFile) file.readLines().forEach { ln -> ln.split(' ').let { if (it.size == 2) map[it[0]] = it[1] } }
        }
    }

    fun id(h: SshHost, pub: String): String {
        val raw = listOf(h.user, h.allAddresses.joinToString(","), h.proxyJump, h.password, pub.split(' ').getOrElse(1) { "" }).joinToString("\u0000")
        return MessageDigest.getInstance("SHA-256").digest(raw.toByteArray()).take(12).joinToString("") { "%02x".format(it) }
    }

    @Synchronized
    fun get(id: String): String? = map[id]

    @Synchronized
    fun set(id: String, value: String) {
        if (map[id] == value) return
        map[id] = value
        while (map.size > 500) map.remove(map.keys.first())
        runCatching { file.writeText(map.entries.joinToString("") { "${it.key} ${it.value}\n" }) }
    }
}
