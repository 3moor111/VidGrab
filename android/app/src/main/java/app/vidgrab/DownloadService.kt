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

/**
 * Keeps downloads going with the screen off or the app in the background, with a progress
 * notification that can pause, resume and stop them. With only paused downloads left the service
 * stops and leaves a plain notification behind, whose Resume starts it again.
 */
class DownloadService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var watch: Job? = null
    private var lastStart = 0

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        lastStart = startId
        val app = VidGrabApp.instance
        val nm = getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26 && nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(NotificationChannel(CHANNEL, tr("Downloads"), NotificationManager.IMPORTANCE_LOW))
            nm.createNotificationChannel(NotificationChannel(DONE_CHANNEL, tr("Finished downloads"), NotificationManager.IMPORTANCE_DEFAULT))
        }
        when (intent?.action) {        // a notification button
            ACTION_PAUSE -> app.pauseAll()
            ACTION_RESUME -> app.resumeAll()
            ACTION_STOP -> app.cancelAll()
        }
        // draw what's happening now: a blank notification here would flash over the progress
        ServiceCompat.startForeground(this, ID, build(app.board.value),
            if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC else 0)
        if (watch == null) {
            val seen = mutableSetOf<String>()
            watch = scope.launch {
                @OptIn(kotlinx.coroutines.FlowPreview::class)
                app.board.sample(500).collect { list ->
                    list.filter { it.status == "done" && it.id !in seen }.forEach {
                        seen += it.id
                        if (!app.inForeground) nm.notify(it.id.hashCode(), NotificationCompat.Builder(this@DownloadService, DONE_CHANNEL)
                            .setSmallIcon(R.drawable.ic_notify).setContentTitle(it.title.ifEmpty { tr("Download finished") })
                            .setContentText(it.detail).setContentIntent(openApp()).setAutoCancel(true).build())
                    }
                    if (list.none { it.active }) {
                        val paused = list.any { it.paused }
                        // paused only: nothing to keep alive, but keep the notification and its Resume
                        ServiceCompat.stopForeground(this@DownloadService,
                            if (paused) ServiceCompat.STOP_FOREGROUND_DETACH else ServiceCompat.STOP_FOREGROUND_REMOVE)
                        if (paused) nm.notify(ID, build(list)) else nm.cancel(ID)
                        watch = null
                        stopSelf(lastStart)   // not if a button press started us again meanwhile
                        cancel()
                    } else nm.notify(ID, build(list))
                }
            }
        }
        return START_NOT_STICKY
    }

    private fun openApp() = PendingIntent.getActivity(this, 0,
        Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    /** A button: brings the service up (or reaches the running one) with that action. */
    private fun button(action: String, label: String, icon: Int): NotificationCompat.Action {
        val i = Intent(this, DownloadService::class.java).setAction(action)
        val code = action.hashCode()
        val flags = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        val pi = if (Build.VERSION.SDK_INT >= 26) PendingIntent.getForegroundService(this, code, i, flags)
                 else PendingIntent.getService(this, code, i, flags)
        return NotificationCompat.Action(icon, label, pi)
    }

    private fun build(board: List<Item>): Notification {
        val active = board.filter { it.active }
        val paused = board.filter { it.paused }
        val shown = active + paused
        val running = active.filter { it.status != "queued" }
        val pct = when {
            running.isNotEmpty() -> running.map { it.percent }.average().toInt()
            paused.isNotEmpty() -> paused.map { it.percent }.average().toInt()
            else -> 0
        }
        val title = when (shown.size) {
            0 -> "VidGrab"
            1 -> shown[0].title.ifEmpty { shown[0].url }
            else -> tr("{n} downloads", "n" to shown.size)
        }
        // one download: its own line ("12.4 MB of 40 MB · 1:05 left"); several: the one in front
        // plus how many are going, waiting and paused
        val lead = running.firstOrNull() ?: active.firstOrNull() ?: paused.firstOrNull()
        val waiting = active.size - running.size
        val text = when {
            lead == null -> tr("Starting…")
            shown.size == 1 -> I18n.line(tr(lead.detail))
            else -> listOfNotNull(
                if (running.isNotEmpty()) tr("{n} running", "n" to running.size) else null,
                if (waiting > 0) tr("{n} waiting", "n" to waiting) else null,
                if (paused.isNotEmpty()) tr("{n} paused", "n" to paused.size) else null,
                tr(lead.detail).takeIf { it.isNotBlank() && !lead.paused },
            ).joinToString(" · ").let(I18n::line)
        }
        val all = shown.size > 1
        val b = NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle(title)
            .setContentText(text)
            .setProgress(100, pct, running.isEmpty() && paused.isEmpty())
            .setOngoing(active.isNotEmpty()).setOnlyAlertOnce(true).setSilent(true)
            .setContentIntent(openApp())
        if (active.any { it.pausable })
            b.addAction(button(ACTION_PAUSE, tr(if (all) "Pause all" else "Pause"), android.R.drawable.ic_media_pause))
        if (paused.isNotEmpty())
            b.addAction(button(ACTION_RESUME, tr(if (paused.size > 1) "Resume all" else "Resume"), android.R.drawable.ic_media_play))
        if (shown.isNotEmpty())
            b.addAction(button(ACTION_STOP, tr(if (all) "Stop all" else "Stop"), android.R.drawable.ic_menu_close_clear_cancel))
        return b.build()
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    companion object {
        const val CHANNEL = "downloads"
        const val DONE_CHANNEL = "finished"
        const val ID = 7
        const val ACTION_PAUSE = "app.vidgrab.PAUSE"
        const val ACTION_RESUME = "app.vidgrab.RESUME"
        const val ACTION_STOP = "app.vidgrab.STOP"
    }
}
