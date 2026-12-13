package cn.zuicat.majing.core

import org.json.JSONObject

internal data class HostVaultState(
    val key: ByteArray,
    val wrap: JSONObject,
    val rev: Int,
    val user: String,
    val lastOk: Long,
)

internal fun exchangeHostVault(
    state: HostVaultState,
    firstSnapshot: JSONObject,
    allowCreate: Boolean,
    fetchSnapshot: () -> JSONObject,
    mergeSnapshot: (JSONObject) -> Unit,
    buildSnapshot: () -> JSONObject,
    upload: (JSONObject) -> Pair<Int, JSONObject>,
): HostVaultState {
    var snapshot = firstSnapshot
    var owner = state.user
    repeat(4) { attempt ->
        if (attempt > 0) snapshot = fetchSnapshot()
        val snapshotOwner = snapshot.optString("user", "")
        check(owner.isEmpty() || snapshotOwner.isEmpty() || owner == snapshotOwner) {
            "本机的同步配置属于另一码境账号，请关闭后重新开启"
        }
        if (owner.isEmpty()) owner = snapshotOwner

        val exists = snapshot.optBoolean("exists", false)
        check(exists || (allowCreate && attempt == 0)) {
            "当前账号没有云端主机快照，请关闭后重新开启同步"
        }
        val rev = if (exists) snapshot.getInt("rev") else 0
        val wrap = if (exists) snapshot.getJSONObject("wrap") else state.wrap
        if (exists) {
            val remote = HostSyncCrypto.unsealBlob(state.key, snapshot.getJSONObject("blob"))
            mergeSnapshot(JSONObject(remote))
        }
        val request = JSONObject()
            .put("base_rev", rev)
            .put("wrap", wrap)
            .put("blob", HostSyncCrypto.sealBlob(state.key, buildSnapshot().toString()))
        val (code, response) = upload(request)
        if (code == 409) return@repeat
        return state.copy(
            wrap = wrap,
            rev = response.optInt("rev", rev + 1),
            user = response.optString("user").ifBlank { owner },
            lastOk = System.currentTimeMillis() / 1000L,
        )
    }
    error("同步冲突过多，请稍后重试")
}

internal data class AutoHostSyncState(
    val user: String = "",
    val rev: Int = 0,
    val hash: String = "",
    val lastOk: Long = 0L,
)

internal data class AutoHostSyncOutcome(
    val state: AutoHostSyncState,
    val remoteChanged: Boolean,
    val uploaded: Boolean,
)

/**
 * Passphrase-free automatic host sync exchange (`?ns=hosts`), 100% aligned with PC `hostsync.py`:
 * - Server derives per-account 32-byte AES-256-GCM key (`sync_key`), stores ciphertext only.
 * - Pulls and merges when remote revision changed; skips PUT when canonical snapshot hash matches remote.
 * - Retries up to 4 times on 409 Conflict.
 */
internal fun exchangeAutoHostVault(
    state: AutoHostSyncState,
    fetchSnapshot: () -> JSONObject,
    mergeSnapshot: (JSONObject) -> Boolean,
    buildSnapshot: () -> JSONObject,
    canonicalHash: (JSONObject) -> String,
    upload: (JSONObject) -> Pair<Int, JSONObject>,
): AutoHostSyncOutcome {
    var curState = state
    var remoteChanged = false
    repeat(4) {
        val snapshot = fetchSnapshot()
        val user = snapshot.optString("user", "")
        val syncKeyB64 = snapshot.optString("sync_key", "")
        check(syncKeyB64.isNotBlank()) { "同步服务器未下发同步密钥" }
        val syncKey = HostSyncCrypto.decodeSyncKey(syncKeyB64)
        val exists = snapshot.optBoolean("exists", false)
        val rev = if (exists) snapshot.optInt("rev", 0) else 0

        if (curState.user.isNotEmpty() && user.isNotEmpty() && curState.user != user) {
            curState = AutoHostSyncState()
        }

        var remoteHash = ""
        if (exists) {
            val remoteObj = JSONObject(HostSyncCrypto.unsealBlob(syncKey, snapshot.getJSONObject("blob")))
            remoteHash = canonicalHash(remoteObj)
            if (rev != curState.rev || curState.user != user) {
                if (mergeSnapshot(remoteObj)) {
                    remoteChanged = true
                }
            }
        }

        val localSnap = buildSnapshot()
        val localHash = canonicalHash(localSnap)
        val now = System.currentTimeMillis() / 1000L

        if (!exists || localHash != remoteHash) {
            val request = JSONObject()
                .put("base_rev", rev)
                .put("blob", HostSyncCrypto.sealBlob(syncKey, localSnap.toString()))
            val (code, response) = upload(request)
            if (code == 409) {
                // 409 说明远端已升至新版本且尚未合并，不要提前推进 curState.rev，下一轮强制拉取并合并最新版本
                curState = curState.copy(rev = -1)
                return@repeat
            }
            val newRev = response.optInt("rev", rev + 1)
            val newState = AutoHostSyncState(
                user = response.optString("user").ifBlank { user },
                rev = newRev,
                hash = localHash,
                lastOk = now,
            )
            return AutoHostSyncOutcome(newState, remoteChanged = remoteChanged, uploaded = true)
        }

        val newState = AutoHostSyncState(
            user = user.ifBlank { curState.user },
            rev = rev,
            hash = localHash,
            lastOk = now,
        )
        return AutoHostSyncOutcome(newState, remoteChanged = remoteChanged, uploaded = false)
    }
    error("同步冲突过多，稍后自动重试")
}
