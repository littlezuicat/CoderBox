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
    val updatedAt: Long = System.currentTimeMillis() / 1000L,
) {
    val allAddresses: List<String>
        get() = buildList {
            if (host.isNotBlank()) add(if (port == 22) host else "$host:$port")
            extraAddrs.filter { it.isNotBlank() }.forEach { if (it !in this) add(it) }
        }
}

@Serializable
data class GpuCard(
    val index: Int = 0,
    val name: String = "",
    val utilPct: Int = 0,
    val memUsedMb: Int = 0,
    val memTotalMb: Int = 0,
    val tempC: Int = 0,
    val processes: List<String> = emptyList(),
)

@Serializable
data class HostSysInfo(
    val os: String = "",
    val cpuPct: Int = 0,
    val memUsedGb: Float = 0f,
    val memTotalGb: Float = 0f,
    val diskUsedGb: Float = 0f,
    val diskTotalGb: Float = 0f,
)

data class HostRuntimeState(
    val alias: String,
    val online: Boolean? = null,
    val activeAddr: String = "",
    val latencyMs: Int = -1,
    val error: String = "",
    val gpus: List<GpuCard> = emptyList(),
    val sysInfo: HostSysInfo? = null,
    val lastCheckedAt: Long = 0L,
) {
    val totalVramMb: Int get() = gpus.sumOf { it.memTotalMb }
    val usedVramMb: Int get() = gpus.sumOf { it.memUsedMb }
    val avgGpuUtil: Int get() = if (gpus.isEmpty()) 0 else gpus.sumOf { it.utilPct } / gpus.size
    val primaryGpuModel: String get() = gpus.firstOrNull()?.name.orEmpty()
}

@Serializable
data class ExperimentRecord(
    val id: String,
    val host: String,
    val user: String = "",
    val name: String = "",
    val cwd: String = "",
    val cmd: String = "",
    val gpus: List<String> = emptyList(),
    val gpuUtilPct: Int = 0,
    val gpuMemUsedMb: Int = 0,
    val gpuMemTotalMb: Int = 0,
    val logFile: String = "",
    val startTs: Long = 0L,
    val endTs: Long = 0L,
    val status: String = "running", // running | done | failed | stopped
    val progress: Float? = null,    // 0f..1f
    val progressText: String = "",
    val etaSec: Long? = null,
    val stage: String = "",
    val note: String = "",
    val subscribed: Boolean = false,
    val mailState: String = "",
    val metrics: Map<String, String> = emptyMap(),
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

@Serializable
data class AccountProfile(
    val bound: Boolean = false,
    val offline: Boolean = false,
    val expired: Boolean = false,
    val name: String = "",
    val username: String = "",
    val avatar: String = "",
    val bio: String = "",
    val email: String = "",
    val hasEmail: Boolean = false,
    val emailVerified: Boolean = false,
)

enum class CheckState { IDLE, RUNNING, PASS, WARN, FAIL, INFO, UNKNOWN }

data class DevSecItem(
    val id: String,
    val label: String,
    val state: CheckState = CheckState.IDLE,
    val text: String = "",
    val sub: String = "",
)

data class OnlineToolItem(
    val title: String,
    val hostLabel: String,
    val description: String,
    val url: String,
    val accentIndex: Int,
)
