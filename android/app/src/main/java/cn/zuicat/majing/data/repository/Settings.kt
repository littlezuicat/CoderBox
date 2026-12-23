package cn.zuicat.majing.data.repository

import android.content.Context
import androidx.core.content.edit
import cn.zuicat.majing.majingApp
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONArray

/** 本机设置。 */
object Settings {
    private val prefs by lazy { majingApp.getSharedPreferences("settings", Context.MODE_PRIVATE) }

    private val _theme by lazy { MutableStateFlow(prefs.getInt("color_mode", 0).takeIf { it in 0..2 } ?: 0) }
    /** 0 跟随系统，1 浅色，2 深色 */
    val theme: StateFlow<Int> get() = _theme.asStateFlow()
    fun setTheme(v: Int) {
        _theme.value = v
        prefs.edit { putInt("color_mode", v) }
    }

    val codeSizes = 10..20
    private val _codeSize by lazy { MutableStateFlow(prefs.getInt("code_size", 13).coerceIn(codeSizes)) }
    val codeSize: StateFlow<Int> get() = _codeSize.asStateFlow()
    fun setCodeSize(v: Int) {
        _codeSize.value = v.coerceIn(codeSizes)
        prefs.edit { putInt("code_size", _codeSize.value) }
    }

    private val _commands by lazy {
        MutableStateFlow(prefs.getString("commands", null)?.let { raw -> runCatching { JSONArray(raw).let { a -> List(a.length()) { a.getString(it) } } }.getOrNull() }
            ?: listOf("nvidia-smi", "ls -lh", "df -h", "tmux ls"))
    }
    val commands: StateFlow<List<String>> get() = _commands.asStateFlow()
    fun setCommands(v: List<String>) {
        _commands.value = v
        prefs.edit { putString("commands", JSONArray(v).toString()) }
    }
}
