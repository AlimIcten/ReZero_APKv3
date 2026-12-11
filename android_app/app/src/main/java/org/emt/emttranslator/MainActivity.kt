package org.emt.emttranslator

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.IntOffset
import androidx.core.content.FileProvider
import org.emt.emttranslator.bridge.PythonBridge
import org.emt.emttranslator.state.EMTViewModel
import org.emt.emttranslator.ui.components.FloatingPillNavBar
import org.emt.emttranslator.ui.components.MainTab
import org.emt.emttranslator.ui.screens.ChaptersScreen
import org.emt.emttranslator.ui.screens.GalleryScreen
import org.emt.emttranslator.ui.screens.GlossaryScreen
import org.emt.emttranslator.ui.screens.LibraryScreen
import org.emt.emttranslator.ui.screens.ReaderScreen
import org.emt.emttranslator.ui.screens.SettingsScreen
import org.emt.emttranslator.ui.screens.TranslateScreen
import org.emt.emttranslator.ui.theme.EMTTheme
import org.emt.emttranslator.ui.theme.LocalEMTColors
import org.emt.emttranslator.ui.theme.paletteForId
import java.io.File

private sealed interface OverlayRoute {
    data object None : OverlayRoute
    data object Settings : OverlayRoute
    data class Reader(val chapterId: String) : OverlayRoute
}

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val app = application as EMTApplication
        val bridge = PythonBridge(app.dataRoot, app.seedRoot)
        val viewModel = EMTViewModel(bridge)

        setContent {
            LaunchedEffect(Unit) {
                viewModel.bootstrap()
            }

            val palette = paletteForId(viewModel.themeId)
            SideEffect {
                val barStyle = if (palette.isLight) {
                    SystemBarStyle.light(android.graphics.Color.TRANSPARENT, android.graphics.Color.TRANSPARENT)
                } else {
                    SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
                }
                enableEdgeToEdge(statusBarStyle = barStyle, navigationBarStyle = barStyle)
            }

            EMTTheme(themeId = viewModel.themeId) {
                EMTAppShell(
                    vm = viewModel,
                    onOpenExternalFile = { path -> openExternalEpub(path) },
                    onShareFile = { path -> shareLocalFile(path) },
                    onScheduleUpdateCheck = { hours -> scheduleUpdateCheckJob(hours) },
                    onRequestBatteryOptimization = { requestIgnoreBatteryOptimization() },
                    onOpenUrl = { url -> openExternalUrl(url) },
                )
            }
        }
    }

    private fun openExternalEpub(path: String) {
        try {
            val f = File(path)
            if (!f.isFile) return
            val uri = FileProvider.getUriForFile(this, "${packageName}.fileprovider", f)
            val mime = if (path.endsWith(".epub", true)) "application/epub+zip" else "*/*"
            val viewIntent = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, mime)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            if (viewIntent.resolveActivity(packageManager) != null) {
                startActivity(Intent.createChooser(viewIntent, "EPUB Uygulamasıyla Aç"))
            } else {
                shareLocalFile(path)
            }
        } catch (_: Exception) {
            shareLocalFile(path)
        }
    }

    private fun shareLocalFile(path: String) {
        try {
            val f = File(path)
            if (!f.isFile) return
            val uri = FileProvider.getUriForFile(this, "${packageName}.fileprovider", f)
            val intent = Intent(Intent.ACTION_SEND).apply {
                type = if (path.endsWith(".epub", true)) "application/epub+zip" else "*/*"
                putExtra(Intent.EXTRA_STREAM, uri)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            startActivity(Intent.createChooser(intent, "EPUB Paylaş"))
        } catch (_: Exception) {
        }
    }

    private fun scheduleUpdateCheckJob(hours: Int) {
        try {
            val cls = Class.forName("org.emt.background.UpdateCheckJobService")
            val method = cls.getMethod("schedule", android.content.Context::class.java, Long::class.javaPrimitiveType)
            method.invoke(null, this, hours.toLong() * 3600_000L)
        } catch (_: Exception) {
        }
    }

    private fun requestIgnoreBatteryOptimization() {
        try {
            val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS).apply {
                data = Uri.parse("package:$packageName")
            }
            startActivity(intent)
        } catch (_: Exception) {
        }
    }

    private fun openExternalUrl(url: String) {
        try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
        } catch (_: Exception) {
        }
    }
}

@Composable
private fun EMTAppShell(
    vm: EMTViewModel,
    onOpenExternalFile: (String) -> Unit,
    onShareFile: (String) -> Unit,
    onScheduleUpdateCheck: (Int) -> Unit,
    onRequestBatteryOptimization: () -> Unit,
    onOpenUrl: (String) -> Unit,
) {
    val c = LocalEMTColors.current
    var activeTab by remember { mutableStateOf(MainTab.TRANSLATE) }
    var overlay by remember { mutableStateOf<OverlayRoute>(OverlayRoute.None) }
    val snackbarHostState = remember { SnackbarHostState() }
    val imeVisible = WindowInsets.ime.getBottom(LocalDensity.current) > 0

    LaunchedEffect(Unit) {
        vm.toast.collect { msg ->
            snackbarHostState.showSnackbar(msg)
        }
    }

    BackHandler(enabled = overlay != OverlayRoute.None) {
        overlay = OverlayRoute.None
    }

    Box(modifier = Modifier.fillMaxSize().background(c.bg)) {
        Scaffold(
            containerColor = c.bg,
            snackbarHost = { SnackbarHost(snackbarHostState) },
            bottomBar = {
                if (!imeVisible && overlay == OverlayRoute.None) {
                    FloatingPillNavBar(
                        activeTab = activeTab,
                        onSelect = { activeTab = it },
                    )
                }
            },
        ) { innerPadding ->
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(c.bg)
                    .statusBarsPadding()
                    .padding(bottom = innerPadding.calculateBottomPadding()),
            ) {
                AnimatedContent(
                    targetState = activeTab,
                    transitionSpec = {
                        val forward = targetState.ordinal >= initialState.ordinal
                        val fadeSpec = tween<Float>(160, easing = FastOutSlowInEasing)
                        val slideSpec = tween<IntOffset>(160, easing = FastOutSlowInEasing)
                        (fadeIn(fadeSpec) + slideInHorizontally(slideSpec) { if (forward) 28 else -28 }) togetherWith
                            (fadeOut(tween(110)) + slideOutHorizontally(slideSpec) { if (forward) -20 else 20 })
                    },
                    label = "mainTab",
                ) { tab ->
                    when (tab) {
                        MainTab.TRANSLATE -> TranslateScreen(
                            vm = vm,
                            onOpenSettings = { overlay = OverlayRoute.Settings },
                        )
                        MainTab.CHAPTERS -> ChaptersScreen(
                            vm = vm,
                            onOpenSettings = { overlay = OverlayRoute.Settings },
                            onOpenExternalFile = onOpenExternalFile,
                            onNavigateToTranslate = { activeTab = MainTab.TRANSLATE },
                        )
                        MainTab.LIBRARY -> LibraryScreen(
                            vm = vm,
                            onOpenSettings = { overlay = OverlayRoute.Settings },
                            onOpenExternalFile = onOpenExternalFile,
                            onOpenReader = { id ->
                                vm.openReader(id)
                                overlay = OverlayRoute.Reader(id)
                            },
                            onShareFile = onShareFile,
                        )
                        MainTab.GALLERY -> GalleryScreen(
                            vm = vm,
                            onOpenSettings = { overlay = OverlayRoute.Settings },
                        )
                        MainTab.GLOSSARY -> GlossaryScreen(
                            vm = vm,
                            onOpenSettings = { overlay = OverlayRoute.Settings },
                        )
                    }
                }
            }
        }

        // Contextual overlays (Settings & Reader — hide bottom nav)
        when (overlay) {
            OverlayRoute.None -> Unit
            OverlayRoute.Settings -> SettingsScreen(
                vm = vm,
                onBack = { overlay = OverlayRoute.None },
                onScheduleUpdateCheck = onScheduleUpdateCheck,
                onRequestBatteryOptimization = onRequestBatteryOptimization,
                onOpenUrl = onOpenUrl,
            )
            is OverlayRoute.Reader -> ReaderScreen(
                vm = vm,
                onBack = { overlay = OverlayRoute.None },
            )
        }
    }
}
