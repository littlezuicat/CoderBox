package com.carriez.flutter_hbb

import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.os.Parcel
import android.util.Log
import androidx.annotation.Keep
import ffi.FFI
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer

/**
 * Lightweight zero-protobuf-plugin RustDesk clipboard bridge.
 * Wire-format compatible with RustDesk 1.5.5 message.proto:
 *   enum ClipboardFormat { Text = 0; Rtf = 1; Html = 2; ... }
 *   message Clipboard { bool compress = 1; bytes content = 2; int32 width = 3; int32 height = 4; ClipboardFormat format = 5; string special_name = 6; }
 *   message MultiClipboards { repeated Clipboard clipboards = 1; }
 */
class RdClipboardManager(private val clipboardManager: ClipboardManager) {
    companion object {
        private const val TAG = "RdClipboardManager"
        private const val MAX_CLIPBOARD_PARCEL_BYTES = 800 * 1024
        private const val FORMAT_TEXT = 0
        private const val FORMAT_HTML = 2
    }

    @Volatile private var lastUpdatedClipData: ClipData? = null
    @Volatile private var isClientEnabled = true
    @Volatile private var _isCaptureStarted = false

    val isCaptureStarted: Boolean
        get() = _isCaptureStarted

    fun setCaptureStarted(started: Boolean) {
        _isCaptureStarted = started
    }

    @Keep
    fun rustEnableClientClipboard(enable: Boolean) {
        Log.d(TAG, "rustEnableClientClipboard: enable=$enable")
        isClientEnabled = enable
        lastUpdatedClipData = null
    }

    fun syncClipboard(isClient: Boolean) {
        if (isClient && !isClientEnabled) return
        val clipData = runCatching { clipboardManager.primaryClip }.getOrNull() ?: return
        if (clipData.itemCount <= 0) return
        val previous = lastUpdatedClipData
        if (isClient && previous != null && isSameClip(clipData, previous)) return

        val clip = clipData.getItemAt(0) ?: return
        val text = clip.text?.toString()
        val html = clip.htmlText
        if (text == null && html == null) return

        val multi = ByteArrayOutputStream()
        if (text != null) {
            val cb = encodeClipboard(text.toByteArray(Charsets.UTF_8), FORMAT_TEXT)
            writeLengthDelimited(multi, 1, cb)
        }
        if (html != null) {
            val cb = encodeClipboard(html.toByteArray(Charsets.UTF_8), FORMAT_HTML)
            writeLengthDelimited(multi, 1, cb)
        }
        val payload = multi.toByteArray()
        if (payload.isEmpty()) return

        val buf = ByteBuffer.allocateDirect(payload.size + 1).apply {
            put(if (isClient) 1.toByte() else 0.toByte())
            put(payload)
            flip()
        }
        lastUpdatedClipData = clipData
        runCatching { FFI.onClipboardUpdate(buf) }
            .onFailure { Log.w(TAG, "onClipboardUpdate failed: ${it.message}") }
    }

    @Keep
    fun rustUpdateClipboard(clips: ByteArray) {
        val entries = decodeMultiClipboards(clips)
        val mimeTypes = mutableListOf<String>()
        var text: String? = null
        var html: String? = null
        for ((format, content) in entries) {
            when (format) {
                FORMAT_TEXT -> {
                    mimeTypes.add(ClipDescription.MIMETYPE_TEXT_PLAIN)
                    text = String(content, Charsets.UTF_8)
                }
                FORMAT_HTML -> {
                    mimeTypes.add(ClipDescription.MIMETYPE_TEXT_HTML)
                    html = String(content, Charsets.UTF_8)
                }
            }
        }
        if (text == null) return
        val desc = ClipDescription("clipboard", mimeTypes.toTypedArray())
        val item = if (html == null) ClipData.Item(text) else ClipData.Item(text, html)
        val clipData = ClipData(desc, item)
        val parcel = Parcel.obtain()
        val tooLarge = try {
            clipData.writeToParcel(parcel, 0)
            parcel.dataSize() > MAX_CLIPBOARD_PARCEL_BYTES
        } finally {
            parcel.recycle()
        }
        if (tooLarge) return
        runCatching {
            clipboardManager.setPrimaryClip(clipData)
            lastUpdatedClipData = clipData
        }.onFailure {
            Log.e(TAG, "setPrimaryClip failed", it)
        }
    }

    private fun isSameClip(a: ClipData, b: ClipData): Boolean {
        if (a.itemCount != b.itemCount || a.itemCount == 0) return false
        val ai = a.getItemAt(0)
        val bi = b.getItemAt(0)
        return ai.text == bi.text && ai.htmlText == bi.htmlText
    }

    private fun encodeClipboard(content: ByteArray, format: Int): ByteArray {
        val out = ByteArrayOutputStream()
        writeLengthDelimited(out, 2, content)
        if (format != 0) {
            writeVarintField(out, 5, format.toLong())
        }
        return out.toByteArray()
    }

    private fun writeVarint(out: ByteArrayOutputStream, value: Long) {
        var v = value
        while ((v and 0x7FL.inv()) != 0L) {
            out.write(((v and 0x7FL) or 0x80L).toInt())
            v = v ushr 7
        }
        out.write((v and 0x7FL).toInt())
    }

    private fun writeVarintField(out: ByteArrayOutputStream, fieldNum: Int, value: Long) {
        writeVarint(out, ((fieldNum shl 3) or 0).toLong())
        writeVarint(out, value)
    }

    private fun writeLengthDelimited(out: ByteArrayOutputStream, fieldNum: Int, bytes: ByteArray) {
        writeVarint(out, ((fieldNum shl 3) or 2).toLong())
        writeVarint(out, bytes.size.toLong())
        out.write(bytes)
    }

    private fun decodeMultiClipboards(data: ByteArray): List<Pair<Int, ByteArray>> {
        val result = mutableListOf<Pair<Int, ByteArray>>()
        var pos = 0
        while (pos < data.size) {
            val (tag, p1) = readVarint(data, pos) ?: break
            pos = p1
            val field = (tag ushr 3).toInt()
            val wire = (tag and 0x7L).toInt()
            when (wire) {
                2 -> {
                    val (len, p2) = readVarint(data, pos) ?: break
                    val end = p2 + len.toInt()
                    if (end > data.size || end < p2) break
                    if (field == 1) {
                        decodeClipboard(data.copyOfRange(p2, end))?.let { result.add(it) }
                    }
                    pos = end
                }
                0 -> {
                    val (_, p2) = readVarint(data, pos) ?: break
                    pos = p2
                }
                1 -> pos += 8
                5 -> pos += 4
                else -> break
            }
        }
        return result
    }

    private fun decodeClipboard(data: ByteArray): Pair<Int, ByteArray>? {
        var pos = 0
        var format = FORMAT_TEXT
        var content = ByteArray(0)
        while (pos < data.size) {
            val (tag, p1) = readVarint(data, pos) ?: break
            pos = p1
            val field = (tag ushr 3).toInt()
            val wire = (tag and 0x7L).toInt()
            when (wire) {
                0 -> {
                    val (v, p2) = readVarint(data, pos) ?: break
                    if (field == 5) format = v.toInt()
                    pos = p2
                }
                2 -> {
                    val (len, p2) = readVarint(data, pos) ?: break
                    val end = p2 + len.toInt()
                    if (end > data.size || end < p2) break
                    if (field == 2) content = data.copyOfRange(p2, end)
                    pos = end
                }
                1 -> pos += 8
                5 -> pos += 4
                else -> break
            }
        }
        // RustDesk decompresses clipboard payloads before invoking JNI and retains the wire flag.
        if (content.isEmpty()) return null
        return format to content
    }

    private fun readVarint(data: ByteArray, start: Int): Pair<Long, Int>? {
        var result = 0L
        var shift = 0
        var pos = start
        while (pos < data.size && shift < 64) {
            val b = data[pos++].toInt() and 0xFF
            result = result or ((b and 0x7F).toLong() shl shift)
            if ((b and 0x80) == 0) return result to pos
            shift += 7
        }
        return null
    }
}
