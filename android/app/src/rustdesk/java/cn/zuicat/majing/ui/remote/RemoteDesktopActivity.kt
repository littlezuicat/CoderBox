package cn.zuicat.majing.ui.remote

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.media.MediaCodecInfo
import android.media.MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface
import android.media.MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420SemiPlanar
import android.media.MediaCodecList
import android.media.projection.MediaProjectionConfig
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.util.DisplayMetrics
import android.util.Log
import android.view.KeyEvent
import android.view.WindowManager
import android.widget.Toast
import cn.zuicat.majing.R
import com.carriez.flutter_hbb.DocumentPicker
import com.carriez.flutter_hbb.InputService
import com.carriez.flutter_hbb.MainService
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
        private const val REQUEST_SCREEN_CAPTURE = 417
        private var rdClipboardManager: RdClipboardManager? = null
        private var activeChannel: MethodChannel? = null
        private var activeActivity: RemoteDesktopActivity? = null

        internal val clipboard: RdClipboardManager?
            get() = rdClipboardManager

        internal fun shareScreenIntent(context: Context) =
            Intent(context, RemoteDesktopActivity::class.java)
                .putExtra(RemoteDesktopLauncher.EXTRA_HOST_SHARE_MODE, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)

        internal fun reportShareState() {
            sendShareEvent("on_state_changed", mapOf("name" to "input", "value" to InputService.isOpen.toString()))
            sendShareEvent("on_state_changed", mapOf("name" to "media", "value" to (MainService.active?.isReady == true).toString()))
        }

        internal fun sendShareEvent(method: String, args: Any? = null) {
            activeChannel?.invokeMethod(method, args)
        }

        internal fun showShareError() {
            activeActivity?.let { Toast.makeText(it, R.string.remote_share_failed, Toast.LENGTH_SHORT).show() }
        }
    }

    private var rustDeskChannel: MethodChannel? = null
    private var requestingProjection = false
    private var disconnectDialog: AlertDialog? = null
    private val documentPicker by lazy { DocumentPicker(this) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        activeActivity = this
        requestingProjection = savedInstanceState?.getBoolean("requesting_projection") == true
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        runCatching {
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

    override fun onResume() {
        super.onResume()
        reportShareState()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putBoolean("requesting_projection", requestingProjection)
        super.onSaveInstanceState(outState)
    }

    private fun requestProjection(): Boolean {
        if (requestingProjection || MainService.active?.isReady == true) return false
        val projectionManager = getSystemService(MediaProjectionManager::class.java)
        val consent = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            projectionManager.createScreenCaptureIntent(MediaProjectionConfig.createConfigForDefaultDisplay())
        } else {
            projectionManager.createScreenCaptureIntent()
        }
        requestingProjection = true
        startActivityForResult(consent, REQUEST_SCREEN_CAPTURE)
        return true
    }

    @Deprecated("FlutterActivity receives plugin results through this callback")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (documentPicker.onResult(requestCode, resultCode, data)) return
        if (requestCode != REQUEST_SCREEN_CAPTURE) return
        val requested = requestingProjection
        requestingProjection = false
        if (!requested) return
        if (resultCode != Activity.RESULT_OK || data == null) {
            sendShareEvent("on_media_projection_canceled")
            return
        }
        val configPath = getSharedPreferences(PREFS_NAME, MODE_PRIVATE).getString("app_dir", null)
        val shareService = Intent(this, MainService::class.java)
            .putExtra(MainService.EXTRA_PROJECTION_DATA, data)
            .putExtra(MainService.EXTRA_CONFIG_PATH, configPath)
        runCatching { startForegroundService(shareService) }.onFailure {
            Log.w(TAG, "Could not start the screen sharing service", it)
            showShareError()
            sendShareEvent("on_media_projection_canceled")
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
        activeChannel = mChannel
        mChannel.setMethodCallHandler { call, result ->
            if (documentPicker.handle(call, result)) return@setMethodCallHandler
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
                    val started = when (perm) {
                        Manifest.permission.POST_NOTIFICATIONS -> runCatching {
                            XXPermissions.with(this).permission(perm).request { _, all ->
                                sendPermissionResult(perm, all)
                            }
                            true
                        }.getOrElse {
                            Log.w(TAG, "Could not request notification permission", it)
                            false
                        }
                        else -> false
                    }
                    if (!started && perm != null) sendPermissionResult(perm, false)
                    result.success(started)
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
                    reportShareState()
                    result.success(true)
                }
                "check_video_permission" -> result.success(MainService.active?.isReady == true)
                "init_service" -> {
                    val pending = runCatching { requestProjection() }.getOrElse {
                        requestingProjection = false
                        Log.w(TAG, "Could not open the screen sharing prompt", it)
                        showShareError()
                        sendShareEvent("on_media_projection_canceled")
                        false
                    }
                    result.success(pending)
                }
                "start_capture" -> result.success(MainService.active?.startCapture() == true)
                "stop_service" -> {
                    requestingProjection = false
                    MainService.active?.stopSharing()
                    result.success(true)
                }
                "stop_input" -> {
                    InputService.ctx?.disableSelf()
                    result.success(true)
                }
                "cancel_notification" -> {
                    (call.arguments as? Int)?.let { MainService.active?.cancelNotification(it) }
                    result.success(true)
                }
                "get_start_on_boot_opt", "set_start_on_boot_opt" -> result.success(false)
                "sync_app_dir" -> {
                    val path = call.arguments as? String ?: ""
                    getSharedPreferences(PREFS_NAME, MODE_PRIVATE).edit().putString("app_dir", path).apply()
                    result.success(true)
                }
                "get_value" -> {
                    when (call.arguments as? String) {
                        "KEY_IS_SUPPORT_VOICE_CALL" -> result.success(false)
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

    private fun sendPermissionResult(permission: String, granted: Boolean) {
        runOnUiThread {
            rustDeskChannel?.invokeMethod(
                "on_android_permission_result",
                mapOf("type" to permission, "result" to granted)
            )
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

    @Deprecated("Handles the host activity back action for the embedded remote viewer")
    override fun onBackPressed() {
        if (intent.getBooleanExtra(RemoteDesktopLauncher.EXTRA_HOST_SHARE_MODE, false)) {
            super.onBackPressed()
            return
        }
        if (disconnectDialog != null || isFinishing) return
        disconnectDialog = AlertDialog.Builder(this)
            .setMessage(R.string.remote_disconnect_confirm)
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(R.string.remote_disconnect) { _, _ -> finish() }
            .setOnDismissListener { disconnectDialog = null }
            .show()
    }

    override fun onDestroy() {
        disconnectDialog?.dismiss()
        if (isFinishing) {
            if (intent.getBooleanExtra(RemoteDesktopLauncher.EXTRA_HOST_SHARE_MODE, false)) {
                MainService.active?.stopSharing(notifyFlutter = true)
            }
            runCatching { FFI.closeAllSessions() }
        }
        if (activeChannel === rustDeskChannel) activeChannel = null
        if (activeActivity === this) activeActivity = null
        documentPicker.close()
        rustDeskChannel?.setMethodCallHandler(null)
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
