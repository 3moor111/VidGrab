package app.vidgrab.ui

import app.vidgrab.tr
import app.vidgrab.I18n
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.OpenInNew
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Share
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import app.vidgrab.Exporter
import app.vidgrab.Item
import app.vidgrab.VidGrabApp

val RControl = RoundedCornerShape(10.dp)
val RCard = RoundedCornerShape(14.dp)
val RSmall = RoundedCornerShape(7.dp)

/** The mark: a play triangle turned down into a tray (play + save in one shape). */
@Composable
fun Mark(size: Dp = 30.dp, scale: Float = 1f, modifier: Modifier = Modifier) {
    val yellow = LocalPalette.current.yellow
    Canvas(modifier.size(size)) {
        val s = this.size.minDimension
        drawRoundRect(yellow, cornerRadius = CornerRadius(s * 0.22f))
        val p = Path().apply {
            moveTo(0.24f * s, 0.17f * s); lineTo(0.76f * s, 0.17f * s); lineTo(0.5f * s, 0.62f * s); close()
        }
        drawPath(p, Color(0xFF101214))
        drawRect(Color(0xFF101214), Offset(0.24f * s, 0.72f * s), Size(0.52f * s, 0.10f * s * scale))
    }
}

@Composable
fun PassCard(modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    val p = LocalPalette.current
    Box(modifier.clip(RCard).background(p.pass).border(1.dp, p.line, RCard)) { content() }
}

@Composable
fun YellowButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true) {
    val p = LocalPalette.current
    Box(
        modifier.heightIn(min = 48.dp).clip(RControl)
            .background(if (enabled) p.yellow else p.select)
            .clickable(enabled = enabled, onClick = onClick).padding(horizontal = 22.dp),
        contentAlignment = Alignment.Center,
    ) { Text(text, style = Type.button, color = if (enabled) p.inkOnYellow else p.steel) }
}

@Composable
fun TextBtn(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, onBoard: Boolean = false, enabled: Boolean = true) {
    val p = LocalPalette.current
    Box(
        modifier.heightIn(min = 40.dp).clip(RSmall).clickable(enabled = enabled, onClick = onClick).padding(horizontal = 10.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(text, style = Type.link, color = when {
            !enabled -> if (onBoard) p.boardMuted else p.steel
            onBoard -> p.yellow
            p.dark -> p.yellow
            else -> p.ink
        })
    }
}

/** Two-way segmented toggle with a sliding thumb (Video / Audio). */
@Composable
fun Toggle(values: List<String>, selected: String, onSelect: (String) -> Unit, modifier: Modifier = Modifier, width: Dp = 200.dp) {
    val p = LocalPalette.current
    val idx = values.indexOf(selected).coerceAtLeast(0)
    val pos by animateFloatAsState(idx.toFloat(), label = "thumb")
    BoxWithConstraints(modifier.width(width).height(44.dp).clip(RControl).background(p.field).border(1.dp, p.line, RControl).padding(3.dp)) {
        val segW = maxWidth / values.size
        Box(Modifier.offset(x = segW * pos).width(segW).fillMaxHeight().clip(RoundedCornerShape(8.dp)).background(p.yellow))
        Row(Modifier.fillMaxWidth().fillMaxHeight()) {
            values.forEachIndexed { i, v ->
                Box(Modifier.weight(1f).fillMaxHeight().clip(RoundedCornerShape(8.dp)).clickable { onSelect(v) }
                    .semantics { contentDescription = v }, contentAlignment = Alignment.Center) {
                    Text(v, style = Type.control, color = if (i == idx) p.inkOnYellow else p.ink, maxLines = 1)
                }
            }
        }
    }
}

/** A dropdown that looks like the desktop's Select: label + chevron, menu below. */
@Composable
fun Select(
    value: String, values: List<String>, onSelect: (String) -> Unit, modifier: Modifier = Modifier,
    width: Dp = 170.dp, enabled: Boolean = true, labels: (String) -> String = { it }, description: String = "",
) {
    val p = LocalPalette.current
    var open by remember { mutableStateOf(false) }
    Box(modifier) {
        Row(
            Modifier.width(width).height(44.dp).clip(RControl).background(p.field).border(1.dp, p.line, RControl)
                .clickable(enabled = enabled) { open = true }.padding(start = 12.dp, end = 6.dp)
                .semantics { contentDescription = description.ifEmpty { value } },
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(I18n.line(labels(value)), style = Type.control, color = if (enabled) p.ink else p.steel, maxLines = 1,
                overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            Icon(Icons.Default.ExpandMore, null, tint = p.steel)
        }
        DropdownMenu(open, { open = false }, Modifier.background(p.pass)) {
            values.forEach { v ->
                DropdownMenuItem(
                    text = { Text(I18n.line(labels(v)), style = Type.control, color = p.ink) },
                    onClick = { open = false; onSelect(v) },
                    modifier = Modifier.background(if (v == value) p.select else p.pass),
                )
            }
        }
    }
}

@Composable
fun VSwitch(checked: Boolean, onChange: (Boolean) -> Unit, description: String = "") {
    val p = LocalPalette.current
    Switch(checked, onChange, Modifier.semantics { if (description.isNotEmpty()) contentDescription = description },
        colors = SwitchDefaults.colors(
            checkedThumbColor = p.inkOnYellow, checkedTrackColor = p.yellow, checkedBorderColor = p.yellow,
            uncheckedThumbColor = p.steel, uncheckedTrackColor = p.field, uncheckedBorderColor = p.lineStrong,
        ))
}

@Composable
fun Hairline(color: Color = LocalPalette.current.line, modifier: Modifier = Modifier) =
    Box(modifier.fillMaxWidth().height(1.dp).background(color))

// --------------------------------------------------------------------------- the board
fun statusWord(i: Item): Pair<String, (Palette) -> Color> = when (i.status) {
    "queued" -> "WAITING" to { p -> p.boardMuted }
    "running" -> "DOWNLOADING" to { p -> p.yellow }
    "processing" -> "PROCESSING" to { p -> p.yellow }
    "saving" -> "SAVING" to { p -> p.yellow }
    "paused" -> "PAUSED" to { p -> p.boardText }
    "done" -> "READY" to { p -> p.green }
    "error" -> "FAILED" to { p -> p.red }
    else -> "CANCELLED" to { p -> p.boardMuted }
}

@Composable
fun Board(
    title: String, items: List<Item>, emptyTitle: String, emptyBody: String,
    modifier: Modifier = Modifier,
) {
    val p = LocalPalette.current
    val app = VidGrabApp.instance
    val active = items.count { it.active }
    val ready = items.count { it.status == "done" }
    val failed = items.count { it.status == "error" }
    Column(modifier.clip(RCard).background(p.board)) {
        Row(Modifier.fillMaxWidth().padding(start = 18.dp, end = 8.dp, top = 12.dp, bottom = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(tr(title).uppercase(), style = Type.label, color = p.boardMuted)
            Spacer(Modifier.width(12.dp))
            if (items.isNotEmpty()) Text(
                listOf("{n} active" to active, "{n} paused" to items.count { it.paused }, "{n} ready" to ready,
                    "{n} failed" to failed).filter { it.second > 0 }.joinToString(" · ") { tr(it.first, "n" to it.second) },
                style = Type.small, color = p.boardText)
            Spacer(Modifier.weight(1f))
            if (items.any { it.finished }) TextBtn(tr("Clear finished"), { app.clearFinished() }, onBoard = true)
        }
        Hairline(p.boardLine)
        if (items.isEmpty()) {
            Column(Modifier.fillMaxWidth().padding(horizontal = 18.dp, vertical = 28.dp)) {
                Text(tr(emptyTitle), style = Type.heading, color = p.boardText)
                Spacer(Modifier.height(4.dp))
                Text(tr(emptyBody), style = Type.body, color = p.boardMuted)
            }
        } else {
            // newest first, like the desktop's departures board
            items.sortedWith(compareBy<Item> { if (it.active || it.paused) 0 else 1 }.thenByDescending { it.seq }).forEach { item ->
                BoardRow(item)
                Hairline(p.boardLine)
            }
        }
    }
}

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
fun BoardRow(item: Item) {
    val p = LocalPalette.current
    val ctx = LocalContext.current
    val app = VidGrabApp.instance
    val (status, color) = statusWord(item)
    val word = tr(status)
    val wordColor by animateColorAsState(color(p), label = "status")
    val bg = if (item.status == "running") p.boardLit else Color.Transparent
    val pct by animateFloatAsState(item.percent / 100f, label = "bar")
    Column(Modifier.fillMaxWidth().background(bg).padding(horizontal = 18.dp, vertical = 12.dp)
        .semantics { contentDescription = "${item.title.ifEmpty { item.url }} $word" }) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.clip(RSmall).border(1.dp, p.boardLine, RSmall).padding(horizontal = 7.dp, vertical = 2.dp)) {
                Text(item.badge, style = Type.label, color = p.boardText)
            }
            Spacer(Modifier.width(10.dp))
            Text(I18n.line(item.title.ifEmpty { item.url }), style = Type.rowTitle, color = p.boardText, maxLines = 1,
                overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            Spacer(Modifier.width(10.dp))
            Text(word, style = Type.status, color = wordColor)
        }
        Spacer(Modifier.height(6.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                I18n.line((if (item.item.isNotEmpty() && item.active) "${item.item} · " else "") + tr(item.detail)),
                style = Type.small, color = if (item.status == "error") p.red else p.boardMuted, maxLines = 2,
                overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            if (item.sizeText.isNotEmpty()) {
                Spacer(Modifier.width(10.dp))
                Text(I18n.line(item.sizeText), style = Type.number.copy(fontSize = Type.status.fontSize), color = p.boardText)
            }
        }
        if (item.active || item.paused) {
            Spacer(Modifier.height(8.dp))
            Box(Modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(2.dp)).background(p.boardTrack)) {
                Box(Modifier.fillMaxWidth(pct.coerceIn(0f, 1f)).fillMaxHeight().background(p.yellow))
            }
        }
        // the buttons wrap onto a second line when they don't fit (a narrow phone, a large font):
        // squeezed into one row, the last one was left a sliver and its words ran down letter by letter
        FlowRow(Modifier.padding(top = 4.dp).offset(x = (-10).dp), horizontalArrangement = Arrangement.spacedBy(2.dp)) {
            if (item.active || item.paused) {
                if (item.pausable) BoardAction(Icons.Default.Pause, "Pause") { app.pause(item) }
                if (item.paused) BoardAction(Icons.Default.PlayArrow, "Resume") { app.resume(item) }
                BoardAction(Icons.Default.Close, "Cancel") { app.cancel(item) }
            } else {
                if (item.uris.isNotEmpty()) {
                    val uri = android.net.Uri.parse(item.uris.last())
                    val name = item.names.lastOrNull() ?: "file.${item.badge.lowercase()}"
                    // a saved file can be deleted from the Files app while this row waits on the board
                    fun ifStillThere(action: () -> Unit) {
                        if (Exporter.exists(ctx, uri)) runCatching(action)
                        else {
                            app.markMissing(item.id)
                            android.widget.Toast.makeText(ctx, tr("That file was moved or deleted"), android.widget.Toast.LENGTH_SHORT).show()
                        }
                    }
                    BoardAction(Icons.Default.PlayArrow, "Play") { ifStillThere { Exporter.open(ctx, uri, name) } }
                    BoardAction(Icons.Default.Folder, "Show in folder") { Exporter.openFolder(ctx, app.settings.value) }
                    BoardAction(Icons.Default.Share, "Share") { ifStillThere { Exporter.share(ctx, uri, name) } }
                }
                if (item.pending.isNotEmpty()) {
                    // the files are still in the task folder: save them again, do not download
                    BoardAction(Icons.Default.Refresh, "Retry save") { app.retryExport(item.id) }
                }
                if (item.status == "error" || item.status == "cancelled") {
                    BoardAction(Icons.Default.Refresh, "Retry") { app.retry(item) }
                } else if (item.status == "done" && item.uris.isEmpty()) {
                    BoardAction(Icons.Default.Refresh, "Download again") { app.retry(item) }
                }
                if (item.url.startsWith("http")) {
                    BoardAction(Icons.AutoMirrored.Filled.OpenInNew, "Open link") {
                        runCatching {
                            ctx.startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse(item.url)))
                        }
                    }
                }
                BoardAction(Icons.Default.Delete, "Remove") { app.remove(item) }
            }
        }
    }
}

@Composable
fun BoardAction(icon: ImageVector, label: String, onClick: () -> Unit) {
    val p = LocalPalette.current
    Row(
        Modifier.clip(RSmall).clickable(onClick = onClick).padding(horizontal = 10.dp, vertical = 8.dp)
            .widthIn(min = 40.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, null, tint = p.boardText, modifier = Modifier.size(18.dp))
        Spacer(Modifier.width(6.dp))
        Text(tr(label), style = Type.link, color = p.boardText, maxLines = 1, softWrap = false)
    }
}

@Composable
fun SmallIconButton(icon: ImageVector, label: String, tint: Color, onClick: () -> Unit) {
    IconButton(onClick, Modifier.semantics { contentDescription = label }) { Icon(icon, label, tint = tint) }
}
