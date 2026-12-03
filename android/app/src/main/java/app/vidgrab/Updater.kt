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

/** In-app updates from GitHub Releases, like the desktop's updater.py: the release's .apk asset. */
object Updater {
    data class Release(val version: String, val notes: String, val apkUrl: String?, val size: Long, val page: String)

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
        for (i in 0 until (assets?.length() ?: 0)) {
            val a = assets!!.getJSONObject(i)
            if (a.optString("name").endsWith(".apk", true)) apk = a
        }
        return Release(
            version = json.optString("tag_name").removePrefix("v"),
            notes = json.optString("body"),
            apkUrl = apk?.optString("browser_download_url"),
            size = apk?.optLong("size") ?: 0,
            page = json.optString("html_url"),
        )
    }

    /** The newer release with an Android build, or null. */
    fun check(): Release? = latest().takeIf { isNewer(it.version) && it.apkUrl != null }

    fun download(ctx: Context, rel: Release, progress: (Float) -> Unit): File {
        val dir = File(ctx.cacheDir, "update").apply { deleteRecursively(); mkdirs() }
        val f = File(dir, "VidGrab-${rel.version}.apk")
        var url = URL(rel.apkUrl)
        var c: HttpURLConnection
        while (true) {          // GitHub redirects to its file host
            c = url.openConnection() as HttpURLConnection
            c.instanceFollowRedirects = false
            c.connectTimeout = 15000; c.readTimeout = 30000
            c.setRequestProperty("User-Agent", "VidGrab-Android/${BuildConfig.VERSION_NAME}")
            if (c.responseCode in 300..399) { url = URL(url, c.getHeaderField("Location")); continue }
            break
        }
        val total = c.contentLengthLong.takeIf { it > 0 } ?: rel.size
        c.inputStream.use { i ->
            f.outputStream().use { o ->
                val buf = ByteArray(64 * 1024)
                var done = 0L
                while (true) {
                    val n = i.read(buf); if (n < 0) break
                    o.write(buf, 0, n); done += n
                    if (total > 0) progress(done.toFloat() / total)
                }
            }
        }
        return f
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
