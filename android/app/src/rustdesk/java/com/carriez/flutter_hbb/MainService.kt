package com.carriez.flutter_hbb

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.content.res.Configuration
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.Looper
import android.util.Log
import android.view.WindowManager
import androidx.annotation.Keep
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.IntentCompat
import cn.zuicat.majing.R
import cn.zuicat.majing.ui.remote.RemoteDesktopActivity
import ffi.FFI
import org.json.JSONObject

/** Hosts RustDesk's JNI callbacks while Android has granted MediaProjection consent. */
class MainService : Service() {
    companion object {
        const val EXTRA_PROJECTION_DATA = "projection_data"
        const val EXTRA_CONFIG_PATH = "config_path"
        private const val ACTION_STOP = "cn.zuicat.majing.remote.STOP_SHARING"
        private const val CHANNEL = "remote_screen_share"
        private const val NOTIFICATION_ID = 5300
        private const val TAG = "MajingScreenShare"
        private var nativeServerStarted = false

        var active: MainService? = null
            private set
    }

    private val main = Handler(Looper.getMainLooper())
    private lateinit var frameThread: HandlerThread
    private lateinit var notifications: NotificationManager
    private val connectionNotifications = mutableSetOf<Int>()
    private var projection: MediaProjection? = null
    private var display: VirtualDisplay? = null
    private var reader: ImageReader? = null
    private var halfScale = false
    private var stopping = false

    @Volatile
    private var screen = Screen(0, 0, 1, 1)

    @Volatile
    private var capturing = false

    val isReady: Boolean
        get() = display != null && !stopping

    val inputScale: Int
        get() = screen.scale

    private data class Screen(val width: Int, val height: Int, val scale: Int, val density: Int)

    private val projectionCallback = object : MediaProjection.Callback() {
        override fun onStop() {
            stopSharing(notifyFlutter = true)
        }
    }

    override fun onCreate() {
        super.onCreate()
        frameThread = HandlerThread("MajingScreenFrames").apply { start() }
        notifications = getSystemService(NotificationManager::class.java)
        notifications.createNotificationChannel(
            NotificationChannel(CHANNEL, getString(R.string.remote_share_channel), NotificationManager.IMPORTANCE_LOW)
        )
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSharing(notifyFlutter = true)
            return START_NOT_STICKY
        }
        if (isReady) return START_NOT_STICKY

        val consent = intent?.let { IntentCompat.getParcelableExtra(it, EXTRA_PROJECTION_DATA, Intent::class.java) }
        if (consent == null) {
            stopSelf()
            return START_NOT_STICKY
        }
        try {
            ServiceCompat.startForeground(this, NOTIFICATION_ID, sharingNotification(),
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
            val granted = getSystemService(MediaProjectionManager::class.java)
                .getMediaProjection(Activity.RESULT_OK, consent)
                ?: error("MediaProjection returned no session")
            granted.registerCallback(projectionCallback, main)
            projection = granted
            FFI.init(this)
            updateScreen(resources.configuration)
            val size = screen
            // Android expires an unused consent token. Attach a capture surface only after login.
            display = granted.createVirtualDisplay("MajingScreenShare", size.width, size.height, size.density,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, null, null, null)
                ?: error("MediaProjection returned no virtual display")
            active = this
            if (!nativeServerStarted) {
                val configPath = intent.getStringExtra(EXTRA_CONFIG_PATH)?.takeIf { it.isNotBlank() }
                    ?: filesDir.absolutePath
                FFI.startServer(configPath, getExternalFilesDir(null)?.absolutePath ?: filesDir.absolutePath, "")
                nativeServerStarted = true
            }
            FFI.setInputServiceOpen(InputService.isOpen)
            FFI.startService()
            RemoteDesktopActivity.reportShareState()
            Log.i(TAG, "MediaProjection ready")
        } catch (error: Exception) {
            Log.e(TAG, "Unable to start screen sharing", error)
            RemoteDesktopActivity.showShareError()
            stopSharing(notifyFlutter = true)
        }
        return START_NOT_STICKY
    }

    private fun sharingNotification(): Notification {
        val open = PendingIntent.getActivity(this, NOTIFICATION_ID,
            RemoteDesktopActivity.shareScreenIntent(this), PendingIntent.FLAG_IMMUTABLE)
        val stop = PendingIntent.getService(this, NOTIFICATION_ID,
            Intent(this, MainService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE)
        return NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_menu_view)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(getString(R.string.remote_share_running))
            .setOngoing(true)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setContentIntent(open)
            .addAction(0, getString(R.string.remote_share_stop), stop)
            .build()
    }

    private fun updateScreen(configuration: Configuration) {
        val dimensions = getSystemService(WindowManager::class.java).maximumWindowMetrics.bounds
        val longSide = maxOf(dimensions.width(), dimensions.height())
        val shortSide = minOf(dimensions.width(), dimensions.height())
        val landscape = configuration.orientation == Configuration.ORIENTATION_LANDSCAPE
        val scale = if (halfScale && longSide > 1200) 2 else 1
        val next = Screen(
            (if (landscape) longSide else shortSide) / scale,
            (if (landscape) shortSide else longSide) / scale,
            scale,
            (configuration.densityDpi / scale).coerceAtLeast(1)
        )
        if (screen == next) return
        screen = next
        if (capturing) {
            stopCapture()
            startCapture()
        }
        FFI.refreshScreen()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        if (isReady) updateScreen(newConfig)
    }

    fun startCapture(): Boolean {
        if (capturing) return true
        val target = display?.takeUnless { stopping } ?: return false
        val size = screen
        return try {
            val capture = ImageReader.newInstance(size.width, size.height, PixelFormat.RGBA_8888, 3)
            reader = capture
            target.resize(size.width, size.height, size.density)
            target.surface = capture.surface
            capturing = true
            FFI.setFrameRawEnable("video", true)
            RemoteDesktopActivity.clipboard?.setCaptureStarted(true)
            capture.setOnImageAvailableListener({ frameReader ->
                try {
                    frameReader.acquireLatestImage()?.use { image ->
                        if (capturing) FFI.onVideoFrameUpdate(image.planes[0].buffer)
                    }
                } catch (error: IllegalStateException) {
                    // An already queued callback can race with closing the reader.
                    if (capturing && reader === frameReader) Log.w(TAG, "Screen frame unavailable", error)
                }
            }, Handler(frameThread.looper))
            Log.i(TAG, "Capturing screen at ${size.width}x${size.height}")
            true
        } catch (error: Exception) {
            Log.e(TAG, "Unable to capture the screen", error)
            RemoteDesktopActivity.showShareError()
            stopSharing(notifyFlutter = true)
            false
        }
    }

    private fun stopCapture() {
        capturing = false
        FFI.setFrameRawEnable("video", false)
        RemoteDesktopActivity.clipboard?.setCaptureStarted(false)
        display?.surface = null
        reader?.close()
        reader = null
    }

    fun stopSharing(notifyFlutter: Boolean = false) {
        if (stopping) return
        stopping = true
        releaseProjection()
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
        if (notifyFlutter) RemoteDesktopActivity.sendShareEvent("stop_service")
    }

    private fun releaseProjection() {
        if (active === this) {
            active = null
            stopCapture()
            RemoteDesktopActivity.reportShareState()
        }
        display?.release()
        display = null
        projection?.unregisterCallback(projectionCallback)
        projection?.stop()
        projection = null
        connectionNotifications.forEach(notifications::cancel)
        connectionNotifications.clear()
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        stopSharing(notifyFlutter = true)
        super.onTaskRemoved(rootIntent)
    }

    override fun onDestroy() {
        releaseProjection()
        frameThread.quitSafely()
        super.onDestroy()
    }

    @Keep
    fun rustGetByName(name: String): String = when (name) {
        "screen_size" -> screen.let { size ->
            JSONObject()
                .put("width", size.width)
                .put("height", size.height)
                .put("scale", size.scale)
                .toString()
        }
        "is_start" -> capturing.toString()
        else -> ""
    }

    @Keep
    fun rustSetByName(name: String, arg1: String, arg2: String) {
        main.post {
            if (!isReady) return@post
            when (name) {
                "stop_capture" -> stopCapture()
                "half_scale" -> {
                    halfScale = arg1.toBoolean()
                    updateScreen(resources.configuration)
                }
                "add_connection" -> runCatching { handleConnection(JSONObject(arg1)) }
                    .onFailure { Log.w(TAG, "Could not handle connection state", it) }
            }
        }
    }

    private fun handleConnection(client: JSONObject) {
        val authorized = client.optBoolean("authorized")
        val viewScreen = !client.optBoolean("is_file_transfer") && !client.optBoolean("is_terminal")
        if (authorized && viewScreen && !startCapture()) return
        val id = NOTIFICATION_ID + 1 + client.getInt("id")
        val open = PendingIntent.getActivity(this, NOTIFICATION_ID,
            RemoteDesktopActivity.shareScreenIntent(this), PendingIntent.FLAG_IMMUTABLE)
        val title = if (authorized) R.string.remote_share_connected else R.string.remote_share_connection
        notifications.notify(id, NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_menu_view)
            .setContentTitle(getString(title))
            .setContentText(client.optString("name"))
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setContentIntent(open)
            .setAutoCancel(true)
            .build())
        connectionNotifications.add(id)
    }

    fun cancelNotification(clientId: Int) {
        val id = NOTIFICATION_ID + 1 + clientId
        notifications.cancel(id)
        connectionNotifications.remove(id)
    }

    @Keep
    fun rustPointerInput(kind: Int, mask: Int, x: Int, y: Int) {
        main.post {
            if (!capturing) return@post
            val input = InputService.ctx ?: return@post
            when (kind) {
                0 -> input.onTouchInput(mask, x, y)
                1 -> input.onMouseInput(mask, x, y)
            }
        }
    }

    @Keep
    fun rustKeyEventInput(data: ByteArray) {
        main.post {
            if (capturing) {
                runCatching { InputService.ctx?.onKeyEvent(data) }
                    .onFailure { Log.w(TAG, "Invalid remote key event", it) }
            }
        }
    }
}
