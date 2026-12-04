package app.vidgrab.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import app.vidgrab.I18n
import app.vidgrab.R

/** DESIGN.md's palette: a boarding pass on paper, a dark departures board. */
data class Palette(
    val dark: Boolean,
    val paper: Color, val pass: Color, val ink: Color, val steel: Color, val line: Color, val lineStrong: Color,
    val field: Color, val fieldHover: Color, val select: Color, val errorText: Color,
    val header: Color, val board: Color, val boardLine: Color, val boardHover: Color, val boardLit: Color,
    val boardText: Color, val boardMuted: Color, val boardTrack: Color,
) {
    val yellow = Color(0xFFF5C400)
    val yellowHover = Color(0xFFFFD633)
    val inkOnYellow = Color(0xFF101214)
    val green = Color(0xFF4CC38A)
    val red = Color(0xFFFF6B5B)
    val headerText = Color(0xFFF2F2F0)
    val headerMuted = Color(0xFFA4A9AE)
    val stage = Color(0xFF0B0C0E)
}

val LightPalette = Palette(
    dark = false,
    paper = Color(0xFFEDEDEB), pass = Color.White, ink = Color(0xFF101214), steel = Color(0xFF5C6166),
    line = Color(0xFFDCDDD9), lineStrong = Color(0xFFC4C6C8), field = Color(0xFFF3F3F1), fieldHover = Color(0xFFEAEAE7),
    select = Color(0xFFDADCDF), errorText = Color(0xFFB3261E),
    header = Color(0xFF101214), board = Color(0xFF15181C), boardLine = Color(0xFF272B31), boardHover = Color(0xFF1E2227),
    boardLit = Color(0xFF2E2A10), boardText = Color(0xFFECEDEE), boardMuted = Color(0xFF9AA0A6), boardTrack = Color(0xFF2C3036),
)

val DarkPalette = Palette(
    dark = true,
    paper = Color(0xFF1B1D20), pass = Color(0xFF25282C), ink = Color(0xFFECECEA), steel = Color(0xFFA4A9AE),
    line = Color(0xFF373B41), lineStrong = Color(0xFF4A4F56), field = Color(0xFF1E2125), fieldHover = Color(0xFF2A2E33),
    select = Color(0xFF3A3F46), errorText = Color(0xFFFF8A80),
    header = Color(0xFF0B0C0E), board = Color(0xFF0E1013), boardLine = Color(0xFF1E2226), boardHover = Color(0xFF171A1E),
    boardLit = Color(0xFF2A260E), boardText = Color(0xFFECEDEE), boardMuted = Color(0xFF9AA0A6), boardTrack = Color(0xFF2C3036),
)

val Barlow = FontFamily(
    Font(R.font.barlow_regular, FontWeight.Normal),
    Font(R.font.barlow_medium, FontWeight.Medium),
    Font(R.font.barlow_semibold, FontWeight.SemiBold),
)
val Condensed = FontFamily(
    Font(R.font.barlow_condensed_medium, FontWeight.Medium),
    Font(R.font.barlow_condensed_semibold, FontWeight.SemiBold),
)

object Type {
    val wordmark = TextStyle(fontFamily = Condensed, fontWeight = FontWeight.SemiBold, fontSize = 28.sp, letterSpacing = 0.5.sp)
    val number = TextStyle(fontFamily = Condensed, fontWeight = FontWeight.SemiBold, fontSize = 22.sp)
    // Spaced-out capitals suit English; Arabic letters join up, so in Arabic these sit unspaced
    // (the phone's Arabic font fills in, as Barlow has no Arabic letters)
    private val statusEn = TextStyle(fontFamily = Condensed, fontWeight = FontWeight.SemiBold, fontSize = 18.sp, letterSpacing = 0.6.sp)
    private val statusAr = statusEn.copy(fontSize = 16.sp, letterSpacing = 0.sp)
    private val labelEn = TextStyle(fontFamily = Condensed, fontWeight = FontWeight.SemiBold, fontSize = 13.sp, letterSpacing = 1.2.sp)
    private val labelAr = labelEn.copy(letterSpacing = 0.sp)
    val status: TextStyle get() = if (I18n.rtl) statusAr else statusEn
    val label: TextStyle get() = if (I18n.rtl) labelAr else labelEn
    val heading = TextStyle(fontFamily = Barlow, fontWeight = FontWeight.SemiBold, fontSize = 19.sp)
    val button = TextStyle(fontFamily = Barlow, fontWeight = FontWeight.SemiBold, fontSize = 17.sp)
    val entry = TextStyle(fontFamily = Barlow, fontWeight = FontWeight.Normal, fontSize = 17.sp)
    val rowTitle = TextStyle(fontFamily = Barlow, fontWeight = FontWeight.Medium, fontSize = 16.sp)
    val control = TextStyle(fontFamily = Barlow, fontWeight = FontWeight.Medium, fontSize = 15.sp)
    val body = TextStyle(fontFamily = Barlow, fontWeight = FontWeight.Normal, fontSize = 15.sp)
    val link = TextStyle(fontFamily = Barlow, fontWeight = FontWeight.Medium, fontSize = 14.sp)
    val small = TextStyle(fontFamily = Barlow, fontWeight = FontWeight.Normal, fontSize = 13.sp)
}

val LocalPalette = staticCompositionLocalOf { LightPalette }

@Composable
fun VidGrabTheme(appearance: String, content: @Composable () -> Unit) {
    val dark = when (appearance) {
        "Dark" -> true
        "Light" -> false
        else -> isSystemInDarkTheme()
    }
    val p = if (dark) DarkPalette else LightPalette
    val scheme = if (dark) darkColorScheme(primary = p.yellow, onPrimary = p.inkOnYellow, surface = p.pass,
        onSurface = p.ink, background = p.paper, onBackground = p.ink, surfaceContainer = p.pass)
    else lightColorScheme(primary = p.yellow, onPrimary = p.inkOnYellow, surface = p.pass,
        onSurface = p.ink, background = p.paper, onBackground = p.ink, surfaceContainer = p.pass)
    CompositionLocalProvider(LocalPalette provides p) {
        MaterialTheme(colorScheme = scheme, content = content)
    }
}
