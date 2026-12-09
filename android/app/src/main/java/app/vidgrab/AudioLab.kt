package app.vidgrab

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.atomic.AtomicInteger

/**
 * The Audio lab tab: split a recording into parts, make it smaller, or take the sound out of a
 * video. The work is the desktop's own vidgrab/audiolab.py, run by the engine process
 * (vg_server.py: lab_info, lab_run, lab_cancel).
 *
 * ffmpeg needs a path, and a file the user picks is a content:// uri, so the file is first
 * copied into the app's cache. The results are written next to that copy and then saved into
 * the download folder with the same Exporter downloads use; the original is never touched.
 */
class AudioLab(private val ctx: Context, private val engine: Engine, private val scope: CoroutineScope) {
    data class Saved(val uri: Uri, val name: String)

    data class State(
        val name: String = "",            // the picked file's own name
        val size: Long = 0,
        val path: String = "",            // its copy in the cache, which ffmpeg reads
        val reading: Boolean = false,     // copying it in or reading its length
        val duration: Double? = null,
        val formats: List<String> = DEFAULT_FORMATS,
        val tool: String = "split",
        val parts: Int = 2,
        val level: String = "medium",
        val fmt: String = "mp3",
        val jobId: String = "",           // set while a job runs
        val cancelling: Boolean = false,
        val percent: Float = 0f,
        val message: String = "",
        val error: Boolean = false,
        val saved: List<Saved> = emptyList(),
    ) {
        val running: Boolean get() = jobId.isNotEmpty()
    }

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state
    private val reqs = AtomicInteger()
    private var infoReq = -1
    private val root: File get() = File(ctx.cacheDir, "lab")

    init {
        scope.launch { engine.events.collect { onEvent(it) } }
        // The engine restarts into a new yt-dlp (or stops): a job or a file check it was running
        // will never answer, so say so instead of spinning forever.
        scope.launch {
            engine.state.collect { st ->
                if (st is Engine.State.Ready) return@collect
                val s = _state.value
                if (s.running || s.reading && s.path.isNotEmpty()) {
                    infoReq = -1
                    _state.update { it.copy(jobId = "", reading = false, cancelling = false, percent = 0f, error = true,
                        message = tr("The download engine restarted. Try again.")) }
                }
            }
        }
    }

    fun setTool(t: String) = _state.update { it.copy(tool = t) }
    fun setParts(n: Int) = _state.update { it.copy(parts = n) }
    fun setLevel(l: String) = _state.update { it.copy(level = l) }
    fun setFmt(f: String) = _state.update { it.copy(fmt = f) }

    /** A file from the system picker: copied in, then measured by the engine. */
    fun pick(uri: Uri) {
        if (_state.value.running) return
        val name = displayName(uri)
        _state.update {
            it.copy(name = name, size = 0, path = "", reading = true, duration = null, percent = 0f,
                message = tr("Reading the file…"), error = false, saved = emptyList())
        }
        scope.launch(Dispatchers.IO) {
            val dir = File(root, "in")
            val copy = File(dir, name)
            try {
                dir.deleteRecursively()
                dir.mkdirs()
                ctx.contentResolver.openInputStream(uri)!!.use { i -> copy.outputStream().use { i.copyTo(it) } }
            } catch (e: Exception) {
                Log.w(TAG, "couldn't copy the picked file", e)
                if (_state.value.name == name)
                    _state.update { it.copy(reading = false, error = true, message = tr("VidGrab couldn't read that file.")) }
                return@launch
            }
            if (_state.value.name != name) return@launch           // another file was picked meanwhile
            val req = reqs.incrementAndGet()
            infoReq = req
            _state.update { it.copy(size = copy.length(), path = copy.absolutePath) }
            engine.send(JSONObject().put("cmd", "lab_info").put("req", req).put("path", copy.absolutePath))
        }
    }

    fun start() {
        val s = _state.value
        if (s.running) return
        if (s.path.isEmpty()) {
            _state.update { it.copy(message = tr("Choose a file first."), error = true) }
            return
        }
        val id = UUID.randomUUID().toString().take(12)
        val out = File(root, "out/$id")
        _state.update { it.copy(jobId = id, cancelling = false, percent = 0f, message = tr("Working…"), error = false,
            saved = emptyList()) }
        engine.send(JSONObject().put("cmd", "lab_run").put("id", id).put("tool", s.tool).put("path", s.path)
            .put("out_dir", out.absolutePath).put("parts", s.parts).put("level", s.level).put("fmt", s.fmt))
    }

    fun cancel() {
        val id = _state.value.jobId
        if (id.isEmpty()) return
        _state.update { it.copy(cancelling = true, message = tr("Cancelling…")) }
        engine.send(JSONObject().put("cmd", "lab_cancel").put("id", id))
    }

    private fun onEvent(ev: JSONObject) {
        when (ev.optString("ev")) {
            "lab_info" -> {
                if (ev.optInt("req") != infoReq) return
                if (!ev.optBoolean("ok")) {
                    _state.update { it.copy(reading = false, error = true, message = ev.optString("error")) }
                    return
                }
                val formats = ev.optJSONArray("formats")?.let { a -> (0 until a.length()).map { a.optString(it) } }
                    ?.takeIf { it.isNotEmpty() } ?: DEFAULT_FORMATS
                val noSound = !ev.optBoolean("has_audio", true)
                _state.update {
                    it.copy(reading = false, duration = ev.optDouble("duration").takeIf { d -> !d.isNaN() },
                        formats = formats, fmt = if (it.fmt in formats) it.fmt else formats.first(),
                        error = noSound, message = if (noSound) tr("This file has no sound to work on.") else "")
                }
            }
            "lab" -> {
                val id = ev.optString("id")
                if (id != _state.value.jobId) return
                when (ev.optString("status")) {
                    "running" -> _state.update { it.copy(percent = ev.optDouble("percent", 0.0).toFloat()) }
                    "cancelled" -> {
                        File(root, "out/$id").deleteRecursively()
                        _state.update { it.copy(jobId = "", cancelling = false, percent = 0f, message = tr("Cancelled.")) }
                    }
                    "error" -> {
                        File(root, "out/$id").deleteRecursively()
                        _state.update { it.copy(jobId = "", cancelling = false, percent = 0f, error = true,
                            message = ev.optString("error").ifEmpty { tr("Something went wrong: {why}", "why" to "?") }) }
                    }
                    "done" -> save(id, ev)
                }
            }
        }
    }

    /** The results go where downloads go; the cache copy of each is removed once it is saved. */
    private fun save(id: String, ev: JSONObject) {
        _state.update { it.copy(percent = 100f, message = tr("Saving to {dir}…", "dir" to dirLabel())) }
        scope.launch(Dispatchers.IO) {
            val dir = File(root, "out/$id")
            val result = try {
                Exporter.exportAll(ctx, dir, VidGrabApp.instance.settings.value)
            } catch (e: Exception) {
                Log.w(TAG, "couldn't save the audio lab results", e)
                null
            }
            val saved = result?.saved.orEmpty().map { Saved(it.first, it.second) }
            val msg = when {
                result == null || saved.isEmpty() -> tr("Couldn't save the file: {e}", "e" to (result?.failed?.joinToString() ?: "?"))
                !result.clean -> tr("{n} of {total} files couldn't be saved", "n" to result.failed.size,
                    "total" to result.failed.size + saved.size)
                ev.has("before") -> tr("Done: {before} → {after} ({kbps} kbps). Saved to {dir}.",
                    "before" to VidGrabApp.fmtBytes(ev.optLong("before")), "after" to VidGrabApp.fmtBytes(ev.optLong("after")),
                    "kbps" to ev.optInt("kbps"), "dir" to dirLabel())
                saved.size > 1 -> tr("Done: {n} files saved to {dir}.", "n" to saved.size, "dir" to dirLabel())
                else -> tr("Done: saved to {dir}.", "dir" to dirLabel())
            }
            _state.update { it.copy(jobId = "", cancelling = false, saved = saved, message = msg,
                error = result == null || saved.isEmpty() || !result.clean) }
        }
    }

    private fun dirLabel() = VidGrabApp.instance.settings.value.downloadLabel

    private fun displayName(uri: Uri): String {
        val raw = runCatching {
            ctx.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
                if (c.moveToFirst()) c.getString(0) else null
            }
        }.getOrNull() ?: uri.lastPathSegment?.substringAfterLast('/') ?: "audio"
        // a file name the cache folder can hold: no folder separators, no leading dot
        val clean = raw.replace(Regex("[/\\\\:*?\"<>|\\x00-\\x1f]"), "_").trimStart('.').ifEmpty { "audio" }
        val ext = clean.substringAfterLast('.', "").let { if (it.isEmpty() || it.length > 6) "" else ".$it" }
        return if (clean.length <= 120) clean else clean.dropLast(ext.length).take(100) + ext
    }

    companion object {
        const val TAG = "VidGrabLab"
        val TOOLS = listOf("split", "compress", "convert")
        val PARTS = listOf(2, 3, 4)
        val LEVELS = listOf("light" to 192, "medium" to 128, "small" to 96, "tiny" to 64)
        /** What each level is called on screen. Not "Light": that word is the light theme's. */
        val LEVEL_NAMES = mapOf("light" to "High", "medium" to "Medium", "small" to "Small", "tiny" to "Tiny")
        val DEFAULT_FORMATS = listOf("mp3", "m4a", "aac", "ogg", "opus", "flac", "wav")
    }
}
