package cn.zuicat.majing.core

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import cn.zuicat.majing.data.model.ExperimentRecord
import cn.zuicat.majing.data.repository.HostRepository
import cn.zuicat.majing.data.repository.SettingsRepositoryImpl
import cn.zuicat.majing.majingApp
import cn.zuicat.majing.ui.MainActivity
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import org.json.JSONArray
import org.json.JSONObject

@Serializable
internal data class ExperimentSubscription(
    val record: ExperimentRecord,
    val emailAccount: String? = null,
    val localDelivered: Boolean = false,
    val subscribedAtMillis: Long = 0,
)

internal object ExperimentSubscriptions {
    private const val WORK_NAME = "experiment-subscriptions"
    private const val CHANNEL = "experiment_finishes"
    private const val EXTRA_RECORDS = "subscriptions"
    private val settings = SettingsRepositoryImpl()
    private val store by lazy { majingApp.getSharedPreferences(WORK_NAME, Context.MODE_PRIVATE) }
    private val mutex = Mutex()
    private val _entries by lazy {
        MutableStateFlow(
            runCatching {
                Json.decodeFromString<Map<String, ExperimentSubscription>>(store.getString(EXTRA_RECORDS, "{}") ?: "{}")
            }.getOrDefault(emptyMap())
        )
    }
    val entries by lazy { _entries.asStateFlow() }

    fun schedule() {
        val manager = WorkManager.getInstance(majingApp)
        if (_entries.value.values.none { it.record.status == "running" }) {
            manager.cancelUniqueWork(WORK_NAME)
            return
        }
        val request = PeriodicWorkRequestBuilder<ExperimentSubscriptionWorker>(15, TimeUnit.MINUTES)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setInitialDelay(15, TimeUnit.MINUTES)
            .build()
        manager.enqueueUniquePeriodicWork(WORK_NAME, ExistingPeriodicWorkPolicy.KEEP, request)
    }

    suspend fun subscribe(record: ExperimentRecord, emailAccount: String?) = withContext(Dispatchers.IO) {
        mutex.withLock {
            val item = ExperimentSubscription(record.copy(subscribed = true), emailAccount,
                subscribedAtMillis = System.currentTimeMillis())
            save(_entries.value + (record.id to item))
            schedule()
        }
    }

    suspend fun unsubscribe(id: String) = withContext(Dispatchers.IO) {
        mutex.withLock {
            save(_entries.value - id)
            schedule()
        }
    }

    suspend fun scanSubscribedHosts() {
        val scanStartedAt = System.currentTimeMillis()
        val subscribedHosts = entries.value.values
            .filter { it.record.status == "running" }
            .mapTo(mutableSetOf()) { it.record.host }
        val hosts = HostRepository.getAll().mapTo(mutableSetOf()) { it.alias }
        val successful = (subscribedHosts intersect hosts).mapNotNull { host ->
            GpuExpMonitor.scanHostExperiments(host).getOrNull()?.let { host to it }
        }.toMap()
        applyScan(successful, scanStartedAt)
    }

    suspend fun applyScan(successful: Map<String, List<ExperimentRecord>>, scanStartedAt: Long) = withContext(Dispatchers.IO) {
        mutex.withLock {
            val now = System.currentTimeMillis() / 1000
            var changed = _entries.value.mapValues { (_, subscription) ->
                val previous = subscription.record
                val scanned = successful[previous.host] ?: return@mapValues subscription
                if (previous.status != "running" || subscription.subscribedAtMillis > scanStartedAt) {
                    return@mapValues subscription
                }
                val current = scanned.firstOrNull { it.id == previous.id }
                subscription.copy(record = current?.copy(subscribed = true, startTs = previous.startTs)
                    ?: previous.copy(status = "done", endTs = now, stage = "已结束"))
            }
            if (changed != _entries.value) save(changed)

            val completed = changed.values.filter { item ->
                item.record.status == "done" && (!item.localDelivered || item.emailAccount != null && item.record.mailState.isBlank())
            }
            if (completed.isEmpty()) return@withLock
            val emailAccount = if (completed.any { it.emailAccount != null && it.record.mailState.isBlank() }) {
                AccountClient.detail().getOrNull()?.takeIf { it.emailVerified }?.username
            } else null
            for (item in completed) {
                val record = item.record
                if (!item.localDelivered && settings.expNotifyLocal) notifyLocally(record)
                val mailState = if (item.emailAccount != null && record.mailState.isBlank()) {
                    if (item.emailAccount == emailAccount && sendEmail(record)) "sent" else "failed"
                } else record.mailState
                val updated = item.copy(record = record.copy(mailState = mailState), localDelivered = true)
                changed = changed + (record.id to updated)
                save(changed)
            }
            schedule()
        }
    }

    private fun save(next: Map<String, ExperimentSubscription>) {
        check(store.edit().putString(EXTRA_RECORDS, Json.encodeToString(next)).commit()) {
            "无法保存实验订阅"
        }
        _entries.value = next
    }

    fun canNotifyLocally(): Boolean {
        val manager = majingApp.getSystemService(NotificationManager::class.java)
        return manager.areNotificationsEnabled() &&
            manager.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE
    }

    private fun notifyLocally(record: ExperimentRecord) {
        if (!canNotifyLocally()) return
        val manager = majingApp.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel(CHANNEL, "实验结束", NotificationManager.IMPORTANCE_DEFAULT))
        val open = PendingIntent.getActivity(majingApp, 0,
            Intent(majingApp, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_IMMUTABLE)
        val notification = NotificationCompat.Builder(majingApp, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("实验已结束")
            .setContentText("${record.host} · ${record.name.ifBlank { "训练任务" }}")
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setContentIntent(open)
            .setOnlyAlertOnce(true)
            .setAutoCancel(true)
            .build()
        try {
            manager.notify(record.id, 1, notification)
        } catch (_: SecurityException) {
            // Android may revoke notification permission while a scan is in progress.
        }
    }

    private suspend fun sendEmail(record: ExperimentRecord): Boolean {
        val payload = JSONObject()
            .put("id", record.id)
            .put("status", record.status)
            .put("name", record.name)
            .put("note", record.note)
            .put("host", record.host)
            .put("gpus", JSONArray(record.gpus))
            .put("start", record.startTs)
            .put("end", record.endTs)
            .put("label", record.progressText)
            .put("metrics", JSONObject(record.metrics))
            .put("error", "")
        return AccountClient.notifyExperiment(payload).optBoolean("ok")
    }
}

class ExperimentSubscriptionWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        ExperimentSubscriptions.scanSubscribedHosts()
        return Result.success()
    }
}
