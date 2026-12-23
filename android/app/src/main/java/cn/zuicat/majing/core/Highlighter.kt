package cn.zuicat.majing.core

/** 简单的代码着色：从头扫一遍，认出注释、字符串、关键字、数字、函数名。颜色照 VSCode 的 Dark+ / Light+。 */
object Highlighter {
    const val COMMENT = 1
    const val STRING = 2
    const val CONTROL = 3
    const val STORAGE = 4
    const val NUMBER = 5
    const val FUNC = 6
    const val TYPE = 7
    const val KEY = 8

    private val dark = longArrayOf(0, 0xFF6A9955, 0xFFCE9178, 0xFFC586C0, 0xFF569CD6, 0xFFB5CEA8, 0xFFDCDCAA, 0xFF4EC9B0, 0xFF9CDCFE)
    private val light = longArrayOf(0, 0xFF008000, 0xFFA31515, 0xFFAF00DB, 0xFF0000FF, 0xFF098658, 0xFF795E26, 0xFF267F99, 0xFF0451A5)
    fun color(kind: Int, isDark: Boolean): Int = (if (isDark) dark else light)[kind].toInt()

    /** 首尾相接的 [起点, 终点, 种类] 三个一组。 */
    class Tokens(val data: IntArray, val size: Int) {
        fun start(i: Int) = data[i * 3]
        fun end(i: Int) = data[i * 3 + 1]
        fun kind(i: Int) = data[i * 3 + 2]
    }

    private class Lang(
        val line: List<String> = emptyList(), val block: Pair<String, String>? = null, val quotes: String = "\"'",
        control: String = "", storage: String = "", val triple: Boolean = false, val calls: Boolean = true, val shell: Boolean = false,
        val keyBy: Char? = null, val fold: Boolean = false,
    ) {
        val control = control.split(' ').toSet()
        val storage = storage.split(' ').toSet()
    }

    private val python = Lang(listOf("#"), triple = true,
        control = "import from as return if elif else for while break continue try except finally raise with yield pass assert await match case del",
        storage = "def class lambda and or not in is None True False global nonlocal async self cls")
    private val shell = Lang(listOf("#"), calls = false, shell = true,
        control = "if then else elif fi for while until do done case esac in return break continue exit",
        storage = "function local export readonly declare set unset alias source echo cd test true false sudo")
    private val c = Lang(listOf("//"), "/*" to "*/", "\"'`",
        control = "if else for while do switch case default break continue return goto try catch finally throw throws import export from package include define ifdef ifndef endif elif pragma using yield await defer go select when match loop",
        storage = "int long short char float double void bool boolean byte unsigned signed const static struct class enum union typedef template typename namespace public private protected virtual override final extern inline auto new delete this super null nullptr true false var let function async interface extends implements type fun val object data sealed abstract suspend func map chan range nil fn mut pub impl trait mod use where self Self crate ref dyn size_t in is as instanceof typeof undefined None Some volatile constexpr operator friend sizeof")
    private val json = Lang(listOf("//"), "/*" to "*/", "\"", storage = "true false null", calls = false, keyBy = ':')
    private val yaml = Lang(listOf("#"), storage = "true false null yes no on off True False", calls = false, keyBy = ':')
    private val ini = Lang(listOf("#", ";"), storage = "true false", calls = false, keyBy = '=')
    private val sql = Lang(listOf("--"), "/*" to "*/", "\"'", fold = true,
        control = "select from where and or not insert into values update set delete create table drop alter join left right inner outer on group by order having limit as distinct union index primary key")
    private val lua = Lang(listOf("--"), control = "if then else elseif end for while do repeat until return break", storage = "function local nil true false and or not in")

    private fun lang(name: String, text: CharSequence): Lang? {
        val n = name.lowercase()
        when (n) {
            "dockerfile", "makefile", "cmakelists.txt", ".gitignore", ".bashrc", ".profile", ".zshrc", ".bash_profile", ".bash_aliases" -> return shell
            "requirements.txt", ".env", "config", "known_hosts" -> return ini
        }
        return when (n.substringAfterLast('.', "")) {
            "py", "pyi", "pyw", "pyx", "ipynb_py" -> python
            "sh", "bash", "zsh", "fish", "mk", "cmake", "slurm", "ps1" -> shell
            "c", "h", "cc", "cpp", "cxx", "hpp", "cu", "cuh", "java", "kt", "kts", "js", "jsx", "mjs", "ts", "tsx", "go", "rs", "cs", "swift", "php", "scala", "css", "scss", "less", "glsl", "proto", "gradle", "dart" -> c
            "json", "jsonl", "ipynb", "json5" -> json
            "yml", "yaml" -> yaml
            "toml", "ini", "cfg", "conf", "properties", "service" -> ini
            "sql" -> sql
            "lua" -> lua
            else -> {
                val first = text.subSequence(0, minOf(80, text.length)).toString().lineSequence().first()
                if (!first.startsWith("#!")) null else if ("python" in first) python else if ("sh" in first) shell else null
            }
        }
    }

    fun tokens(name: String, s: CharSequence): Tokens {
        val l = lang(name, s) ?: return Tokens(IntArray(0), 0)
        var out = IntArray(3072)
        var n = 0
        fun add(a: Int, b: Int, k: Int) {
            if (b <= a) return
            if (n * 3 + 3 > out.size) out = out.copyOf(out.size * 2)
            out[n * 3] = a; out[n * 3 + 1] = b; out[n * 3 + 2] = k
            n++
        }
        val len = s.length
        fun at(i: Int, t: String): Boolean {
            if (i + t.length > len) return false
            for (k in t.indices) if (s[i + k] != t[k]) return false
            return true
        }
        fun lineEnd(i: Int): Int { var j = i; while (j < len && s[j] != '\n') j++; return j }
        fun word(ch: Char) = ch.isLetterOrDigit() || ch == '_'
        var i = 0
        var last = ""                                       // 上一个单词，用来认 def / class 后面的名字
        while (i < len) {
            val ch = s[i]
            if (ch == '\n') { last = ""; i++; continue }
            if (ch.isWhitespace()) { i++; continue }
            // 注释。shell / yaml 里 # 前面得是空白，a#b 不算
            val cm = l.line.firstOrNull { at(i, it) }
            if (cm != null && (cm != "#" || i == 0 || l === python || s[i - 1].isWhitespace() || s[i - 1] == ';')) {
                val e = lineEnd(i)
                add(i, e, COMMENT)
                i = e
                continue
            }
            if (l.block != null && at(i, l.block.first)) {
                var e = i + l.block.first.length
                while (e < len && !at(e, l.block.second)) e++
                e = minOf(len, e + l.block.second.length)
                add(i, e, COMMENT)
                i = e
                continue
            }
            if (ch in l.quotes) {
                val tri = l.triple && i + 2 < len && s[i + 1] == ch && s[i + 2] == ch
                var e: Int
                if (tri) {
                    e = i + 3
                    while (e < len && !(s[e] == ch && e + 2 < len && s[e + 1] == ch && s[e + 2] == ch)) e += if (s[e] == '\\') 2 else 1
                    e = minOf(len, e + 3)
                } else {
                    e = i + 1
                    val multi = l.shell || ch == '`'
                    while (e < len && s[e] != ch && (multi || s[e] != '\n')) e += if (s[e] == '\\' && !(l.shell && ch == '\'')) 2 else 1
                    if (e < len && s[e] == ch) e++
                    e = minOf(len, e)
                }
                var kind = STRING
                if (l === json) {
                    var j = e
                    while (j < len && (s[j] == ' ' || s[j] == '\t')) j++
                    if (j < len && s[j] == ':') kind = KEY
                }
                add(i, e, kind)
                i = e
                continue
            }
            if (ch.isDigit() && (i == 0 || !word(s[i - 1]))) {
                var e = i + 1
                while (e < len && (s[e].isLetterOrDigit() || s[e] == '.' || s[e] == '_' || ((s[e] == '-' || s[e] == '+') && (s[e - 1] == 'e' || s[e - 1] == 'E')))) e++
                add(i, e, NUMBER)
                i = e
                continue
            }
            if (l.shell && ch == '$') {
                var e = i + 1
                if (e < len && s[e] == '{') { while (e < len && s[e] != '}' && s[e] != '\n') e++; if (e < len) e++ } else while (e < len && word(s[e])) e++
                add(i, e, KEY)
                i = maxOf(e, i + 1)
                continue
            }
            if (ch == '@' && (l === python || l === c) && i + 1 < len && s[i + 1].isLetter()) {
                var e = i + 1
                while (e < len && (word(s[e]) || s[e] == '.')) e++
                add(i, e, FUNC)
                i = e
                continue
            }
            if (l === ini && ch == '[') { val e = lineEnd(i); add(i, e, TYPE); i = e; continue }
            if (ch.isLetter() || ch == '_') {
                var e = i + 1
                while (e < len && (word(s[e]) || (l.keyBy != null && l !== json && (s[e] == '-' || s[e] == '.')))) e++
                val w = s.subSequence(i, e).toString()
                val k = if (l.fold) w.lowercase() else w
                var j = e
                while (j < len && (s[j] == ' ' || s[j] == '\t')) j++
                val next = if (j < len) s[j] else '\n'
                val member = i > 0 && s[i - 1] == '.'
                when {
                    l.keyBy != null && next == l.keyBy && l !== json -> add(i, e, KEY)
                    last == "class" || last == "struct" || last == "interface" -> add(i, e, TYPE)
                    last == "def" || last == "fun" || last == "func" || last == "fn" || last == "function" -> add(i, e, FUNC)
                    !member && k in l.control -> add(i, e, CONTROL)
                    !member && k in l.storage -> add(i, e, STORAGE)
                    l.calls && next == '(' -> add(i, e, if (w[0].isUpperCase()) TYPE else FUNC)
                }
                last = w
                i = e
                continue
            }
            if (ch != '*' && ch != '&') last = ""
            i++
        }
        return Tokens(out, n)
    }
}
