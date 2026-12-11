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
