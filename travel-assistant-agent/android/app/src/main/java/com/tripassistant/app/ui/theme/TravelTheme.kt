package com.tripassistant.app.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

object TravelColors {
    val Forest = Color(0xFF173D37)
    val ForestDeep = Color(0xFF0E2D29)
    val Terracotta = Color(0xFFF4A261)
    val TerracottaDeep = Color(0xFFB75E2B)
    val Cream = Color(0xFFF7F4ED)
    val Paper = Color(0xFFFFFDF8)
    val Sage = Color(0xFFDDE8E2)
    val SageDark = Color(0xFF6F9188)
    val Ink = Color(0xFF1C2926)
    val Muted = Color(0xFF64736F)
    val Line = Color(0xFFDDE2DD)
    val Sand = Color(0xFFF0E5D3)
    val Success = Color(0xFF2C7A5B)
    val SuccessSoft = Color(0xFFE4F3EB)
    val Warning = Color(0xFF9B5B20)
    val WarningSoft = Color(0xFFFFEEDB)
    val Error = Color(0xFFB33C36)
    val ErrorSoft = Color(0xFFFFE7E4)
    val Night = Color(0xFF0C1B19)
    val NightSurface = Color(0xFF132724)
}

private val LightColors: ColorScheme = lightColorScheme(
    primary = TravelColors.Forest,
    onPrimary = Color.White,
    primaryContainer = TravelColors.Sage,
    onPrimaryContainer = TravelColors.ForestDeep,
    secondary = TravelColors.TerracottaDeep,
    onSecondary = Color.White,
    secondaryContainer = TravelColors.Sand,
    onSecondaryContainer = Color(0xFF3F2B1B),
    tertiary = TravelColors.SageDark,
    onTertiary = Color.White,
    background = TravelColors.Cream,
    onBackground = TravelColors.Ink,
    surface = TravelColors.Paper,
    onSurface = TravelColors.Ink,
    surfaceVariant = Color(0xFFF1F0EA),
    onSurfaceVariant = TravelColors.Muted,
    outline = Color(0xFF96A39F),
    outlineVariant = TravelColors.Line,
    error = TravelColors.Error,
    onError = Color.White,
    errorContainer = TravelColors.ErrorSoft,
    onErrorContainer = Color(0xFF5D1915),
    surfaceContainerLowest = TravelColors.Paper,
    surfaceContainerLow = Color(0xFFFFFAF3),
    surfaceContainer = Color(0xFFF9F4EC),
    surfaceContainerHigh = Color(0xFFF4EEE5),
    surfaceContainerHighest = Color(0xFFEFE8DD),
)

private val DarkColors: ColorScheme = darkColorScheme(
    primary = Color(0xFFA8D5C8),
    onPrimary = TravelColors.ForestDeep,
    primaryContainer = Color(0xFF254D46),
    onPrimaryContainer = Color(0xFFD7F2EA),
    secondary = Color(0xFFFFBE85),
    onSecondary = Color(0xFF512E13),
    secondaryContainer = Color(0xFF5D4531),
    onSecondaryContainer = Color(0xFFFFE2C7),
    tertiary = Color(0xFFB6D0C8),
    background = TravelColors.Night,
    onBackground = Color(0xFFE7EFEC),
    surface = TravelColors.NightSurface,
    onSurface = Color(0xFFE7EFEC),
    surfaceVariant = Color(0xFF203331),
    onSurfaceVariant = Color(0xFFB5C4C0),
    outline = Color(0xFF7E918C),
    outlineVariant = Color(0xFF334744),
    error = Color(0xFFFFB4AB),
    errorContainer = Color(0xFF7A2A25),
    onErrorContainer = Color(0xFFFFDAD6),
    surfaceContainerLowest = Color(0xFF091614),
    surfaceContainerLow = TravelColors.Night,
    surfaceContainer = TravelColors.NightSurface,
    surfaceContainerHigh = Color(0xFF1B312E),
    surfaceContainerHighest = Color(0xFF243B38),
)

private val BaseSerif = FontFamily.Serif
private val BaseSans = FontFamily.SansSerif

val TravelTypography = Typography(
    displaySmall = TextStyle(
        fontFamily = BaseSerif,
        fontWeight = FontWeight.Bold,
        fontSize = 38.sp,
        lineHeight = 44.sp,
        letterSpacing = (-0.4).sp,
    ),
    displayMedium = TextStyle(
        fontFamily = BaseSerif,
        fontWeight = FontWeight.Bold,
        fontSize = 46.sp,
        lineHeight = 52.sp,
        letterSpacing = (-0.6).sp,
    ),
    headlineLarge = TextStyle(
        fontFamily = BaseSerif,
        fontWeight = FontWeight.Bold,
        fontSize = 30.sp,
        lineHeight = 38.sp,
    ),
    headlineMedium = TextStyle(
        fontFamily = BaseSerif,
        fontWeight = FontWeight.Bold,
        fontSize = 26.sp,
        lineHeight = 33.sp,
    ),
    headlineSmall = TextStyle(
        fontFamily = BaseSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 22.sp,
        lineHeight = 29.sp,
    ),
    titleLarge = TextStyle(
        fontFamily = BaseSans,
        fontWeight = FontWeight.Bold,
        fontSize = 20.sp,
        lineHeight = 27.sp,
    ),
    titleMedium = TextStyle(
        fontFamily = BaseSans,
        fontWeight = FontWeight.SemiBold,
        fontSize = 17.sp,
        lineHeight = 24.sp,
    ),
    titleSmall = TextStyle(
        fontFamily = BaseSans,
        fontWeight = FontWeight.SemiBold,
        fontSize = 14.sp,
        lineHeight = 20.sp,
    ),
    bodyLarge = TextStyle(
        fontFamily = BaseSans,
        fontWeight = FontWeight.Normal,
        fontSize = 16.sp,
        lineHeight = 25.sp,
    ),
    bodyMedium = TextStyle(
        fontFamily = BaseSans,
        fontWeight = FontWeight.Normal,
        fontSize = 14.sp,
        lineHeight = 22.sp,
    ),
    bodySmall = TextStyle(
        fontFamily = BaseSans,
        fontWeight = FontWeight.Normal,
        fontSize = 12.sp,
        lineHeight = 18.sp,
    ),
    labelLarge = TextStyle(
        fontFamily = BaseSans,
        fontWeight = FontWeight.SemiBold,
        fontSize = 14.sp,
        lineHeight = 20.sp,
        letterSpacing = 0.1.sp,
    ),
    labelMedium = TextStyle(
        fontFamily = BaseSans,
        fontWeight = FontWeight.SemiBold,
        fontSize = 12.sp,
        lineHeight = 16.sp,
        letterSpacing = 0.2.sp,
    ),
    labelSmall = TextStyle(
        fontFamily = BaseSans,
        fontWeight = FontWeight.Medium,
        fontSize = 11.sp,
        lineHeight = 15.sp,
        letterSpacing = 0.5.sp,
    ),
)

@Composable
fun TravelAssistantTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit,
) {
    MaterialTheme(
        colorScheme = if (darkTheme) DarkColors else LightColors,
        typography = TravelTypography,
        content = content,
    )
}
