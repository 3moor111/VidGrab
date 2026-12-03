package app.vidgrab.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.foundation.layout.widthIn
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import app.vidgrab.Item
import app.vidgrab.VidGrabApp

/** The desktop converter.FORMATS, by label. */
val CONVERT_FORMATS = listOf("MP3 (audio)", "M4A (audio)", "WAV (audio)", "MP4 (H.264 video)")
val CONVERT_BITRATES = listOf("320 kbps", "256 kbps", "192 kbps", "128 kbps")

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ConvertScreen(wide: Boolean) {
    val app = VidGrabApp.instance
    val p = LocalPalette.current
    val settings by app.settings.flow.collectAsState()
    val board by app.board.collectAsState()
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (uris.isNotEmpty()) app.convertUris(uris, settings.convertFormat, settings.convertBitrate.split(" ")[0].toInt())
    }
    val hasBitrate = settings.convertFormat.startsWith("MP3") || settings.convertFormat.startsWith("M4A")

    val card = @Composable {
        PassCard(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(18.dp)) {
                Text("Convert files on this tablet", style = Type.heading, color = p.ink)
                Spacer(Modifier.height(4.dp))
                Text("Turn a video into an MP3, M4A or WAV, or any video into an MP4 that plays everywhere. " +
                    "Results are saved to ${settings.downloadLabel}.", style = Type.body, color = p.steel)
                Spacer(Modifier.height(16.dp))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp),
                    itemVerticalAlignment = Alignment.Bottom) {
                    Column {
                        Text("CONVERT TO", style = Type.label, color = p.steel)
                        Spacer(Modifier.height(4.dp))
                        Select(settings.convertFormat, CONVERT_FORMATS, { f -> app.settings.update { it.copy(convertFormat = f) } },
                            width = 210.dp, description = "Convert to")
                    }
                    Column {
                        Text("BITRATE", style = Type.label, color = p.steel)
                        Spacer(Modifier.height(4.dp))
                        Select(settings.convertBitrate, CONVERT_BITRATES, { b -> app.settings.update { it.copy(convertBitrate = b) } },
                            width = 150.dp, enabled = hasBitrate, description = "Bitrate")
                    }
                    YellowButton("Choose files…", { pick.launch(arrayOf("video/*", "audio/*")) }, Modifier.width(190.dp))
                }
            }
        }
    }
    val boardView = @Composable {
        Board("Conversions", board.filter { it.kind == Item.Kind.Convert }, "No conversions yet",
            "Choose one or more files above. Each one gets a row here.", Item.Kind.Convert, Modifier.fillMaxWidth())
    }
    if (wide) {
        // one centred column, like the Download tab: side by side left half the screen empty
        androidx.compose.foundation.layout.Box(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp),
            contentAlignment = Alignment.TopCenter) {
            Column(Modifier.widthIn(max = 920.dp).fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                card(); boardView()
            }
        }
    } else {
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            card(); boardView()
        }
    }
}
