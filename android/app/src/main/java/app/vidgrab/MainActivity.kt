package app.vidgrab

import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.runtime.CompositionLocalProvider
import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.Crossfade
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import app.vidgrab.ui.DownloadScreen
import app.vidgrab.ui.LibraryScreen
import app.vidgrab.ui.AudioLabScreen
import app.vidgrab.ui.LocalPalette
import app.vidgrab.ui.Mark
import app.vidgrab.ui.PassCard
import app.vidgrab.ui.RControl
import app.vidgrab.ui.SettingsScreen
import app.vidgrab.ui.TextBtn
import app.vidgrab.ui.Type
import app.vidgrab.ui.VidGrabTheme
import app.vidgrab.ui.YellowButton
import app.vidgrab.ui.treeLabel
import kotlinx.coroutines.delay

class MainActivity : ComponentActivity() {
    private val app get() = application as VidGrabApp

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(SystemBarStyle.dark(0xFF101214.toInt()), SystemBarStyle.dark(0xFF101214.toInt()))
        super.onCreate(savedInstanceState)
        // not again when the app is rebuilt, or reopened from the recent apps list
        if (savedInstanceState == null && intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY == 0) handlePaste(intent)
        handleShare(intent)
        val firstLaunch = savedInstanceState == null
        // "Automatic" follows the phone's language, which may have changed since the app started
        val was = I18n.lang
        I18n.apply(app.settings.value.language)
        if (I18n.lang != was) app.engine.settings(app.settings.value.engineJson())
        setContent {
            val settings by app.settings.flow.collectAsState()
            // Arabic lays the whole app out right to left; English stays left to right on any phone
            val dir = if (I18n.rtl) LayoutDirection.Rtl else LayoutDirection.Ltr
            CompositionLocalProvider(LocalLayoutDirection provides dir) {
                VidGrabTheme(settings.appearance) { Root(firstLaunch) }
            }
        }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        // the link box fills from the clipboard when the app comes back, the way the browser
        // extension shows the video you just copied. Android 10+ hands the clipboard only to the
        // app that has input focus, and onResume runs before the window gets it: the clip read
        // there came back empty, so this waits for the focus itself.
        if (hasFocus) app.foregroundTick.value = app.foregroundTick.value + 1
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handlePaste(intent)
        handleShare(intent)
    }

    override fun onStart() { super.onStart(); app.inForeground = true }
    override fun onStop() { super.onStop(); app.inForeground = false }

    private fun handlePaste(intent: Intent?) {
        if (intent?.action == QuickAdd.ACTION_PASTE) app.pasteRequest.value = true
    }

    private fun handleShare(intent: Intent?) {
        if (intent?.action == Intent.ACTION_SEND) {
            val text = intent.getStringExtra(Intent.EXTRA_TEXT) ?: return
            app.sharedLink.value = text
        }
    }
}

private val TABS = listOf("Download", "Library", "Audio lab", "Settings")

private val TIPS = listOf(
    Triple("Paste, then Download",
        "Copy a video link in your browser or an app, come back here, tap Paste, then Download. " +
            "You can also use Share → VidGrab straight from YouTube, TikTok or your browser.",
        "A moment after you paste, VidGrab reads the link: the Quality list then shows the sizes " +
            "that video really has, with how big each file will be."),
    Triple("Watch the board",
        "Every download gets its own row on the board, with its progress. Downloads keep going " +
            "when you switch apps.",
        "When it says READY, use Play or Show in folder. If it says FAILED, the reason is written " +
            "under the title and Retry tries again."),
    Triple("Two more things",
        "For music, pick MP3 audio under the link before you tap Download: you get just the sound.",
        "If a video only plays when you're signed in, open Settings and import a cookies.txt " +
            "under “Cookies for signed-in videos”."),
)

@Composable
private fun Root(firstLaunch: Boolean) {
    val app = VidGrabApp.instance
    val p = LocalPalette.current
    val settings by app.settings.flow.collectAsState()
    var intro by rememberSaveable { mutableStateOf(firstLaunch) }
    var tab by rememberSaveable { mutableStateOf("Download") }
    val ctx = LocalContext.current
    val notifPerm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    LaunchedEffect(settings.welcomed) {
        if (settings.welcomed && Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(ctx, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            notifPerm.launch(Manifest.permission.POST_NOTIFICATIONS)
    }
    val shared by app.sharedLink.collectAsState()
    LaunchedEffect(shared) { if (shared != null) tab = "Download" }
    LaunchedEffect(app.pasteRequest.value) { if (app.pasteRequest.value) tab = "Download" }

    Box(Modifier.fillMaxSize().background(p.header)) {
        Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().imePadding()) {
            Header(tab) { tab = it }
            BoxWithConstraints(Modifier.fillMaxSize().background(p.paper)) {
                val wide = maxWidth >= 840.dp
                Crossfade(tab, label = "tab") { t ->
                    when (t) {
                        "Download" -> DownloadScreen(wide)
                        "Library" -> LibraryScreen(wide)
                        "Audio lab" -> AudioLabScreen(wide)
                        else -> SettingsScreen()
                    }
                }
                UpdateCard(Modifier.align(Alignment.BottomEnd))
            }
        }
        if (!settings.welcomed && !intro) Welcome()
        if (intro) Intro { intro = false }
    }
}

@Composable
private fun Header(tab: String, onTab: (String) -> Unit) {
    val p = LocalPalette.current
    val note by VidGrabApp.instance.engineNote.collectAsState()
    // Four tabs and the name don't fit across a phone held upright: there the mark stands alone
    // and the tabs sit closer together
    BoxWithConstraints(Modifier.fillMaxWidth()) {
    val narrow = maxWidth < 600.dp
    Row(Modifier.fillMaxWidth().height(64.dp).background(p.header).padding(horizontal = if (narrow) 12.dp else 20.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Mark(30.dp)
        if (!narrow) {
            Spacer(Modifier.width(12.dp))
            Text("VidGrab", style = Type.wordmark, color = p.headerText)
        }
        if (note.isNotEmpty() && !narrow) {
            Spacer(Modifier.width(14.dp))
            Text(note, style = Type.small, color = p.headerMuted)
        }
        Spacer(Modifier.width(8.dp))
        // with a large font or display size the four tabs are wider than the phone: they scroll
        // sideways then, each word kept on one line (squeezed, "Settings" broke into "S / et")
        Box(Modifier.weight(1f), contentAlignment = Alignment.CenterEnd) {
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(if (narrow) 0.dp else 4.dp)) {
            TABS.forEach { t ->
                val on = t == tab
                Column(Modifier.clip(RControl).clickable { onTab(t) }
                    .padding(horizontal = if (narrow) 8.dp else 14.dp, vertical = 8.dp)
                    .semantics { contentDescription = tr(t) },
                    horizontalAlignment = Alignment.CenterHorizontally) {
                    Text(tr(t), style = Type.control, color = if (on) p.headerText else p.headerMuted, maxLines = 1, softWrap = false)
                    Spacer(Modifier.height(5.dp))
                    val w by animateDpAsState(if (on) 28.dp else 0.dp, tween(220, easing = FastOutSlowInEasing), label = "ind")
                    Box(Modifier.width(w).height(3.dp).clip(CircleShape).background(p.yellow))
                }
            }
        }
        }
    }
    }
}

/** Launch intro: the mark drops its tray into place and the name slides in. */
@Composable
private fun Intro(done: () -> Unit) {
    val p = LocalPalette.current
    val t = remember { Animatable(0f) }
    val fade = remember { Animatable(1f) }
    LaunchedEffect(Unit) {
        t.animateTo(1f, tween(750, easing = FastOutSlowInEasing))
        delay(250)
        fade.animateTo(0f, tween(260))
        done()
    }
    Box(Modifier.fillMaxSize().alpha(fade.value).background(p.header).clickable { done() }, contentAlignment = Alignment.Center) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Mark(72.dp, scale = (t.value * 1.6f).coerceAtMost(1f), modifier = Modifier.scale(0.7f + 0.3f * t.value))
            Spacer(Modifier.width(18.dp))
            Text("VidGrab", style = Type.wordmark.copy(fontSize = Type.wordmark.fontSize * 2), color = p.headerText,
                modifier = Modifier.alpha(((t.value - 0.3f) / 0.7f).coerceIn(0f, 1f)).offset(x = (24 * (1 - t.value)).dp))
        }
    }
}

/** First launch only: choose the download folder, then three short tips. */
@Composable
private fun Welcome() {
    val app = VidGrabApp.instance
    val p = LocalPalette.current
    val ctx = LocalContext.current
    val s by app.settings.flow.collectAsState()
    var step by rememberSaveable { mutableIntStateOf(0) }
    val total = TIPS.size + 1
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) {
            ctx.contentResolver.takePersistableUriPermission(uri,
                Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
            app.settings.update { it.copy(downloadTree = uri.toString(), downloadLabel = treeLabel(uri)) }
        }
    }
    fun finish() = app.settings.update { it.copy(welcomed = true) }

    Box(Modifier.fillMaxSize().background(Color(0xB3000000)).clickable(enabled = false) {}, contentAlignment = Alignment.Center) {
        PassCard(Modifier.widthIn(max = 620.dp).padding(24.dp)) {
            Column(Modifier.padding(32.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (step == 0) { Mark(30.dp); Spacer(Modifier.width(12.dp)) }
                    Text(if (step == 0) tr("WELCOME TO VIDGRAB") else tr("STEP {n} OF {total}", "n" to step + 1, "total" to total), style = Type.label, color = p.steel)
                    Spacer(Modifier.weight(1f))
                    repeat(total) { i ->
                        Box(Modifier.padding(horizontal = 2.dp).size(if (i == step) 18.dp else 6.dp, 6.dp).clip(CircleShape)
                            .background(if (i == step) p.ink else p.select))
                    }
                }
                if (step == 0) {
                    Text(tr("Where should your downloads go?"), style = Type.heading, color = p.ink, modifier = Modifier.padding(top = 22.dp, bottom = 6.dp))
                    Text(tr("Pick a folder once. You can change it any time in Settings."), style = Type.body, color = p.steel)
                    Spacer(Modifier.height(18.dp))
                    Row(Modifier.fillMaxWidth().clip(RControl).background(p.field).padding(start = 14.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
                        verticalAlignment = Alignment.CenterVertically) {
                        Text(s.downloadLabel, style = Type.rowTitle, color = p.ink, modifier = Modifier.weight(1f))
                        TextBtn(tr("Choose another folder"), { pick.launch(null) })
                    }
                } else {
                    val (title, a, b) = TIPS[step - 1]
                    Text(tr(title), style = Type.heading, color = p.ink, modifier = Modifier.padding(top = 22.dp, bottom = 6.dp))
                    Text(tr(a), style = Type.body, color = p.ink)
                    Spacer(Modifier.height(10.dp))
                    Text(tr(b), style = Type.body, color = p.steel)
                }
                Row(Modifier.fillMaxWidth().padding(top = 28.dp), verticalAlignment = Alignment.CenterVertically) {
                    if (step > 0) TextBtn(tr("Back"), { step-- })
                    if (step in 1 until TIPS.size) TextBtn(tr("Skip tips"), { finish() })
                    Spacer(Modifier.weight(1f))
                    YellowButton(tr(when (step) { 0 -> "Use this folder"; TIPS.size -> "Start downloading"; else -> "Next" }),
                        { if (step == TIPS.size) finish() else step++ }, Modifier.width(200.dp))
                }
            }
        }
    }
}

/** The desktop's update card: offer, notes, progress, install. */
@Composable
private fun UpdateCard(modifier: Modifier) {
    val app = VidGrabApp.instance
    val p = LocalPalette.current
    val ctx = LocalContext.current
    val state by app.update.collectAsState()
    val shown = state is VidGrabApp.UpdateState.Available || state is VidGrabApp.UpdateState.Downloading ||
        state is VidGrabApp.UpdateState.Ready || (state is VidGrabApp.UpdateState.Failed)
    AnimatedVisibility(shown, modifier.padding(20.dp), enter = slideInVertically { it }, exit = slideOutVertically { it } + fadeOut()) {
        PassCard(Modifier.width(380.dp)) {
            Column(Modifier.padding(20.dp)) {
                when (val s = state) {
                    is VidGrabApp.UpdateState.Available -> {
                        Text(tr("VidGrab {v} is available", "v" to s.rel.version), style = Type.heading, color = p.ink)
                        val points = s.rel.notes.lines().map { it.trim().trimStart('-', '*', '•', ' ') }.filter { it.isNotEmpty() }.take(5)
                        points.forEach { Text("•  $it", style = Type.small, color = p.steel) }
                        Spacer(Modifier.height(14.dp))
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            TextBtn(tr("Not now"), { app.skipUpdate(s.rel) })
                            Spacer(Modifier.weight(1f))
                            YellowButton(tr("Update"), { app.downloadUpdate(s.rel) })
                        }
                    }
                    is VidGrabApp.UpdateState.Downloading -> {
                        Text(tr("Downloading {v}…", "v" to s.rel.version), style = Type.heading, color = p.ink)
                        Spacer(Modifier.height(12.dp))
                        LinearProgressIndicator({ s.progress }, Modifier.fillMaxWidth(), color = p.yellow, trackColor = p.field)
                    }
                    is VidGrabApp.UpdateState.Ready -> {
                        Text(tr("Ready to install {v}", "v" to s.rel.version), style = Type.heading, color = p.ink)
                        Text(tr(if (Updater.canInstall(ctx)) "Android will ask you to confirm the update."
                        else "First allow VidGrab to install updates, then come back and tap Install."), style = Type.small, color = p.steel)
                        Spacer(Modifier.height(14.dp))
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            TextBtn(tr("Later"), { app.dismissUpdate() })
                            Spacer(Modifier.weight(1f))
                            YellowButton(tr("Install"), {
                                if (Updater.canInstall(ctx)) Updater.install(ctx, s.apk) else Updater.askInstallPermission(ctx)
                            })
                        }
                    }
                    is VidGrabApp.UpdateState.Failed -> {
                        Text(tr("Update failed"), style = Type.heading, color = p.errorText)
                        Text(s.message, style = Type.small, color = p.steel)
                        Row { Spacer(Modifier.weight(1f)); TextBtn(tr("Close"), { app.dismissUpdate() }) }
                    }
                    else -> {}
                }
            }
        }
    }
}
