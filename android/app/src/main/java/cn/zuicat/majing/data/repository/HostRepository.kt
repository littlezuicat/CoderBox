package cn.zuicat.majing.data.repository

import cn.zuicat.majing.BuildConfig
import cn.zuicat.majing.core.AccountClient
import cn.zuicat.majing.core.DeviceIdentity
import cn.zuicat.majing.core.HostSyncCrypto
import cn.zuicat.majing.core.KeystoreCrypto
import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.majingApp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.Base64

@Serializable
internal data class LocalHostsStore(
    val hosts: List<SshHost> = emptyList(),
    val deleted: Map<String, Long> = emptyMap(),
    val keyUpdatedAt: Long = 0L,
) {
    fun nextRevision(alias: String, now: Long): Long {
        val updatedAt = hosts.firstOrNull { it.alias == alias }?.updatedAt ?: 0
        val deletedAt = deleted[alias] ?: 0
        return maxOf(now, maxOf(updatedAt, deletedAt) + 1)
    }
}

internal fun isHostDeleted(host: SshHost, deletedAt: Long?): Boolean =
    deletedAt != null && deletedAt > 0 && deletedAt >= host.updatedAt

data class HostSyncStatus(
    val accountLoggedIn: Boolean = false,
    val enabled: Boolean = false,
    val user: String = "",
    val lastOk: Long = 0L,
)

/**
 * Local encrypted SSH hosts repository + Option B end-to-end encrypted cloud sync
 * (reusing `/toolbox/api/vault` with schema `majing-hosts-v1`, 100% compatible with PC `hostsync.py`).
 */
object HostRepository {
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }
    private val JSON_MEDIA = "application/json; charset=utf-8".toMediaType()

    private fun dataDir(): File = File(majingApp.filesDir, "majing").apply { mkdirs() }
    private fun hostsFile(): File = File(dataDir(), "hosts.bin")
    private fun syncStateFile(): File = File(dataDir(), "hostsync.bin")

    private val _hosts = MutableStateFlow<List<SshHost>>(emptyList())
    val hosts: StateFlow<List<SshHost>> = _hosts.asStateFlow()

    private var store: LocalHostsStore = LocalHostsStore()

    @Synchronized
    fun ensureLoaded() {
        val raw = KeystoreCrypto.readProtected(hostsFile())
        if (raw != null) {
            runCatching {
                store = json.decodeFromString<LocalHostsStore>(raw.toString(Charsets.UTF_8))
                _hosts.value = store.hosts
            }
        }
    }

    @Synchronized
    private fun persist() {
        val text = json.encodeToString(store)
        KeystoreCrypto.writeProtected(hostsFile(), text.toByteArray(Charsets.UTF_8))
        _hosts.value = store.hosts
    }

    @Synchronized
    fun getAll(): List<SshHost> {
        if (store.hosts.isEmpty() && hostsFile().isFile) ensureLoaded()
        return store.hosts
    }

    @Synchronized
    fun getByAlias(alias: String): SshHost? = getAll().find { it.alias == alias }

    @Synchronized
    fun saveHost(host: SshHost, oldAlias: String? = null) {
        ensureLoaded()
        val now = System.currentTimeMillis() / 1000L
        val updated = host.copy(updatedAt = store.nextRevision(host.alias, now))
        val list = store.hosts.toMutableList()
        val del = store.deleted.toMutableMap()
        if (!oldAlias.isNullOrBlank() && oldAlias != host.alias) {
            list.removeAll { it.alias == oldAlias }
            del[oldAlias] = store.nextRevision(oldAlias, now)
        }
        del.remove(host.alias)
        val idx = list.indexOfFirst { it.alias == host.alias }
        if (idx >= 0) list[idx] = updated else list.add(updated)
        store = store.copy(hosts = list, deleted = del)
        persist()
    }

    @Synchronized
    fun deleteHost(alias: String) {
        ensureLoaded()
        val now = System.currentTimeMillis() / 1000L
        val list = store.hosts.filterNot { it.alias == alias }
        val del = store.deleted + (alias to store.nextRevision(alias, now))
        store = store.copy(hosts = list, deleted = del)
        persist()
    }

    // ---------------- End-to-End Encrypted Cloud Sync (Option B) ----------------

    private data class SyncState(
        val key: ByteArray,
        val wrap: JSONObject,
        val rev: Int,
        val user: String,
        val lastOk: Long,
    )

    private fun loadSyncState(): SyncState? {
        val raw = KeystoreCrypto.readProtected(syncStateFile()) ?: return null
        return runCatching {
            val j = JSONObject(raw.toString(Charsets.UTF_8))
            SyncState(
                key = Base64.getDecoder().decode(j.getString("k")),
                wrap = j.getJSONObject("wrap"),
                rev = j.optInt("rev", 0),
                user = j.optString("user", ""),
                lastOk = j.optLong("last_ok", 0L),
            )
        }.getOrNull()
    }

    private fun saveSyncState(st: SyncState) {
        val j = JSONObject()
            .put("k", Base64.getEncoder().encodeToString(st.key))
            .put("wrap", st.wrap)
            .put("rev", st.rev)
            .put("user", st.user)
            .put("last_ok", st.lastOk)
        KeystoreCrypto.writeProtected(syncStateFile(), j.toString().toByteArray(Charsets.UTF_8))
    }

    fun syncStatus(): HostSyncStatus {
        val st = loadSyncState()
        return HostSyncStatus(
            accountLoggedIn = !AccountClient.loadToken().isNullOrBlank(),
            enabled = st != null,
            user = st?.user.orEmpty(),
            lastOk = st?.lastOk ?: 0L,
        )
    }

    fun disableSync() {
        runCatching { syncStateFile().delete() }
    }

    private fun httpSync(method: String, body: JSONObject? = null): Pair<Int, JSONObject> {
        val tok = AccountClient.loadToken() ?: throw IllegalStateException("请先登录码境账号")
        val reqBuilder = Request.Builder()
            .url(HostSyncCrypto.SYNC_URL)
            .header("Authorization", "Bearer $tok")
            .header("User-Agent", "MajingToolbox-Android/${BuildConfig.VERSION_NAME}")
            .header("Accept", "application/json")
        when (method) {
            "GET" -> reqBuilder.get()
            "DELETE" -> reqBuilder.delete()
            else -> reqBuilder.method(method, (body ?: JSONObject()).toString().toRequestBody(JSON_MEDIA))
        }
        majingApp.okhttpClient.newCall(reqBuilder.build()).execute().use { resp ->
            val j = runCatching { JSONObject(resp.body?.string().orEmpty()) }.getOrDefault(JSONObject())
            if (resp.code == 401) throw IllegalStateException("码境账号登录已失效，请重新登录")
            if (resp.code != 409 && !resp.isSuccessful) {
                throw IllegalStateException(j.optString("error").ifBlank { "同步服务器出错 (${resp.code})" })
            }
            return resp.code to j
        }
    }

    suspend fun probeRemote(): Result<Boolean> = withContext(Dispatchers.IO) {
        runCatching {
            val (_, j) = httpSync("GET")
            j.optBoolean("exists", false)
        }
    }

    suspend fun enableSync(password: String): Result<String> = withContext(Dispatchers.IO) {
        runCatching {
            require(password.length >= 4) { "同步口令至少 4 位" }
            ensureLoaded()
            val (_, remote) = httpSync("GET")
            val user = remote.optString("user", "")
            val exists = remote.optBoolean("exists", false)
            if (exists) {
                val wrap = remote.getJSONObject("wrap")
                val syncKey = HostSyncCrypto.openWrap(password, wrap)
                val rev = remote.optInt("rev", 0)
                val remoteJson = JSONObject(HostSyncCrypto.unsealBlob(syncKey, remote.getJSONObject("blob")))
                val merged = mergeWithRemote(remoteJson)
                val st = SyncState(syncKey, wrap, rev, user, System.currentTimeMillis() / 1000L)
                saveSyncState(st)
                if (merged.localChanged || merged.shouldPush) {
                    pushOrMerge(st)
                }
                "已连接云端并完成主机合并同步（共 ${store.hosts.size} 台主机）"
            } else {
                val syncKey = HostSyncCrypto.randomKey32()
                val wrap = HostSyncCrypto.makeWrap(password, syncKey)
                val st = SyncState(syncKey, wrap, 0, user, 0L)
                pushOrMerge(st)
                "已开启端到端加密同步并上传（共 ${store.hosts.size} 台主机）"
            }
        }
    }

    suspend fun syncNow(): Result<String> = withContext(Dispatchers.IO) {
        runCatching {
            ensureLoaded()
            val st = loadSyncState() ?: throw IllegalStateException("尚未开启主机云同步")
            pushOrMerge(st)
            "同步完成，当前共 ${store.hosts.size} 台主机"
        }
    }

    private fun pushOrMerge(initialState: SyncState) {
        var st = initialState
        repeat(4) {
            val (_, remote) = httpSync("GET")
            val exists = remote.optBoolean("exists", false)
            val remoteRev = if (exists) remote.optInt("rev", 0) else 0
            if (exists) {
                val remoteJson = JSONObject(HostSyncCrypto.unsealBlob(st.key, remote.getJSONObject("blob")))
                mergeWithRemote(remoteJson)
            }
            val payloadStr = buildSnapshotJson().toString()
            val blob = HostSyncCrypto.sealBlob(st.key, payloadStr)
            val body = JSONObject()
                .put("base_rev", remoteRev)
                .put("wrap", st.wrap)
                .put("blob", blob)
            val (code, resp) = httpSync("PUT", body)
            if (code == 409) {
                st = st.copy(rev = resp.optInt("rev", remoteRev))
                return@repeat
            }
            val newRev = resp.optInt("rev", remoteRev + 1)
            val updated = st.copy(
                rev = newRev,
                user = resp.optString("user", st.user),
                lastOk = System.currentTimeMillis() / 1000L,
            )
            saveSyncState(updated)
            return
        }
        throw IllegalStateException("同步冲突过多，请稍后重试")
    }

    @Synchronized
    private fun buildSnapshotJson(): JSONObject {
        val (privPem, pubLine) = DeviceIdentity.ensureUniversalSshKey()
        val hostsArr = JSONArray()
        for (h in store.hosts) {
            hostsArr.put(
                JSONObject()
                    .put("alias", h.alias)
                    .put("host", h.host)
                    .put("port", h.port)
                    .put("user", h.user)
                    .put("password", h.password)
                    .put("extra_addrs", JSONArray(h.extraAddrs))
                    .put("proxy_jump", h.proxyJump)
                    .put("note", h.note)
                    .put("is_share", h.isShare)
                    .put("share_code", h.shareCode)
                    .put("updated_at", h.updatedAt)
            )
        }
        val delObj = JSONObject()
        store.deleted.forEach { (k, v) -> delObj.put(k, v) }
        val keyObj = JSONObject()
            .put("private_pem", privPem)
            .put("public_ssh", pubLine)
            .put("updated_at", store.keyUpdatedAt)
        return JSONObject()
            .put("schema", HostSyncCrypto.SCHEMA_HOSTS_V1)
            .put("hosts", hostsArr)
            .put("deleted", delObj)
            .put("ssh_key", keyObj)
    }

    private data class MergeOutcome(val localChanged: Boolean, val shouldPush: Boolean)

    @Synchronized
    private fun mergeWithRemote(remote: JSONObject): MergeOutcome {
        // If remote was an older deprecated vault snapshot without `schema == majing-hosts-v1`, treat remote hosts as empty and overwrite with hosts schema
        if (remote.optString("schema") != HostSyncCrypto.SCHEMA_HOSTS_V1) {
            return MergeOutcome(localChanged = false, shouldPush = true)
        }
        val localMap = store.hosts.associateBy { it.alias }.toMutableMap()
        val delMap = store.deleted.toMutableMap()

        val remoteDel = remote.optJSONObject("deleted")
        if (remoteDel != null) {
            val keys = remoteDel.keys()
            while (keys.hasNext()) {
                val k = keys.next()
                val ts = remoteDel.optLong(k, 0L)
                if (ts > (delMap[k] ?: 0L)) delMap[k] = ts
            }
        }

        val remoteHostsArr = remote.optJSONArray("hosts") ?: JSONArray()
        var changed = false
        for (i in 0 until remoteHostsArr.length()) {
            val o = remoteHostsArr.optJSONObject(i) ?: continue
            val alias = o.optString("alias").trim()
            if (alias.isBlank()) continue
            val extrasArr = o.optJSONArray("extra_addrs")
            val extras = buildList {
                if (extrasArr != null) {
                    for (j in 0 until extrasArr.length()) {
                        val s = extrasArr.optString(j).trim()
                        if (s.isNotBlank()) add(s)
                    }
                }
            }
            val rh = SshHost(
                alias = alias,
                host = o.optString("host"),
                port = o.optInt("port", 22),
                user = o.optString("user", "root").ifBlank { "root" },
                password = o.optString("password", ""),
                extraAddrs = extras,
                proxyJump = o.optString("proxy_jump", ""),
                note = o.optString("note", ""),
                isShare = o.optBoolean("is_share", false),
                shareCode = o.optString("share_code", ""),
                updatedAt = o.optLong("updated_at", 0L),
            )
            if (isHostDeleted(rh, delMap[alias])) continue
            val lh = localMap[alias]
            if (lh == null || rh.updatedAt > lh.updatedAt) {
                localMap[alias] = rh
                changed = true
            }
        }

        // Older clients can save and delete within the same timestamp second.
        val iter = localMap.entries.iterator()
        while (iter.hasNext()) {
            val (alias, h) = iter.next()
            if (isHostDeleted(h, delMap[alias])) {
                iter.remove()
                changed = true
            }
        }

        // Sync universal Ed25519 SSH key (prefer newer updated_at; if local has never been synced and remote has one, import PC's universal key!)
        var keyTs = store.keyUpdatedAt
        val rKey = remote.optJSONObject("ssh_key")
        if (rKey != null) {
            val rPriv = rKey.optString("private_pem", "")
            val rPub = rKey.optString("public_ssh", "")
            val rTs = rKey.optLong("updated_at", 0L)
            if (rPriv.isNotBlank() && (keyTs == 0L || rTs > keyTs)) {
                DeviceIdentity.importUniversalSshKey(rPriv, rPub)
                keyTs = if (rTs > 0L) rTs else System.currentTimeMillis() / 1000L
                changed = true
            }
        }

        store = LocalHostsStore(
            hosts = localMap.values.sortedBy { it.alias.lowercase() },
            deleted = delMap,
            keyUpdatedAt = keyTs,
        )
        persist()
        return MergeOutcome(localChanged = changed, shouldPush = true)
    }
}
