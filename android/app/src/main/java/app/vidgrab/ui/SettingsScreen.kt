package app.vidgrab.ui

import android.content.Intent
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.documentfile.provider.DocumentFile
import app.vidgrab.BuildConfig
import app.vidgrab.Engine
import app.vidgrab.VidGrabApp
import kotlinx.coroutines.launch
import java.io.File

/** Human name for a picked folder: "Download/Videos", "SD card/Movies". */
fun treeLabel(uri: Uri): String {
    val id = runCatching { android.provider.DocumentsContract.getTreeDocumentId(uri) }.getOrDefault("")
    val (vol, path) = id.split(":", limit = 2).let { it[0] to it.getOrElse(1) { "" } }
    val root = if (vol == "primary") "" else "SD card/"
    return (root + path).ifEmpty { "Internal storage" }
}

@Composable
fun SettingsScreen() {
    val app = VidGrabApp.instance
    val p = LocalPalette.current
    val ctx = LocalContext.current
    val s by app.settings.flow.collectAsState()
    val update by app.update.collectAsState()
    val engineState by app.engine.state.collectAsState()
    val scope = rememberCoroutineScope()
    var engineMsg by remember { mutableStateOf("") }

    val pickFolder = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) {
            ctx.contentResolver.takePersistableUriPermission(uri,
                Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
            app.settings.update { it.copy(downloadTree = uri.toString(), downloadLabel = treeLabel(uri)) }
        }
    }
    val pickCookies = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            val f = File(ctx.filesDir, "cookies.txt")
            runCatching {
                ctx.contentResolver.openInputStream(uri)!!.use { i -> f.outputStream().use { i.copyTo(it) } }
                val name = DocumentFile.fromSingleUri(ctx, uri)?.name ?: "cookies.txt"
                app.settings.update { it.copy(cookieFile = f.absolutePath, cookieLabel = name) }
            }
        }
    }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 24.dp, vertical = 20.dp),
        horizontalAlignment = Alignment.CenterHorizontally) {
        PassCard(Modifier.widthIn(max = 920.dp).fillMaxWidth()) {
            Column {
                var first = true
                @Composable
                fun row(title: String, hint: String?, control: @Composable () -> Unit) {
                    if (!first) Hairline(modifier = Modifier.padding(horizontal = 24.dp))
                    first = false
                    Row(Modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f).padding(end = 16.dp)) {
                            Text(title, style = Type.rowTitle, color = p.ink)
                            if (hint != null) Text(hint, style = Type.small, color = p.steel)
                        }
                        control()
                    }
                }
                row("Download folder", "Where new videos and MP3s are saved: ${s.downloadLabel}") {
                    Row {
                        if (s.downloadTree.isNotEmpty()) TextBtn("Reset", {
                            app.settings.update { it.copy(downloadTree = "", downloadLabel = "Download/VidGrab") }
                        })
                        TextBtn("Change", { pickFolder.launch(null) })
                    }
                }
                row("Downloads at the same time", "More is faster on a quick connection.") {
                    Select(s.concurrent.toString(), listOf("1", "2", "3", "4", "5"),
                        { v -> app.settings.update { it.copy(concurrent = v.toInt()) } }, width = 100.dp, description = "Downloads at the same time")
                }
                row("Prefer H.264 video", "Plays everywhere: phones, TVs, editors. Turn off to get 4K and other high resolutions where only newer formats exist.") {
                    VSwitch(s.preferH264, { v -> app.settings.update { it.copy(preferH264 = v) } }, "Prefer H.264 video")
                }
                row("Add cover art to MP3s", "Uses the video thumbnail, plus title and artist tags.") {
                    VSwitch(s.embedThumbnail, { v -> app.settings.update { it.copy(embedThumbnail = v) } }, "Add cover art to MP3s")
                }
                row("Cookies for signed-in videos",
                    if (s.cookieFile.isEmpty()) "For videos that need you to be signed in: import a cookies.txt exported from your browser."
                    else "Using ${s.cookieLabel}") {
                    Row {
                        if (s.cookieFile.isNotEmpty()) TextBtn("Remove", {
                            File(s.cookieFile).delete()
                            app.settings.update { it.copy(cookieFile = "", cookieLabel = "") }
                        })
                        TextBtn("Import", { pickCookies.launch(arrayOf("text/*", "*/*")) })
                    }
                }
                row("Appearance", null) {
                    Select(s.appearance, listOf("Light", "Dark", "System"), { v -> app.settings.update { it.copy(appearance = v) } },
                        width = 130.dp, description = "Appearance")
                }
                row("Updates", "VidGrab looks for a new version when it starts and asks before installing it.") {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(when (val u = update) {
                            is VidGrabApp.UpdateState.Checking -> "Checking…"
                            is VidGrabApp.UpdateState.UpToDate -> "Up to date (${BuildConfig.VERSION_NAME})"
                            is VidGrabApp.UpdateState.Available -> "${u.rel.version} is available"
                            is VidGrabApp.UpdateState.Failed -> u.message.take(60)
                            else -> "You have ${BuildConfig.VERSION_NAME}"
                        }, style = Type.small, color = p.steel)
                        TextBtn("Check now", { app.checkUpdates(manual = true) })
                    }
                }
                row("Check for updates on start", null) {
                    VSwitch(s.checkUpdates, { v -> app.settings.update { it.copy(checkUpdates = v) } }, "Check for updates on start")
                }
                row("Download engine", "yt-dlp: sites change often; a fresh engine keeps them working. It updates itself on start.") {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(engineMsg.ifEmpty {
                            when (val e = engineState) {
                                is Engine.State.Ready -> "yt-dlp ${e.ytdlp}"
                                is Engine.State.Failed -> e.message.take(50)
                                else -> "Starting…"
                            }
                        }, style = Type.small, color = p.steel)
                        TextBtn("Update now", {
                            engineMsg = "Updating…"
                            scope.launch { engineMsg = app.updateEngineNow() }
                        })
                    }
                }
            }
        }
        Spacer(Modifier.height(16.dp))
        Text("VidGrab ${BuildConfig.VERSION_NAME} for Android", style = Type.small, color = p.steel)
    }
}
