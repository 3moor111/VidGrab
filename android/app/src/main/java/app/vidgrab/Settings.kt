package app.vidgrab

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONObject

/** The desktop's settings.json, as SharedPreferences. */
data class Settings(
    val downloadTree: String = "",          // SAF tree URI the user picked; "" = Download/VidGrab
    val downloadLabel: String = "Download/VidGrab",
    val mode: String = "Video (MP4)",
    val videoQuality: String = "Best",
    val audioBitrate: String = "320 kbps",
    val playlist: Boolean = false,
    val concurrent: Int = 2,
    val preferH264: Boolean = true,
    val embedThumbnail: Boolean = true,
    val cookieFile: String = "",            // imported cookies.txt (private copy)
    val cookieLabel: String = "",
    val appearance: String = "System",
    val welcomed: Boolean = false,
    val checkUpdates: Boolean = true,
    val skippedVersion: String = "",
    val convertFormat: String = "MP3 (audio)",
    val convertBitrate: String = "192 kbps",
) {
    fun engineJson(): JSONObject = JSONObject()
        .put("concurrent", concurrent).put("prefer_h264", preferH264).put("embed_thumbnail", embedThumbnail)
        .put("cookies_browser", "None").put("cookie_file", cookieFile).put("playlist", playlist)
}

class SettingsStore(ctx: Context) {
    private val prefs = ctx.getSharedPreferences("settings", Context.MODE_PRIVATE)
    private val _flow = MutableStateFlow(load())
    val flow: StateFlow<Settings> = _flow
    val value: Settings get() = _flow.value

    private fun load(): Settings {
        val d = Settings()
        return with(prefs) {
            Settings(
                downloadTree = getString("download_tree", d.downloadTree)!!,
                downloadLabel = getString("download_label", d.downloadLabel)!!,
                mode = getString("mode", d.mode)!!,
                videoQuality = getString("video_quality", d.videoQuality)!!,
                audioBitrate = getString("audio_bitrate", d.audioBitrate)!!,
                playlist = getBoolean("playlist", d.playlist),
                concurrent = getInt("concurrent", d.concurrent),
                preferH264 = getBoolean("prefer_h264", d.preferH264),
                embedThumbnail = getBoolean("embed_thumbnail", d.embedThumbnail),
                cookieFile = getString("cookie_file", d.cookieFile)!!,
                cookieLabel = getString("cookie_label", d.cookieLabel)!!,
                appearance = getString("appearance", d.appearance)!!,
                welcomed = getBoolean("welcomed", d.welcomed),
                checkUpdates = getBoolean("check_updates", d.checkUpdates),
                skippedVersion = getString("skipped_version", d.skippedVersion)!!,
                convertFormat = getString("convert_format", d.convertFormat)!!,
                convertBitrate = getString("convert_bitrate", d.convertBitrate)!!,
            )
        }
    }

    fun update(f: (Settings) -> Settings) {
        val s = f(_flow.value)
        _flow.value = s
        prefs.edit()
            .putString("download_tree", s.downloadTree).putString("download_label", s.downloadLabel)
            .putString("mode", s.mode).putString("video_quality", s.videoQuality)
            .putString("audio_bitrate", s.audioBitrate).putBoolean("playlist", s.playlist)
            .putInt("concurrent", s.concurrent).putBoolean("prefer_h264", s.preferH264)
            .putBoolean("embed_thumbnail", s.embedThumbnail).putString("cookie_file", s.cookieFile)
            .putString("cookie_label", s.cookieLabel).putString("appearance", s.appearance)
            .putBoolean("welcomed", s.welcomed).putBoolean("check_updates", s.checkUpdates)
            .putString("skipped_version", s.skippedVersion).putString("convert_format", s.convertFormat)
            .putString("convert_bitrate", s.convertBitrate)
            .apply()
    }
}
