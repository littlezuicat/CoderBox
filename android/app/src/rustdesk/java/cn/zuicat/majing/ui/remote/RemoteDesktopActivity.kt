package cn.zuicat.majing.ui.remote

import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.media.MediaCodecInfo
import android.media.MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface
import android.media.MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420SemiPlanar
import android.media.MediaCodecList
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.util.DisplayMetrics
import android.util.Log
import android.view.KeyEvent
import android.view.WindowManager
import com.carriez.flutter_hbb.RdClipboardManager
import com.hjq.permissions.XXPermissions
import ffi.FFI
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.android.FlutterView
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import org.json.JSONArray
import org.json.JSONObject
import kotlin.concurrent.thread

/**
 * Embedded RustDesk 1.5.5 Remote Desktop Activity.
 * Hosts the Flutter Add-to-App rendering engine (MajingDirectRemoteHost) directly inside MajingToolbox
 * without jumping to any external app or showing RustDesk's home page.
 */
class RemoteDesktopActivity : FlutterActivity() {

    companion object {
        private const val TAG = "MajingRemoteDesktop"
        private const val CHANNEL_MAJING = "majing_rdesk"
        private const val CHANNEL_RUSTDESK = "mChannel"
        private const val PREFS_NAME = "majing_rdesk_prefs"
        private var rdClipboardManager: RdClipboardManager? = null
        private var ffiInitialized = false
    }

    private var rustDeskChannel: MethodChannel? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        runCatching {
            if (!ffiInitialized) {
                FFI.init(applicationContext)
                ffiInitialized = true
            }
            if (rdClipboardManager == null) {
                val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                rdClipboardManager = RdClipboardManager(cm).also {
                    FFI.setClipboardManager(it)
                }
            }
        }.onFailure {
            Log.e(TAG, "Failed to initialize RustDesk native FFI", it)
        }
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)

        // 1. MajingToolbox launch & control channel
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL_MAJING)
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "getLaunchConfig" -> {
                        val cfg = hashMapOf<String, Any>(
                            "id" to (intent.getStringExtra(RemoteDesktopLauncher.EXTRA_ID) ?: ""),
                            "password" to (intent.getStringExtra(RemoteDesktopLauncher.EXTRA_PASSWORD) ?: ""),
                            "server" to (intent.getStringExtra(RemoteDesktopLauncher.EXTRA_SERVER) ?: "todesk.zuicat.cn"),
                            "key" to (intent.getStringExtra(RemoteDesktopLauncher.EXTRA_KEY) ?: ""),
                            "forceRelay" to intent.getBooleanExtra(RemoteDesktopLauncher.EXTRA_FORCE_RELAY, false),
                            "title" to (intent.getStringExtra(RemoteDesktopLauncher.EXTRA_TITLE) ?: ""),
                            "modeLabel" to (intent.getStringExtra(RemoteDesktopLauncher.EXTRA_MODE_LABEL) ?: ""),
                            "hostShareMode" to intent.getBooleanExtra(RemoteDesktopLauncher.EXTRA_HOST_SHARE_MODE, false),
                        )
                        result.success(cfg)
                    }
                    "closeActivity" -> {
                        result.success(true)
                        finish()
                    }
                    else -> result.notImplemented()
                }
            }

        // 2. RustDesk internal Android platform channel ("mChannel")
        val mChannel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL_RUSTDESK)
        rustDeskChannel = mChannel
        mChannel.setMethodCallHandler { call, result ->
            when (call.method) {
                "try_sync_clipboard" -> {
                    rdClipboardManager?.syncClipboard(true)
                    result.success(true)
                }
                "enable_soft_keyboard" -> {
                    val enable = call.arguments as? Boolean ?: true
                    if (enable) {
                        window.clearFlags(WindowManager.LayoutParams.FLAG_ALT_FOCUSABLE_IM)
                    } else {
                        window.addFlags(WindowManager.LayoutParams.FLAG_ALT_FOCUSABLE_IM)
                    }
                    result.success(true)
                }
                "check_permission" -> {
                    val perm = call.arguments as? String
                    result.success(if (perm != null) runCatching { XXPermissions.isGranted(this, perm) }.getOrDefault(false) else false)
                }
                "request_permission" -> {
                    val perm = call.arguments as? String
                    if (perm != null) {
                        runCatching {
                            XXPermissions.with(this).permission(perm).request { _, all ->
                                runOnUiThread {
                                    rustDeskChannel?.invokeMethod(
                                        "on_android_permission_result",
                                        mapOf("type" to perm, "result" to all)
                                    )
                                }
                            }
                        }
                        result.success(true)
                    } else {
                        result.success(false)
                    }
                }
                "start_action" -> {
                    val action = call.arguments as? String
                    if (action != null) {
                        runCatching {
                            startActivity(Intent(action).apply {
                                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                                if (Settings.ACTION_ACCESSIBILITY_SETTINGS != action) {
                                    data = Uri.parse("package:$packageName")
                                }
                            })
                        }
                        result.success(true)
                    } else {
                        result.success(false)
                    }
                }
                "check_service" -> {
                    mChannel.invokeMethod("on_state_changed", mapOf("name" to "input", "value" to "false"))
                    mChannel.invokeMethod("on_state_changed", mapOf("name" to "media", "value" to "false"))
                    result.success(true)
                }
                "check_video_permission", "init_service", "start_capture", "stop_service", "stop_input" -> {
                    result.success(false)
                }
                "cancel_notification" -> result.success(true)
                "get_start_on_boot_opt" -> {
                    val prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                    result.success(prefs.getBoolean("start_on_boot", false))
                }
                "set_start_on_boot_opt" -> {
                    val v = call.arguments as? Boolean ?: false
                    getSharedPreferences(PREFS_NAME, MODE_PRIVATE).edit().putBoolean("start_on_boot", v).apply()
                    result.success(true)
                }
                "sync_app_dir" -> {
                    val path = call.arguments as? String ?: ""
                    getSharedPreferences(PREFS_NAME, MODE_PRIVATE).edit().putString("app_dir", path).apply()
                    result.success(true)
                }
                "get_value" -> {
                    when (call.arguments as? String) {
                        "KEY_IS_SUPPORT_VOICE_CALL" -> result.success(Build.VERSION.SDK_INT >= Build.VERSION_CODES.R)
                        else -> result.success(null)
                    }
                }
                else -> {
                    Log.d(TAG, "Unhandled mChannel method: ${call.method}")
                    result.success(null)
                }
            }
        }

        // Report hardware video codecs to librustdesk.so asynchronously
        thread(name = "majing-rd-codec") {
            runCatching { reportHardwareCodecs() }
                .onFailure { Log.w(TAG, "reportHardwareCodecs failed: ${it.message}") }
        }
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (event.action == KeyEvent.ACTION_DOWN &&
            KeyEvent.isModifierKey(event.keyCode) && currentFocus == null
        ) {
            findViewById<FlutterView>(FlutterActivity.FLUTTER_VIEW_ID)?.requestFocus()
        }
        return super.dispatchKeyEvent(event)
    }

    override fun onDestroy() {
        if (isFinishing) {
            runCatching { FFI.closeAllSessions() }
        }
        rustDeskChannel = null
        super.onDestroy()
    }

    private fun reportHardwareCodecs() {
        val codecList = MediaCodecList(MediaCodecList.REGULAR_CODECS)
        val codecArray = JSONArray()
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        val (rawW, rawH) = getScreenSize(wm)
        val align = 64
        val w = (rawW + align - 1) / align * align
        val h = (rawH + align - 1) / align * align

        for (codec in codecList.codecInfos) {
            val hw = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                codec.isHardwareAccelerated
            } else {
                listOf("c2.qti", "OMX.qcom.video", "OMX.Exynos", "OMX.hisi", "OMX.MTK", "OMX.Intel", "OMX.Nvidia")
                    .any { codec.name.startsWith(it, ignoreCase = true) }
            }
            if (!hw || !codec.isEncoder) continue
            val mimeType = codec.supportedTypes.lastOrNull { it == "video/avc" || it == "video/hevc" } ?: continue
            val caps = runCatching { codec.getCapabilitiesForType(mimeType) }.getOrNull() ?: continue
            val videoCaps = caps.videoCapabilities ?: continue
            if (!videoCaps.isSizeSupported(w, h) && !videoCaps.isSizeSupported(h, w)) continue
            val surface = caps.colorFormats.contains(COLOR_FormatSurface)
            val nv12 = caps.colorFormats.contains(COLOR_FormatYUV420SemiPlanar)
            if (!surface && !nv12) continue

            val obj = JSONObject().apply {
                put("name", codec.name)
                put("is_encoder", true)
                put("hw", true)
                put("mime_type", mimeType)
                put("min_width", videoCaps.supportedWidths.lower)
                put("max_width", videoCaps.supportedWidths.upper)
                put("min_height", videoCaps.supportedHeights.lower)
                put("max_height", videoCaps.supportedHeights.upper)
                put("surface", surface)
                put("nv12", nv12)
                put("min_bitrate", videoCaps.bitrateRange.lower / 1000)
                put("max_bitrate", videoCaps.bitrateRange.upper / 1000)
            }
            codecArray.put(obj)
        }
        val payload = JSONObject().apply {
            put("version", Build.VERSION.SDK_INT)
            put("w", w)
            put("h", h)
            put("codecs", codecArray)
        }
        FFI.setCodecInfo(payload.toString())
    }

    private fun getScreenSize(windowManager: WindowManager): Pair<Int, Int> {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val bounds = windowManager.maximumWindowMetrics.bounds
            bounds.width() to bounds.height()
        } else {
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION")
            windowManager.defaultDisplay.getRealMetrics(dm)
            dm.widthPixels to dm.heightPixels
        }
    }
}
