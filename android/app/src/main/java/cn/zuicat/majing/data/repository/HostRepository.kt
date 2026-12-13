package cn.zuicat.majing.data.repository

import cn.zuicat.majing.BuildConfig
import cn.zuicat.majing.core.AccountClient
import cn.zuicat.majing.core.AutoHostSyncState
import cn.zuicat.majing.core.DeviceIdentity
import cn.zuicat.majing.core.HostSyncCrypto
import cn.zuicat.majing.core.KeystoreCrypto
import cn.zuicat.majing.core.exchangeAutoHostVault
import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.majingApp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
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
import java.security.MessageDigest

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
    val busy: Boolean = false,
    val user: String = "",
    val lastOk: Long = 0L,
    val count: Int = 0,
    val error: String = "",
)

/**
 * Local encrypted SSH hosts repository + passphrase-free automatic 3-way cloud sync
 * (Windows / macOS / Android via `/toolbox/api/vault?ns=hosts`, schema `majing-hosts-v1`).
 */
object HostRepository {
    private const val POLL_INTERVAL_MS = 45_000L
    private const val DEBOUNCE_MS = 1_500L

    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }
    private val JSON_MEDIA = "application/json; charset=utf-8".toMediaType()
    private val syncMutex = Mutex()
    private val syncScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    private var debounceJob: Job? = null
    private var pollJob: Job? = null

    private fun dataDir(): File = File(majingApp.filesDir, "majing").apply { mkdirs() }
    private fun hostsFile(): File = File(dataDir(), "hosts.bin")
    private fun autoSyncStateFile(): File = File(dataDir(), "hostsync_auto.json")
    private fun legacySyncStateFile(): File = File(dataDir(), "hostsync.bin")

    private val _hosts = MutableStateFlow<List<SshHost>>(emptyList())
    val hosts: StateFlow<List<SshHost>> = _hosts.asStateFlow()

    private val _syncStatus = MutableStateFlow(HostSyncStatus())
    val syncStatusFlow: StateFlow<HostSyncStatus> = _syncStatus.asStateFlow()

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
        refreshStatusSnapshot()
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
        scheduleAutoSync()
    }

    @Synchronized
    fun deleteHost(alias: String) {
        ensureLoaded()
        val now = System.currentTimeMillis() / 1000L
        val list = store.hosts.filterNot { it.alias == alias }
        val del = store.deleted + (alias to store.nextRevision(alias, now))
        store = store.copy(hosts = list, deleted = del)
        persist()
        scheduleAutoSync()
    }

    // ---------------- Passphrase-Free Automatic Cloud Sync ----------------

    private fun loadAutoState(): AutoHostSyncState {
        return runCatching {
            val f = autoSyncStateFile()
            if (!f.isFile) return AutoHostSyncState()
            val j = JSONObject(f.readText(Charsets.UTF_8))
            AutoHostSyncState(
                user = j.optString("user", ""),
                rev = j.optInt("rev", 0),
                hash = j.optString("hash", ""),
                lastOk = j.optLong("last_ok", 0L),
            )
        }.getOrDefault(AutoHostSyncState())
    }

    private fun saveAutoState(st: AutoHostSyncState) {
        val j = JSONObject()
            .put("user", st.user)
            .put("rev", st.rev)
            .put("hash", st.hash)
            .put("last_ok", st.lastOk)
        val f = autoSyncStateFile()
        val tmp = File(f.parentFile, f.name + ".tmp")
        tmp.writeText(j.toString(), Charsets.UTF_8)
        tmp.renameTo(f)
    }

    private fun refreshStatusSnapshot(busy: Boolean? = null, error: String? = null) {
        val logged = !AccountClient.loadToken().isNullOrBlank()
        val st = if (logged) loadAutoState() else AutoHostSyncState()
        val prev = _syncStatus.value
        _syncStatus.value = HostSyncStatus(
            accountLoggedIn = logged,
            enabled = logged,
            busy = busy ?: prev.busy,
            user = st.user,
            lastOk = st.lastOk,
            count = store.hosts.size,
            error = if (!logged) "" else (error ?: prev.error),
        )
    }

    fun syncStatus(): HostSyncStatus {
        refreshStatusSnapshot()
        return _syncStatus.value
    }

    fun startAutoSyncLoop() {
        synchronized(this) {
            if (pollJob?.isActive == true) return
            pollJob = syncScope.launch {
                while (isActive) {
                    if (!AccountClient.loadToken().isNullOrBlank()) {
                        syncAuto()
                    } else {
                        refreshStatusSnapshot(busy = false, error = "")
                    }
                    delay(POLL_INTERVAL_MS)
                }
            }
        }
    }

    fun scheduleAutoSync(delayMs: Long = DEBOUNCE_MS) {
        if (AccountClient.loadToken().isNullOrBlank()) return
        synchronized(this) {
            debounceJob?.cancel()
            debounceJob = syncScope.launch {
                delay(delayMs)
                syncAuto()
            }
        }
    }

    fun triggerAutoSync() {
        if (AccountClient.loadToken().isNullOrBlank()) {
            refreshStatusSnapshot(busy = false, error = "")
            return
        }
        syncScope.launch { syncAuto() }
    }

    fun clearSyncState() {
        syncScope.launch {
            syncMutex.withLock {
                runCatching { autoSyncStateFile().delete() }
                runCatching { legacySyncStateFile().delete() }
                refreshStatusSnapshot(busy = false, error = "")
            }
        }
    }

    private fun verifySession(token: String) {
        check(AccountClient.loadToken() == token) { "码境账号会话已变更" }
    }

    private fun httpAutoSync(token: String, body: JSONObject? = null): Pair<Int, JSONObject> {
        verifySession(token)
        val reqBuilder = Request.Builder()
            .url(HostSyncCrypto.SYNC_AUTO_URL)
            .header("Authorization", "Bearer $token")
            .header("User-Agent", "MajingToolbox-Android/${BuildConfig.VERSION_NAME}")
            .header("Accept", "application/json")
        if (body == null) reqBuilder.get() else reqBuilder.put(body.toString().toRequestBody(JSON_MEDIA))
        majingApp.okhttpClient.newCall(reqBuilder.build()).execute().use { resp ->
            val j = runCatching { JSONObject(resp.body?.string().orEmpty()) }.getOrNull()
            if (resp.code == 401) throw IllegalStateException("码境账号登录已失效，请重新登录")
            if (!resp.isSuccessful && (body == null || resp.code != 409)) {
                error(j?.optString("error").orEmpty().ifBlank { "同步服务器出错 (${resp.code})" })
            }
            if (body == null) check(j?.opt("exists") is Boolean) { "同步服务器未返回有效的主机快照" }
            return resp.code to (j ?: JSONObject())
        }
    }

    suspend fun syncAuto(): Result<Boolean> = withContext(Dispatchers.IO) {
        val token = AccountClient.loadToken()
        if (token.isNullOrBlank()) {
            refreshStatusSnapshot(busy = false, error = "")
            return@withContext Result.success(false)
        }
        syncMutex.withLock {
            refreshStatusSnapshot(busy = true, error = "")
            val res = runCatching {
                ensureLoaded()
                val cur = loadAutoState()
                val outcome = exchangeAutoHostVault(
                    state = cur,
                    fetchSnapshot = { httpAutoSync(token).second },
                    mergeSnapshot = {
                        verifySession(token)
                        mergeWithRemote(it)
                    },
                    buildSnapshot = ::buildSnapshotJson,
                    canonicalHash = ::canonicalSnapshotHash,
                    upload = { httpAutoSync(token, it) },
                )
                verifySession(token)
                saveAutoState(outcome.state)
                outcome.remoteChanged
            }
            refreshStatusSnapshot(
                busy = false,
                error = res.exceptionOrNull()?.message.orEmpty(),
            )
            res
        }
    }

    @Synchronized
    private fun buildSnapshotJson(): JSONObject {
        val (privPem, pubLine) = DeviceIdentity.ensureUniversalSshKey()
        val hostsArr = JSONArray()
        for (h in store.hosts.sortedBy { it.alias.lowercase() }) {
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
                    .put("use_common_key", h.useCommonKey)
                    .put("updated_at", h.updatedAt)
            )
        }
        val delObj = JSONObject()
        store.deleted.toSortedMap().forEach { (k, v) -> delObj.put(k, v) }
        val keyObj = JSONObject()
            .put("private_pem", privPem.trim())
            .put("public_ssh", pubLine.trim())
            .put("updated_at", store.keyUpdatedAt)
        return JSONObject()
            .put("schema", HostSyncCrypto.SCHEMA_HOSTS_V1)
            .put("hosts", hostsArr)
            .put("deleted", delObj)
            .put("ssh_key", keyObj)
    }

    internal fun canonicalSnapshotHash(snap: JSONObject): String {
        val hostsArr = snap.optJSONArray("hosts") ?: JSONArray()
        val hostRows = mutableListOf<Pair<String, String>>()
        for (i in 0 until hostsArr.length()) {
            val h = hostsArr.optJSONObject(i) ?: continue
            val alias = h.optString("alias", "")
            val extras = h.optJSONArray("extra_addrs")
            val extraList = buildList {
                if (extras != null) {
                    for (j in 0 until extras.length()) add(extras.optString(j, ""))
                }
            }
            val row = buildString {
                append(alias).append('\u0000')
                append(h.optString("host", "")).append('\u0000')
                append(h.optInt("port", 22)).append('\u0000')
                append(h.optString("user", "root").ifBlank { "root" }).append('\u0000')
                append(h.optString("password", "")).append('\u0000')
                append(extraList.joinToString("\u0001")).append('\u0000')
                append(h.optString("proxy_jump", "")).append('\u0000')
                append(h.optString("note", "")).append('\u0000')
                append(h.optBoolean("is_share", false)).append('\u0000')
                append(h.optString("share_code", "")).append('\u0000')
                append(h.optBoolean("use_common_key", false)).append('\u0000')
                append(h.optLong("updated_at", 0L))
            }
            hostRows.add(alias.lowercase() to row)
        }
        hostRows.sortBy { it.first }

        val delObj = snap.optJSONObject("deleted")
        val delRows = mutableListOf<Pair<String, Long>>()
        if (delObj != null) {
            val keys = delObj.keys()
            while (keys.hasNext()) {
                val k = keys.next()
                delRows.add(k to delObj.optLong(k, 0L))
            }
            delRows.sortBy { it.first }
        }

        val rk = snap.optJSONObject("ssh_key")
        val canon = buildString {
            append(snap.optString("schema", HostSyncCrypto.SCHEMA_HOSTS_V1)).append('\n')
            hostRows.forEach { append("H:").append(it.second).append('\n') }
            delRows.forEach { append("D:").append(it.first).append('=').append(it.second).append('\n') }
            append("K:")
            append(rk?.optString("private_pem", "")?.trim().orEmpty()).append('\u0000')
            append(rk?.optString("public_ssh", "")?.trim().orEmpty()).append('\u0000')
            append(rk?.optLong("updated_at", 0L) ?: 0L)
        }
        val digest = MessageDigest.getInstance("SHA-256").digest(canon.toByteArray(Charsets.UTF_8))
        return digest.joinToString("") { "%02x".format(it) }
    }

    @Synchronized
    private fun mergeWithRemote(remote: JSONObject): Boolean {
        if (remote.optString("schema") != HostSyncCrypto.SCHEMA_HOSTS_V1) {
            return false
        }
        val prevHosts = store.hosts
        val prevKeyTs = store.keyUpdatedAt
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

        var keyTs = store.keyUpdatedAt
        val rKey = remote.optJSONObject("ssh_key")
        if (rKey != null) {
            val rPriv = rKey.optString("private_pem", "").trim()
            val rPub = rKey.optString("public_ssh", "").trim()
            val rTs = rKey.optLong("updated_at", 0L)
            if (rPriv.isNotBlank() && (keyTs == 0L || rTs > keyTs)) {
                DeviceIdentity.importUniversalSshKey(rPriv, rPub)
                keyTs = if (rTs > 0L) rTs else System.currentTimeMillis() / 1000L
            }
        }

        val remoteHostsArr = remote.optJSONArray("hosts") ?: JSONArray()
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
                useCommonKey = o.optBoolean("use_common_key", false),
                updatedAt = o.optLong("updated_at", 0L),
            )
            if (isHostDeleted(rh, delMap[alias])) continue
            val lh = localMap[alias]
            if (lh == null || rh.updatedAt > lh.updatedAt) {
                localMap[alias] = rh
            }
        }

        val iter = localMap.entries.iterator()
        while (iter.hasNext()) {
            val (alias, h) = iter.next()
            if (isHostDeleted(h, delMap[alias])) {
                iter.remove()
            }
        }

        val newHosts = localMap.values.sortedBy { it.alias.lowercase() }
        store = LocalHostsStore(
            hosts = newHosts,
            deleted = delMap,
            keyUpdatedAt = keyTs,
        )
        persist()
        return newHosts != prevHosts || keyTs != prevKeyTs
    }
}
