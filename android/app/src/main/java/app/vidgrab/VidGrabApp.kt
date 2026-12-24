package app.vidgrab

import android.app.Application
import android.content.Intent
import android.net.Uri
import android.os.Build
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.util.UUID

/** One row of the departures board: a download. */
data class Item(
    val id: String,
    val seq: Int,
    val url: String = "",             // the link
    val mode: String = "video",       // video | audio
    val quality: String = "best",
    val playlist: Boolean = false,
    val badge: String = "MP4",
    val title: String = "",
    val filename: String = "",        // the name the user chose; "" = the video's title
    val status: String = "queued",    // queued running processing saving done error cancelled
    val percent: Float = 0f,
    val detail: String = "Waiting…",
    val sizeText: String = "",
    val item: String = "",
    val uris: List<String> = emptyList(),
    val names: List<String> = emptyList(),
    val thumb: String = "",           // the picture the site offered, shown in the library
    // files that were downloaded but could not be saved to the download folder; they are still
    // in the task's folder, so "Retry save" saves them again without downloading anything
    val pending: List<String> = emptyList(),
) {
    val finished get() = status in setOf("done", "error", "cancelled")
    val paused get() = status == "paused"
    /** working or waiting to: a paused download is neither active nor finished */
    val active get() = !finished && !paused
    /** downloads can stop and later continue their partial file; not once they're converting or saving */
    val pausable get() = status in setOf("queued", "running")

    fun toJson(): JSONObject = JSONObject().put("id", id).put("seq", seq).put("url", url).put("mode", mode)
        .put("quality", quality).put("playlist", playlist).put("badge", badge).put("title", title)
        .put("filename", filename)
        .put("status", status).put("percent", percent.toDouble()).put("detail", detail).put("sizeText", sizeText)
        .put("uris", org.json.JSONArray(uris)).put("names", org.json.JSONArray(names)).put("thumb", thumb)
        .put("pending", org.json.JSONArray(pending))

    companion object {
        fun fromJson(o: JSONObject): Item {
            fun list(key: String) = o.optJSONArray(key)?.let { a -> (0 until a.length()).map { a.optString(it) } } ?: emptyList()
            return Item(id = o.getString("id"), seq = o.optInt("seq"), url = o.optString("url"),
                mode = o.optString("mode", "video"), quality = o.optString("quality", "best"),
                playlist = o.optBoolean("playlist"), badge = o.optString("badge", "MP4"), title = o.optString("title"),
                filename = o.optString("filename"),
                status = o.optString("status", "cancelled"), percent = o.optDouble("percent", 0.0).toFloat(),
                detail = o.optString("detail"), sizeText = o.optString("sizeText"),
                uris = list("uris"), names = list("names"), pending = list("pending"),
                thumb = o.optString("thumb"))
        }
    }
}

data class Preview(
    val url: String,
    val loading: Boolean = true,
    val info: JSONObject? = null,
    val sources: List<JSONObject> = emptyList(),
    val defaultSource: Int = 0,
    val error: String? = null,
)

class VidGrabApp : Application() {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    lateinit var settings: SettingsStore
    lateinit var engine: Engine
    lateinit var lab: AudioLab
    private val _items = MutableStateFlow<List<Item>>(emptyList())
    val board: StateFlow<List<Item>> = _items
    private val _preview = MutableStateFlow<Preview?>(null)
    val preview: StateFlow<Preview?> = _preview
    private val _update = MutableStateFlow<UpdateState>(UpdateState.None)
    val update: StateFlow<UpdateState> = _update
    private val _engineNote = MutableStateFlow("")
    val engineNote: StateFlow<String> = _engineNote
    private var seq = 0
    @Volatile var inForeground = false
    val sharedLink = MutableStateFlow<String?>(null)
    /** Bumped whenever the app comes back to the front, so a screen can look at the clipboard. */
    val foregroundTick = androidx.compose.runtime.mutableStateOf(0)
    /** The widget or the notification asked for the copied link; waits for the window's focus. */
    val pasteRequest = androidx.compose.runtime.mutableStateOf(false)
    /** The clipboard clip last read for the link box (its time, and the links it gave). */
    var lastClipStamp = 0L
    var lastClipText = ""
    /** What is in the link box. */
    val link = androidx.compose.runtime.mutableStateOf("")
    private val outDirs = mutableMapOf<String, File>()

    sealed interface UpdateState {
        data object None : UpdateState
        data object Checking : UpdateState
        data class UpToDate(val manual: Boolean) : UpdateState
        data class Available(val rel: Updater.Release) : UpdateState
        data class Downloading(val rel: Updater.Release, val progress: Float) : UpdateState
        data class Ready(val rel: Updater.Release, val apk: File) : UpdateState
        data class Failed(val message: String) : UpdateState
    }

    override fun onCreate() {
        super.onCreate()
        instance = this
        settings = SettingsStore(this)
        I18n.apply(settings.value.language)
        engine = Engine(this)
        lab = AudioLab(this, engine, scope)
        restoreBoard()
        scope.launch(Dispatchers.IO) { keepBoardSaved() }
        scope.launch(Dispatchers.IO) { forgetMissingFiles() }
        scope.launch(Dispatchers.IO) {
            engine.start()
            engine.settings(settings.value.engineJson())
            engine.clean()
            // Sites change weekly; a fresh yt-dlp keeps them working. Restart into it while idle.
            if (engine.updateYtdlp()) {
                _items.first { list -> list.none { it.active } }
                _engineNote.value = tr("Download engine updated")
                engine.restart()
            }
        }
        scope.launch { engine.events.collect { onEvent(it) } }
        scope.launch {
            settings.flow.collect { I18n.apply(it.language); engine.settings(it.engineJson()) }
        }
        scope.launch {
            // the widget and the notification follow the switch and the language
            settings.flow.map { it.quickNotification to it.language }.distinctUntilChanged()
                .collect { (on, lang) -> I18n.apply(lang); QuickAdd.refresh(this@VidGrabApp, on) }
        }
        scope.launch {
            // Start the service when work begins, not on every progress tick: each start request
            // made it redraw its notification, so it flickered between progress and a placeholder.
            board.map { list -> list.any { it.active } }.distinctUntilChanged().collect { busy ->
                if (busy) {
                    val i = Intent(this@VidGrabApp, DownloadService::class.java)
                    runCatching { ContextCompat.startForegroundService(this@VidGrabApp, i) }
                }
            }
        }
        if (settings.value.checkUpdates) checkUpdates(manual = false)
    }

    // ------------------------------------------------------------------ history (the board survives restarts)
    private val boardFile get() = File(filesDir, "board.json")

    /** The board as it was when the app last ran. Downloads that were still going come back paused. */
    private fun restoreBoard() {
        val saved = runCatching {
            val arr = org.json.JSONArray(boardFile.readText())
            (0 until arr.length()).mapNotNull { runCatching { Item.fromJson(arr.getJSONObject(it)) }.getOrNull() }
        }.getOrDefault(emptyList())
        val items = saved.map { item ->
            if (item.finished) {
                if (item.pending.isNotEmpty()) {
                    File(engine.outRoot, item.id).takeIf { it.isDirectory }?.let { outDirs[item.id] = it }
                }
                item
            }
            else {
                // its engine job died with the app; the partial file stays in the engine's work folder
                // (for a week), and resuming hands the same id back to the engine to continue it
                outDirs[item.id] = File(engine.outRoot, item.id)
                item.copy(status = "paused", detail = tr("Paused at {p}%", "p" to item.percent.toInt()))
            }
        }
        seq = items.maxOfOrNull { it.seq } ?: 0
        _items.value = items
    }

    private fun saveBoard(list: List<Item>) {
        // everything unfinished, plus the newest finished ones: the file stays small
        val finished = list.filter { it.finished }.sortedByDescending { it.seq }.take(HISTORY_LIMIT).toSet()
        val keep = list.filter { !it.finished || it in finished }
        val arr = org.json.JSONArray().apply { keep.forEach { put(it.toJson()) } }
        val tmp = File(filesDir, "board.json.tmp")
        runCatching {
            tmp.writeText(arr.toString())
            if (!tmp.renameTo(boardFile)) { boardFile.delete(); tmp.renameTo(boardFile) }
        }.onFailure { android.util.Log.w(Engine.TAG, "saving the board failed", it) }
    }

    /** Writes the board whenever a row starts, stops, finishes or goes away; progress at most every few seconds. */
    private suspend fun keepBoardSaved() {
        var lastShape = _items.value.joinToString { "${it.id}:${it.status}:${it.uris.size}" }
        var lastSave = 0L
        board.collect { list ->
            val shape = list.joinToString { "${it.id}:${it.status}:${it.uris.size}" }
            val now = android.os.SystemClock.elapsedRealtime()
            if (shape != lastShape || (now - lastSave > 3000 && list.any { it.active })) {
                lastShape = shape
                lastSave = now
                saveBoard(list)
            }
        }
    }

    /** Finished downloads whose file the user has since deleted lose their Play and Share buttons. */
    private fun forgetMissingFiles() {
        _items.value.filter { it.status == "done" && it.uris.isNotEmpty() }.forEach { item ->
            if (item.uris.none { Exporter.exists(this, Uri.parse(it)) }) markMissing(item.id)
        }
    }

    fun markMissing(id: String) = patch(id) {
        it.copy(uris = emptyList(), names = emptyList(), detail = tr("No longer in {dir}: moved or deleted", "dir" to settings.value.downloadLabel))
    }

    // ------------------------------------------------------------------ link preview
    fun probe(url: String) {
        val u = url.trim()
        if (u.isEmpty()) { _preview.value = null; return }
        if (_preview.value?.url == u && _preview.value?.error == null) return
        _preview.value = Preview(u)
        scope.launch {
            val r = engine.probe(u, settings.value.playlist)
            if (_preview.value?.url != u) return@launch
            _preview.value = if (r.optBoolean("ok")) {
                val arr = r.optJSONArray("sources")
                Preview(u, loading = false, info = r.getJSONObject("info"),
                    sources = (0 until (arr?.length() ?: 0)).map { arr!!.getJSONObject(it) },
                    defaultSource = r.optInt("default_source"))
            } else Preview(u, loading = false, error = r.optString("error", tr("Couldn't read this link")))
        }
    }

    fun clearPreview() { _preview.value = null }

    // ------------------------------------------------------------------ downloads
    /** filename: the name the user chose for a single link ("" = the video's title). */
    fun startDownloads(links: List<String>, audio: Boolean, quality: String, playlist: Boolean, filename: String = "") {
        val name = if (links.size == 1) filename.trim() else ""
        for (link in links) {
            val id = UUID.randomUUID().toString().take(8)
            val looked = _preview.value?.takeIf { it.url == link }?.info
            val title = name.ifEmpty { looked?.optString("title").orEmpty() }
            // the picture the site offered for this very link; the library caches it with Coil
            val thumb = looked?.optString("thumbnail").orEmpty().takeIf { it.startsWith("http") }.orEmpty()
            val item = Item(id = id, seq = ++seq, url = link,
                mode = if (audio) "audio" else "video", quality = quality, playlist = playlist,
                badge = if (audio) "MP3" else "MP4", title = title, filename = name, thumb = thumb)
            _items.update { it + item }
            outDirs[id] = engine.download(id, link, item.mode, quality, playlist, name)
        }
    }

    fun retry(item: Item) {
        remove(item)
        startDownloads(listOf(item.url), item.mode == "audio", item.quality, item.playlist, item.filename)
    }

    // Paused downloads whose engine job hasn't confirmed it stopped yet → resume as soon as it has.
    // (Starting the same id again before that would have two jobs writing one partial file.)
    private val stopping = java.util.concurrent.ConcurrentHashMap<String, Boolean>()

    /** Stop the download but keep its partial file: [resume] continues from there. */
    fun pause(item: Item) {
        if (!item.pausable) return
        stopping[item.id] = false
        engine.cancel(item.id)
        patch(item.id) { it.copy(status = "paused", detail = tr("Paused at {p}%", "p" to it.percent.toInt())) }
        // the engine answers within a second or two; if it never does (it restarted, or never had
        // the job), don't leave a resume waiting forever
        scope.launch {
            kotlinx.coroutines.delay(20_000)
            if (stopping.remove(item.id) == true) restart(item.id)
        }
    }

    fun resume(item: Item) {
        if (!item.paused) return
        patch(item.id) { it.copy(status = "queued", detail = tr("Resuming…")) }
        if (stopping.replace(item.id, true) == null) restart(item.id)   // else: once the old job ends
    }

    private fun restart(id: String) {
        val item = _items.value.firstOrNull { it.id == id } ?: return
        outDirs[id] = File(engine.outRoot, id)
        // Resuming a download restored from the last run can come before the engine is up; a
        // command sent then would be lost and leave the row waiting forever.
        scope.launch {
            engine.state.first { it !is Engine.State.Starting }
            if (_items.value.firstOrNull { it.id == id }?.status != "queued") return@launch
            outDirs[id] = engine.download(id, item.url, item.mode, item.quality, item.playlist, item.filename)
        }
    }

    fun pauseAll() = board.value.filter { it.pausable }.forEach(::pause)
    fun resumeAll() = board.value.filter { it.paused }.forEach(::resume)
    fun cancelAll() = board.value.filter { it.active || it.paused }.forEach(::cancel)

    fun cancel(item: Item) {
        if (item.paused || stopping.containsKey(item.id)) {
            // nothing running (or about to stop anyway): just close it, keeping what a playlist finished
            stopping.remove(item.id)
            engine.cancel(item.id)
            patch(item.id) { it.copy(status = "cancelled", detail = tr("Cancelled")) }
            salvage(item.id)
            return
        }
        engine.cancel(item.id)
        if (item.status == "queued") patch(item.id) { it.copy(status = "cancelled", detail = tr("Cancelled")) }
    }

    fun remove(item: Item) {
        if (item.active) engine.cancel(item.id)
        stopping.remove(item.id)
        _items.update { l -> l.filterNot { it.id == item.id } }
    }

    fun clearFinished() = _items.update { l -> l.filterNot { it.finished } }

    // ------------------------------------------------------------------ engine events
    private fun patch(id: String, f: (Item) -> Item) = _items.update { l -> l.map { if (it.id == id) f(it) else it } }

    private fun onEvent(ev: JSONObject) {
        when (ev.optString("ev")) {
            "job" -> {
                val id = ev.optString("id")
                val status = ev.optString("status")
                if (stopping.containsKey(id) && status != "done") {
                    // the paused job winding down: its "cancelled" means it has let go of the file
                    if (status in setOf("cancelled", "error") && stopping.remove(id) == true) restart(id)
                    return
                }
                stopping.remove(id)   // it finished before the pause reached it
                patch(id) {
                    if (it.status == "saving" || it.status == "done") it else it.copy(
                        status = if (status == "done") "saving" else status,
                        percent = ev.optDouble("percent", 0.0).toFloat(),
                        detail = if (status == "done") tr("Saving to {dir}…", "dir" to settings.value.downloadLabel) else ev.optString("detail"),
                        title = ev.optString("title").ifEmpty { it.title },
                        sizeText = ev.optString("size_text").ifEmpty { it.sizeText },
                        item = ev.optString("item"),
                    )
                }
                if (status == "done") finish(id, ev.optString("detail"))
                if (status in setOf("error", "cancelled")) salvage(id)
            }
        }
    }

    private fun finish(id: String, engineDetail: String?) {
        val dir = outDirs[id] ?: return
        scope.launch(Dispatchers.IO) {
            val sizes = dir.walkTopDown().filter { it.isFile }.sumOf { it.length() }
            val result = try {
                Exporter.exportAll(this@VidGrabApp, dir, settings.value)
            } catch (e: Exception) {
                patch(id) { it.copy(status = "error", detail = tr("Couldn't save the file: {e}", "e" to e.message)) }
                return@launch
            }
            if (result.saved.isEmpty() && result.failed.isEmpty()) {
                outDirs.remove(id)
                patch(id) { it.copy(status = "error", detail = tr("Nothing was saved")) }
                return@launch
            }
            if (result.clean) outDirs.remove(id)      // the folder is gone with the last file
            val names = result.saved.map { it.second }
            patch(id) {
                if (!result.clean) {
                    // Say what was lost. The files stay in the task folder and the row keeps a
                    // "Retry save" action, so nothing is downloaded a second time.
                    it.copy(status = "error", percent = 100f, pending = result.failed,
                        uris = result.saved.map { s -> s.first.toString() }, names = names,
                        sizeText = if (names.size > 1) "${names.size} files" else it.sizeText,
                        detail = tr("{n} of {total} files couldn't be saved - Retry save keeps them, no new download",
                            "n" to result.failed.size, "total" to result.failed.size + result.saved.size))
                } else {
                    it.copy(status = "done", percent = 100f, pending = emptyList(),
                        uris = result.saved.map { s -> s.first.toString() }, names = names,
                        sizeText = if (names.size > 1) "${names.size} files" else fmtBytes(sizes),
                        detail = if (names.size > 1) "${names.size} items saved to ${settings.value.downloadLabel}"
                        else "${names.firstOrNull() ?: engineDetail} · ${settings.value.downloadLabel}")
                }
            }
        }
    }

    /** Saves again the files a task could not save. No download: they are still in its folder. */
    fun retryExport(id: String) {
        val dir = outDirs[id] ?: File(engine.outRoot, id).takeIf { it.isDirectory }
        if (dir == null) {
            patch(id) { it.copy(pending = emptyList(), detail = tr("Those files are gone - download again")) }
            return
        }
        outDirs[id] = dir
        patch(id) { it.copy(status = "saving", detail = tr("Saving to {dir}…", "dir" to settings.value.downloadLabel)) }
        finish(id, null)
    }

    /** A playlist stopped part-way (cancelled or failed): keep the items it already finished, as the desktop does. */
    private fun salvage(id: String) {
        val dir = outDirs.remove(id) ?: return
        scope.launch(Dispatchers.IO) {
            val result = runCatching { Exporter.exportAll(this@VidGrabApp, dir, settings.value) }
                .getOrElse { Exporter.Exported(emptyList(), emptyList()) }
            if (result.saved.isEmpty() && result.failed.isEmpty()) return@launch
            val n = result.saved.size
            patch(id) {
                it.copy(uris = result.saved.map { s -> s.first.toString() }, names = result.saved.map { s -> s.second },
                    pending = result.failed,
                    detail = "${it.detail} · $n ${if (n == 1) "item" else "items"} saved to ${settings.value.downloadLabel}" +
                        if (result.failed.isEmpty()) "" else
                            " · ${result.failed.size} could not be saved")
            }
        }
    }

    // ------------------------------------------------------------------ updates
    fun checkUpdates(manual: Boolean) {
        _update.value = UpdateState.Checking
        scope.launch(Dispatchers.IO) {
            _update.value = try {
                val rel = Updater.check()
                when {
                    rel == null -> UpdateState.UpToDate(manual)
                    !manual && rel.version == settings.value.skippedVersion -> UpdateState.None
                    else -> UpdateState.Available(rel)
                }
            } catch (e: Exception) {
                if (manual) UpdateState.Failed(tr("Couldn't reach GitHub: {e}", "e" to e.message)) else UpdateState.None
            }
        }
    }

    fun skipUpdate(rel: Updater.Release) {
        settings.update { it.copy(skippedVersion = rel.version) }
        _update.value = UpdateState.None
    }

    fun dismissUpdate() { _update.value = UpdateState.None }

    fun downloadUpdate(rel: Updater.Release) {
        _update.value = UpdateState.Downloading(rel, 0f)
        scope.launch(Dispatchers.IO) {
            _update.value = try {
                val f = Updater.download(this@VidGrabApp, rel) { p -> _update.value = UpdateState.Downloading(rel, p) }
                UpdateState.Ready(rel, f)
            } catch (e: Exception) {
                UpdateState.Failed(tr("Download failed: {e}", "e" to e.message))
            }
        }
    }

    suspend fun updateEngineNow(): String = withContext(Dispatchers.IO) {
        val updated = engine.updateYtdlp()
        if (updated && board.value.none { it.active }) engine.restart()
        tr(if (updated) "Updated. Restarting the engine…" else "Already up to date")
    }

    companion object {
        /** finished downloads kept on the board (and in board.json) across restarts */
        const val HISTORY_LIMIT = 200

        lateinit var instance: VidGrabApp
            private set

        fun fmtBytes(n: Long): String {
            if (n <= 0) return "?"
            var v = n.toDouble()
            for (unit in listOf("B", "KB", "MB", "GB")) {
                if (v < 1024) return if (unit == "B" || unit == "KB") "%.0f %s".format(v, unit) else "%.1f %s".format(v, unit)
                v /= 1024
            }
            return "%.2f TB".format(v)
        }
    }
}
