package app.vidgrab

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.widget.RemoteViews
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat

/**
 * Two ways to hand VidGrab a copied link from outside the app: a home screen widget and an
 * optional notification that stays. Both only open the app, which then reads the clipboard:
 * Android 10+ hands the clipboard to the app that has focus and to nothing in the background,
 * so neither can show or download the link by itself.
 */
object QuickAdd {
    const val ACTION_PASTE = "app.vidgrab.PASTE"
    private const val CHANNEL = "quick"
    private const val ID = 7001

    private fun paste(ctx: Context): PendingIntent = PendingIntent.getActivity(ctx, ID,
        Intent(ctx, MainActivity::class.java).setAction(ACTION_PASTE)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

    /** The shapes in the widget picker. They differ only in their layout. */
    private val widgetKinds = listOf(
        LinkWidget::class.java to R.layout.widget_link,
        ClearWidget::class.java to R.layout.widget_clear,
        LightWidget::class.java to R.layout.widget_light,
        SmallWidget::class.java to R.layout.widget_small,
    )

    fun widgetViews(ctx: Context, layout: Int) = RemoteViews(ctx.packageName, layout).apply {
        setTextViewText(R.id.widget_hint, tr("Paste a video link"))
        setOnClickPendingIntent(R.id.widget_root, paste(ctx))
    }

    /** Draws the widgets again and shows or removes the notification, as the settings say now. */
    fun refresh(ctx: Context, on: Boolean) {
        val widgets = AppWidgetManager.getInstance(ctx)
        for ((kind, layout) in widgetKinds) {
            val ids = widgets.getAppWidgetIds(ComponentName(ctx, kind))
            if (ids.isNotEmpty()) widgets.updateAppWidget(ids, widgetViews(ctx, layout))
        }

        // the phone only wakes VidGrab after a restart or an update while the notification is on
        ctx.packageManager.setComponentEnabledSetting(ComponentName(ctx, QuickRestore::class.java),
            if (on) PackageManager.COMPONENT_ENABLED_STATE_ENABLED else PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
            PackageManager.DONT_KILL_APP)

        val nm = NotificationManagerCompat.from(ctx)
        if (!on) { nm.cancel(ID); return }
        if (Build.VERSION.SDK_INT >= 26) nm.createNotificationChannel(
            NotificationChannel(CHANNEL, tr("Paste button"), NotificationManager.IMPORTANCE_LOW))
        val open = paste(ctx)
        val note = NotificationCompat.Builder(ctx, CHANNEL)
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle(tr("Download a copied link"))
            .setContentText(tr("Copy a video link, then tap here."))
            .setContentIntent(open)
            .addAction(0, tr("Paste"), open)
            .setOngoing(true).setSilent(true).setShowWhen(false)
            .build()
        // without the notification permission there is nothing to show
        runCatching { nm.notify(ID, note) }
    }
}

abstract class PasteWidget(private val layout: Int) : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        manager.updateAppWidget(ids, QuickAdd.widgetViews(context, layout))
    }
}

class LinkWidget : PasteWidget(R.layout.widget_link)       // dark, yellow button
class ClearWidget : PasteWidget(R.layout.widget_clear)     // see-through, the wallpaper shows
class LightWidget : PasteWidget(R.layout.widget_light)     // white, quiet
class SmallWidget : PasteWidget(R.layout.widget_small)     // one see-through round button

/** After a restart or an update: starting the app's process is enough, it posts the notification. */
class QuickRestore : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {}
}
