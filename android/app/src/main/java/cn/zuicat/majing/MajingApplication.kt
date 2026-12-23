package cn.zuicat.majing

import android.app.Application
import cn.zuicat.majing.core.AppLog
import okhttp3.OkHttpClient
import java.util.concurrent.TimeUnit

lateinit var majingApp: MajingApplication

class MajingApplication : Application() {
    val okhttpClient: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(12, TimeUnit.SECONDS)
            .readTimeout(20, TimeUnit.SECONDS)
            .writeTimeout(30, TimeUnit.SECONDS)
            .addInterceptor { it.proceed(it.request().newBuilder().header("User-Agent", "MajingToolbox-Android/${BuildConfig.VERSION_NAME}").build()) }
            .build()
    }

    override fun onCreate() {
        super.onCreate()
        majingApp = this
        val old = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { t, e ->
            AppLog.add("崩溃（${t.name}）\n${e.stackTraceToString().take(6000)}")
            old?.uncaughtException(t, e)
        }
        AppLog.add("启动 ${BuildConfig.VERSION_NAME}")
    }
}
