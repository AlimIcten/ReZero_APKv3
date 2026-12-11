package org.emt.emttranslator.ui.theme

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.ExperimentalTextApi
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontVariation
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import org.emt.emttranslator.R

@Immutable
data class EMTCharacterPalette(
    val id: String,
    val title: String,
    val subtitle: String,
    val isLight: Boolean,
    val bg: Color,
    val surface: Color,
    val surfaceAlt: Color,
    val accent: Color,
    val accentSoft: Color,
    val accentOn: Color,
    val secondary: Color,
    val text: Color,
    val textSub: Color,
    val textMuted: Color,
    val divider: Color,
    val success: Color,
    val warning: Color,
    val danger: Color,
    val pillBg: Color,
    val pillBorder: Color,
    val previewDots: List<Color>,
)

val EmiliaPalette = EMTCharacterPalette(
    id = "emilia",
    title = "Emilia",
    subtitle = "Gümüş & Buz",
    isLight = false,
    bg = Color(0xFF0A0D14),
    surface = Color(0xFF131823),
    surfaceAlt = Color(0xFF1A2130),
    accent = Color(0xFFA78BFA),
    accentSoft = Color(0x22A78BFA),
    accentOn = Color(0xFF0D0A1A),
    secondary = Color(0xFF7DD3FC),
    text = Color(0xFFF3F6FC),
    textSub = Color(0xFF9EA8BE),
    textMuted = Color(0xFF6B768D),
    divider = Color(0xFF1E2534),
    success = Color(0xFF34D399),
    warning = Color(0xFFFBBF24),
    danger = Color(0xFFF87171),
    pillBg = Color(0xE8131823),
    pillBorder = Color(0xFF283145),
    previewDots = listOf(Color(0xFF0A0D14), Color(0xFFA78BFA), Color(0xFF7DD3FC)),
)

val RemPalette = EMTCharacterPalette(
    id = "rem",
    title = "Rem",
    subtitle = "Gece Mavisi",
    isLight = false,
    bg = Color(0xFF07111C),
    surface = Color(0xFF0F1D2E),
    surfaceAlt = Color(0xFF172940),
    accent = Color(0xFF38BDF8),
    accentSoft = Color(0x2238BDF8),
    accentOn = Color(0xFF05131E),
    secondary = Color(0xFF93C5FD),
    text = Color(0xFFF0F7FF),
    textSub = Color(0xFF96B0CC),
    textMuted = Color(0xFF5F7C99),
    divider = Color(0xFF1A2C42),
    success = Color(0xFF34D399),
    warning = Color(0xFFFBBF24),
    danger = Color(0xFFF87171),
    pillBg = Color(0xE80F1D2E),
    pillBorder = Color(0xFF223954),
    previewDots = listOf(Color(0xFF07111C), Color(0xFF38BDF8), Color(0xFF93C5FD)),
)

val BeatricePalette = EMTCharacterPalette(
    id = "beatrice",
    title = "Beatrice",
    subtitle = "Yasak Kütüphane",
    isLight = true,
    bg = Color(0xFFF7F4EE),
    surface = Color(0xFFEDE7DC),
    surfaceAlt = Color(0xFFE4DCCE),
    accent = Color(0xFFB45309),
    accentSoft = Color(0x1EB45309),
    accentOn = Color(0xFFFFFBF5),
    secondary = Color(0xFFBE185D),
    text = Color(0xFF1C1714),
    textSub = Color(0xFF5F5347),
    textMuted = Color(0xFF8C7E70),
    divider = Color(0xFFE0D7C8),
    success = Color(0xFF059669),
    warning = Color(0xFFD97706),
    danger = Color(0xFFDC2626),
    pillBg = Color(0xECEDE7DC),
    pillBorder = Color(0xFFD7CDBA),
    previewDots = listOf(Color(0xFFF7F4EE), Color(0xFFB45309), Color(0xFFBE185D)),
)

val SubaruPalette = EMTCharacterPalette(
    id = "subaru",
    title = "Subaru",
    subtitle = "Gölge & Turuncu",
    isLight = false,
    bg = Color(0xFF070709),
    surface = Color(0xFF121216),
    surfaceAlt = Color(0xFF1B1B21),
    accent = Color(0xFFFB923C),
    accentSoft = Color(0x22FB923C),
    accentOn = Color(0xFF170B02),
    secondary = Color(0xFFF59E0B),
    text = Color(0xFFF6F6F7),
    textSub = Color(0xFFA3A3AD),
    textMuted = Color(0xFF6B6B76),
    divider = Color(0xFF22222A),
    success = Color(0xFF34D399),
    warning = Color(0xFFFBBF24),
    danger = Color(0xFFF87171),
    pillBg = Color(0xE8121216),
    pillBorder = Color(0xFF2A2A34),
    previewDots = listOf(Color(0xFF070709), Color(0xFFFB923C), Color(0xFFF59E0B)),
)

val AllCharacterPalettes = listOf(EmiliaPalette, RemPalette, BeatricePalette, SubaruPalette)

fun paletteForId(id: String?): EMTCharacterPalette = when (id?.lowercase()) {
    "rem" -> RemPalette
    "beatrice", "light" -> BeatricePalette
    "subaru" -> SubaruPalette
    else -> EmiliaPalette
}

@OptIn(ExperimentalTextApi::class)
val PlusJakartaSans = FontFamily(
    Font(
        resId = R.font.plus_jakarta_sans,
        weight = FontWeight.Normal,
        variationSettings = FontVariation.Settings(FontVariation.weight(400)),
    ),
    Font(
        resId = R.font.plus_jakarta_sans,
        weight = FontWeight.Medium,
        variationSettings = FontVariation.Settings(FontVariation.weight(500)),
    ),
    Font(
        resId = R.font.plus_jakarta_sans,
        weight = FontWeight.SemiBold,
        variationSettings = FontVariation.Settings(FontVariation.weight(600)),
    ),
    Font(
        resId = R.font.plus_jakarta_sans,
        weight = FontWeight.Bold,
        variationSettings = FontVariation.Settings(FontVariation.weight(700)),
    ),
)

@OptIn(ExperimentalTextApi::class)
val LiterataFont = FontFamily(
    Font(
        resId = R.font.literata,
        weight = FontWeight.Normal,
        variationSettings = FontVariation.Settings(FontVariation.weight(400)),
    ),
    Font(
        resId = R.font.literata,
        weight = FontWeight.Medium,
        variationSettings = FontVariation.Settings(FontVariation.weight(500)),
    ),
    Font(
        resId = R.font.literata,
        weight = FontWeight.SemiBold,
        variationSettings = FontVariation.Settings(FontVariation.weight(600)),
    ),
    Font(
        resId = R.font.literata,
        weight = FontWeight.Bold,
        variationSettings = FontVariation.Settings(FontVariation.weight(700)),
    ),
)

private val EMTTypography = Typography(
    displaySmall = TextStyle(
        fontFamily = PlusJakartaSans,
        fontWeight = FontWeight.Bold,
        fontSize = 30.sp,
        lineHeight = 36.sp,
        letterSpacing = (-0.6).sp,
    ),
    headlineSmall = TextStyle(
        fontFamily = PlusJakartaSans,
        fontWeight = FontWeight.Bold,
        fontSize = 22.sp,
        lineHeight = 28.sp,
        letterSpacing = (-0.3).sp,
    ),
    titleMedium = TextStyle(
        fontFamily = PlusJakartaSans,
        fontWeight = FontWeight.SemiBold,
        fontSize = 16.sp,
        lineHeight = 22.sp,
    ),
    bodyMedium = TextStyle(
        fontFamily = PlusJakartaSans,
        fontWeight = FontWeight.Normal,
        fontSize = 14.sp,
        lineHeight = 20.sp,
    ),
    labelMedium = TextStyle(
        fontFamily = PlusJakartaSans,
        fontWeight = FontWeight.SemiBold,
        fontSize = 12.sp,
        lineHeight = 16.sp,
    ),
    labelSmall = TextStyle(
        fontFamily = PlusJakartaSans,
        fontWeight = FontWeight.Medium,
        fontSize = 11.sp,
        lineHeight = 14.sp,
    ),
)

val LocalEMTColors = staticCompositionLocalOf { EmiliaPalette }

@Composable
fun EMTTheme(
    themeId: String,
    content: @Composable () -> Unit,
) {
    val target = paletteForId(themeId)
    val anim = tween<Color>(durationMillis = 140)

    val bg by animateColorAsState(target.bg, anim, label = "bg")
    val surface by animateColorAsState(target.surface, anim, label = "surface")
    val surfaceAlt by animateColorAsState(target.surfaceAlt, anim, label = "surfaceAlt")
    val accent by animateColorAsState(target.accent, anim, label = "accent")
    val accentSoft by animateColorAsState(target.accentSoft, anim, label = "accentSoft")
    val accentOn by animateColorAsState(target.accentOn, anim, label = "accentOn")
    val secondary by animateColorAsState(target.secondary, anim, label = "secondary")
    val text by animateColorAsState(target.text, anim, label = "text")
    val textSub by animateColorAsState(target.textSub, anim, label = "textSub")
    val textMuted by animateColorAsState(target.textMuted, anim, label = "textMuted")
    val divider by animateColorAsState(target.divider, anim, label = "divider")
    val pillBg by animateColorAsState(target.pillBg, anim, label = "pillBg")
    val pillBorder by animateColorAsState(target.pillBorder, anim, label = "pillBorder")

    val animatedPalette = target.copy(
        bg = bg,
        surface = surface,
        surfaceAlt = surfaceAlt,
        accent = accent,
        accentSoft = accentSoft,
        accentOn = accentOn,
        secondary = secondary,
        text = text,
        textSub = textSub,
        textMuted = textMuted,
        divider = divider,
        pillBg = pillBg,
        pillBorder = pillBorder,
    )

    val colorScheme = if (target.isLight) {
        lightColorScheme(
            primary = accent,
            onPrimary = accentOn,
            secondary = secondary,
            background = bg,
            onBackground = text,
            surface = surface,
            onSurface = text,
            surfaceVariant = surfaceAlt,
            onSurfaceVariant = textSub,
            outline = divider,
            error = target.danger,
        )
    } else {
        darkColorScheme(
            primary = accent,
            onPrimary = accentOn,
            secondary = secondary,
            background = bg,
            onBackground = text,
            surface = surface,
            onSurface = text,
            surfaceVariant = surfaceAlt,
            onSurfaceVariant = textSub,
            outline = divider,
            error = target.danger,
        )
    }

    CompositionLocalProvider(LocalEMTColors provides animatedPalette) {
        MaterialTheme(
            colorScheme = colorScheme,
            typography = EMTTypography,
            content = content,
        )
    }
}
