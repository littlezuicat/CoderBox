package cn.zuicat.majing.core

import android.net.ConnectivityManager
import android.net.Network
import cn.zuicat.majing.data.model.DiskInfo
import cn.zuicat.majing.data.model.GpuCard
import cn.zuicat.majing.data.model.HostState
import cn.zuicat.majing.data.model.HostStats
import cn.zuicat.majing.data.model.SshHost
import cn.zuicat.majing.data.repository.HostRepository
import cn.zuicat.majing.majingApp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.ConcurrentHashMap

/**
 * 主机的在线状态、显卡和系统占用。只在软件开着的时候查，每台主机一条连接反复用。
 * 登录失败、公钥变了的主机不自动重试：失败攒多了，对方会把这台手机的地址拉黑。
 */
object HostMonitor {
    private val _states = MutableStateFlow<Map<String, HostState>>(emptyMap())
    val states = _states.asStateFlow()

    /** 正在看的那台查得勤一点，也只有它查硬盘。 */
    val focus = MutableStateFlow<String?>(null)

    private val wakes = ConcurrentHashMap<String, Channel<Unit>>()
    private val blocked = ConcurrentHashMap<String, String>()       // 别名 → 当时的连接信息：改过主机、或用户手动刷新才再试
    private val windows = ConcurrentHashMap<String, Boolean>()
    private val gpuMiss = ConcurrentHashMap<String, Int>()
    private val limit = Semaphore(6)

    private fun conn(h: SshHost) = listOf(h.user, h.allAddresses, h.password, h.proxyJump).joinToString("\u0000")
    private fun wake(alias: String) = wakes.getOrPut(alias) { Channel(Channel.CONFLATED) }
    private fun set(alias: String, f: (HostState) -> HostState) = _states.update { it + (alias to f(it[alias] ?: HostState())) }

    /** 用户要看最新的：马上查，之前登录失败的也再试一次。 */
    fun refresh(alias: String? = null) {
        for (a in if (alias != null) listOf(alias) else HostRepository.getAll().map { it.alias }) {
            blocked.remove(a)
            set(a) { it.copy(checking = true) }
            wake(a).trySend(Unit)
        }
    }

    suspend fun run(): Unit = coroutineScope {
        val cm = majingApp.getSystemService(ConnectivityManager::class.java)
        var current: Network? = cm.activeNetwork
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                // 从 Wi-Fi 切到流量（或反过来）：旧连接已经断了，不等它超时
                if (current != null && network != current) launch(Dispatchers.IO) {
                    if (!SshManager.transferring) SshManager.dropAll()
                    HostRepository.getAll().forEach { wake(it.alias).trySend(Unit) }
                }
                current = network
            }
        }
        cm.registerDefaultNetworkCallback(cb)
        val jobs = mutableMapOf<String, Pair<String, Job>>()
        try {
            HostRepository.hosts.collect { list ->
                val alive = list.map { it.alias }.toSet()
                (jobs.keys - alive).forEach { gone ->
                    jobs.remove(gone)?.second?.cancel()
                    _states.update { it - gone }
                    launch(Dispatchers.IO) { SshManager.dropPool(gone) }
                }
                for (h in list) {
                    val key = conn(h)
                    val old = jobs[h.alias]
                    if (old?.first == key) continue
                    if (old != null) {
                        old.second.cancel()
                        windows.remove(h.alias)
                        launch(Dispatchers.IO) { SshManager.dropPool(h.alias) }
                    }
                    jobs[h.alias] = key to launch { watch(h, key) }
                }
            }
        } finally {
            cm.unregisterNetworkCallback(cb)
            _states.update { m -> m.mapValues { it.value.copy(checking = false) } }
        }
    }

    private suspend fun watch(h: SshHost, key: String) {
        val a = h.alias
        var fails = 0
        var diskAt = 0L
        while (true) {
            if (blocked[a] == key) {
                wake(a).receive()
                continue
            }
            if (_states.value[a]?.online != true) set(a) { it.copy(checking = true) }
            val r = limit.withPermit { runCatching { withContext(Dispatchers.IO) { sample(a) } } }
            r.onFailure { e ->
                if (e is kotlinx.coroutines.CancellationException) throw e
                fails++
                val kind = (e as? SshException)?.kind
                if (kind == SshFail.AUTH || kind == SshFail.HOST_KEY || kind == SshFail.LOGIN) blocked[a] = key
                AppLog.add("主机 $a 没连上（第 $fails 次，${kind ?: "其它"}）", e)
                // 连着的偶尔失败一次不马上说离线，下一次还不行才算
                val keep = fails == 1 && _states.value[a]?.online == true && kind != SshFail.AUTH && kind != SshFail.HOST_KEY
                set(a) { it.copy(online = if (keep) true else false, checking = false, error = if (keep) "" else e.message ?: "连不上。", hostKeyChanged = kind == SshFail.HOST_KEY) }
            }
            r.onSuccess { s ->
                fails = 0
                set(a) { old -> HostState(online = true, stats = if (windows[a] == true) s else s.copy(disks = old.stats?.disks.orEmpty())) }
                if (focus.value == a && System.currentTimeMillis() - diskAt > 120_000 && windows[a] != true) {
                    diskAt = System.currentTimeMillis()
                    SshManager.exec(a, SshManager.shell(DISK), 45_000).onSuccess { d ->
                        val disks = parseDisks(d.stdout)
                        set(a) { st -> st.copy(stats = st.stats?.copy(disks = disks)) }
                    }
                }
            }
            val wait = when {
                blocked[a] == key -> continue
                fails == 1 && _states.value[a]?.online == true -> 3_000L
                fails > 0 -> (15_000L shl (fails - 1).coerceAtMost(4)).coerceAtMost(240_000L)
                focus.value == a -> if (windows[a] == true) 5_000L else 3_000L
                focus.value != null -> 30_000L                                   // 在看别的主机，这台先少查点
                else -> if (windows[a] == true) 15_000L else 8_000L
            }
            withTimeoutOrNull(wait) { wake(a).receive() }
        }
    }

    private suspend fun sample(alias: String): HostStats {
        val win = windows[alias] ?: run {
            val r = SshManager.exec(alias, "uname -s && echo MARK_POSIX", 10_000).getOrThrow()
            ("MARK_POSIX" !in r.stdout).also { windows[alias] = it }
        }
        val cmd = if (win) SshManager.powershell(WIN) else SshManager.shell(POSIX)
        val r = SshManager.exec(alias, cmd, if (win) 25_000 else 20_000).getOrThrow()
        val s = if (win) parseWindows(r.stdout) else parsePosix(r.stdout)
        if (s == null) {
            AppLog.add("主机 $alias 没读到占用：${r.stderr.take(200)}")
            return _states.value[alias]?.stats ?: HostStats()
        }
        // nvidia-smi 偶尔卡住或报错：先留着上次的，连着三次都读不到才当成没有显卡
        val gpus = s.second ?: run {
            val n = gpuMiss.merge(alias, 1, Int::plus) ?: 1
            return s.first.copy(gpus = if (n < 3) _states.value[alias]?.stats?.gpus.orEmpty() else emptyList())
        }
        gpuMiss.remove(alias)
        return s.first.copy(gpus = gpus)
    }

    // 算法和电脑版 sshsys._SYS_LINUX 一致：在容器里看的是分给它的额度，不是整台宿主机
    internal val POSIX = """
        PATH=${'$'}PATH:/usr/bin:/bin:/usr/local/bin:/usr/sbin:/sbin
        if [ "${'$'}(uname -s)" = Darwin ]; then
          echo "OS=macOS ${'$'}(sw_vers -productVersion 2>/dev/null)"
          echo "CPU=${'$'}(top -l 1 -n 0 2>/dev/null | awk '/CPU usage:/ {gsub(/%/,""); printf "%.1f", ${'$'}3+${'$'}5}')"
          echo "MEM=${'$'}(sysctl -n hw.memsize 2>/dev/null) ${'$'}(vm_stat 2>/dev/null | awk '/page size of/{match(${'$'}0,/[0-9]+/); ps=substr(${'$'}0,RSTART,RLENGTH)} /Pages active:/{a=${'$'}3+0} /Pages wired down:/{w=${'$'}4+0} /Pages occupied by compressor:/{c=${'$'}5+0} END{if(!ps)ps=16384; printf "%.0f",(a+w+c)*ps}')"
          exit 0
        fi
        (. /etc/os-release 2>/dev/null; echo "OS=${'$'}{NAME:-${'$'}(uname -s)} ${'$'}VERSION_ID")
        if [ -r /sys/fs/cgroup/cpu.max ]; then
          V2=1; read q p < /sys/fs/cgroup/cpu.max
          MEMMAX=/sys/fs/cgroup/memory.max; MEMUSE=/sys/fs/cgroup/memory.current; MEMSTAT=/sys/fs/cgroup/memory.stat; INACT=inactive_file
        else
          V2=0; q=${'$'}(cat /sys/fs/cgroup/cpu/cpu.cfs_quota_us 2>/dev/null); p=${'$'}(cat /sys/fs/cgroup/cpu/cpu.cfs_period_us 2>/dev/null)
          ACCT=/sys/fs/cgroup/cpuacct/cpuacct.usage; [ -r "${'$'}ACCT" ] || ACCT=/sys/fs/cgroup/cpu,cpuacct/cpuacct.usage
          MEMMAX=/sys/fs/cgroup/memory/memory.limit_in_bytes; MEMUSE=/sys/fs/cgroup/memory/memory.usage_in_bytes; MEMSTAT=/sys/fs/cgroup/memory/memory.stat; INACT=total_inactive_file
        fi
        acct() { if [ "${'$'}V2" = 1 ]; then awk '/^usage_usec/{printf "%.0f", ${'$'}2*1000}' /sys/fs/cgroup/cpu.stat; elif [ -r "${'$'}ACCT" ]; then cat "${'$'}ACCT"; else awk -v hz="${'$'}(getconf CLK_TCK 2>/dev/null || echo 100)" '/^cpu /{printf "%.0f", (${'$'}2+${'$'}3+${'$'}4+${'$'}7+${'$'}8+${'$'}9)*1e9/hz}' /proc/stat; fi; }
        N=${'$'}(nproc 2>/dev/null || grep -c ^processor /proc/cpuinfo)
        if [ -n "${'$'}q" ] && [ "${'$'}q" != max ] && [ "${'$'}q" -gt 0 ] 2>/dev/null; then C=${'$'}(awk -v q="${'$'}q" -v p="${'$'}p" 'BEGIN{printf "%.2f", q/p}'); else C=${'$'}N; fi
        a1=${'$'}(acct); t1=${'$'}(date +%s%N); sleep 0.5; a2=${'$'}(acct); t2=${'$'}(date +%s%N)
        echo "CPU=${'$'}(awk -v a="${'$'}a1" -v b="${'$'}a2" -v s="${'$'}t1" -v e="${'$'}t2" -v c="${'$'}C" 'BEGIN{d=e-s; if(d>0 && c>0){v=(b-a)/d/c*100; if(v<0)v=0; if(v>100)v=100; printf "%.1f", v}}')"
        T=${'$'}(awk '/^MemTotal:/{printf "%.0f", ${'$'}2*1024}' /proc/meminfo)
        L=${'$'}(cat ${'$'}MEMMAX 2>/dev/null); case "${'$'}L" in ''|max|*[!0-9]*) L=${'$'}T;; esac
        [ "${'$'}{#L}" -gt "${'$'}{#T}" ] && L=${'$'}T; [ "${'$'}L" -gt "${'$'}T" ] 2>/dev/null && L=${'$'}T
        if [ "${'$'}L" = "${'$'}T" ]; then U=; else U=${'$'}(cat ${'$'}MEMUSE 2>/dev/null); fi
        if [ -n "${'$'}U" ]; then I=${'$'}(awk -v k=${'$'}INACT '${'$'}1==k{print ${'$'}2}' ${'$'}MEMSTAT 2>/dev/null); else U=${'$'}(awk '/^MemTotal:/{t=${'$'}2} /^MemAvailable:/{a=${'$'}2} END{printf "%.0f", (t-a)*1024}' /proc/meminfo); I=0; fi
        echo "MEM=${'$'}L ${'$'}(awk -v u="${'$'}U" -v i="${'$'}{I:-0}" 'BEGIN{x=u-i; if(x<0)x=0; printf "%.0f", x}')"
        if command -v nvidia-smi >/dev/null 2>&1; then
          if g=${'$'}(timeout 8 nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits 2>/dev/null); then echo "${'$'}g" | sed 's/^/GPU=/'; else echo "GPUERR=1"; fi
        fi
    """.trimIndent()

    internal val DISK = """
        PATH=${'$'}PATH:/usr/bin:/bin:/usr/local/bin
        if [ "${'$'}(uname -s)" = Darwin ]; then df -kP / | awk 'NR==2 {printf "VOL=/|%.0f|%.0f|apfs|%s\n", ${'$'}2*1024, (${'$'}2-${'$'}4)*1024, ${'$'}1}'; exit 0; fi
        echo "RO=${'$'}(awk '${'$'}4 ~ /^ro(,|${'$'})/ {print ${'$'}2}' /proc/mounts 2>/dev/null | paste -sd, -)"
        timeout 6 df -PB1 -T 2>/dev/null | awk 'NR>1 && ${'$'}2 ~ /^(ext[234]|xfs|btrfs|zfs|ceph|nfs|nfs4|cifs|smbfs|fuse)/ && ${'$'}7 !~ /^\/(etc|usr|proc|sys|dev|run|boot|snap)(\/|${'$'})/ {printf "VOL=%s|%s|%s|%s|%s\n", ${'$'}7, ${'$'}3, ${'$'}4, ${'$'}2, ${'$'}1}'
        if [ "${'$'}(stat -f -c %T / 2>/dev/null)" = overlayfs ] || [ -e /.dockerenv ] || [ -e /run/.containerenv ]; then
          echo "GPUS=${'$'}(timeout 8 nvidia-smi -L 2>/dev/null | grep -c '^GPU')"
          echo "DU=${'$'}(timeout 25 du -sxB1 --exclude=/proc --exclude=/sys --exclude=/dev / 2>/dev/null | tail -1 | awk '{print ${'$'}1}')"
        fi
    """.trimIndent()

    private const val WIN = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; \$o=Get-CimInstance Win32_OperatingSystem; \$c=(Get-CimInstance Win32_Processor | Measure-Object LoadPercentage -Average).Average; " +
        "\$d=@(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object { [pscustomobject]@{ id=\$_.DeviceID; size=[int64]\$_.Size; free=[int64]\$_.FreeSpace } }); " +
        "\$g=@(); \$e=\$false; \$s=\"\$env:SystemRoot\\System32\\nvidia-smi.exe\"; if(Test-Path \$s){ \$ErrorActionPreference='Continue'; \$g=@(& \$s '--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu' '--format=csv,noheader,nounits' 2>\$null); if(\$LASTEXITCODE -ne 0){ \$g=@(); \$e=\$true } }; " +
        "[pscustomobject]@{ os=\$o.Caption; build=[string]\$o.BuildNumber; cpu=\$c; total=[int64]\$o.TotalVisibleMemorySize*1024; free=[int64]\$o.FreePhysicalMemory*1024; drives=\$d; gpu=\$g; gpuErr=\$e } | ConvertTo-Json -Compress -Depth 4"

    private fun kv(out: String) = out.lineSequence().mapNotNull { l -> l.indexOf('=').takeIf { it > 0 }?.let { l.take(it).trim() to l.substring(it + 1).trim() } }
    private fun num(s: String) = Regex("-?\\d+(\\.\\d+)?").find(s)?.value?.toDoubleOrNull() ?: 0.0

    internal fun parseGpu(line: String): GpuCard? {
        val p = line.split(',').map { it.trim() }
        if (p.size < 6) return null
        val n = p.size                                       // 型号里万一有逗号，从两头取
        val idx = p[0].toIntOrNull() ?: return null
        return GpuCard(idx, p.subList(1, n - 4).joinToString(", "), num(p[n - 4]).toInt().coerceIn(0, 100), num(p[n - 3]).toInt(), num(p[n - 2]).toInt(), num(p[n - 1]).toInt())
    }

    /** 第二项为 null：这次没读到显卡（命令出错），不等于没有显卡。 */
    internal fun parsePosix(out: String): Pair<HostStats, List<GpuCard>?>? {
        val rows = kv(out).toList()
        val m = rows.toMap()
        if ("OS" !in m) return null
        val os = m.getValue("OS").replace("\"", "").replace(Regex("\\s+(GNU/)?Linux\\b"), "").trim().ifBlank { "Linux" }
        val mem = m["MEM"].orEmpty().split(' ')
        return HostStats(
            os = os, cpuPct = Math.round(num(m["CPU"].orEmpty())).toInt().coerceIn(0, 100),
            memTotal = num(mem.getOrElse(0) { "" }).toLong(), memUsed = num(mem.getOrElse(1) { "" }).toLong(),
        ) to if ("GPUERR" in m) null else rows.filter { it.first == "GPU" }.mapNotNull { parseGpu(it.second) }
    }

    internal fun parseDisks(out: String): List<DiskInfo> {
        val rows = kv(out).toList()
        val m = rows.toMap()
        val ro = m["RO"].orEmpty().split(',').toSet()
        val seen = mutableSetOf<String>()
        val disks = rows.filter { it.first == "VOL" }.mapNotNull { (_, v) ->
            val p = v.split('|')
            if (p.size < 5 || p[0] in ro) return@mapNotNull null
            val total = num(p[1]).toLong()
            if (total <= 0 || !seen.add("${p[4]}|$total")) return@mapNotNull null        // 同一个设备挂了多次只算一次
            DiskInfo(p[0], num(p[2]).toLong().coerceAtMost(total), total)
        }.sortedWith(compareBy({ it.mount != "/" }, { it.mount })).toMutableList()
        if ("DU" in m) {
            // 容器里 df 报的是宿主机整块盘。平台给的额度读不到，和电脑版一样按每张显卡 100 GB、没显卡 200 GB 算
            val gpus = num(m["GPUS"].orEmpty()).toLong()
            val total = (if (gpus > 0) 100L * gpus else 200L) shl 30
            disks.removeAll { it.mount == "/" }
            val used = num(m.getValue("DU")).toLong()
            if (used > 0) disks.add(0, DiskInfo("/", used.coerceAtMost(total), total))
        }
        return disks
    }

    internal fun parseWindows(out: String): Pair<HostStats, List<GpuCard>?>? {
        val j = runCatching { JSONObject(out.substring(out.indexOf('{'), out.lastIndexOf('}') + 1)) }.getOrNull() ?: return null
        fun list(k: String) = when (val v = j.opt(k)) { is JSONArray -> (0 until v.length()).map { v.get(it) }; null, JSONObject.NULL -> emptyList(); else -> listOf(v) }
        val server = Regex("Server \\d{4}( R2)?").find(j.optString("os"))?.value
        val total = j.optLong("total")
        return HostStats(
            os = "Windows " + (server ?: if ((j.optString("build").toIntOrNull() ?: 0) >= 22000) "11" else "10"),
            cpuPct = j.optDouble("cpu", 0.0).let { if (it.isNaN()) 0 else Math.round(it).toInt() }.coerceIn(0, 100),
            memTotal = total, memUsed = (total - j.optLong("free")).coerceAtLeast(0),
            disks = list("drives").mapNotNull { it as? JSONObject }.filter { it.optLong("size") > 0 }.map { DiskInfo(it.optString("id"), it.optLong("size") - it.optLong("free"), it.optLong("size")) },
        ) to if (j.optBoolean("gpuErr")) null else list("gpu").mapNotNull { parseGpu(it.toString()) }
    }
}
