package app.vidgrab.ui

import app.vidgrab.tr
import android.view.ViewGroup
import androidx.annotation.OptIn
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Fullscreen
import androidx.compose.material.icons.filled.FullscreenExit
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.DialogWindowProvider
import androidx.compose.ui.platform.LocalView
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.hls.HlsMediaSource
import androidx.media3.exoplayer.source.MediaSource
import androidx.media3.exoplayer.source.MergingMediaSource
import androidx.media3.exoplayer.source.ProgressiveMediaSource
import androidx.media3.ui.PlayerView
import org.json.JSONObject

private val SPEEDS = listOf("0.5×", "1×", "1.25×", "1.5×", "2×")

/** Streams the link before downloading (the desktop's libmpv preview), with quality and speed choices. */
@OptIn(UnstableApi::class)
@Composable
fun PreviewPlayer(sources: List<JSONObject>, defaultIndex: Int, title: String, onClose: () -> Unit) {
    val ctx = LocalContext.current
    val p = LocalPalette.current
    var index by remember { mutableIntStateOf(defaultIndex.coerceIn(0, sources.size - 1)) }
    var speed by remember { mutableStateOf("1×") }
    var fullscreen by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val player = remember { ExoPlayer.Builder(ctx).build() }

    fun mediaSource(src: JSONObject): MediaSource {
        val headers = mutableMapOf<String, String>()
        src.optJSONObject("headers")?.let { h -> h.keys().forEach { k -> headers[k] = h.getString(k) } }
        val ua = headers.remove("User-Agent")
        // Generous timeouts: the engine's relay (MEGA, Abyss, converted streams) may need a few
        // tries to reach the file host before it answers.
        val f = DefaultHttpDataSource.Factory().setAllowCrossProtocolRedirects(true)
            .setConnectTimeoutMs(15_000).setReadTimeoutMs(30_000)
            .setDefaultRequestProperties(headers)
        if (ua != null) f.setUserAgent(ua)
        fun one(url: String, hls: Boolean): MediaSource =
            if (hls) HlsMediaSource.Factory(f).createMediaSource(MediaItem.Builder().setUri(url).setMimeType(MimeTypes.APPLICATION_M3U8).build())
            else ProgressiveMediaSource.Factory(ChunkedDataSource.Factory(f)).createMediaSource(MediaItem.fromUri(url))
        val v = one(src.getString("video"), src.optBoolean("hls"))
        val a = src.optString("audio").takeIf { it.isNotEmpty() && it != "null" }
        return if (a != null) MergingMediaSource(true, v, one(a, src.optBoolean("audio_hls"))) else v
    }

    /** The engine's converted stream (ordinary H.264 as MPEG-TS) for a video this device can't decode. */
    fun convertedSource(src: JSONObject): MediaSource =
        ProgressiveMediaSource.Factory(DefaultHttpDataSource.Factory().setReadTimeoutMs(30_000))
            .createMediaSource(MediaItem.fromUri(src.getString("convert")))

    val failed = remember { mutableSetOf<Int>() }
    var retried by remember { mutableStateOf(false) }
    var converting by remember { mutableStateOf(false) }
    LaunchedEffect(index) {
        val pos = player.currentPosition
        error = null
        retried = false
        converting = false
        player.setMediaSource(mediaSource(sources[index]), pos)
        player.prepare()
        player.playWhenReady = true
    }
    LaunchedEffect(speed) { player.setPlaybackSpeed(speed.removeSuffix("×").toFloat()) }
    // File hosts drop a request now and then: try the same quality again once, then the other
    // qualities, before telling the user the preview can't play.
    DisposableEffect(Unit) {
        val l = object : Player.Listener {
            override fun onPlayerError(e: PlaybackException) {
                val app = ctx.applicationContext as? app.vidgrab.VidGrabApp
                app?.engine?.log("preview ${sources[index].optString("label")} failed: ${e.errorCodeName} ${e.cause ?: ""}")
                // The decoder refused the video itself (H.264 4:4:4, 10-bit…): play the engine's
                // converted stream instead. Every quality of the link is usually encoded the same.
                val decoding = e.errorCode in PlaybackException.ERROR_CODE_DECODER_INIT_FAILED..PlaybackException.ERROR_CODE_DECODING_RESOURCES_RECLAIMED
                val src = sources[index]
                if (decoding && !converting && src.optString("convert").startsWith("http")) {
                    converting = true
                    app?.engine?.log("preview ${src.optString("label")}: playing the converted stream")
                    player.setMediaSource(convertedSource(src))
                    player.prepare()
                    player.playWhenReady = true
                    return
                }
                if (!retried && !converting) {
                    retried = true
                    val pos = player.currentPosition
                    player.setMediaSource(mediaSource(sources[index]), pos)
                    player.prepare()
                    return
                }
                failed += index
                val next = sources.indices.firstOrNull { it !in failed }
                if (next != null) { retried = false; index = next }
                else error = tr("This video can't be previewed here ({code}). It can still be downloaded.", "code" to e.errorCodeName)
            }
        }
        player.addListener(l)
        onDispose { player.removeListener(l); player.release() }
    }

    val body = @Composable { m: Modifier ->
        Box(m.background(Color.Black)) {
            AndroidView({ c ->
                PlayerView(c).apply {
                    layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
                    setShowBuffering(PlayerView.SHOW_BUFFERING_ALWAYS)
                    this.player = player
                }
            }, Modifier.fillMaxSize(), update = { it.player = player })
            // full screen: clear of the camera cutout, and of the bars when swiped into view
            Row(Modifier.align(Alignment.TopEnd)
                .then(if (fullscreen) Modifier.windowInsetsPadding(WindowInsets.safeDrawing) else Modifier)
                .padding(8.dp), horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalAlignment = Alignment.CenterVertically) {
                if (sources.size > 1) Select(sources[index].optString("label"), sources.map { it.optString("label") },
                    { l -> index = sources.indexOfFirst { it.optString("label") == l } }, width = 110.dp, description = tr("Preview quality"))
                Select(speed, SPEEDS, { speed = it }, width = 90.dp, description = tr("Playback speed"))
                SmallIconButton(if (fullscreen) Icons.Default.FullscreenExit else Icons.Default.Fullscreen,
                    tr(if (fullscreen) "Exit full screen" else "Full screen"), Color.White) { fullscreen = !fullscreen }
                SmallIconButton(Icons.Default.Close, tr("Close player"), Color.White) { if (fullscreen) fullscreen = false else onClose() }
            }
            error?.let {
                androidx.compose.material3.Text(it, style = Type.body, color = Color.White,
                    modifier = Modifier.align(Alignment.Center).background(Color(0xCC101214)).padding(16.dp))
            }
        }
    }

    if (fullscreen) {
        Dialog({ fullscreen = false }, DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
            // hide the status and navigation bars, as video players do; a swipe from the edge shows them
            val view = LocalView.current
            DisposableEffect(view) {
                val window = (view.parent as? DialogWindowProvider)?.window
                val bars = window?.let { WindowCompat.getInsetsController(it, view) }
                window?.attributes = window?.attributes?.apply {
                    if (android.os.Build.VERSION.SDK_INT >= 28) layoutInDisplayCutoutMode =
                        android.view.WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
                }
                bars?.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                bars?.hide(WindowInsetsCompat.Type.systemBars())
                onDispose { bars?.show(WindowInsetsCompat.Type.systemBars()) }
            }
            body(Modifier.fillMaxSize())
        }
    } else body(Modifier.fillMaxSize())
}
