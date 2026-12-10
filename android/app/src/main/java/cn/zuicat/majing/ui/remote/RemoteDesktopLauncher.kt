package cn.zuicat.majing.ui.remote

import android.content.Context
import android.content.Intent
import android.util.Log
import android.widget.Toast
import cn.zuicat.majing.BuildConfig
import cn.zuicat.majing.core.RDeskBridge
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

object RemoteDesktopLauncher {
    const val EXTRA_ID = "majing_rd_id"
    const val EXTRA_PASSWORD = "majing_rd_password"
    const val EXTRA_SERVER = "majing_rd_server"
    const val EXTRA_KEY = "majing_rd_key"
    const val EXTRA_FORCE_RELAY = "majing_rd_force_relay"
    const val EXTRA_TITLE = "majing_rd_title"
    const val EXTRA_MODE_LABEL = "majing_rd_mode_label"
    const val EXTRA_HOST_SHARE_MODE = "majing_rd_host_share_mode"

    fun launch(context: Context, target: RDeskBridge.RemoteSessionTarget) {
        if (!BuildConfig.RUSTDESK_EMBEDDED) {
            Toast.makeText(
                context,
                "内置 RustDesk 渲染模块未打包进当前构建（目标：${target.targetIdOrIp} · ${target.modeLabel}）",
                Toast.LENGTH_LONG
            ).show()
            return
        }
        runCatching {
            val cls = Class.forName("cn.zuicat.majing.ui.remote.RemoteDesktopActivity")
            val intent = Intent(context, cls).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                putExtra(EXTRA_ID, target.targetIdOrIp)
                putExtra(EXTRA_PASSWORD, target.password)
                putExtra(EXTRA_SERVER, target.serverIp)
                putExtra(EXTRA_KEY, target.serverKey)
                putExtra(EXTRA_FORCE_RELAY, target.forceRelay)
                putExtra(EXTRA_TITLE, target.displayTitle)
                putExtra(EXTRA_MODE_LABEL, target.modeLabel)
                putExtra(EXTRA_HOST_SHARE_MODE, false)
            }
            context.startActivity(intent)
        }.onFailure {
            Log.e("MajingRemote", "Failed to launch RemoteDesktopActivity", it)
            Toast.makeText(context, "启动内置远程桌面失败：${it.message}", Toast.LENGTH_LONG).show()
        }
    }

    fun launchDirectId(
        context: Context,
        idOrIp: String,
        password: String,
        title: String = idOrIp,
        forceRelay: Boolean = false,
    ) {
        val appCtx = context.applicationContext
        CoroutineScope(Dispatchers.IO).launch {
            val srv = runCatching { RDeskBridge.resolveServerIp() }.getOrDefault(RDeskBridge.SERVER_FALLBACK_IP)
            withContext(Dispatchers.Main) {
                launch(
                    appCtx,
                    RDeskBridge.RemoteSessionTarget(
                        displayTitle = title,
                        targetIdOrIp = idOrIp.trim(),
                        password = password,
                        serverIp = srv,
                        serverKey = RDeskBridge.SERVER_KEY,
                        forceRelay = forceRelay,
                        modeLabel = if (forceRelay) "强制中转" else "直连 / P2P",
                    )
                )
            }
        }
    }

    fun launchHostShareMode(context: Context) {
        if (!BuildConfig.RUSTDESK_EMBEDDED) {
            Toast.makeText(context, "内置 RustDesk 渲染模块尚未打包", Toast.LENGTH_SHORT).show()
            return
        }
        val appCtx = context.applicationContext
        CoroutineScope(Dispatchers.IO).launch {
            val srv = runCatching { RDeskBridge.resolveServerIp() }.getOrDefault(RDeskBridge.SERVER_FALLBACK_IP)
            withContext(Dispatchers.Main) {
                runCatching {
                    val cls = Class.forName("cn.zuicat.majing.ui.remote.RemoteDesktopActivity")
                    val intent = Intent(appCtx, cls).apply {
                        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        putExtra(EXTRA_SERVER, srv)
                        putExtra(EXTRA_KEY, RDeskBridge.SERVER_KEY)
                        putExtra(EXTRA_HOST_SHARE_MODE, true)
                        putExtra(EXTRA_TITLE, "共享手机屏幕")
                    }
                    appCtx.startActivity(intent)
                }.onFailure {
                    Log.e("MajingRemote", "Failed to launch host share RemoteDesktopActivity", it)
                    Toast.makeText(appCtx, "启动屏幕共享失败：${it.message}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }
}
