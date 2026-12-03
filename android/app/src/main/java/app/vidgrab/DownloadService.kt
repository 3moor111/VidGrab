package app.vidgrab

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.sample
import kotlinx.coroutines.launch

/** Keeps downloads going with the screen off or the app in the background, with a progress notification. */
class DownloadService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var watch: Job? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val nm = getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26 && nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Downloads", NotificationManager.IMPORTANCE_LOW))
            nm.createNotificationChannel(NotificationChannel(DONE_CHANNEL, "Finished downloads", NotificationManager.IMPORTANCE_DEFAULT))
        }
        ServiceCompat.startForeground(this, ID, build(emptyList()),
            if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC else 0)
        if (watch == null) {
            val app = VidGrabApp.instance
            val seen = mutableSetOf<String>()
            watch = scope.launch {
                @OptIn(kotlinx.coroutines.FlowPreview::class)
                app.board.sample(500).collect { list ->
                    val active = list.filter { it.active }
                    list.filter { it.status == "done" && it.id !in seen }.forEach {
                        seen += it.id
                        if (!app.inForeground) nm.notify(it.id.hashCode(), NotificationCompat.Builder(this@DownloadService, DONE_CHANNEL)
                            .setSmallIcon(R.drawable.ic_notify).setContentTitle(it.title.ifEmpty { "Download finished" })
                            .setContentText(it.detail).setContentIntent(openApp()).setAutoCancel(true).build())
                    }
                    if (active.isEmpty()) {
                        ServiceCompat.stopForeground(this@DownloadService, ServiceCompat.STOP_FOREGROUND_REMOVE)
                        stopSelf()
                    } else nm.notify(ID, build(active))
                }
            }
        }
        return START_NOT_STICKY
    }

    private fun openApp() = PendingIntent.getActivity(this, 0,
        Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    private fun build(active: List<Item>): Notification {
        val running = active.filter { it.status != "queued" }
        val pct = if (running.isEmpty()) 0 else running.map { it.percent }.average().toInt()
        val title = when (active.size) {
            0 -> "VidGrab"
            1 -> active[0].title.ifEmpty { active[0].url }
            else -> "${active.size} downloads"
        }
        return NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle(title)
            .setContentText(active.firstOrNull()?.detail ?: "Working…")
            .setProgress(100, pct, running.isEmpty())
            .setOngoing(true).setOnlyAlertOnce(true).setSilent(true)
            .setContentIntent(openApp())
            .build()
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    companion object {
        const val CHANNEL = "downloads"
        const val DONE_CHANNEL = "finished"
        const val ID = 7
    }
}
