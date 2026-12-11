package cn.zuicat.majing.core

import cn.zuicat.majing.data.model.ExperimentRecord
import cn.zuicat.majing.data.model.GpuCard
import cn.zuicat.majing.data.model.HostSysInfo
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.security.MessageDigest

/**
 * Samples GPU telemetry, system resource info, and active deep-learning experiments via SSH
 * (mirroring PC `gpumon.py` + `expmon.py`).
 */
object GpuExpMonitor {

    private val PROBE_GPU_SYS_CMD = """
        echo '===SYS==='
        uname -s 2>/dev/null || echo Unknown
        awk '/^cpu /{u=${'$'}2+${'$'}4; t=${'$'}2+${'$'}4+${'$'}5; printf "%d\n", (t>0?u*100/t:0)}' /proc/stat 2>/dev/null || echo 0
        free -m 2>/dev/null | awk '/Mem:/{printf "%.1f %.1f\n", ${'$'}3/1024, ${'$'}2/1024}' || echo '0 0'
        df -BG / 2>/dev/null | awk 'NR==2{gsub(/G/,""); printf "%.0f %.0f\n", ${'$'}3, ${'$'}2}' || echo '0 0'
        echo '===GPU==='
        nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits 2>/dev/null || true
        echo '===GPUPROC==='
        nvidia-smi --query-compute-apps=gpu_uuid,pid,process_name,used_memory --format=csv,noheader,nounits 2>/dev/null || true
    """.trimIndent()

    suspend fun sampleHostTelemetry(alias: String): Result<Pair<HostSysInfo, List<GpuCard>>> = withContext(Dispatchers.IO) {
        runCatching {
            val res = SshManager.exec(alias, PROBE_GPU_SYS_CMD, timeoutMs = 12_000).getOrThrow()
            val out = res.stdout
            val sysSec = out.substringAfter("===SYS===", "").substringBefore("===GPU===").trim().lines().filter { it.isNotBlank() }
            val gpuSec = out.substringAfter("===GPU===", "").substringBefore("===GPUPROC===").trim().lines().filter { it.isNotBlank() }

            val osName = sysSec.getOrNull(0)?.trim().orEmpty()
            val cpuPct = sysSec.getOrNull(1)?.trim()?.toIntOrNull() ?: 0
            val memParts = sysSec.getOrNull(2)?.trim()?.split(Regex("\\s+")) ?: emptyList()
            val diskParts = sysSec.getOrNull(3)?.trim()?.split(Regex("\\s+")) ?: emptyList()

            val sysInfo = HostSysInfo(
                os = osName,
                cpuPct = cpuPct.coerceIn(0, 100),
                memUsedGb = memParts.getOrNull(0)?.toFloatOrNull() ?: 0f,
                memTotalGb = memParts.getOrNull(1)?.toFloatOrNull() ?: 0f,
                diskUsedGb = diskParts.getOrNull(0)?.toFloatOrNull() ?: 0f,
                diskTotalGb = diskParts.getOrNull(1)?.toFloatOrNull() ?: 0f,
            )

            val gpus = gpuSec.mapNotNull { line ->
                val p = line.split(',').map { it.trim() }
                if (p.size < 6) return@mapNotNull null
                GpuCard(
                    index = p[0].toIntOrNull() ?: 0,
                    name = p[1].removePrefix("NVIDIA ").removePrefix("GeForce "),
                    utilPct = p[2].toIntOrNull() ?: 0,
                    memUsedMb = p[3].toIntOrNull() ?: 0,
                    memTotalMb = p[4].toIntOrNull() ?: 0,
                    tempC = p[5].toIntOrNull() ?: 0,
                )
            }
            sysInfo to gpus
        }
    }

    private val SCAN_EXP_CMD = """
        test -r /proc/self/status || exit 1
        nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,memory.total --format=csv,noheader,nounits 2>/dev/null | sed 's/^/GPU|/'
        for p in /proc/[0-9]*; do
          pid=${'$'}{p#/proc/}
          ls -l "${'$'}p/fd" 2>/dev/null | grep -q '/dev/nvidia[0-9]' || continue
          cmd=$(tr '\0' ' ' < "${'$'}p/cmdline" 2>/dev/null | tr '\n\t' '  ')
          echo "${'$'}cmd" | grep -Eiq '(python|torchrun|accelerate|deepspeed)' || continue
          echo "${'$'}cmd" | grep -Eiq '(ipykernel|jupyter|vscode-server|debugpy)' && continue
          user=$(stat -c '%U' "${'$'}p" 2>/dev/null)
          cwd=$(readlink -f "${'$'}p/cwd" 2>/dev/null)
          logf=$(readlink -f "${'$'}p/fd/1" 2>/dev/null)
          case "${'$'}logf" in /dev/*|pipe:*|socket:*|"") logf=$(readlink -f "${'$'}p/fd/2" 2>/dev/null) ;; esac
          case "${'$'}logf" in /dev/*|pipe:*|socket:*) logf="" ;; esac
          if [ -z "${'$'}logf" ] && [ -d "${'$'}cwd" ]; then
            logf=$(ls -t "${'$'}cwd"/*.log "${'$'}cwd"/nohup.out "${'$'}cwd"/logs/*.log 2>/dev/null | head -n 1)
          fi
          etime=$(ps -o etimes= -p "${'$'}pid" 2>/dev/null | tr -d ' ')
          cvis=$(tr '\0' '\n' < "${'$'}p/environ" 2>/dev/null | grep '^CUDA_VISIBLE_DEVICES=' | head -n 1 | cut -d= -f2-)
          echo "PROC|${'$'}pid|${'$'}user|${'$'}etime|${'$'}cvis|${'$'}cwd|${'$'}logf|${'$'}cmd"
        done
        printf '\n===SCAN_COMPLETE===\n'
    """.trimIndent()

    private fun expId(host: String, user: String, cwd: String, cmd: String): String {
        val normCmd = cmd.replace(Regex("""--local[_-]rank[=\s]+\d+"""), "").trim()
        val raw = "$host|$user|$cwd|$normCmd"
        return MessageDigest.getInstance("SHA-256").digest(raw.toByteArray())
            .take(8).joinToString("") { "%02x".format(it) }
    }

    suspend fun scanHostExperiments(alias: String): Result<List<ExperimentRecord>> = withContext(Dispatchers.IO) {
        runCatching {
            val res = SshManager.exec(alias, SCAN_EXP_CMD, timeoutMs = 15_000).getOrThrow()
            check(res.exitCode == 0 && res.stdout.trimEnd().endsWith("===SCAN_COMPLETE===")) {
                "未能完成实验扫描"
            }
            val lines = res.stdout.lines()
            val gpus = mutableListOf<GpuCard>()
            val seenIds = mutableSetOf<String>()
            val out = mutableListOf<ExperimentRecord>()
            val nowSec = System.currentTimeMillis() / 1000L

            for (ln in lines) {
                if (ln.startsWith("GPU|")) {
                    val p = ln.removePrefix("GPU|").split(',').map { it.trim() }
                    if (p.size >= 5) {
                        gpus.add(
                            GpuCard(
                                index = p[0].toIntOrNull() ?: 0,
                                name = p[1].removePrefix("NVIDIA ").removePrefix("GeForce "),
                                utilPct = p[2].toIntOrNull() ?: 0,
                                memUsedMb = p[3].toIntOrNull() ?: 0,
                                memTotalMb = p[4].toIntOrNull() ?: 0,
                            )
                        )
                    }
                } else if (ln.startsWith("PROC|")) {
                    val p = ln.split('|', limit = 8)
                    if (p.size < 8) continue
                    val user = p[2].trim()
                    val etime = p[3].trim().toLongOrNull() ?: 0L
                    val cvis = p[4].trim()
                    val cwd = p[5].trim()
                    val logFile = p[6].trim()
                    val cmd = p[7].trim()
                    val id = expId(alias, user, cwd, cmd)
                    if (!seenIds.add(id)) continue

                    val matchedGpus = if (cvis.isNotBlank()) {
                        val idxs = cvis.split(',').mapNotNull { it.trim().toIntOrNull() }.toSet()
                        gpus.filter { it.index in idxs }.ifEmpty { gpus.filter { it.memUsedMb > 400 } }
                    } else {
                        gpus.filter { it.memUsedMb > 400 }.ifEmpty { gpus.take(1) }
                    }

                    val gpuLabels = matchedGpus.map { "GPU${it.index} ${it.name}" }
                    val util = if (matchedGpus.isEmpty()) 0 else matchedGpus.sumOf { it.utilPct } / matchedGpus.size
                    val memUsed = matchedGpus.sumOf { it.memUsedMb }
                    val memTotal = matchedGpus.sumOf { it.memTotalMb }

                    var analysis = LogProg.Analysis(stage = "运行中")
                    if (logFile.isNotBlank()) {
                        val esc = logFile.replace("'", "'\"'\"'")
                        val logCmd = "head -c 8192 '$esc' 2>/dev/null; echo '===TAIL==='; tail -c 49152 '$esc' 2>/dev/null"
                        val logOut = SshManager.exec(alias, logCmd, timeoutMs = 8_000).getOrNull()?.stdout.orEmpty()
                        if (logOut.isNotBlank()) {
                            val head = logOut.substringBefore("===TAIL===")
                            val tail = logOut.substringAfter("===TAIL===", logOut)
                            analysis = LogProg.analyze(
                                head = head,
                                tail = tail,
                                cmd = cmd,
                                nowSec = nowSec.toDouble(),
                                startedSec = (nowSec - etime).toDouble(),
                            )
                        }
                    }

                    out.add(
                        ExperimentRecord(
                            id = id,
                            host = alias,
                            user = user,
                            name = LogProg.guessName(cmd, cwd),
                            cwd = cwd,
                            cmd = cmd,
                            gpus = gpuLabels,
                            gpuUtilPct = util,
                            gpuMemUsedMb = memUsed,
                            gpuMemTotalMb = memTotal,
                            logFile = logFile,
                            startTs = nowSec - etime,
                            status = "running",
                            progress = analysis.frac,
                            progressText = analysis.label,
                            etaSec = analysis.etaSec,
                            stage = analysis.stage,
                            metrics = analysis.metrics,
                        )
                    )
                }
            }
            out
        }
    }

    suspend fun fetchLogTail(alias: String, logFile: String, bytes: Int = 32768): Result<String> = withContext(Dispatchers.IO) {
        runCatching {
            require(logFile.isNotBlank()) { "未发现重定向日志文件" }
            val esc = logFile.replace("'", "'\"'\"'")
            val res = SshManager.exec(alias, "tail -c $bytes '$esc'", timeoutMs = 10_000).getOrThrow()
            check(res.exitCode == 0) { res.stderr.trim().ifBlank { "未能读取实验日志" } }
            res.stdout
        }
    }
}
