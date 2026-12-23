package app.vidgrab

import android.app.Activity
import android.app.WallpaperManager
import android.appwidget.AppWidgetManager
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ComponentName
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Shader
import android.os.Bundle
import android.view.Gravity
import android.widget.FrameLayout

/**
 * Debug builds only: the emulator check drives the widget through this.
 *  --es do clip  --es text URL   put a link on the clipboard
 *  --es do wallpaper             a colourful wallpaper, so the glass has something to show through
 *  --es do pin                   ask the launcher to place the widget (it shows its own dialog)
 *  --es do show                  draw the widget's real RemoteViews over that wallpaper, here
 *  --es do lang  --es text ar    switch the app's language
 */
class DebugActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val text = intent.getStringExtra("text").orEmpty()
        when (intent.getStringExtra("do")) {
            "clip" -> {
                (getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText("link", text))
                finish()
            }
            "wallpaper" -> {
                WallpaperManager.getInstance(this).setBitmap(wall(1080, 2400))
                finish()
            }
            "pin" -> {
                AppWidgetManager.getInstance(this).requestPinAppWidget(ComponentName(this, QuickWidget::class.java), null, null)
                finish()
            }
            "lang" -> {
                VidGrabApp.instance.settings.update { it.copy(language = text) }
                finish()
            }
            "show" -> {
                val root = FrameLayout(this)
                root.background = android.graphics.drawable.BitmapDrawable(resources, wall(1080, 2400))
                val v = QuickWidget.views(this).apply(this, root)
                val d = resources.displayMetrics.density
                root.addView(v, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, (72 * d).toInt(), Gravity.TOP).apply {
                    setMargins((16 * d).toInt(), (220 * d).toInt(), (16 * d).toInt(), 0)
                })
                setContentView(root)
            }
            else -> finish()
        }
    }

    private fun wall(w: Int, h: Int): Bitmap {
        val b = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val c = Canvas(b)
        c.drawColor(Color.rgb(20, 22, 48))
        val blobs = listOf(
            floatArrayOf(.2f, .18f, .7f) to Color.rgb(90, 50, 190), floatArrayOf(.9f, .32f, .6f) to Color.rgb(235, 95, 60),
            floatArrayOf(.15f, .62f, .65f) to Color.rgb(20, 165, 175), floatArrayOf(.85f, .85f, .6f) to Color.rgb(160, 55, 150),
            floatArrayOf(.5f, .98f, .45f) to Color.rgb(245, 175, 60),
        )
        val p = Paint(Paint.ANTI_ALIAS_FLAG)
        for ((f, col) in blobs) {
            val r = f[2] * w
            p.shader = RadialGradient(f[0] * w, f[1] * h, r, col, Color.argb(0, Color.red(col), Color.green(col), Color.blue(col)), Shader.TileMode.CLAMP)
            c.drawCircle(f[0] * w, f[1] * h, r, p)
        }
        return b
    }
}
