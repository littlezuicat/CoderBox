package cn.zuicat.majing.data.model

import kotlinx.serialization.Serializable

@Serializable
data class SshHost(
    val alias: String,
    val host: String,
    val port: Int = 22,
    val user: String = "root",
    val password: String = "",
    val extraAddrs: List<String> = emptyList(),
    val proxyJump: String = "",
    val note: String = "",
    val isShare: Boolean = false,
    val shareCode: String = "",
    val useCommonKey: Boolean = false,
    val pinned: Boolean = false,        // 手机上不能改，只是原样带回去，别把电脑上的置顶弄丢
    val pinnedAt: Long = 0L,
    val updatedAt: Long = System.currentTimeMillis() / 1000L,
) {
    val title: String get() = note.ifBlank { alias }
    val allAddresses: List<String>
        get() = buildList {
            if (host.isNotBlank()) add(if (port == 22) host else "$host:$port")
            extraAddrs.filter { it.isNotBlank() }.forEach { if (it !in this) add(it) }
        }
}

data class GpuCard(
    val index: Int,
    val name: String,
    val util: Int,
    val memUsedMb: Int,
    val memTotalMb: Int,
    val temp: Int,
) {
    val memRatio: Float get() = if (memTotalMb > 0) (memUsedMb.toFloat() / memTotalMb).coerceIn(0f, 1f) else 0f
}

data class DiskInfo(val mount: String, val used: Long, val total: Long) {
    val ratio: Float get() = if (total > 0) (used.toFloat() / total).coerceIn(0f, 1f) else 0f
}

data class HostStats(
    val os: String = "",
    val cpuPct: Int = 0,
    val memUsed: Long = 0L,
    val memTotal: Long = 0L,
    val disks: List<DiskInfo> = emptyList(),
    val gpus: List<GpuCard> = emptyList(),
) {
    val memRatio: Float get() = if (memTotal > 0) (memUsed.toFloat() / memTotal).coerceIn(0f, 1f) else 0f
}

/** online 为 null：还没连过。hostKeyChanged：主机公钥和上次记下的不一样，要用户确认才继续。 */
data class HostState(
    val online: Boolean? = null,
    val checking: Boolean = false,
    val error: String = "",
    val hostKeyChanged: Boolean = false,
    val stats: HostStats? = null,
)

data class SftpEntry(
    val name: String,
    val path: String,
    val isDir: Boolean,
    val size: Long,
    val mtimeSec: Long,
    val permissions: String,
    val isSymlink: Boolean = false,
)

data class Account(
    val bound: Boolean = false,
    val offline: Boolean = false,
    val expired: Boolean = false,
    val username: String = "",
    val avatar: String = "",
    val bio: String = "",
    val hasPassword: Boolean = false,
    val needOld: Boolean = false,
    val links: Map<String, String> = emptyMap(),
)
