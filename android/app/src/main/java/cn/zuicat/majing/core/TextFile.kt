package cn.zuicat.majing.core

import java.nio.ByteBuffer
import java.nio.CharBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.Charset
import java.nio.charset.CodingErrorAction

/** 文字文件：认编码（UTF-8，不行再试 GB18030）、BOM 和换行，保存时原样还回去。 */
class TextFile private constructor(val text: String, val charset: Charset, private val bom: Boolean, private val crlf: Boolean) {

    /** 有字符用原编码存不了返回 null。 */
    fun encode(edited: String): ByteArray? {
        val s = (if (bom) "\uFEFF" else "") + if (crlf) edited.replace("\r\n", "\n").replace("\n", "\r\n") else edited
        return try {
            val b = charset.newEncoder().onMalformedInput(CodingErrorAction.REPORT).onUnmappableCharacter(CodingErrorAction.REPORT).encode(CharBuffer.wrap(s))
            ByteArray(b.remaining()).also { b.get(it) }
        } catch (_: CharacterCodingException) {
            null
        }
    }

    companion object {
        private val GB: Charset = Charset.forName("GB18030")

        private fun strict(cs: Charset, b: ByteArray): String? = try {
            cs.newDecoder().onMalformedInput(CodingErrorAction.REPORT).onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(b)).toString()
        } catch (_: CharacterCodingException) {
            null
        }

        /** 不是文字返回 null。 */
        fun decode(b: ByteArray): TextFile? {
            if (b.any { it.toInt() == 0 }) return null
            for (cs in listOf(Charsets.UTF_8, GB)) {
                val raw = strict(cs, b) ?: continue
                val bom = raw.startsWith("\uFEFF")
                val s = if (bom) raw.substring(1) else raw
                val lf = s.count { it == '\n' }
                val pairs = Regex("\r\n").findAll(s).count()
                val crlf = pairs > 0 && pairs == lf             // 混着用的不动，免得把没改的行也改了
                val t = TextFile(if (crlf) s.replace("\r\n", "\n") else s, cs, bom, crlf)
                // 还原不回一模一样的字节，就当成打不开，别把文件存坏
                return if (t.encode(t.text)?.contentEquals(b) == true) t else null
            }
            return null
        }

        /** 只看末尾：开头可能切在半个字上，坏的字符丢掉，从下一整行开始。 */
        fun tail(b: ByteArray): TextFile? {
            if (b.take(4096).any { it.toInt() == 0 }) return null
            val i = b.indexOf('\n'.code.toByte())
            val s = String(b, i + 1, b.size - i - 1, Charsets.UTF_8).replace("\r\n", "\n").replace('\r', '\n')
            return TextFile(s, Charsets.UTF_8, bom = false, crlf = false)
        }
    }
}
