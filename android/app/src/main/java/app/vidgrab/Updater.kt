package app.vidgrab

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings as SysSettings
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/** In-app updates from GitHub Releases, like the desktop's updater.py: the release's .apk asset. */
object Updater {
    data class Release(val version: String, val notes: String, val apkUrl: String?, val size: Long, val page: String,
                       val apkName: String? = null, val sha256: String? = null)

    private const val MAX_REDIRECTS = 5
    private val UA get() = "VidGrab-Android/${BuildConfig.VERSION_NAME}"

    /** An update is code we install with the user's permissions: every hop must be https. */
    private fun requireHttps(url: URL) {
        if (!url.protocol.equals("https", true))
            throw IllegalStateException("refusing a non-https update address: ${url.protocol}")
    }

    private fun sha256Of(f: File): String {
        val d = MessageDigest.getInstance("SHA-256")
        f.inputStream().use { i ->
            val buf = ByteArray(1 shl 16)
            while (true) { val n = i.read(buf); if (n < 0) break; d.update(buf, 0, n) }
        }
        return d.digest().joinToString("") { "%02x".format(it) }
    }

    /** The digest the release publishes for [name] in its SHA256SUMS.txt, or null. */
    private fun publishedSum(url: String, name: String): String? {
        var u = URL(url)
        var hops = 0
        while (true) {
            requireHttps(u)
            val c = u.openConnection() as HttpURLConnection
            c.instanceFollowRedirects = false
            c.connectTimeout = 10000; c.readTimeout = 15000
            c.setRequestProperty("User-Agent", UA)
            if (c.responseCode in 300..399) {
                if (++hops > MAX_REDIRECTS) throw IllegalStateException("the checksum address redirected too many times")
                val next = c.getHeaderField("Location") ?: throw IllegalStateException("redirect without a location")
                u = URL(u, next); c.disconnect(); continue
            }
            val text = c.inputStream.bufferedReader().use { it.readText() }
            for (line in text.lineSequence()) {
                val parts = line.trim().split(Regex("\\s+"))
                if (parts.size >= 2 && parts.last().removePrefix("*").removePrefix("./") == name &&
                    parts[0].length == 64 && parts[0].all { it.isDigit() || it.lowercaseChar() in 'a'..'f' })
                    return parts[0].lowercase()
            }
            return null
        }
    }

    private fun parse(v: String): List<Int> = Regex("\\d+").findAll(v).map { it.value.toInt() }.toList()

    fun isNewer(remote: String, local: String = BuildConfig.VERSION_NAME): Boolean {
        val a = parse(remote); val b = parse(local)
        for (i in 0 until maxOf(a.size, b.size)) {
            val x = a.getOrElse(i) { 0 }; val y = b.getOrElse(i) { 0 }
            if (x != y) return x > y
        }
        return false
    }

    fun latest(): Release {
        val c = URL("https://api.github.com/repos/${BuildConfig.GITHUB_REPO}/releases/latest").openConnection() as HttpURLConnection
        c.connectTimeout = 10000; c.readTimeout = 10000
        c.setRequestProperty("Accept", "application/vnd.github+json")
        c.setRequestProperty("User-Agent", "VidGrab-Android/${BuildConfig.VERSION_NAME}")
        val json = c.inputStream.bufferedReader().use { JSONObject(it.readText()) }
        val assets = json.optJSONArray("assets")
        var apk: JSONObject? = null
        var sums: JSONObject? = null
        for (i in 0 until (assets?.length() ?: 0)) {
            val a = assets!!.getJSONObject(i)
            val name = a.optString("name")
            if (name.endsWith(".apk", true)) apk = a
            if (name.equals("SHA256SUMS.txt", true)) sums = a
        }
        val apkName = apk?.optString("name")
        val sha = runCatching {
            val url = sums?.optString("browser_download_url")
            if (url.isNullOrEmpty() || apkName.isNullOrEmpty()) null else publishedSum(url, apkName)
        }.getOrNull()
        return Release(
            version = json.optString("tag_name").removePrefix("v"),
            notes = json.optString("body"),
            apkUrl = apk?.optString("browser_download_url"),
            size = apk?.optLong("size") ?: 0,
            page = json.optString("html_url"),
            apkName = apkName,
            sha256 = sha,
        )
    }

    /** The newer release with an Android build, or null. */
    fun check(): Release? = latest().takeIf { isNewer(it.version) && it.apkUrl != null }

    // The APK is ~115 MB. GitHub's file host gives each connection its own speed, and on many
    // phone connections one connection is the slow part, so a big update comes down in pieces over
    // several connections at once. Finished pieces are listed next to the file, so a dropped
    // download resumes where it stopped.
    private const val PAR_MIN = 8L shl 20
    private const val PAR_CONNECTIONS = 4
    private const val PAR_PIECE = 4L shl 20

    private class NoRanges(msg: String) : Exception(msg)

    /** Where GitHub's download address leads: the file host's signed address (no Range sent). */
    private fun resolve(start: String): URL {
        var url = URL(start)
        var hops = 0
        while (true) {
            requireHttps(url)
            val c = url.openConnection() as HttpURLConnection
            c.instanceFollowRedirects = false
            c.requestMethod = "HEAD"
            c.connectTimeout = 15000; c.readTimeout = 30000
            c.setRequestProperty("User-Agent", UA)
            val code = c.responseCode
            if (code in 300..399) {
                if (++hops > MAX_REDIRECTS) throw IllegalStateException("the update address redirected too many times")
                val next = c.getHeaderField("Location") ?: throw IllegalStateException("redirect without a location")
                url = URL(url, next); c.disconnect(); continue
            }
            c.disconnect()
            return url
        }
    }

    /** GET bytes [from, to) and check the host answered with exactly that range; returns (connection, file size). */
    private fun ranged(url: URL, from: Long, to: Long): Pair<HttpURLConnection, Long> {
        requireHttps(url)
        val c = url.openConnection() as HttpURLConnection
        c.instanceFollowRedirects = false
        c.connectTimeout = 15000; c.readTimeout = 30000
        c.setRequestProperty("User-Agent", UA)
        c.setRequestProperty("Range", "bytes=$from-${to - 1}")
        val code = c.responseCode
        if (code == 401 || code == 403 || code == 410) { c.disconnect(); throw SecurityException("expired: $code") }
        val m = Regex("bytes\\s+(\\d+)-(\\d+)/(\\d+)").find(c.getHeaderField("Content-Range") ?: "")
        if (code != 206 || m == null || m.groupValues[1].toLong() != from) {
            c.disconnect(); throw NoRanges("no range answer for bytes $from-${to - 1} ($code)")
        }
        return c to m.groupValues[3].toLong()
    }

    private fun piecesOf(size: Long): List<Pair<Long, Long>> =
        (0 until size step PAR_PIECE).map { it to minOf(it + PAR_PIECE, size) }

    private fun fetchParallel(rel: Release, f: File, size: Long, progress: (Float) -> Unit) {
        var url = resolve(rel.apkUrl!!)
        val (probe, reported) = ranged(url, 0, 1)
        probe.disconnect()
        if (reported != size) throw NoRanges("the host reports $reported bytes, the release $size")
        val pieces = piecesOf(size)
        val state = File(f.path + ".pieces")
        val finished = java.util.Collections.synchronizedSet(HashSet<Int>())
        if (state.exists() && f.exists()) {
            val lines = runCatching { state.readLines() }.getOrDefault(emptyList())
            if (lines.firstOrNull() == "$size $PAR_PIECE")
                lines.drop(1).mapNotNull { it.trim().toIntOrNull() }.filter { it in pieces.indices }.forEach { finished.add(it) }
        } else if (f.exists()) {    // a file from the one-connection download: its start is done
            val prefix = f.length()
            pieces.forEachIndexed { i, p -> if (p.second <= prefix) finished.add(i) }
        }
        java.io.RandomAccessFile(f, "rw").use { it.setLength(size) }
        val lock = Any()
        fun save() = synchronized(lock) {
            val tmp = File(state.path + ".tmp")
            tmp.writeText("$size $PAR_PIECE\n" + synchronized(finished) { finished.sorted() }.joinToString("\n"))
            tmp.renameTo(state) || run { state.delete(); tmp.renameTo(state) }
        }
        save()
        val todo = java.util.concurrent.ConcurrentLinkedQueue(pieces.indices.filter { it !in finished })
        val live = java.util.concurrent.atomic.AtomicLong(0)
        val error = java.util.concurrent.atomic.AtomicReference<Throwable?>(null)
        val current = java.util.concurrent.atomic.AtomicReference(url)

        fun fetch(i: Int) {
            val (from, to) = pieces[i]
            var addr = current.get()
            for (renewed in listOf(false, true)) {
                var got = 0L
                try {
                    val (c, _) = ranged(addr, from, to)
                    try {
                        java.io.RandomAccessFile(f, "rw").use { raf ->
                            raf.seek(from)
                            c.inputStream.use { inp ->
                                val buf = ByteArray(64 * 1024)
                                while (got < to - from && error.get() == null) {
                                    val n = inp.read(buf, 0, minOf(buf.size.toLong(), to - from - got).toInt())
                                    if (n < 0) break
                                    raf.write(buf, 0, n); got += n; live.addAndGet(n.toLong())
                                }
                            }
                        }
                    } finally { c.disconnect() }
                    live.addAndGet(-got)
                    if (got != to - from) throw IllegalStateException("the update download stopped early")
                    finished.add(i); save()
                    return
                } catch (e: SecurityException) {
                    live.addAndGet(-got)
                    if (renewed) throw IllegalStateException("the update address was refused")
                    // the file host's signed address runs out after a few minutes: ask GitHub again
                    synchronized(lock) { if (current.get() == addr) current.set(resolve(rel.apkUrl!!)) }
                    addr = current.get()
                } catch (e: Throwable) {
                    live.addAndGet(-got); throw e
                }
            }
        }

        val workers = (0 until minOf(PAR_CONNECTIONS, todo.size)).map {
            Thread {
                while (error.get() == null) {
                    val i = todo.poll() ?: break
                    try { fetch(i) } catch (e: Throwable) { error.compareAndSet(null, e) }
                }
            }.apply { isDaemon = true; start() }
        }
        fun done(): Long = synchronized(finished) { finished.sumOf { pieces[it].second - pieces[it].first } } + live.get()
        while (workers.any { it.isAlive }) {
            workers.forEach { it.join(250) }
            progress((done().toFloat() / size).coerceIn(0f, 1f))
        }
        error.get()?.let { throw it }
        if (finished.size != pieces.size) throw IllegalStateException("the update download stopped early")
        state.delete()
    }

    fun download(ctx: Context, rel: Release, progress: (Float) -> Unit): File {
        val dir = File(ctx.cacheDir, "update").apply { mkdirs() }
        val f = File(dir, "VidGrab-${rel.version}.apk")
        val state = File(f.path + ".pieces")
        // keep a half-downloaded copy of this same version (and its list of finished pieces);
        // anything older is dropped
        dir.listFiles()?.filter { it.name != f.name && it.name != state.name }?.forEach { it.deleteRecursively() }
        var parallel = rel.size >= PAR_MIN
        if (parallel) {
            try { fetchParallel(rel, f, rel.size, progress) }
            catch (e: NoRanges) { parallel = false; f.delete(); state.delete() }
        }
        if (!parallel) fetchOne(rel, f, progress)
        // Nothing is offered for install until the bytes match what the release published. A
        // release read before its SHA256SUMS.txt listed the APK is asked again.
        val expected = rel.sha256 ?: runCatching { latest().takeIf { it.apkName == rel.apkName }?.sha256 }.getOrNull()
            ?: throw IllegalStateException("this release doesn't publish a SHA-256 checksum, so it can't be installed")
        val got = sha256Of(f)
        if (!got.equals(expected, true)) {
            f.delete(); state.delete()
            throw IllegalStateException("the update failed its SHA-256 check")
        }
        return f
    }

    private fun fetchOne(rel: Release, f: File, progress: (Float) -> Unit) {
        // a whole file left from a run that failed its check: start over (a Range past the end
        // would only get a 416)
        if (rel.size > 0 && f.length() >= rel.size) f.delete()
        var have = if (f.exists()) f.length() else 0L
        var url = URL(rel.apkUrl)
        var c: HttpURLConnection
        var hops = 0
        while (true) {          // GitHub redirects to its file host
            requireHttps(url)
            c = url.openConnection() as HttpURLConnection
            c.instanceFollowRedirects = false
            c.connectTimeout = 15000; c.readTimeout = 30000
            c.setRequestProperty("User-Agent", UA)
            if (have > 0) c.setRequestProperty("Range", "bytes=$have-")   // resume what a dropped run left
            if (c.responseCode in 300..399) {
                if (++hops > MAX_REDIRECTS) throw IllegalStateException("the update address redirected too many times")
                val next = c.getHeaderField("Location") ?: throw IllegalStateException("redirect without a location")
                url = URL(url, next); c.disconnect(); continue
            }
            break
        }
        val resuming = c.responseCode == 206 && have > 0
        if (!resuming) { have = 0; f.delete() }        // the server ignored the Range: start clean
        val total = if (resuming) have + c.contentLengthLong else c.contentLengthLong.takeIf { it > 0 } ?: rel.size
        c.inputStream.use { i ->
            java.io.FileOutputStream(f, resuming).use { o ->
                val buf = ByteArray(64 * 1024)
                var done = have
                while (true) {
                    val n = i.read(buf); if (n < 0) break
                    o.write(buf, 0, n); done += n
                    if (total > 0) progress(done.toFloat() / total)
                }
            }
        }
        if (total > 0 && f.length() < total) throw IllegalStateException("the update download stopped early")
    }

    fun canInstall(ctx: Context) = Build.VERSION.SDK_INT < 26 || ctx.packageManager.canRequestPackageInstalls()

    fun askInstallPermission(ctx: Context) {
        if (Build.VERSION.SDK_INT >= 26) ctx.startActivity(
            Intent(SysSettings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${ctx.packageName}"))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }

    fun install(ctx: Context, apk: File) {
        val uri = FileProvider.getUriForFile(ctx, "${ctx.packageName}.files", apk)
        ctx.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}
