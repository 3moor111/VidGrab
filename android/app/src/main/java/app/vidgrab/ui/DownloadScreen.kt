package app.vidgrab.ui

import app.vidgrab.tr
import app.vidgrab.I18n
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

fun niceDate(d: String?): String = I18n.niceDate(d)

fun count(n: Long, noun: String): String = I18n.count(n, noun)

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
    // the file's name: filled with the video's title once the link is read, editable; "auto" is
    // the title put there for the user, so leaving it as it is keeps the usual naming
    var name by remember { mutableStateOf("") }
    var nameAuto by remember { mutableStateOf("") }
    val ctx = LocalContext.current
    val focus = LocalFocusManager.current
    val video = settings.mode.startsWith("Video")
    val info = preview?.info
    val items = qualityItems(video, info)
    var quality by remember(video, info) {
        mutableStateOf(pickQuality(items, if (video) settings.videoQuality else settings.audioBitrate))
    }

    // coming back to the app with an empty box: the link on the clipboard fills it, the way the
    // browser extension shows the video you just copied. Android only allows reading the
    // clipboard while this window has focus, which is exactly when this runs.
    // Only a clip that is new since the last look is read: Android 12+ shows "VidGrab pasted from
    // your clipboard" on every read, and the description (which carries the clip's time) can be
    // checked without that notice. A clip that was already offered once is not put back either.
    val tick by app.foregroundTick
    LaunchedEffect(tick) {
        if (link.isNotBlank() || app.pasteRequest.value) return@LaunchedEffect
        val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        val desc = cm.primaryClipDescription ?: return@LaunchedEffect
        if (!desc.hasMimeType("text/*")) return@LaunchedEffect
        val stamp = if (android.os.Build.VERSION.SDK_INT >= 26) desc.timestamp else 0L
        if (stamp != 0L && stamp == app.lastClipStamp) return@LaunchedEffect
        val text = cm.primaryClip?.getItemAt(0)?.coerceToText(ctx)?.toString().orEmpty()
        app.lastClipStamp = stamp
        val urls = URL_RE.findAll(text).map { it.value }.toList()
        if (urls.isEmpty()) return@LaunchedEffect
        val joined = urls.joinToString(" ")
        if (joined == app.lastClipText) return@LaunchedEffect
        app.lastClipText = joined
        link = joined
    }

    // the widget or the notification: the copied link replaces what is in the box. Until the
    // window has focus the clipboard reads as empty, so the request waits for the next tick.
    LaunchedEffect(tick, app.pasteRequest.value) {
        if (!app.pasteRequest.value) return@LaunchedEffect
        val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        val clip = cm.primaryClip ?: return@LaunchedEffect
        app.pasteRequest.value = false
        val text = clip.getItemAt(0)?.coerceToText(ctx)?.toString().orEmpty()
        val urls = URL_RE.findAll(text).map { it.value }.toList()
        if (urls.isNotEmpty()) link = urls.joinToString(" ") else flash = true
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
    val oneLink = URL_RE.findAll(link).map { it.value }.distinct().count() == 1
    LaunchedEffect(oneLink) { if (!oneLink) { name = ""; nameAuto = "" } }
    LaunchedEffect(info) {
        val title = info?.optString("title")?.takeIf { it != "null" }?.trim().orEmpty()
        if (title.isNotEmpty() && name.trim() in setOf("", nameAuto.trim())) { name = title; nameAuto = title }
    }

    fun start() {
        val urls = URL_RE.findAll(link).map { it.value }.distinct().toList()
        if (urls.isEmpty()) { flash = true; return }
        val v = items.firstOrNull { it.first == quality }?.second ?: 0
        val q = if (video) (if (v == 0 || quality == items.first().first) "best" else v.toString()) else (if (v == 0) "320" else v.toString())
        val chosen = if (urls.size == 1 && name.trim() != nameAuto.trim()) name.trim() else ""
        app.startDownloads(urls, !video, q, settings.playlist, chosen)
        name = ""; nameAuto = ""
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
            preview?.let { PreviewCard(it, playing, { playing = it }, onRetry = { app.clearPreview(); app.probe(it.url) }, onClose = { link = ""; app.clearPreview(); playing = false },
                name = if (oneLink) name else null, onName = { name = it }, onStart = ::start) }
        }
    }
    val boardView = @Composable { m: Modifier ->
        Board("Departures", board,
            "Nothing downloading yet",
            "Paste a link above and press Download. Each download gets a row here with its progress.",
            m)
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
            Text(tr("LINK"), style = Type.label, color = p.steel)
            Spacer(Modifier.height(6.dp))
            Row(
                Modifier.fillMaxWidth().heightIn(min = 52.dp).clip(RControl).background(p.field)
                    .border(if (flash) 2.dp else 1.dp, if (flash) p.errorText else p.line, RControl),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(Modifier.weight(1f).padding(horizontal = 14.dp, vertical = 12.dp)) {
                    if (link.isEmpty()) Text(tr("Paste a video link (YouTube, TikTok, Facebook, X…)"), style = Type.entry,
                        color = if (flash) p.errorText else p.steel, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    BasicTextField(
                        link, onLink, singleLine = true, textStyle = Type.entry.copy(color = p.ink),
                        cursorBrush = SolidColor(p.ink),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Go, autoCorrectEnabled = false),
                        keyboardActions = KeyboardActions(onGo = { onStart() }),
                        modifier = Modifier.fillMaxWidth().focusRequester(fr).semantics { contentDescription = tr("Video link") },
                    )
                }
                if (link.isNotEmpty()) SmallIconButton(Icons.Default.Close, tr("Clear link"), p.steel) { onLink("") }
                Row(
                    Modifier.padding(end = 6.dp).clip(RSmall).clickable(onClick = onPaste).padding(horizontal = 10.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(Icons.Default.ContentPaste, null, tint = p.ink, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(tr("Paste"), style = Type.link, color = p.ink)
                }
            }
            Spacer(Modifier.height(14.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp),
                itemVerticalAlignment = Alignment.CenterVertically) {
                Column {
                    Text(tr("FORMAT"), style = Type.label, color = p.steel)
                    Spacer(Modifier.height(4.dp))
                    val mp4 = tr("MP4 video"); val mp3 = tr("MP3 audio")
                    Toggle(listOf(mp4, mp3), if (video) mp4 else mp3,
                        { onMode(if (it == mp4) "Video (MP4)" else "Audio (MP3)") }, width = 220.dp)
                }
                Column {
                    Text(tr("QUALITY"), style = Type.label, color = p.steel)
                    Spacer(Modifier.height(4.dp))
                    Select(quality, items.map { it.first }, onQuality, width = 200.dp, labels = { tr(it) }, description = tr("Quality"))
                }
                Column {
                    Text(tr("PLAYLIST"), style = Type.label, color = p.steel)
                    Row(Modifier.height(48.dp), verticalAlignment = Alignment.CenterVertically) {
                        VSwitch(playlist, onPlaylist, tr("Whole playlist"))
                        Spacer(Modifier.width(8.dp))
                        Text(tr("Whole playlist"), style = Type.control, color = p.ink)
                    }
                }
                Column {
                    Spacer(Modifier.height(18.dp))
                    YellowButton(tr("Download"), onStart, Modifier.width(170.dp))
                }
            }
        }
    }
}

@Composable
private fun PreviewCard(pv: Preview, playing: Boolean, onPlaying: (Boolean) -> Unit, onRetry: () -> Unit, onClose: () -> Unit,
                        name: String? = null, onName: (String) -> Unit = {}, onStart: () -> Unit = {}) {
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
                                .semantics { contentDescription = tr("Play preview") }, contentAlignment = Alignment.Center) {
                                Icon(Icons.Default.PlayArrow, null, tint = p.yellow, modifier = Modifier.size(40.dp))
                            }
                        }
                        val dur = info?.optDouble("duration")?.takeIf { !it.isNaN() }
                        val badge = if (info?.optBoolean("is_live") == true) tr("LIVE") else fmtEta(dur)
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
                            Text(tr("Reading the link…"), style = Type.heading, color = p.ink)
                            Text(pv.url, style = Type.small, color = p.steel, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        pv.error != null -> {
                            Text(tr("Couldn't read this link"), style = Type.heading, color = p.errorText)
                            Spacer(Modifier.height(4.dp))
                            Text(pv.error, style = Type.body, color = p.ink)
                            Spacer(Modifier.height(6.dp))
                            Text(tr("You can still press Download to try anyway."), style = Type.small, color = p.steel)
                            TextBtn(tr("Try again"), onRetry, Modifier.padding(top = 4.dp))
                        }
                        info != null -> {
                            Text(I18n.line(info.optString("title")), style = Type.heading, color = p.ink, maxLines = 3, overflow = TextOverflow.Ellipsis)
                            Spacer(Modifier.height(4.dp))
                            val site = info.optString("domain").ifEmpty { info.optString("site") }
                            val up = info.optString("uploader").takeIf { it != info.optString("site") && it != "null" }.orEmpty()
                            val meta = listOf(site, up, niceDate(info.optString("upload_date")),
                                count(info.optLong("view_count"), "view"), count(info.optLong("like_count"), "like"),
                                if (info.optBoolean("is_playlist")) tr("playlist of {n}", "n" to info.optString("count", "?")) else "")
                            Text(I18n.line(meta.filter { it.isNotEmpty() && it != "null" }.joinToString("  ·  ")), style = Type.body, color = p.steel)
                            val w = info.optInt("width"); val h = info.optInt("height")
                            val vo = info.optJSONArray("video_options")
                            val details = listOf(
                                if (w > 0 && h > 0) "$w×$h" else if (vo != null && vo.length() > 0) tr("up to {q}", "q" to vo.getJSONObject(0).optString("label")) else "",
                                if (info.optInt("fps") > 0) tr("{n} fps", "n" to info.optInt("fps")) else "",
                                info.optString("vcodec").takeIf { it != "null" }.orEmpty(),
                                if (info.optDouble("best_size", 0.0) > 0) "~" + VidGrabApp.fmtBytes(info.optDouble("best_size").toLong()) else "",
                                if (info.optInt("audio_source_kbps") > 0) tr("audio {n} kbps", "n" to info.optInt("audio_source_kbps")) else "",
                            ).filter { it.isNotEmpty() }
                            if (details.isNotEmpty()) {
                                Spacer(Modifier.height(4.dp))
                                Text(I18n.line(details.joinToString("  ·  ")), style = Type.small, color = p.steel)
                            }
                        }
                    }
                }
                SmallIconButton(Icons.Default.Close, tr("Close preview"), p.steel, onClose)
            }
            if (name != null && !pv.loading) NameField(name, onName, onStart)
        }
    }
}

/** The name the file is saved under: the video's title to start with, the user's to change. */
@Composable
private fun NameField(name: String, onName: (String) -> Unit, onStart: () -> Unit) {
    val p = LocalPalette.current
    Column(Modifier.padding(start = 18.dp, end = 18.dp, bottom = 18.dp)) {
        Text(tr("FILE NAME"), style = Type.label, color = p.steel)
        Spacer(Modifier.height(6.dp))
        Row(
            Modifier.fillMaxWidth().heightIn(min = 48.dp).clip(RControl).background(p.field).border(1.dp, p.line, RControl),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(Modifier.weight(1f).padding(horizontal = 14.dp, vertical = 12.dp)) {
                if (name.isEmpty()) Text(tr("Named after the video"), style = Type.body, color = p.steel, maxLines = 1)
                BasicTextField(
                    name, onName, singleLine = true, textStyle = Type.body.copy(color = p.ink),
                    cursorBrush = SolidColor(p.ink),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Go),
                    keyboardActions = KeyboardActions(onGo = { onStart() }),
                    modifier = Modifier.fillMaxWidth().semantics { contentDescription = tr("File name") },
                )
            }
            if (name.isNotEmpty()) SmallIconButton(Icons.Default.Close, tr("Clear file name"), p.steel) { onName("") }
        }
    }
}
