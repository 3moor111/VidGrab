package app.vidgrab.ui

import android.content.Context
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Share
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.vidgrab.Exporter
import app.vidgrab.I18n
import app.vidgrab.Item
import app.vidgrab.VidGrabApp
import app.vidgrab.tr
import coil.compose.AsyncImage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * The library: everything this phone downloaded, in one place.
 *
 * It is a view of the board (VidGrabApp.board), which is the app's own record of what it
 * downloaded and where it saved it - there is no second list. This is *not* the desktop's
 * history.json: the two are separate stores on separate devices.
 *
 * Compose's LazyColumn builds only the rows on screen and recycles them as it scrolls, so a
 * phone with two hundred downloads lays out the same dozen rows as one with a dozen.
 */

private enum class LState { ON_DISK, GONE, DOWNLOADING, PAUSED, FAILED }

/** What this row is, decided against the storage the file was saved to. */
private fun stateOf(ctx: Context, item: Item): LState = when {
    item.active -> LState.DOWNLOADING
    item.paused -> LState.PAUSED
    item.status == "error" || item.status == "cancelled" -> LState.FAILED
    item.uris.isNotEmpty() && item.uris.any {
        runCatching { Exporter.exists(ctx, Uri.parse(it)) }.getOrDefault(false)
    } -> LState.ON_DISK
    item.uris.isNotEmpty() -> LState.GONE
    else -> LState.FAILED
}

/** "1.5 MB" as a number, so the sort is a sort and not an alphabet. */
private fun sizeOf(item: Item): Long {
    val text = item.sizeText.trim()
    val number = text.takeWhile { it.isDigit() || it == '.' }.toDoubleOrNull() ?: return 0L
    val unit = text.dropWhile { it.isDigit() || it == '.' }.trim().uppercase()
    val mult = when {
        unit.startsWith("TB") -> 1024L * 1024 * 1024 * 1024
        unit.startsWith("GB") -> 1024L * 1024 * 1024
        unit.startsWith("MB") -> 1024L * 1024
        unit.startsWith("KB") -> 1024L
        else -> 1L
    }
    return (number * mult).toLong()
}

private fun siteOf(url: String): String = runCatching {
    Uri.parse(url).host.orEmpty().removePrefix("www.")
}.getOrDefault("")

private fun uriOf(item: Item): Uri? =
    item.uris.firstOrNull()?.let { runCatching { Uri.parse(it) }.getOrNull() }

@Composable
private fun stateWord(state: LState): Pair<String, Color> {
    val p = LocalPalette.current
    return when (state) {
        LState.ON_DISK -> tr("On disk") to p.green
        LState.GONE -> tr("File is gone") to p.red
        LState.DOWNLOADING -> tr("Downloading") to p.yellow
        LState.PAUSED -> tr("Paused") to p.boardText
        LState.FAILED -> tr("Failed") to p.red
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun LibraryScreen(wide: Boolean) {
    val app = VidGrabApp.instance
    val ctx = LocalContext.current
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    val p = LocalPalette.current
    val items by app.board.collectAsState()
    var query by remember { mutableStateOf("") }
    var kind by remember { mutableStateOf("all") }
    var state by remember { mutableStateOf("all") }
    var sort by remember { mutableStateOf("newest") }
    var confirming by remember { mutableStateOf<Item?>(null) }

    // the disk decides each row's state, so it is asked once per change, off the UI thread
    val states by produceState<Map<String, LState>>(emptyMap(), items) {
        value = withContext(Dispatchers.IO) {
            items.associate { it.id to stateOf(ctx, it) }
        }
    }

    val visible = remember(items, states, query, kind, state, sort) {
        val text = query.trim().lowercase()
        items.filter { item ->
            val st = states[item.id] ?: LState.ON_DISK
            val kindOk = kind == "all" ||
                (kind == "audio" && item.mode == "audio") ||
                (kind == "video" && item.mode != "audio")
            val stateOk = when (state) {
                "on_disk" -> st == LState.ON_DISK
                "gone" -> st == LState.GONE
                "paused" -> st == LState.PAUSED
                else -> true
            }
            val textOk = text.isEmpty() ||
                item.title.lowercase().contains(text) ||
                siteOf(item.url).contains(text) ||
                item.url.lowercase().contains(text) ||
                item.badge.lowercase().contains(text)
            kindOk && stateOk && textOk
        }.let { list ->
            when (sort) {
                "oldest" -> list.sortedBy { it.seq }
                "largest" -> list.sortedByDescending { sizeOf(it) }
                "name" -> list.sortedBy { it.title.lowercase() }
                else -> list.sortedByDescending { it.seq }
            }
        }
    }

    fun delete(item: Item) {
        if (!item.finished) return                     // never a file that is still being written
        confirming = null
        scope.launch {
            // the files first, off the UI thread; the row goes only once every file is gone, so
            // a refused delete never leaves a file on the phone that the library no longer shows
            val kept = withContext(Dispatchers.IO) {
                item.uris.count { u -> !runCatching { Exporter.delete(ctx, Uri.parse(u)) }.getOrDefault(false) }
            }
            if (kept == 0) app.remove(item)            // the board and its saved copy follow
            else android.widget.Toast.makeText(ctx, tr("Android didn't let VidGrab delete this file."),
                android.widget.Toast.LENGTH_LONG).show()
        }
    }

    Box(Modifier.fillMaxSize()) {
        Column(
            Modifier.fillMaxSize().padding(if (wide) 24.dp else 16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(tr("LIBRARY"), style = Type.label, color = p.steel)
                Spacer(Modifier.width(12.dp))
                Text(
                    run {
                        // the item count always; gone and paused only when there are some (a text
                        // test for "0" missed the English wording, which puts the number first)
                        val gone = visible.count { states[it.id] == LState.GONE }
                        val paused = visible.count { states[it.id] == LState.PAUSED }
                        listOfNotNull(
                            tr(if (visible.size == 1) "{n} item" else "{n} items", "n" to visible.size),
                            if (gone > 0) tr("{n} gone", "n" to gone) else null,
                            if (paused > 0) tr("{n} paused", "n" to paused) else null,
                        ).joinToString("  ·  ")
                    },
                    style = Type.small, color = p.steel,
                )
                Spacer(Modifier.weight(1f))
                if (items.isNotEmpty()) TextBtn(tr("Clear finished"), { app.clearFinished() })
            }

            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Row(
                    Modifier.width(if (wide) 280.dp else 180.dp).height(44.dp).clip(RControl)
                        .background(p.field).border(1.dp, p.line, RControl).padding(horizontal = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(Icons.Default.Search, null, tint = p.steel)
                    Spacer(Modifier.width(8.dp))
                    Box(Modifier.weight(1f)) {
                        if (query.isEmpty()) Text(tr("Search by name or site"), style = Type.small, color = p.steel)
                        BasicTextField(
                            value = query,
                            onValueChange = { query = it },
                            singleLine = true,
                            textStyle = Type.control.copy(color = p.ink),
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                    if (query.isNotEmpty()) SmallIconButton(Icons.Default.Close, tr("Clear search"), p.steel) { query = "" }
                }
                Select(
                    kind, listOf("all", "video", "audio"), { kind = it }, width = 140.dp,
                    labels = {
                        tr(when (it) {
                            "video" -> "Video"
                            "audio" -> "Audio"
                            else -> "Everything"
                        })
                    },
                    description = tr("Kind"),
                )
                Select(
                    state, listOf("all", "on_disk", "gone", "paused"), { state = it }, width = 150.dp,
                    labels = {
                        tr(when (it) {
                            "on_disk" -> "On disk"
                            "gone" -> "File is gone"
                            "paused" -> "Paused"
                            else -> "Any state"
                        })
                    },
                    description = tr("State"),
                )
                Select(
                    sort, listOf("newest", "oldest", "largest", "name"), { sort = it }, width = 150.dp,
                    labels = {
                        tr(when (it) {
                            "oldest" -> "Oldest first"
                            "largest" -> "Largest first"
                            "name" -> "Name"
                            else -> "Newest first"
                        })
                    },
                    description = tr("Sort"),
                )
            }

            Column(Modifier.fillMaxWidth().clip(RCard).background(p.board)) {
                if (visible.isEmpty()) {
                    Column(Modifier.fillMaxWidth().padding(horizontal = 18.dp, vertical = 28.dp)) {
                        Text(
                            tr(if (items.isEmpty()) "Nothing here yet" else "Nothing matches"),
                            style = Type.heading, color = p.boardText,
                        )
                        Spacer(Modifier.height(4.dp))
                        Text(
                            tr(
                                if (items.isEmpty()) "Download something and it will show up here."
                                else "Change the search or the filters above."
                            ),
                            style = Type.body, color = p.boardMuted,
                        )
                    }
                } else {
                    LazyColumn(Modifier.fillMaxWidth()) {
                        items(visible, key = { it.id }) { item ->
                            LibraryRow(
                                item = item,
                                state = states[item.id] ?: LState.ON_DISK,
                                onPlay = {
                                    uriOf(item)?.let { u ->
                                        Exporter.open(ctx, u, item.names.lastOrNull() ?: "file.${item.badge.lowercase()}")
                                    }
                                },
                                onReveal = { Exporter.openFolder(ctx, app.settings.value) },
                                onShare = {
                                    uriOf(item)?.let { u ->
                                        Exporter.share(ctx, u, item.names.lastOrNull() ?: "file.${item.badge.lowercase()}")
                                    }
                                },
                                onAgain = { app.retry(item) },
                                onDelete = { confirming = item },
                            )
                            Hairline(p.boardLine)
                        }
                    }
                }
            }
        }

        confirming?.let { item ->
            Box(
                Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.38f)).clickable { confirming = null },
                contentAlignment = Alignment.Center,
            ) {
                PassCard(Modifier.widthIn(max = 460.dp).padding(24.dp)) {
                    Column(Modifier.padding(22.dp)) {
                        Text(tr("Delete this download?"), style = Type.heading, color = p.ink)
                        Spacer(Modifier.height(8.dp))
                        Text(
                            I18n.line(item.title.ifEmpty { item.url }), style = Type.rowTitle, color = p.ink,
                            maxLines = 2, overflow = TextOverflow.Ellipsis,
                        )
                        Spacer(Modifier.height(6.dp))
                        Text(
                            tr(
                                if (item.uris.isEmpty()) "The file is already gone. This only clears the row."
                                else "The file will be deleted from this phone. This cannot be undone."
                            ),
                            style = Type.body, color = p.steel,
                        )
                        if (item.sizeText.isNotEmpty()) {
                            Spacer(Modifier.height(6.dp))
                            Text(I18n.line(item.sizeText), style = Type.small, color = p.steel)
                        }
                        Spacer(Modifier.height(16.dp))
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            YellowButton(tr(if (item.uris.isEmpty()) "Remove row" else "Delete"), { delete(item) })
                            TextBtn(tr("Cancel"), { confirming = null })
                        }
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun LibraryRow(
    item: Item,
    state: LState,
    onPlay: () -> Unit,
    onReveal: () -> Unit,
    onShare: () -> Unit,
    onAgain: () -> Unit,
    onDelete: () -> Unit,
) {
    val p = LocalPalette.current
    val (word, color) = stateWord(state)
    // the buttons get the row's whole width under the picture and the title: beside the picture
    // they had a third of a phone's width and wrapped one per line, with "Show in folder" cut off
    Column(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 10.dp)) {
        Row(
            Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            // the picture the site offered, cached by Coil; no picture means the badge, not a hole
            if (item.thumb.startsWith("http")) {
                AsyncImage(
                    model = item.thumb, contentDescription = null, contentScale = ContentScale.Crop,
                    modifier = Modifier.width(96.dp).height(54.dp).clip(RSmall).background(p.boardHover),
                )
            } else {
                Box(
                    Modifier.width(96.dp).height(54.dp).clip(RSmall).background(p.boardHover)
                        .border(1.dp, p.boardLine, RSmall),
                    contentAlignment = Alignment.Center,
                ) { Text(item.badge, style = Type.label, color = p.boardMuted) }
            }
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(
                    I18n.line(item.title.ifEmpty { item.url }), style = Type.rowTitle, color = p.boardText,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
                Spacer(Modifier.height(3.dp))
                val bits = listOfNotNull(
                    siteOf(item.url).ifEmpty { null },
                    item.badge,
                    item.sizeText.ifEmpty { null },
                    item.detail.takeIf { state == LState.DOWNLOADING || state == LState.PAUSED },
                )
                Text(
                    I18n.line(bits.joinToString("  ·  ")), style = Type.small, color = p.boardMuted,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            }
            Spacer(Modifier.width(10.dp))
            Text(word, style = Type.status, color = color)
        }
        Spacer(Modifier.height(4.dp))
        FlowRow(Modifier.offset(x = (-10).dp), horizontalArrangement = Arrangement.spacedBy(2.dp)) {
            when (state) {
                LState.ON_DISK -> {
                    BoardAction(Icons.Default.PlayArrow, "Play", onPlay)
                    BoardAction(Icons.Default.Folder, "Show in folder", onReveal)
                    BoardAction(Icons.Default.Share, "Share", onShare)
                    BoardAction(Icons.Default.Delete, "Delete", onDelete)
                }
                LState.GONE -> {
                    BoardAction(Icons.Default.Refresh, "Download again", onAgain)
                    BoardAction(Icons.Default.Delete, "Remove row", onDelete)
                }
                LState.FAILED -> {
                    BoardAction(Icons.Default.Refresh, "Download again", onAgain)
                    BoardAction(Icons.Default.Delete, "Remove row", onDelete)
                }
                LState.DOWNLOADING, LState.PAUSED -> {
                    BoardAction(Icons.Default.Folder, "Show in folder", onReveal)
                }
            }
        }
    }
}
