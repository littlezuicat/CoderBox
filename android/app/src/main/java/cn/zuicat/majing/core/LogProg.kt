package cn.zuicat.majing.core

import java.time.LocalDateTime
import java.time.ZoneId
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToLong

/**
 * 1:1 Kotlin port of PC `toolbox/py/majing/core/logprog.py`:
 * Pure rule-based training log progress & ETA analyzer supporting BasicSR, MMagic, mmcv,
 * tqdm, PyTorch Lightning, FFA-Net, KAIR, CycleGAN, HuggingFace, RT-DETR, etc.
 */
object LogProg {
    private val ANSI = Regex("""\x1B\[[0-9;?]*[ -/]*[@-~]""")
    private const val N = """(\d[\d,_]*(?:\.\d+)?)"""

    private val RE_EPOCH_RATIO = Regex("""\b(?:epochs?|ep)\b[^\d\n]{0,10}$N\s*/\s*$N""", RegexOption.IGNORE_CASE)
    private val RE_EPOCH_MM = Regex("""\bepoch\b\W*(?:\(\w+\))?\W*\[\s*(\d+)\s*\]\s*\[\s*(\d+)\s*/\s*(\d+)\s*\]""", RegexOption.IGNORE_CASE)
    private val RE_EPOCH_ONE = Regex("""\b(?:epochs?|ep)\b[^\d\n]{0,6}?$N(?!\s*/)(?![\d.]*\s*/)""", RegexOption.IGNORE_CASE)
    private val RE_ITER_RATIO = Regex("""\b(iters?|iterations?|steps?|updates?|global[_ ]?steps?|itr|it|batch(?:es)?)\b[^\d\n]{0,8}?(?:\(\w+\)[^\d\n]{0,6})?$N\s*/\s*$N""", RegexOption.IGNORE_CASE)
    private val RE_ITER_ONE = Regex("""\b(iters?|iterations?|steps?|updates?|global[_ ]?steps?|itr)\b[^\d\n]{0,6}?$N(?!\s*/)(?![\d.]*\s*/)""", RegexOption.IGNORE_CASE)
    private val RE_TQDM = Regex("""(?:(\d{1,3})%\|[^|\n]*\|\s*)?(\d[\d,]*)/(\d[\d,]*)\s*\[\s*((?:\d+:)?\d+:\d+)\s*<\s*((?:\d+:)?\d+:\d+|\?)""")
    private val RE_TQDM_VAL = Regex("""\b(?:val|valid|validation|validating|test|testing|eval|evaluating|evaluation|infer|inference)\b""", RegexOption.IGNORE_CASE)
    private val RE_BRACKET_BATCH = Regex("""\[\s*(\d[\d,]*)\s*/\s*(\d[\d,]*)\s*(?:\(\s*\d+%\s*\))?\s*\]""")
    private val RE_ETA = Regex("""\beta\b\W{0,3}(?:(\d+)\s*days?,?\s*)?(\d+):(\d{2}):(\d{2})""", RegexOption.IGNORE_CASE)
    private val RE_ETA2 = Regex("""\b(?:remaining|time left|eta)\b\W{0,3}(\d+(?:\.\d+)?)\s*(h|hr|hrs|hours?|m|min|mins|minutes?)\b""", RegexOption.IGNORE_CASE)

    private val RE_TS_1 = Regex("""(\d{4})[-/](\d{2})[-/](\d{2})[ T](\d{2}):(\d{2}):(\d{2})""")
    private val RE_TS_2 = Regex("""(?<![\d/-])(\d{2})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})""")
    private val RE_TS_3 = Regex("""(?<![\d/-])(\d{2})/(\d{2}) (\d{2}):(\d{2}):(\d{2})""")

    private val RE_ERR = Regex("""Traceback \(most recent call last\)|CUDA out of memory|OutOfMemoryError|RuntimeError:|\bKilled\b|Segmentation fault|NCCL (?:error|Error)|\bAssertionError|\bKeyError|\bValueError|\bFileNotFoundError|\bImportError|\bModuleNotFoundError|Error:""")
    private val RE_DONE = Regex("""training (?:finished|complete[d]?|done|ended)|finished training|train(?:ing)? (?:is )?(?:over|finish)|end of training|all (?:done|epochs? finished)|optimization finished|done training""", RegexOption.IGNORE_CASE)
    private val RE_EVAL_DONE = Regex("""(?:test|eval(?:uation)?|inference|testing)\s+(?:finished|complete[d]?|done)|(?:test|eval(?:uation)?|overall|final)\s+(?:averages?|results?|summary|metrics)\b|\baverages?\s*[:=]|\bsummary\b""", RegexOption.IGNORE_CASE)
    private val RE_INTR = Regex("""KeyboardInterrupt|\bTerminated\b|\bInterrupted\b|Aborted \(core dumped\)""")
    private val RE_EVAL_CMD = Regex("""(?:^|[\s/\\])[\w.\-]*(?:eval|evaluate|test|infer|inference|predict|benchmark|metric)[\w.\-]*\.py\b|\.py\s+(?:eval|evaluate|test|infer|predict)\b""", RegexOption.IGNORE_CASE)
    private val RE_VAL = Regex("""valid|\bval\b|evaluat|\btest(?:ing)?\b|# *validation|psnr|ssim|\bmetric""", RegexOption.IGNORE_CASE)
    private val RE_SAVE = Regex("""sav(?:ing|ed)\b.{0,40}(?:model|ckpt|checkpoint|state|weight|net|\.pth|\.pt\b|\.safetensors)|checkpoint.{0,20}sav""", RegexOption.IGNORE_CASE)
    private val RE_INIT = Regex("""\bload(?:ing|ed)\b|\bbuild(?:ing)?\b|prepar|dataset|data ?loader|total params|#params|number of param|parameters|initiali[sz]""", RegexOption.IGNORE_CASE)
    private val RE_PSNR = Regex("""psnr\W{0,6}(\d+(?:\.\d+)?)""", RegexOption.IGNORE_CASE)
    private val RE_SSIM = Regex("""ssim\W{0,6}(\d?\.\d+)""", RegexOption.IGNORE_CASE)
    private val RE_LOSS = Regex("""\b(?:total[_ ])?loss(?:[_ ][A-Za-z]\w*)?\W{0,6}(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)""", RegexOption.IGNORE_CASE)

    private val TOTAL_KEYS = listOf(
        "epoch" to """(?:epoches|niter|num[_-]?train[_-]?epochs?|train[_-]?epochs?|max[_-]?epochs?|total[_-]?epochs?|num[_-]?epochs?|n[_-]?epochs?|nepochs?|epochs?|epoch[_-]?num|max[_-]?epoch|n[_-]?epoch)""",
        "iter" to """(?:total[_-]?iters?|max[_-]?iters?|num[_-]?iters?|n[_-]?iters?|train[_-]?iters?|iterations?|max[_-]?steps?|total[_-]?steps?|num[_-]?steps?|train[_-]?steps?|train[_-]?num[_-]?steps|steps|iters)""",
    )
    private const val DECAY_KEYS = """(?:n[_-]?epochs?[_-]?decay|niter[_-]?decay|epochs?[_-]?decay|decay[_-]?epochs?)"""

    data class Analysis(
        val frac: Float? = null,
        val label: String = "",
        val etaSec: Long? = null,
        val stage: String = "",
        val lastLine: String = "",
        val metrics: Map<String, String> = emptyMap(),
        val error: String = "",
        val finished: Boolean = false,
        val interrupted: Boolean = false,
    )

    private data class Rec(
        val i: Int,
        val line: String,
        var ts: Double? = null,
        var epoch: Double? = null,
        var epochTot: Int? = null,
        var epochFloat: Boolean = false,
        var batch: Pair<Int, Int>? = null,
        var it: Int? = null,
        var itTot: Int? = null,
        var tq: Quad? = null,
        var eta: Double? = null,
    ) {
        val hasProgress: Boolean get() = epoch != null || it != null || batch != null || tq != null
    }

    private data class Quad(val n: Int, val tot: Int, val elapsed: Long, val remain: Long?)

    private fun toInt(s: String?): Int? = s?.replace(",", "")?.replace("_", "")?.toDoubleOrNull()?.toInt()
    private fun toDbl(s: String?): Double? = s?.replace(",", "")?.replace("_", "")?.toDoubleOrNull()
    private fun clean(text: String?): String = ANSI.replace(text.orEmpty(), "").replace("\r\n", "\n").replace("\r", "\n")

    private fun secs(hms: String): Long = hms.split(':').fold(0L) { acc, part -> acc * 60L + (part.toLongOrNull() ?: 0L) }

    private fun parseTs(line: String): Double? {
        val zone = ZoneId.systemDefault()
        RE_TS_1.find(line)?.let { m ->
            return runCatching {
                val g = m.groupValues.drop(1).map { it.toInt() }
                LocalDateTime.of(g[0], g[1], g[2], g[3], g[4], g[5]).atZone(zone).toEpochSecond().toDouble()
            }.getOrNull()
        }
        RE_TS_2.find(line)?.let { m ->
            return runCatching {
                val g = m.groupValues.drop(1).map { it.toInt() }
                LocalDateTime.of(2000 + g[0], g[1], g[2], g[3], g[4], g[5]).atZone(zone).toEpochSecond().toDouble()
            }.getOrNull()
        }
        RE_TS_3.find(line)?.let { m ->
            return runCatching {
                val g = m.groupValues.drop(1).map { it.toInt() }
                LocalDateTime.of(LocalDateTime.now().year, g[0], g[1], g[2], g[3], g[4]).atZone(zone).toEpochSecond().toDouble()
            }.getOrNull()
        }
        return null
    }

    fun findTotals(vararg texts: String): Map<String, Int> {
        val found = mutableMapOf<String, Int>()
        for ((kind, keys) in TOTAL_KEYS) {
            val rx1 = Regex("""(?<![\w.])--?(?:$keys)(?![\w-])[=\s:]+['"]?(\d[\d,]*)""", RegexOption.IGNORE_CASE)
            val rx2 = Regex("""(?<![\w.-])['"]?(?:$keys)['"]?\s*[:=]\s*['"]?(\d[\d,]*)(?![\d.])""", RegexOption.IGNORE_CASE)
            for (t in texts) {
                if (t.isBlank()) continue
                for (rx in listOf(rx1, rx2)) {
                    val v = rx.findAll(t).mapNotNull { toInt(it.groupValues[1]) }.firstOrNull { it > 0 }
                    if (v != null && kind !in found) found[kind] = v
                }
                if (kind in found) break
            }
        }
        if ("epoch" in found) {
            val dec = Regex("""(?<![\w.])--?$DECAY_KEYS[=\s:]+(\d+)""", RegexOption.IGNORE_CASE)
            for (t in texts) {
                val m = dec.find(t)
                if (m != null) {
                    found["epoch"] = found["epoch"]!! + (m.groupValues[1].toIntOrNull() ?: 0)
                    break
                }
            }
        }
        return found
    }

    private fun parseLine(i: Int, line: String): Rec {
        val r = Rec(i, line, ts = parseTs(line))
        RE_EPOCH_MM.find(line)?.let { m ->
            r.epoch = toInt(m.groupValues[1])?.toDouble()
            val b1 = toInt(m.groupValues[2])
            val b2 = toInt(m.groupValues[3])
            if (b1 != null && b2 != null && b2 > 0) r.batch = b1 to b2
        } ?: run {
            val mr = RE_EPOCH_RATIO.find(line)
            val a = toInt(mr?.groupValues?.get(1))
            val b = toInt(mr?.groupValues?.get(2))
            if (a != null && b != null && b > 0 && a <= b + 1) {
                r.epoch = a.toDouble()
                r.epochTot = b
            } else {
                RE_EPOCH_ONE.find(line)?.let { m ->
                    val v = toDbl(m.groupValues[1])
                    if (v != null) {
                        r.epochFloat = abs(v - v.roundToLong()) > 1e-9 || "." in m.groupValues[1]
                        r.epoch = if (r.epochFloat) v else v.toInt().toDouble()
                    }
                }
            }
        }

        val mir = RE_ITER_RATIO.find(line)
        val ia = toInt(mir?.groupValues?.get(2))
        val ib = toInt(mir?.groupValues?.get(3))
        if (mir != null && ia != null && ib != null && ib > 0 && ia <= ib + 1) {
            val lab = mir.groupValues[1].lowercase()
            if (lab.startsWith("batch")) r.batch = ia to ib
            else { r.it = ia; r.itTot = ib }
        } else {
            RE_ITER_ONE.find(line)?.let { m ->
                toInt(m.groupValues[2])?.let { r.it = it }
            }
        }

        val mtq = RE_TQDM.find(line)
        if (mtq != null) {
            val ctx = line.substring(0, mtq.range.first) + line.substring((mtq.range.last + 1).coerceAtMost(line.length), (mtq.range.last + 41).coerceAtMost(line.length))
            if (!RE_TQDM_VAL.containsMatchIn(ctx)) {
                val n = toInt(mtq.groupValues[2])
                val tot = toInt(mtq.groupValues[3])
                if (n != null && tot != null && tot > 0 && n <= tot) {
                    val rem = if (mtq.groupValues[5] == "?") null else secs(mtq.groupValues[5])
                    r.tq = Quad(n, tot, secs(mtq.groupValues[4]), rem)
                }
            }
        }

        if (r.it == null && r.batch == null) {
            RE_BRACKET_BATCH.find(line)?.let { m ->
                val n = toInt(m.groupValues[1])
                val tot = toInt(m.groupValues[2])
                if (n != null && tot != null && tot > 0 && n <= tot) r.batch = n to tot
            }
        }

        RE_ETA.find(line)?.let { m ->
            val d = m.groupValues[1].toIntOrNull() ?: 0
            val h = m.groupValues[2].toIntOrNull() ?: 0
            val mm = m.groupValues[3].toIntOrNull() ?: 0
            val ss = m.groupValues[4].toIntOrNull() ?: 0
            r.eta = (d * 86400 + h * 3600 + mm * 60 + ss).toDouble()
        } ?: RE_ETA2.find(line)?.let { m ->
            val v = m.groupValues[1].toDoubleOrNull() ?: 0.0
            r.eta = v * if (m.groupValues[2].lowercase().startsWith("h")) 3600.0 else 60.0
        }
        return r
    }

    private fun innerIsPerEpoch(recs: List<Rec>): Boolean? {
        var lastE: Double? = null
        var lastV: Int? = null
        var reset = 0
        var grow = 0
        for (r in recs) {
            val v = r.it ?: r.tq?.n
            if (r.epoch != null) {
                if (lastE != null && r.epoch != lastE && v != null && lastV != null) {
                    if (v < lastV) reset++ else if (v > lastV) grow++
                }
                lastE = r.epoch
            }
            if (v != null) lastV = v
        }
        return if (reset > 0 || grow > 0) reset >= grow else null
    }

    fun analyze(
        head: String,
        tail: String,
        cmd: String = "",
        cfgText: String = "",
        nowSec: Double = System.currentTimeMillis() / 1000.0,
        startedSec: Double? = null,
    ): Analysis {
        val lines = clean(tail).split('\n').filter { it.isNotBlank() }.takeLast(3000)
        if (lines.isEmpty()) return Analysis(stage = "启动中（暂无日志）")

        val lastLine = lines.last().trim().takeLast(220)
        val recs = lines.mapIndexed { i, ln -> parseLine(i, ln) }
        val prog = recs.filter { it.hasProgress }
        val headLines = clean(head).split('\n').filter { it.isNotBlank() }.take(400)
        val headRecs = headLines.mapIndexed { i, ln -> parseLine(i, ln) }
        val totals = findTotals(cmd, cfgText, clean(head).take(20000))

        val metrics = linkedMapOf<String, String>()
        val recent200 = lines.takeLast(200).asReversed()
        for ((k, rx) in listOf("PSNR" to RE_PSNR, "SSIM" to RE_SSIM, "loss" to RE_LOSS)) {
            recent200.firstNotNullOfOrNull { rx.find(it)?.groupValues?.get(1) }?.let { metrics[k] = it }
        }

        val err = lines.takeLast(80).asReversed().firstOrNull { RE_ERR.containsMatchIn(it) }?.trim()?.take(200).orEmpty()
        val isEval = RE_EVAL_CMD.containsMatchIn(cmd)
        val tail40 = lines.takeLast(40).joinToString("\n")
        val interrupted = RE_INTR.containsMatchIn(tail40)
        var finished = RE_DONE.containsMatchIn(tail40)
        if (!finished && isEval && !interrupted) {
            finished = RE_EVAL_DONE.containsMatchIn(lines.takeLast(8).joinToString("\n"))
        }

        val lastProgI = prog.lastOrNull()?.i ?: -1
        var stage = ""
        for (idx in lines.lastIndex downTo max(0, lines.size - 25)) {
            if (idx <= lastProgI) break
            val ln = lines[idx]
            if (RE_SAVE.containsMatchIn(ln)) { stage = "保存模型"; break }
            if (RE_VAL.containsMatchIn(ln)) { stage = "验证 / 测试中"; break }
        }
        if (stage.isBlank()) {
            stage = when {
                prog.isNotEmpty() -> "训练中"
                lines.takeLast(15).any { RE_INIT.containsMatchIn(it) } -> "加载数据 / 构建模型"
                else -> "运行中（未识别进度）"
            }
        }
        if (prog.isEmpty()) {
            return Analysis(stage = stage, lastLine = lastLine, metrics = metrics, error = err, finished = finished, interrupted = interrupted)
        }

        val epochTot = prog.asReversed().firstNotNullOfOrNull { it.epochTot } ?: totals["epoch"]
        val itTot = prog.asReversed().firstNotNullOfOrNull { it.itTot }
        val itDeclared = totals["iter"]
        val hasEpoch = prog.any { it.epoch != null }
        val perEpoch = innerIsPerEpoch(prog)
        val hasIter = prog.any { it.it != null }
        val iterGlobal = if (hasIter) {
            when (perEpoch) {
                true -> false
                false -> true
                null -> !hasEpoch || (itDeclared != null && itTot == itDeclared) ||
                    (itTot != null && prog.none { it.epochTot != null } && itTot > 5000) ||
                    (itTot == null && itDeclared != null)
            }
        } else false

        val firstEpochs = (headRecs.filter { it.epoch != null && !it.epochFloat }.take(3).ifEmpty {
            prog.filter { it.epoch != null && !it.epochFloat }.take(3)
        }).mapNotNull { it.epoch?.toInt() }
        val base = if (firstEpochs.minOrNull() == 0 || prog.any { !it.epochFloat && it.epoch?.toInt() == 0 }) 0 else 1

        val iTotal = itTot ?: itDeclared
        val mode = when {
            iterGlobal && iTotal != null -> "iter"
            hasEpoch && epochTot != null -> "epoch"
            !iterGlobal && hasIter && !hasEpoch && iTotal != null -> "iter"
            prog.any { it.tq != null } -> "bar"
            prog.any { it.batch != null } -> "bar"
            else -> null
        }

        val series = mutableListOf<Pair<Rec, Double>>()
        var curE: Double? = null
        var curEFloat = false
        var curIt: Int? = null
        var curInner: Double? = null

        for (r in prog) {
            if (r.epoch != null) {
                curE = r.epoch
                curEFloat = r.epochFloat
                if (r.tq == null && r.batch == null && r.it == null) curInner = null
            }
            if (r.it != null) curIt = r.it
            val inner: Double? = when {
                r.batch != null -> r.batch!!.first.toDouble() / r.batch!!.second
                r.tq != null && (hasEpoch || !iterGlobal) && mode != "iter" -> r.tq!!.n.toDouble() / r.tq!!.tot
                r.it != null && r.itTot != null && !iterGlobal -> r.it!!.toDouble() / r.itTot!!
                else -> null
            }
            if (inner != null) curInner = inner
            val f: Double? = when (mode) {
                "iter" -> if (curIt != null && iTotal != null) curIt.toDouble() / iTotal else null
                "epoch" -> if (curE != null && epochTot != null) {
                    when {
                        curEFloat -> curE / epochTot
                        curInner != null && (r.batch != null || r.tq != null || r.it != null) -> (curE - base + curInner) / epochTot
                        else -> (curE - base + 1.0) / epochTot
                    }
                } else null
                "bar" -> r.tq?.let { it.n.toDouble() / it.tot } ?: r.batch?.let { it.first.toDouble() / it.second }
                else -> null
            }
            if (f != null) series.add(r to min(1.0, max(0.0, f)))
        }

        if (series.isEmpty()) {
            val lr = prog.last()
            val bits = buildList {
                lr.epoch?.let { add("epoch ${if (lr.epochFloat) it else it.toInt()}") }
                lr.it?.let { add("iter %,d".format(it)) }
            }
            val label = if (bits.isNotEmpty()) bits.joinToString(" · ") + "（总数未识别）" else ""
            return Analysis(label = label, stage = stage, lastLine = lastLine, metrics = metrics, error = err, finished = finished, interrupted = interrupted)
        }

        val (lastr, frac) = series.last()
        val label = when (mode) {
            "iter" -> {
                val cur = lastr.it ?: curIt ?: 0
                val baseLbl = "iter %,d / %,d".format(cur, iTotal ?: 0)
                if (hasEpoch && curE != null) "$baseLbl（epoch ${if (curEFloat) curE else curE.toInt()}）" else baseLbl
            }
            "epoch" -> "epoch ${if (curEFloat) curE else curE?.toInt()} / $epochTot"
            else -> {
                val (n, t) = lastr.tq?.let { it.n to it.tot } ?: lastr.batch!!
                when {
                    totals["epoch"] != null && (t == totals["epoch"] || t == totals["epoch"]!! + 1) -> "epoch %,d / %,d".format(n, t)
                    totals["iter"] != null && t == totals["iter"] -> "iter %,d / %,d".format(n, t)
                    else -> "进度条 %,d / %,d".format(n, t)
                }
            }
        }

        var eta: Double? = prog.takeLast(30).asReversed().firstNotNullOfOrNull { it.eta }
        val tsPts = series.mapNotNull { (r, f) -> r.ts?.let { it to f } }.takeLast(400)
        if (tsPts.size >= 3) {
            val half = if (tsPts.size >= 8) tsPts.drop(tsPts.size / 2) else tsPts
            val dt = half.last().first - half.first().first
            val df = half.last().second - half.first().second
            if (dt >= 60.0 && df > 0.0) {
                val rate = df / dt
                if (eta == null) eta = (1.0 - frac) / rate
            }
        }
        if (eta == null && mode == "bar" && lastr.tq?.remain != null) {
            eta = lastr.tq!!.remain!!.toDouble()
        }
        if (eta == null && startedSec != null && frac > 0.02) {
            val el = max(0.0, nowSec - startedSec)
            if (el > 120.0) eta = el * (1.0 - frac) / frac
        }
        if (frac >= 0.995) eta = 0.0

        return Analysis(
            frac = frac.toFloat(),
            label = label,
            etaSec = eta?.toLong(),
            stage = stage,
            lastLine = lastLine,
            metrics = metrics,
            error = err,
            finished = finished,
            interrupted = interrupted,
        )
    }

    fun guessName(cmd: String, cwd: String = ""): String {
        val patterns = listOf(
            Regex("""(?:^|\s)-opt[=\s]+(\S+)"""),
            Regex("""--(?:exp[_-]?name|name|exp|experiment|run[_-]?name|tag)[=\s]+(\S+)"""),
            Regex("""--(?:config|cfg|cfg[_-]?file|yaml|opt|option|conf)[=\s]+(\S+)"""),
            Regex("""(?:^|\s)-c[=\s]+(\S+\.(?:ya?ml|json))"""),
        )
        for (rx in patterns) {
            val m = rx.find(cmd)
            if (m != null) {
                val v = m.groupValues[1].trim('\'', '"').trimEnd('/')
                val base = v.substringAfterLast('/')
                val stem = if (Regex("""\.(?:ya?ml|json|py|cfg|toml)$""").containsMatchIn(base)) base.substringBeforeLast('.') else base
                if (stem.isNotBlank() && !stem.startsWith("-")) return stem.take(60)
            }
        }
        val script = Regex("""(\S+\.py)\b""").find(cmd)?.groupValues?.get(1)?.substringAfterLast('/')?.substringBeforeLast('.') ?: "train"
        val proj = cwd.trimEnd('/').substringAfterLast('/')
        return (if (proj.isNotBlank() && proj != script) "$proj · $script" else script).take(60)
    }

    fun fmtDur(sec: Long): String {
        val s = max(0L, sec)
        val d = s / 86400
        val h = (s % 86400) / 3600
        val m = (s % 3600) / 60
        return when {
            d > 0 -> "${d}天${h}小时"
            h > 0 -> "${h}小时${m}分"
            else -> "${max(1L, m)}分钟"
        }
    }
}
