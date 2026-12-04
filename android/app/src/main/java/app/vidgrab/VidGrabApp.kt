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

/** One row of the departures board: a download or a conversion. */
data class Item(
    val id: String,
    val seq: Int,
    val kind: Kind,
    val url: String = "",             // download: the link; convert: the source file's name
    val mode: String = "video",       // video | audio
    val quality: String = "best",
    val playlist: Boolean = false,
    val badge: String = "MP4",
    val title: String = "",
    val status: String = "queued",    // queued running processing saving done error cancelled
    val percent: Float = 0f,
    val detail: String = "Waiting…",
    val sizeText: String = "",
    val item: String = "",
    val uris: List<String> = emptyList(),
    val names: List<String> = emptyList(),
    // convert
    val src: String = "",
    val fmt: String = "",
    val bitrate: Int = 192,
) {
    enum class Kind { Download, Convert }
    val finished get() = status in setOf("done", "error", "cancelled")
    val paused get() = status == "paused"
    /** working or waiting to: a paused download is neither active nor finished */
    val active get() = !finished && !paused
    /** downloads can stop and later continue their partial file; not once they're converting or saving */
    val pausable get() = kind == Kind.Download && status in setOf("queued", "running")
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
        engine = Engine(this)
        scope.launch(Dispatchers.IO) {
            engine.start()
            engine.settings(settings.value.engineJson())
            engine.clean()
            // Sites change weekly; a fresh yt-dlp keeps them working. Restart into it while idle.
            if (engine.updateYtdlp()) {
                _items.first { list -> list.none { it.active } }
                _engineNote.value = "Download engine updated"
                engine.restart()
            }
        }
        scope.launch { engine.events.collect { onEvent(it) } }
        scope.launch {
            settings.flow.collect { engine.settings(it.engineJson()) }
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
            } else Preview(u, loading = false, error = r.optString("error", "Couldn't read this link"))
        }
    }

    fun clearPreview() { _preview.value = null }

    // ------------------------------------------------------------------ downloads
    fun startDownloads(links: List<String>, audio: Boolean, quality: String, playlist: Boolean) {
        for (link in links) {
            val id = UUID.randomUUID().toString().take(8)
            val title = _preview.value?.takeIf { it.url == link }?.info?.optString("title").orEmpty()
            val item = Item(id = id, seq = ++seq, kind = Item.Kind.Download, url = link,
                mode = if (audio) "audio" else "video", quality = quality, playlist = playlist,
                badge = if (audio) "MP3" else "MP4", title = title)
            _items.update { it + item }
            outDirs[id] = engine.download(id, link, item.mode, quality, playlist)
        }
    }

    fun retry(item: Item) {
        remove(item)
        if (item.kind == Item.Kind.Download) {
            startDownloads(listOf(item.url), item.mode == "audio", item.quality, item.playlist)
        } else {
            startConvert(File(item.src), item.fmt, item.bitrate)
        }
    }

    // Paused downloads whose engine job hasn't confirmed it stopped yet → resume as soon as it has.
    // (Starting the same id again before that would have two jobs writing one partial file.)
    private val stopping = java.util.concurrent.ConcurrentHashMap<String, Boolean>()

    /** Stop the download but keep its partial file: [resume] continues from there. */
    fun pause(item: Item) {
        if (!item.pausable) return
        stopping[item.id] = false
        engine.cancel(item.id)
        patch(item.id) { it.copy(status = "paused", detail = "Paused at ${it.percent.toInt()}%") }
        // the engine answers within a second or two; if it never does (it restarted, or never had
        // the job), don't leave a resume waiting forever
        scope.launch {
            kotlinx.coroutines.delay(20_000)
            if (stopping.remove(item.id) == true) restart(item.id)
        }
    }

    fun resume(item: Item) {
        if (!item.paused) return
        patch(item.id) { it.copy(status = "queued", detail = "Resuming…") }
        if (stopping.replace(item.id, true) == null) restart(item.id)   // else: once the old job ends
    }

    private fun restart(id: String) {
        val item = _items.value.firstOrNull { it.id == id } ?: return
        outDirs[id] = engine.download(id, item.url, item.mode, item.quality, item.playlist)
    }

    fun pauseAll() = board.value.filter { it.pausable }.forEach(::pause)
    fun resumeAll() = board.value.filter { it.paused }.forEach(::resume)
    fun cancelAll() = board.value.filter { it.active || it.paused }.forEach(::cancel)

    fun cancel(item: Item) {
        if (item.paused || stopping.containsKey(item.id)) {
            // nothing running (or about to stop anyway): just close it, keeping what a playlist finished
            stopping.remove(item.id)
            engine.cancel(item.id)
            patch(item.id) { it.copy(status = "cancelled", detail = "Cancelled") }
            salvage(item.id)
            return
        }
        engine.cancel(item.id)
        if (item.status == "queued") patch(item.id) { it.copy(status = "cancelled", detail = "Cancelled") }
    }

    fun remove(item: Item) {
        if (item.active) engine.cancel(item.id)
        stopping.remove(item.id)
        _items.update { l -> l.filterNot { it.id == item.id } }
    }

    fun clearFinished(kind: Item.Kind) = _items.update { l -> l.filterNot { it.kind == kind && it.finished } }

    // ------------------------------------------------------------------ convert
    fun convertUris(uris: List<Uri>, fmt: String, bitrate: Int) {
        scope.launch(Dispatchers.IO) {
            for (uri in uris) {
                val dir = File(cacheDir, "convert/" + UUID.randomUUID().toString().take(8))
                val f = runCatching { Exporter.importToCache(this@VidGrabApp, uri, dir) }.getOrNull() ?: continue
                startConvert(f, fmt, bitrate)
            }
        }
    }

    fun startConvert(src: File, fmt: String, bitrate: Int) {
        val id = UUID.randomUUID().toString().take(8)
        val badge = fmt.substringBefore(" ")
        _items.update {
            it + Item(id = id, seq = ++seq, kind = Item.Kind.Convert, url = src.name, title = src.nameWithoutExtension,
                badge = badge, src = src.absolutePath, fmt = fmt, bitrate = bitrate, detail = "Starting…")
        }
        outDirs[id] = engine.convert(id, src, fmt, bitrate)
    }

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
                        detail = if (status == "done") "Saving to ${settings.value.downloadLabel}…" else ev.optString("detail"),
                        title = ev.optString("title").ifEmpty { it.title },
                        sizeText = ev.optString("size_text").ifEmpty { it.sizeText },
                        item = ev.optString("item"),
                    )
                }
                if (status == "done") finish(id, ev.optString("detail"))
                if (status in setOf("error", "cancelled")) salvage(id)
            }
            "convert" -> {
                val id = ev.optString("id")
                when (val status = ev.optString("status")) {
                    "running" -> patch(id) {
                        it.copy(status = "running", percent = ev.optDouble("percent", 0.0).toFloat(),
                            detail = "Converting… ${ev.optDouble("percent", 0.0).toInt()}%")
                    }
                    "done" -> { patch(id) { it.copy(status = "saving", percent = 100f, detail = "Saving…") }; finish(id, null) }
                    "cancelled" -> patch(id) { it.copy(status = "cancelled", detail = "Cancelled") }
                    "error" -> patch(id) { it.copy(status = "error", detail = ev.optString("error", "Conversion failed")) }
                    else -> patch(id) { it.copy(status = status) }
                }
                if (ev.optString("status") in setOf("done", "error", "cancelled")) {
                    _items.value.firstOrNull { it.id == id }?.src?.let { File(it).parentFile?.deleteRecursively() }
                }
            }
        }
    }

    private fun finish(id: String, engineDetail: String?) {
        val dir = outDirs.remove(id) ?: return
        scope.launch(Dispatchers.IO) {
            val sizes = dir.walkTopDown().filter { it.isFile }.sumOf { it.length() }
            val saved = try {
                Exporter.exportAll(this@VidGrabApp, dir, settings.value)
            } catch (e: Exception) {
                patch(id) { it.copy(status = "error", detail = "Couldn't save the file: ${e.message}") }
                return@launch
            }
            if (saved.isEmpty()) {
                patch(id) { it.copy(status = "error", detail = "Nothing was saved") }
                return@launch
            }
            val names = saved.map { it.second }
            patch(id) {
                it.copy(status = "done", percent = 100f, uris = saved.map { s -> s.first.toString() }, names = names,
                    sizeText = if (names.size > 1) "${names.size} files" else fmtBytes(sizes),
                    detail = if (names.size > 1) "${names.size} items saved to ${settings.value.downloadLabel}"
                    else "${names.firstOrNull() ?: engineDetail} · ${settings.value.downloadLabel}")
            }
        }
    }

    /** A playlist stopped part-way (cancelled or failed): keep the items it already finished, as the desktop does. */
    private fun salvage(id: String) {
        val dir = outDirs.remove(id) ?: return
        scope.launch(Dispatchers.IO) {
            val saved = runCatching { Exporter.exportAll(this@VidGrabApp, dir, settings.value) }.getOrDefault(emptyList())
            dir.deleteRecursively()
            if (saved.isEmpty()) return@launch
            val n = saved.size
            patch(id) {
                it.copy(uris = saved.map { s -> s.first.toString() }, names = saved.map { s -> s.second },
                    detail = "${it.detail} · $n ${if (n == 1) "item" else "items"} saved to ${settings.value.downloadLabel}")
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
                if (manual) UpdateState.Failed("Couldn't reach GitHub: ${e.message}") else UpdateState.None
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
                UpdateState.Failed("Download failed: ${e.message}")
            }
        }
    }

    suspend fun updateEngineNow(): String = withContext(Dispatchers.IO) {
        val updated = engine.updateYtdlp()
        if (updated && board.value.none { it.active }) engine.restart()
        if (updated) "Updated. Restarting the engine…" else "Already up to date"
    }

    companion object {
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
