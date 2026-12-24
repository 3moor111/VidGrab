package app.vidgrab.ui

import app.vidgrab.tr
import app.vidgrab.I18n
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
import app.vidgrab.XLogin
import app.vidgrab.XLoginActivity
import android.widget.Toast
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

    var xSignedIn by remember { mutableStateOf(XLogin.signedIn(ctx)) }
    val xLogin = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        xSignedIn = XLogin.signedIn(ctx)
        Toast.makeText(ctx, tr(if (xSignedIn) "Signed in to X ✓" else "X sign-in closed before it finished."), Toast.LENGTH_SHORT).show()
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
                            Text(tr(title), style = Type.rowTitle, color = p.ink)
                            if (hint != null) Text(I18n.line(hint), style = Type.small, color = p.steel)
                        }
                        control()
                    }
                }
                row("Download folder", tr("Where new videos and MP3s are saved: {dir}", "dir" to s.downloadLabel)) {
                    Row {
                        if (s.downloadTree.isNotEmpty()) TextBtn(tr("Reset"), {
                            app.settings.update { it.copy(downloadTree = "", downloadLabel = "Download/VidGrab") }
                        })
                        TextBtn(tr("Change"), { pickFolder.launch(null) })
                    }
                }
                row("Downloads at the same time", tr("More is faster on a quick connection.")) {
                    Select(s.concurrent.toString(), listOf("1", "2", "3", "4", "5"),
                        { v -> app.settings.update { it.copy(concurrent = v.toInt()) } }, width = 100.dp, description = tr("Downloads at the same time"))
                }
                row("Prefer H.264 video", tr("Plays everywhere: phones, TVs, editors. Turn off to get 4K and other high resolutions " +
                    "where only newer formats exist.")) {
                    VSwitch(s.preferH264, { v -> app.settings.update { it.copy(preferH264 = v) } }, tr("Prefer H.264 video"))
                }
                row("Paste button in notifications", tr("A notification that stays: copy a link, tap it, and VidGrab opens with the link.")) {
                    VSwitch(s.quickNotification, { v -> app.settings.update { it.copy(quickNotification = v) } }, tr("Paste button in notifications"))
                }
                row("Add cover art to MP3s", tr("Uses the video thumbnail, plus title and artist tags.")) {
                    VSwitch(s.embedThumbnail, { v -> app.settings.update { it.copy(embedThumbnail = v) } }, tr("Add cover art to MP3s"))
                }
                row("Cookies for signed-in videos",
                    if (s.cookieFile.isEmpty()) tr("For videos that need you to be signed in: import a cookies.txt exported from your browser.")
                    else tr("Using {name}", "name" to s.cookieLabel)) {
                    Row {
                        if (s.cookieFile.isNotEmpty()) TextBtn(tr("Remove"), {
                            File(s.cookieFile).delete()
                            app.settings.update { it.copy(cookieFile = "", cookieLabel = "") }
                        })
                        TextBtn(tr("Import"), { pickCookies.launch(arrayOf("text/*", "*/*")) })
                    }
                }
                row("X account", tr("Optional: most X videos download without it. Sign in only for private accounts you follow; your password goes to X only.") +
                    " · " + tr(if (xSignedIn) "Signed in" else "Not signed in")) {
                    Row {
                        if (xSignedIn) TextBtn(tr("Sign out"), {
                            XLogin.signOut(ctx)
                            xSignedIn = false
                            Toast.makeText(ctx, tr("Signed out of X"), Toast.LENGTH_SHORT).show()
                        })
                        else TextBtn(tr("Sign in…"), { xLogin.launch(Intent(ctx, XLoginActivity::class.java)) })
                    }
                }
                row("Appearance", null) {
                    Select(s.appearance, listOf("Light", "Dark", "System"), { v -> app.settings.update { it.copy(appearance = v) } },
                        width = 150.dp, labels = { tr(it) }, description = tr("Appearance"))
                }
                row("Language / اللغة", null) {
                    val names = mapOf("" to tr("Automatic"), "en" to "English", "ar" to "العربية")
                    Select(s.language, names.keys.toList(), { v -> app.settings.update { it.copy(language = v) } },
                        width = 150.dp, labels = { names[it] ?: it }, description = tr("Language / اللغة"))
                }
                row("Updates", tr("VidGrab looks for a new version when it starts and asks before installing it.")) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(when (val u = update) {
                            is VidGrabApp.UpdateState.Checking -> tr("Checking…")
                            is VidGrabApp.UpdateState.UpToDate -> tr("Up to date ({v})", "v" to BuildConfig.VERSION_NAME)
                            is VidGrabApp.UpdateState.Available -> tr("{v} is available", "v" to u.rel.version)
                            is VidGrabApp.UpdateState.Failed -> u.message.take(60)
                            else -> tr("You have {v}", "v" to BuildConfig.VERSION_NAME)
                        }, style = Type.small, color = p.steel)
                        TextBtn(tr("Check now"), { app.checkUpdates(manual = true) })
                    }
                }
                row("Check for updates on start", null) {
                    VSwitch(s.checkUpdates, { v -> app.settings.update { it.copy(checkUpdates = v) } }, tr("Check for updates on start"))
                }
                row("Download engine", tr("yt-dlp: sites change often; a fresh engine keeps them working. It updates itself on start.")) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(engineMsg.ifEmpty {
                            when (val e = engineState) {
                                is Engine.State.Ready -> "yt-dlp ${e.ytdlp}"
                                is Engine.State.Failed -> e.message.take(50)
                                else -> tr("Starting…")
                            }
                        }, style = Type.small, color = p.steel)
                        TextBtn(tr("Update now"), {
                            engineMsg = tr("Updating…")
                            scope.launch { engineMsg = app.updateEngineNow() }
                        })
                    }
                }
            }
        }
        Spacer(Modifier.height(16.dp))
        Text(tr("VidGrab {v} for Android", "v" to BuildConfig.VERSION_NAME), style = Type.small, color = p.steel)
    }
}
