package app.vidgrab.ui

import android.content.ClipboardManager
import android.content.Context
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.ContentPaste
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.vidgrab.Item
import app.vidgrab.Preview
import app.vidgrab.VidGrabApp
import coil.compose.AsyncImage
import kotlinx.coroutines.delay
import org.json.JSONObject

// a link ends at whitespace or where the next one starts (two links pasted with no space between)
val URL_RE = Regex("""https?://\S+?(?=https?://|\s|$)""")
val VIDEO_QUALITIES = listOf("Best", "2160p", "1440p", "1080p", "720p", "480p", "360p")
val AUDIO_QUALITIES = listOf("320 kbps", "256 kbps", "192 kbps", "128 kbps")

fun fmtEta(s: Double?): String {
    if (s == null || s <= 0) return ""
    val t = s.toInt(); val h = t / 3600; val m = t % 3600 / 60; val sec = t % 60
    return if (h > 0) "%d:%02d:%02d".format(h, m, sec) else "%d:%02d".format(m, sec)
}

fun niceDate(d: String?): String = runCatching {
    val months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")
    "${d!!.substring(6, 8).toInt()} ${months[d.substring(4, 6).toInt() - 1]} ${d.substring(0, 4)}"
}.getOrDefault("")

fun count(n: Long, noun: String): String {
    if (n <= 0) return ""
    for ((div, suf) in listOf(1e9 to "B", 1e6 to "M", 1e3 to "K")) {
        if (n >= div) {
            val v = n / div
            val num = if (v < 10) "%.1f".format(v).trimEnd('0').trimEnd('.') else "%.0f".format(v)
            return "$num$suf ${noun}s"
        }
    }
    return "$n $noun" + if (n != 1L) "s" else ""
}

/** (menu label, value) pairs: this link's real qualities once checked, else generic caps. */
fun qualityItems(video: Boolean, info: JSONObject?): List<Pair<String, Int>> {
    val vo = info?.optJSONArray("video_options")
    val ao = info?.optJSONArray("audio_options")
    if (video && vo != null && vo.length() > 0) return (0 until vo.length()).map { vo.getJSONObject(it) }.map { o ->
        val size = o.optDouble("size", 0.0).toLong()
        o.optString("label") + (if (size > 0) "  ·  " + VidGrabApp.fmtBytes(size) else "") to o.optInt("res")
    }
    if (!video && ao != null && ao.length() > 0) return (0 until ao.length()).map { ao.getJSONObject(it) }.map { o ->
        val size = o.optDouble("size", 0.0).toLong()
        "${o.optInt("kbps")} kbps" + (if (size > 0) "  ·  " + VidGrabApp.fmtBytes(size) else "") to o.optInt("kbps")
    }
    return if (video) VIDEO_QUALITIES.map { it to if (it == "Best") 0 else it.removeSuffix("p").toInt() }
    else AUDIO_QUALITIES.map { it to it.split(" ")[0].toInt() }
}

/** The saved choice is a ceiling: the best real quality at or under it. */
fun pickQuality(items: List<Pair<String, Int>>, pref: String): String {
    val cap = Regex("\\d+").find(pref)?.value?.toInt() ?: 0
    if (cap == 0) return items.first().first
    return items.firstOrNull { it.second in 1..cap }?.first ?: items.last().first
}

@Composable
fun DownloadScreen(wide: Boolean) {
    val app = VidGrabApp.instance
    val settings by app.settings.flow.collectAsState()
    val preview by app.preview.collectAsState()
    val board by app.board.collectAsState()
    val shared by app.sharedLink.collectAsState()
    var link by app.link      // kept by the app, so it survives a trip to another tab
    var flash by remember { mutableStateOf(false) }
    var playing by remember { mutableStateOf(false) }
    val ctx = LocalContext.current
    val focus = LocalFocusManager.current
    val video = settings.mode.startsWith("Video")
    val info = preview?.info
    val items = qualityItems(video, info)
    var quality by remember(video, info) {
        mutableStateOf(pickQuality(items, if (video) settings.videoQuality else settings.audioBitrate))
    }

    // a link arrived from the share sheet
    LaunchedEffect(shared) {
        shared?.let { s ->
            val urls = URL_RE.findAll(s).map { it.value }.toList()
            if (urls.isNotEmpty()) { link = urls.joinToString(" "); app.probe(urls.last()) }
            app.sharedLink.value = null
        }
    }
    // read the link a moment after typing stops
    LaunchedEffect(link) {
        delay(500)
        val urls = URL_RE.findAll(link).map { it.value }.toList()
        if (urls.isEmpty()) { app.clearPreview(); playing = false } else if (preview?.url != urls.last()) { playing = false; app.probe(urls.last()) }
    }
    LaunchedEffect(flash) { if (flash) { delay(900); flash = false } }

    fun start() {
        val urls = URL_RE.findAll(link).map { it.value }.distinct().toList()
        if (urls.isEmpty()) { flash = true; return }
        val v = items.firstOrNull { it.first == quality }?.second ?: 0
        val q = if (video) (if (v == 0 || quality == items.first().first) "best" else v.toString()) else (if (v == 0) "320" else v.toString())
        app.startDownloads(urls, !video, q, settings.playlist)
        link = ""
        playing = false
        app.clearPreview()
        focus.clearFocus()
    }

    fun paste() {
        val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        val text = cm.primaryClip?.getItemAt(0)?.coerceToText(ctx)?.toString().orEmpty()
        val urls = URL_RE.findAll(text).map { it.value }.toList()
        if (urls.isNotEmpty()) link = urls.joinToString(" ") else flash = true
    }

    val pass = @Composable {
        LinkPass(link, { link = it }, flash, ::paste, ::start, video, items, quality,
            onQuality = { label ->
                quality = label
                val v = items.firstOrNull { it.first == label }?.second ?: 0
                if (video) app.settings.update { it.copy(videoQuality = if (v == 0 || label == items.first().first) "Best" else "${v}p") }
                else app.settings.update { it.copy(audioBitrate = "$v kbps") }
            },
            onMode = { m -> app.settings.update { it.copy(mode = m) } },
            playlist = settings.playlist,
            onPlaylist = { on -> app.settings.update { it.copy(playlist = on) }; URL_RE.findAll(link).lastOrNull()?.let { app.clearPreview(); app.probe(it.value) } },
        )
    }
    val previewCard = @Composable {
        AnimatedVisibility(preview != null) {
            preview?.let { PreviewCard(it, playing, { playing = it }, onRetry = { app.clearPreview(); app.probe(it.url) }, onClose = { link = ""; app.clearPreview(); playing = false }) }
        }
    }
    val boardView = @Composable { m: Modifier ->
        Board("Departures", board.filter { it.kind == Item.Kind.Download },
            "Nothing downloading yet",
            "Paste a link above and press Download. Each download gets a row here with its progress.",
            Item.Kind.Download, m)
    }

    if (wide && preview != null) {
        // Link and downloads on the left, the video beside them, in view without scrolling
        Row(Modifier.fillMaxSize().padding(24.dp), horizontalArrangement = Arrangement.spacedBy(24.dp)) {
            Column(Modifier.weight(1f).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                pass(); boardView(Modifier.fillMaxWidth())
            }
            Column(Modifier.weight(1.15f).verticalScroll(rememberScrollState())) { previewCard() }
        }
    } else if (wide) {
        // Nothing to show beside the link: one centred column, not a half-empty screen
        Box(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp), contentAlignment = Alignment.TopCenter) {
            Column(Modifier.widthIn(max = 920.dp).fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                pass(); boardView(Modifier.fillMaxWidth())
            }
        }
    } else {
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            pass(); previewCard(); boardView(Modifier.fillMaxWidth())
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun LinkPass(
    link: String, onLink: (String) -> Unit, flash: Boolean, onPaste: () -> Unit, onStart: () -> Unit,
    video: Boolean, items: List<Pair<String, Int>>, quality: String, onQuality: (String) -> Unit,
    onMode: (String) -> Unit, playlist: Boolean, onPlaylist: (Boolean) -> Unit,
) {
    val p = LocalPalette.current
    val fr = remember { FocusRequester() }
    PassCard(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(18.dp)) {
            Text("LINK", style = Type.label, color = p.steel)
            Spacer(Modifier.height(6.dp))
            Row(
                Modifier.fillMaxWidth().heightIn(min = 52.dp).clip(RControl).background(p.field)
                    .border(if (flash) 2.dp else 1.dp, if (flash) p.errorText else p.line, RControl),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(Modifier.weight(1f).padding(horizontal = 14.dp, vertical = 12.dp)) {
                    if (link.isEmpty()) Text("Paste a video link (YouTube, TikTok, Facebook, X…)", style = Type.entry,
                        color = if (flash) p.errorText else p.steel, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    BasicTextField(
                        link, onLink, singleLine = true, textStyle = Type.entry.copy(color = p.ink),
                        cursorBrush = SolidColor(p.ink),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Go, autoCorrectEnabled = false),
                        keyboardActions = KeyboardActions(onGo = { onStart() }),
                        modifier = Modifier.fillMaxWidth().focusRequester(fr).semantics { contentDescription = "Video link" },
                    )
                }
                if (link.isNotEmpty()) SmallIconButton(Icons.Default.Close, "Clear link", p.steel) { onLink("") }
                Row(
                    Modifier.padding(end = 6.dp).clip(RSmall).clickable(onClick = onPaste).padding(horizontal = 10.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(Icons.Default.ContentPaste, null, tint = p.ink, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text("Paste", style = Type.link, color = p.ink)
                }
            }
            Spacer(Modifier.height(14.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp),
                itemVerticalAlignment = Alignment.CenterVertically) {
                Column {
                    Text("FORMAT", style = Type.label, color = p.steel)
                    Spacer(Modifier.height(4.dp))
                    Toggle(listOf("MP4 video", "MP3 audio"), if (video) "MP4 video" else "MP3 audio",
                        { onMode(if (it == "MP4 video") "Video (MP4)" else "Audio (MP3)") }, width = 220.dp)
                }
                Column {
                    Text("QUALITY", style = Type.label, color = p.steel)
                    Spacer(Modifier.height(4.dp))
                    Select(quality, items.map { it.first }, onQuality, width = 200.dp, description = "Quality")
                }
                Column {
                    Text("PLAYLIST", style = Type.label, color = p.steel)
                    Row(Modifier.height(48.dp), verticalAlignment = Alignment.CenterVertically) {
                        VSwitch(playlist, onPlaylist, "Whole playlist")
                        Spacer(Modifier.width(8.dp))
                        Text("Whole playlist", style = Type.control, color = p.ink)
                    }
                }
                Column {
                    Spacer(Modifier.height(18.dp))
                    YellowButton("Download", onStart, Modifier.width(170.dp))
                }
            }
        }
    }
}

@Composable
private fun PreviewCard(pv: Preview, playing: Boolean, onPlaying: (Boolean) -> Unit, onRetry: () -> Unit, onClose: () -> Unit) {
    val p = LocalPalette.current
    val info = pv.info
    PassCard(Modifier.fillMaxWidth()) {
        Column {
            BoxWithConstraints(Modifier.fillMaxWidth().aspectRatio(16f / 9f).background(p.stage)) {
                when {
                    playing && pv.sources.isNotEmpty() -> PreviewPlayer(pv.sources, pv.defaultSource, info?.optString("title").orEmpty()) { onPlaying(false) }
                    else -> {
                        val thumb = info?.optString("thumbnail")?.takeIf { it.isNotEmpty() && it != "null" }
                        if (thumb != null) {
                            // some hosts (Abyss) only serve the poster with their Referer
                            val req = coil.request.ImageRequest.Builder(LocalContext.current).data(thumb).apply {
                                info.optJSONObject("thumbnail_headers")?.let { h -> h.keys().forEach { k -> addHeader(k, h.getString(k)) } }
                            }.build()
                            AsyncImage(req, null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
                        }
                        if (pv.loading) Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                            CircularProgressIndicator(color = p.yellow, strokeWidth = 3.dp)
                        }
                        if (pv.sources.isNotEmpty()) Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                            Box(Modifier.size(68.dp).clip(CircleShape).background(Color(0xCC101214)).clickable { onPlaying(true) }
                                .semantics { contentDescription = "Play preview" }, contentAlignment = Alignment.Center) {
                                Icon(Icons.Default.PlayArrow, null, tint = p.yellow, modifier = Modifier.size(40.dp))
                            }
                        }
                        val dur = info?.optDouble("duration")?.takeIf { !it.isNaN() }
                        val badge = if (info?.optBoolean("is_live") == true) "LIVE" else fmtEta(dur)
                        if (badge.isNotEmpty()) Box(Modifier.align(Alignment.BottomEnd).padding(10.dp).clip(RSmall)
                            .background(Color(0xE6101214)).padding(horizontal = 8.dp, vertical = 3.dp)) {
                            Text(badge, style = Type.label, color = Color.White)
                        }
                    }
                }
            }
            Row(Modifier.padding(start = 18.dp, end = 6.dp, top = 14.dp, bottom = 16.dp)) {
                Column(Modifier.weight(1f)) {
                    when {
                        pv.loading -> {
                            Text("Reading the link…", style = Type.heading, color = p.ink)
                            Text(pv.url, style = Type.small, color = p.steel, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        pv.error != null -> {
                            Text("Couldn't read this link", style = Type.heading, color = p.errorText)
                            Spacer(Modifier.height(4.dp))
                            Text(pv.error, style = Type.body, color = p.ink)
                            Spacer(Modifier.height(6.dp))
                            Text("You can still press Download to try anyway.", style = Type.small, color = p.steel)
                            TextBtn("Try again", onRetry, Modifier.padding(top = 4.dp))
                        }
                        info != null -> {
                            Text(info.optString("title"), style = Type.heading, color = p.ink, maxLines = 3, overflow = TextOverflow.Ellipsis)
                            Spacer(Modifier.height(4.dp))
                            val site = info.optString("domain").ifEmpty { info.optString("site") }
                            val up = info.optString("uploader").takeIf { it != info.optString("site") && it != "null" }.orEmpty()
                            val meta = listOf(site, up, niceDate(info.optString("upload_date")),
                                count(info.optLong("view_count"), "view"), count(info.optLong("like_count"), "like"),
                                if (info.optBoolean("is_playlist")) "playlist of ${info.optString("count", "?")}" else "")
                            Text(meta.filter { it.isNotEmpty() && it != "null" }.joinToString("  ·  "), style = Type.body, color = p.steel)
                            val w = info.optInt("width"); val h = info.optInt("height")
                            val vo = info.optJSONArray("video_options")
                            val details = listOf(
                                if (w > 0 && h > 0) "$w×$h" else if (vo != null && vo.length() > 0) "up to ${vo.getJSONObject(0).optString("label")}" else "",
                                if (info.optInt("fps") > 0) "${info.optInt("fps")} fps" else "",
                                info.optString("vcodec").takeIf { it != "null" }.orEmpty(),
                                if (info.optDouble("best_size", 0.0) > 0) "~" + VidGrabApp.fmtBytes(info.optDouble("best_size").toLong()) else "",
                                if (info.optInt("audio_source_kbps") > 0) "audio ${info.optInt("audio_source_kbps")} kbps" else "",
                            ).filter { it.isNotEmpty() }
                            if (details.isNotEmpty()) {
                                Spacer(Modifier.height(4.dp))
                                Text(details.joinToString("  ·  "), style = Type.small, color = p.steel)
                            }
                        }
                    }
                }
                SmallIconButton(Icons.Default.Close, "Close preview", p.steel, onClose)
            }
        }
    }
}
