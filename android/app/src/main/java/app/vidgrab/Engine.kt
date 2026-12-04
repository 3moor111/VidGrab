package app.vidgrab

import android.content.Context
import android.util.Log
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONObject
import java.io.BufferedWriter
import java.io.File
import java.util.concurrent.atomic.AtomicInteger

/**
 * Runs the desktop's Python engine (assets/py) in a long-lived process with the Python, ffmpeg
 * and QuickJS that youtubedl-android ships, and talks to it in JSON lines.
 */
class Engine(private val ctx: Context) {
    sealed interface State {
        data object Starting : State
        data class Ready(val ytdlp: String) : State
        data class Failed(val message: String) : State
    }

    private val _state = MutableStateFlow<State>(State.Starting)
    val state: StateFlow<State> = _state
    private val _events = MutableSharedFlow<JSONObject>(extraBufferCapacity = 512)
    val events: SharedFlow<JSONObject> = _events

    private var process: Process? = null
    private var writer: BufferedWriter? = null
    private val lock = Any()
    private val reqIds = AtomicInteger()
    private val pendingProbes = mutableMapOf<Int, CompletableDeferred<JSONObject>>()
    private val probeMsgs = mutableMapOf<Int, JSONObject>()     // to re-send after a restart
    private var lastSettings: JSONObject? = null
    // Commands sent while no engine process is listening (first-run unpacking, a restart into a
    // new yt-dlp). A link opened into a cold app arrives exactly then; dropping its check and
    // download left the preview spinning and the row waiting forever.
    private val outbox = mutableListOf<JSONObject>()
    val outRoot: File get() = File(ctx.filesDir, "out")

    val nativeDir: File get() = File(ctx.applicationInfo.nativeLibraryDir)
    private val baseDir: File get() = File(ctx.noBackupFilesDir, YoutubeDL.baseName)

    /** Blocking: unpacks Python/ffmpeg on first run, copies the engine, starts the process. */
    fun start() {
        try {
            YoutubeDL.getInstance().init(ctx)
            FFmpeg.getInstance().init(ctx)
            launch()
        } catch (e: Throwable) {
            Log.e(TAG, "engine start failed", e)
            _state.value = State.Failed(e.message ?: e.toString())
            failWaiting(tr("The download engine couldn't start: {e}", "e" to (e.message ?: e)))
        }
    }

    /** No engine to run them: tell whoever waits on held commands, instead of leaving them hanging. */
    private fun failWaiting(why: String) {
        val (held, probes) = synchronized(lock) {
            val h = outbox.toList(); outbox.clear()
            val p = pendingProbes.values.toList(); pendingProbes.clear(); probeMsgs.clear()
            h to p
        }
        probes.forEach { it.complete(JSONObject().put("ok", false).put("error", why)) }
        held.filter { it.optString("cmd") == "download" }.forEach {
            _events.tryEmit(JSONObject().put("ev", "job").put("id", it.getJSONObject("job").optString("id"))
                .put("status", "error").put("detail", why))
        }
    }

    /** Re-reads the yt-dlp release on GitHub; true when a newer one was installed. */
    fun updateYtdlp(): Boolean = try {
        YoutubeDL.getInstance().updateYoutubeDL(ctx, YoutubeDL.UpdateChannel.STABLE) == YoutubeDL.UpdateStatus.DONE
    } catch (e: Throwable) {
        Log.w(TAG, "yt-dlp update failed", e); false
    }

    fun restart() {
        synchronized(lock) {
            process?.destroy()
            process = null
            writer = null
            // Link checks the old process was still running (on first run the yt-dlp update restarts
            // the engine seconds after a shared link arrives): ask the new one instead of failing them.
            probeMsgs.values.forEach { m -> if (outbox.none { it === m }) outbox.add(m) }
        }
        _state.value = State.Starting
        try {
            launch()
        } catch (e: Throwable) {
            Log.e(TAG, "engine restart failed", e)
            _state.value = State.Failed(e.message ?: e.toString())
            failWaiting(tr("The download engine couldn't start: {e}", "e" to (e.message ?: e)))
        }
    }

    private fun copyEngine(): File {
        val dir = File(ctx.filesDir, "py")
        val stamp = File(dir, ".version")
        val version = "${BuildConfig.VERSION_CODE}-${ctx.packageManager.getPackageInfo(ctx.packageName, 0).lastUpdateTime}"
        if (stamp.exists() && stamp.readText() == version) return dir
        dir.deleteRecursively()
        fun copy(asset: String, to: File) {
            val children = ctx.assets.list(asset) ?: emptyArray()
            if (children.isEmpty()) {
                to.parentFile?.mkdirs()
                ctx.assets.open(asset).use { i -> to.outputStream().use { i.copyTo(it) } }
            } else children.forEach { copy("$asset/$it", File(to, it)) }
        }
        copy("py", dir)
        stamp.writeText(version)
        return dir
    }

    private fun launch() {
        val py = copyEngine()
        val pkgs = File(baseDir, "packages")
        val pythonUsr = File(pkgs, "python/usr")
        val pb = ProcessBuilder(File(nativeDir, "libpython.so").absolutePath, "-u", File(py, "vg_server.py").absolutePath)
        pb.environment().apply {
            put("LD_LIBRARY_PATH", "$pythonUsr/lib:${File(pkgs, "ffmpeg/usr/lib")}:${File(pkgs, "aria2c/usr/lib")}")
            put("SSL_CERT_FILE", "$pythonUsr/etc/tls/cert.pem")
            put("PYTHONHOME", pythonUsr.absolutePath)
            put("HOME", ctx.filesDir.absolutePath)
            put("TMPDIR", ctx.cacheDir.absolutePath)
            put("XDG_CACHE_HOME", File(ctx.cacheDir, "ytdlp").absolutePath)
            put("PATH", (System.getenv("PATH") ?: "") + ":" + nativeDir.absolutePath)
            put("LOCALAPPDATA", ctx.filesDir.absolutePath)     // engine.work_dir → files/VidGrab/partial
            put("APPDATA", ctx.filesDir.absolutePath)
            put("VIDGRAB_FFMPEG", File(nativeDir, "libffmpeg.so").absolutePath)
            put("VIDGRAB_QJS", File(nativeDir, "libqjs.so").absolutePath)
            put("VIDGRAB_YTDLP", File(baseDir, "yt-dlp/yt-dlp").absolutePath)
            put("PYTHONIOENCODING", "utf-8")
            put("PYTHONUNBUFFERED", "1")
            // Some phones (Honor, Huawei) drop app lines from logcat: the engine also keeps its
            // log in a file adb can read (Android/data/app.vidgrab/files/engine.log).
            ctx.getExternalFilesDir(null)?.let { put("VIDGRAB_LOG", File(it, "engine.log").absolutePath) }
        }
        val p = pb.start()
        synchronized(lock) {
            process = p
            writer = p.outputStream.bufferedWriter()
            // settings first, so held link checks and downloads run with the user's cookies etc.
            lastSettings?.let { write(JSONObject().put("cmd", "settings").put("settings", it)) }
            outbox.forEach { write(it) }
            outbox.clear()
        }
        Thread({
            runCatching { p.inputStream.bufferedReader().forEachLine { line ->
                if (!line.contains("\"ev\": \"job\"")) Log.i(TAG, "ev " + line.take(400))
                val ev = try { JSONObject(line) } catch (_: Exception) { return@forEachLine }
                when (ev.optString("ev")) {
                    "ready" -> _state.value = State.Ready(ev.optString("ytdlp"))
                    "probe" -> synchronized(lock) {
                        probeMsgs.remove(ev.optInt("req"))
                        pendingProbes.remove(ev.optInt("req"))
                    }?.complete(ev)
                }
                _events.tryEmit(ev)
            } }       // a restart closes the old process's pipes mid-read
            val code = runCatching { p.waitFor() }.getOrDefault(-1)
            synchronized(lock) {
                if (process === p) {      // died on its own (a restart has already replaced it)
                    process = null
                    writer = null
                    _state.value = State.Failed(tr("The download engine stopped (code {code})", "code" to code))
                    true
                } else false
            }.let { died -> if (died) failWaiting(tr("The download engine stopped")) }
        }, "engine-out").apply { isDaemon = true }.start()
        Thread({
            runCatching { p.errorStream.bufferedReader().forEachLine { Log.w(TAG, it) } }
        }, "engine-err").apply { isDaemon = true }.start()
    }

    fun send(msg: JSONObject) {
        synchronized(lock) {
            if (writer == null) {
                // nothing listening yet: hold it for the process launch() starts next, unless the
                // engine has already failed for good (then nothing would ever deliver it)
                if (_state.value !is State.Failed) outbox.add(msg)
                else if (msg.optString("cmd") == "download") {
                    _events.tryEmit(JSONObject().put("ev", "job").put("id", msg.getJSONObject("job").optString("id"))
                        .put("status", "error").put("detail", (_state.value as State.Failed).message))
                }
                return
            }
            write(msg)
        }
    }

    /** Caller holds [lock]. */
    private fun write(msg: JSONObject) {
        try {
            writer?.apply { write(msg.toString()); newLine(); flush() }
        } catch (e: Exception) {
            Log.w(TAG, "send failed", e)
        }
    }

    fun settings(s: JSONObject) {
        lastSettings = s
        send(JSONObject().put("cmd", "settings").put("settings", s))
    }

    suspend fun probe(url: String, playlist: Boolean): JSONObject {
        val req = reqIds.incrementAndGet()
        val d = CompletableDeferred<JSONObject>()
        val msg = JSONObject().put("cmd", "probe").put("req", req).put("url", url).put("playlist", playlist)
        val failed = _state.value as? State.Failed
        if (failed != null && synchronized(lock) { writer == null }) {
            return JSONObject().put("ok", false).put("error", failed.message)
        }
        synchronized(lock) { pendingProbes[req] = d; probeMsgs[req] = msg }
        send(msg)
        return d.await()
    }

    /** filename: the name the user chose (the engine makes it safe); "" names the file after the video. */
    fun download(id: String, url: String, mode: String, quality: String, playlist: Boolean, filename: String = ""): File {
        val out = File(outRoot, id).apply { mkdirs() }
        send(JSONObject().put("cmd", "download").put("job", JSONObject()
            .put("id", id).put("url", url).put("mode", mode).put("quality", quality)
            .put("playlist", playlist).put("out_dir", out.absolutePath).put("filename", filename)))
        return out
    }

    /** A note for the engine's log file (engine.log): phones that hide logcat lines still keep it. */
    fun log(msg: String) {
        Log.w(TAG, msg)
        send(JSONObject().put("cmd", "log").put("msg", msg))
    }

    fun cancel(id: String) = send(JSONObject().put("cmd", "cancel").put("id", id))

    fun clean() = send(JSONObject().put("cmd", "clean").put("out_dir", outRoot.absolutePath))

    companion object { const val TAG = "VidGrabEngine" }
}
