package cn.zuicat.majing

import android.app.Application
import android.content.pm.ApplicationInfo
import android.os.Build
import android.system.Os
import android.util.Log
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.ViewModelStoreOwner
import cn.zuicat.majing.data.repository.SettingsRepositoryImpl
import okhttp3.Cache
import okhttp3.OkHttpClient
import org.lsposed.hiddenapibypass.HiddenApiBypass
import java.io.File
import java.util.Locale
import java.util.concurrent.TimeUnit

lateinit var majingApp: MajingApplication

class MajingApplication : Application(), ViewModelStoreOwner {

    companion object {
        private const val TAG = "MajingApp"

        fun setEnableOnBackInvokedCallback(appInfo: ApplicationInfo, enable: Boolean) {
            try {
                val method = ApplicationInfo::class.java.getDeclaredMethod(
                    "setEnableOnBackInvokedCallback",
                    Boolean::class.javaPrimitiveType
                )
                method.isAccessible = true
                method.invoke(appInfo, enable)
            } catch (error: ReflectiveOperationException) {
                Log.w(TAG, "Could not configure predictive back", error)
            }
        }
    }

    lateinit var okhttpClient: OkHttpClient
    private val appViewModelStore by lazy { ViewModelStore() }

    override fun onCreate() {
        super.onCreate()
        majingApp = this

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            val enable = SettingsRepositoryImpl().enablePredictiveBack
            runCatching {
                HiddenApiBypass.addHiddenApiExemptions("Landroid/content/pm/ApplicationInfo;->setEnableOnBackInvokedCallback")
                setEnableOnBackInvokedCallback(applicationInfo, enable)
            }
        }

        runCatching { Os.setenv("TMPDIR", cacheDir.absolutePath, true) }

        okhttpClient = OkHttpClient.Builder()
            .cache(Cache(File(cacheDir, "okhttp"), 16L * 1024 * 1024))
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(20, TimeUnit.SECONDS)
            .writeTimeout(20, TimeUnit.SECONDS)
            .addInterceptor { chain ->
                chain.proceed(
                    chain.request().newBuilder()
                        .header("User-Agent", "MajingToolbox-Android/${BuildConfig.VERSION_NAME}")
                        .header("Accept-Language", Locale.getDefault().toLanguageTag())
                        .build()
                )
            }
            .build()

        // RustDesk native engine initialization hook (when embedded AAR + librustdesk.so is linked)
        if (BuildConfig.RUSTDESK_EMBEDDED) {
            runCatching {
                val ffiClass = Class.forName("ffi.FFI")
                val instance = ffiClass.getField("INSTANCE").get(null)
                val onAppStart = ffiClass.getMethod("onAppStart", android.content.Context::class.java)
                onAppStart.invoke(instance, applicationContext)
            }.onFailure {
                Log.w(TAG, "RustDesk FFI.onAppStart skipped: ${it.message}")
            }
        }
    }

    @androidx.annotation.Keep
    fun rustDocumentStorage(request: String): String {
        return runCatching {
            val cls = Class.forName("com.carriez.flutter_hbb.DocumentStorage")
            val ctor = cls.getConstructor(android.content.Context::class.java)
            val inst = ctor.newInstance(this)
            cls.getMethod("request", String::class.java).invoke(inst, request) as String
        }.getOrDefault("""{"ok":false,"error":"unavailable"}""")
    }

    override val viewModelStore: ViewModelStore
        get() = appViewModelStore
}
