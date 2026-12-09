package app.vidgrab.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Share
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.vidgrab.AudioLab
import app.vidgrab.Exporter
import app.vidgrab.I18n
import app.vidgrab.VidGrabApp
import app.vidgrab.tr

/**
 * Audio lab: pick a file, pick one of three tools, press the yellow button. The same tool as
 * the desktop's tab, in the same words; the results go to the download folder.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun AudioLabScreen(wide: Boolean) {
    val app = VidGrabApp.instance
    val lab = app.lab
    val p = LocalPalette.current
    val ctx = LocalContext.current
    val s by lab.state.collectAsState()
    val settings by app.settings.flow.collectAsState()
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) lab.pick(uri)
    }
    val busy = s.running || s.reading

    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(if (wide) 24.dp else 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        PassCard(Modifier.fillMaxWidth().widthIn(max = 900.dp)) {
            Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                Section(tr("File")) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        FieldButton(tr("Choose a file…"), enabled = !busy) {
                            pick.launch(arrayOf("audio/*", "video/*"))
                        }
                        Spacer(Modifier.width(14.dp))
                        Text(
                            if (s.name.isEmpty()) tr("An audio or video file from this phone.")
                            else I18n.line(listOfNotNull(
                                s.name,
                                s.duration?.let { d -> "%d:%02d".format(d.toInt() / 60, d.toInt() % 60) },
                                s.size.takeIf { it > 0 }?.let { VidGrabApp.fmtBytes(it) },
                            ).joinToString("  ·  ")),
                            style = if (s.name.isEmpty()) Type.small else Type.body,
                            color = if (s.name.isEmpty()) p.steel else p.ink,
                            maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f),
                        )
                    }
                }
                Section(tr("Tool")) {
                    val names = AudioLab.TOOLS.associateBy { tr(it.replaceFirstChar(Char::uppercase)) }
                    Toggle(names.keys.toList(), tr(s.tool.replaceFirstChar(Char::uppercase)),
                        { names[it]?.let(lab::setTool) }, width = 300.dp)
                }
                when (s.tool) {
                    "split" -> Section(tr("Split into"), tr("Equal parts of the same format, cut without losing quality.")) {
                        Toggle(AudioLab.PARTS.map { it.toString() }, s.parts.toString(),
                            { v -> v.toIntOrNull()?.let(lab::setParts) }, width = 200.dp)
                    }
                    "compress" -> Section(tr("Level"),
                        tr("Smaller file at a lower quality. A file that is already small is not made bigger.")) {
                        val labels = AudioLab.LEVELS.associate { (lv, kb) ->
                            lv to "${tr(AudioLab.LEVEL_NAMES[lv] ?: lv)} · $kb kbps"
                        }
                        Select(s.level, AudioLab.LEVELS.map { it.first }, lab::setLevel, width = 220.dp,
                            labels = { labels[it] ?: it }, description = tr("Level"))
                    }
                    else -> Section(tr("Convert to"), tr("The sound of the file, in the format you choose.")) {
                        Select(s.fmt, s.formats, lab::setFmt, width = 160.dp, description = tr("Convert to"))
                    }
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (s.running) FieldButton(tr("Cancel"), enabled = !s.cancelling) { lab.cancel() }
                    else YellowButton(tr("Start"), { lab.start() }, Modifier.widthIn(min = 150.dp),
                        enabled = s.path.isNotEmpty() && !s.reading)
                    if (s.saved.isNotEmpty() && !s.running) {
                        Spacer(Modifier.width(8.dp))
                        TextBtn(tr("Show in folder"), { Exporter.openFolder(ctx, settings) })
                    }
                }
                if (s.running || s.saved.isNotEmpty()) Progress(if (s.saved.isNotEmpty()) 1f else s.percent / 100f)
                if (s.message.isNotEmpty()) {
                    Text(I18n.line(s.message), style = Type.body, color = if (s.error) p.errorText else p.steel)
                }
                if (s.saved.isNotEmpty() && !s.running) {
                    Column {
                        s.saved.forEach { f ->
                            Hairline()
                            FlowRow(Modifier.fillMaxWidth().padding(vertical = 6.dp),
                                verticalArrangement = Arrangement.Center) {
                                Text(I18n.line(f.name), style = Type.control, color = p.ink, maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                    modifier = Modifier.align(Alignment.CenterVertically).widthIn(max = 420.dp)
                                        .padding(end = 10.dp))
                                LabAction(Icons.Default.PlayArrow, tr("Play")) { Exporter.open(ctx, f.uri, f.name) }
                                LabAction(Icons.Default.Share, tr("Share")) { Exporter.share(ctx, f.uri, f.name) }
                            }
                        }
                    }
                }
            }
        }
        Text(tr("The original file is never changed. Results are saved to {dir}.", "dir" to settings.downloadLabel),
            style = Type.small, color = p.steel, modifier = Modifier.padding(horizontal = 4.dp))
    }
}

@Composable
private fun Section(title: String, hint: String = "", content: @Composable () -> Unit) {
    val p = LocalPalette.current
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(if (I18n.rtl) title else title.uppercase(), style = Type.label, color = p.steel)
        content()
        if (hint.isNotEmpty()) Text(hint, style = Type.small, color = p.steel)
    }
}

/** The light grey button (Choose a file…, Cancel): the yellow one is kept for Start. */
@Composable
private fun FieldButton(text: String, enabled: Boolean = true, onClick: () -> Unit) {
    val p = LocalPalette.current
    Box(
        Modifier.heightIn(min = 48.dp).clip(RControl).background(p.field).border(1.dp, p.line, RControl)
            .clickable(enabled = enabled, onClick = onClick).padding(horizontal = 18.dp),
        contentAlignment = Alignment.Center,
    ) { Text(text, style = Type.button, color = if (enabled) p.ink else p.steel) }
}

@Composable
private fun Progress(fraction: Float) {
    val p = LocalPalette.current
    val f by animateFloatAsState(fraction.coerceIn(0f, 1f), label = "lab-progress")
    Box(Modifier.fillMaxWidth().height(6.dp).clip(RSmall).background(p.field)) {
        Box(Modifier.fillMaxWidth(f).height(6.dp).clip(RSmall).background(p.yellow))
    }
}

@Composable
private fun LabAction(icon: ImageVector, label: String, onClick: () -> Unit) {
    val p = LocalPalette.current
    Row(Modifier.clip(RSmall).clickable(onClick = onClick).padding(horizontal = 8.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, null, tint = p.ink, modifier = Modifier.height(18.dp))
        Spacer(Modifier.width(4.dp))
        Text(label, style = Type.link, color = p.ink)
    }
}
