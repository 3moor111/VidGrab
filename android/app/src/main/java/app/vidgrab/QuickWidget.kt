package app.vidgrab

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.view.View
import android.widget.RemoteViews

/**
 * The see-through home-screen widget: a bar of clear glass that opens [QuickGrabActivity],
 * which downloads the link you just copied. Widgets can't read the clipboard, so the tap does.
 */
class QuickWidget : AppWidgetProvider() {
    override fun onUpdate(ctx: Context, mgr: AppWidgetManager, ids: IntArray) {
        ids.forEach { mgr.updateAppWidget(it, views(ctx)) }
    }

    companion object {
        fun views(ctx: Context): RemoteViews = RemoteViews(ctx.packageName, R.layout.widget_quick).apply {
            setTextViewText(R.id.widget_title, tr("Download the link you copied"))
            setTextViewText(R.id.widget_hint, tr("Copy a video link, then tap here"))
            setInt(R.id.widget_root, "setLayoutDirection", if (I18n.rtl) View.LAYOUT_DIRECTION_RTL else View.LAYOUT_DIRECTION_LTR)
            val open = Intent(ctx, QuickGrabActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)
            setOnClickPendingIntent(R.id.widget_root,
                PendingIntent.getActivity(ctx, 0, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
        }

        /** Redraw placed widgets, e.g. after the app's language changed. */
        fun refresh(ctx: Context) {
            val mgr = AppWidgetManager.getInstance(ctx)
            val ids = runCatching { mgr.getAppWidgetIds(ComponentName(ctx, QuickWidget::class.java)) }.getOrNull() ?: return
            if (ids.isNotEmpty()) ids.forEach { mgr.updateAppWidget(it, views(ctx)) }
        }
    }
}
