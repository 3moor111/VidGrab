package app.vidgrab

import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.enableEdgeToEdge
import androidx.activity.compose.setContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.slideInVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Download
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import app.vidgrab.ui.Type
import app.vidgrab.ui.URL_RE
import kotlinx.coroutines.delay

/**
 * The glass window the home-screen widget opens: it reads the link that was just copied, shows
 * it over the home screen (blurred behind, where the phone can), and starts the download with
 * one tap. It is a window of its own, not the main app: Android only hands the clipboard to the
 * app whose window has focus, so the widget can't read the link itself.
 */
class QuickGrabActivity : ComponentActivity() {
    private val clip = mutableStateOf<String?>(null)     // null = not read yet; "" = no link
    private var read = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (Build.VERSION.SDK_INT >= 31) {
            window.addFlags(WindowManager.LayoutParams.FLAG_BLUR_BEHIND)
            window.attributes = window.attributes.apply { blurBehindRadius = 48 }
        }
        val app = VidGrabApp.instance
        setContent {
            val dir = if (I18n.rtl) LayoutDirection.Rtl else LayoutDirection.Ltr
            CompositionLocalProvider(LocalLayoutDirection provides dir) {
                val link by clip
                QuickGrab(link, onClose = { finish() }, onOpenApp = {
                    startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    finish()
                })
            }
        }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        // the clipboard comes back empty before the window has focus (Android 10+)
        if (hasFocus && !read) {
            read = true
            val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            val text = runCatching { cm.primaryClip?.getItemAt(0)?.coerceToText(this)?.toString() }.getOrNull().orEmpty()
            clip.value = URL_RE.findAll(text).map { it.value }.distinct().joinToString(" ")
        }
    }

    override fun onStop() {
        super.onStop()
        if (!isChangingConfigurations) finish()       // a glass window left behind would be odd to come back to
    }
}

private val GlassFill = Color(0x29FFFFFF)
private val GlassEdge = Color(0x66FFFFFF)
private val Yellow = Color(0xFFF5C400)
private val InkOnYellow = Color(0xFF101214)
private val Soft = Color(0xC8FFFFFF)

@Composable
private fun QuickGrab(link: String?, onClose: () -> Unit, onOpenApp: () -> Unit) {
    val app = VidGrabApp.instance
    val settings by app.settings.flow.collectAsState()
    val video = settings.mode.startsWith("Video")
    var title by remember(link) { mutableStateOf("") }
    var started by remember { mutableStateOf(false) }
    var shown by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { shown = true }
    LaunchedEffect(link) {
        val url = link?.split(" ")?.lastOrNull()?.takeIf { it.isNotEmpty() } ?: return@LaunchedEffect
        if (link.split(" ").size > 1) return@LaunchedEffect
        val r = runCatching { app.engine.probe(url, settings.playlist) }.getOrNull()
        val t = r?.takeIf { it.optBoolean("ok") }?.optJSONObject("info")?.optString("title")
        if (!t.isNullOrBlank() && t != "null") title = t
    }
    LaunchedEffect(started) { if (started) { delay(1400); onClose() } }

    fun go() {
        val urls = link?.split(" ")?.filter { it.isNotEmpty() }.orEmpty()
        if (urls.isEmpty()) return
        val q = if (video) settings.videoQuality.removeSuffix("p").let { if (it == "Best") "best" else it }
                else settings.audioBitrate.split(" ")[0]
        app.startDownloads(urls, !video, q, settings.playlist, if (urls.size == 1) title.trim() else "")
        started = true
    }

    // the dimmed, blurred home screen: a tap there closes the window
    Box(
        Modifier.fillMaxSize().background(Color(0x33000000))
            .clickable(remember { MutableInteractionSource() }, null, onClick = onClose),
        contentAlignment = Alignment.BottomCenter,
    ) {
        AnimatedVisibility(shown, enter = fadeIn(tween(180)) + slideInVertically(tween(260)) { it / 3 }) {
            val shape = RoundedCornerShape(30.dp)
            Column(
                Modifier.navigationBarsPadding().padding(16.dp).widthIn(max = 520.dp).fillMaxWidth()
                    .clip(shape)
                    .background(Brush.verticalGradient(listOf(Color(0x40FFFFFF), GlassFill, Color(0x1AFFFFFF))))
                    .border(1.dp, Brush.verticalGradient(listOf(Color(0x99FFFFFF), Color(0x33FFFFFF))), shape)
                    .clickable(remember { MutableInteractionSource() }, null) { }   // taps on the glass stay on it
                    .padding(18.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(tr(if (started) "Download started" else "Download the link you copied"), style = Type.heading, color = Color.White)
                        Spacer(Modifier.height(2.dp))
                        Text(
                            when {
                                link == null -> tr("Reading the clipboard…")
                                link.isEmpty() -> tr("No video link on the clipboard. Copy one, then tap again.")
                                title.isNotEmpty() -> I18n.line(title)
                                else -> link
                            },
                            style = Type.body, color = Soft, maxLines = 2, overflow = TextOverflow.Ellipsis,
                        )
                    }
                    Spacer(Modifier.width(14.dp))
                    val ready = !link.isNullOrEmpty() && !started
                    Box(
                        Modifier.size(56.dp).clip(CircleShape).background(if (ready || started) Yellow else Color(0x33FFFFFF))
                            .clickable(enabled = ready) { go() }.semantics { contentDescription = tr("Download") },
                        contentAlignment = Alignment.Center,
                    ) {
                        when {
                            started -> Icon(Icons.Default.Check, null, tint = InkOnYellow, modifier = Modifier.size(30.dp))
                            link == null -> CircularProgressIndicator(color = Color.White, strokeWidth = 2.dp, modifier = Modifier.size(22.dp))
                            else -> Icon(Icons.Default.Download, null, tint = if (ready) InkOnYellow else Soft, modifier = Modifier.size(30.dp))
                        }
                    }
                }
                Spacer(Modifier.height(14.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Chip(tr("MP4 video"), video) { app.settings.update { it.copy(mode = "Video (MP4)") } }
                    Chip(tr("MP3 audio"), !video) { app.settings.update { it.copy(mode = "Audio (MP3)") } }
                    Spacer(Modifier.weight(1f))
                    Text(tr("Open VidGrab"), style = Type.link, color = Color.White,
                        modifier = Modifier.clip(RoundedCornerShape(12.dp)).clickable(onClick = onOpenApp)
                            .padding(horizontal = 10.dp, vertical = 10.dp))
                }
            }
        }
    }
}

@Composable
private fun Chip(text: String, on: Boolean, onClick: () -> Unit) {
    val shape = RoundedCornerShape(18.dp)
    Box(
        Modifier.heightIn(min = 36.dp).clip(shape)
            .background(if (on) Color(0xE6101214) else Color(0x26FFFFFF))
            .border(1.dp, if (on) Color.Transparent else GlassEdge, shape)
            .clickable(onClick = onClick).padding(horizontal = 14.dp),
        contentAlignment = Alignment.Center,
    ) { Text(text, style = Type.link, color = if (on) Yellow else Color.White, maxLines = 1) }
}
