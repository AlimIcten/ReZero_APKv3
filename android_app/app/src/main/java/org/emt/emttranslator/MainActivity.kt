package org.emt.emttranslator

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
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
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import org.emt.emttranslator.bridge.PythonBridge
import org.emt.emttranslator.ui.components.FloatingPillNavBar
import org.emt.emttranslator.ui.components.MainTab
import org.emt.emttranslator.ui.theme.EMTTheme
import org.emt.emttranslator.ui.theme.LocalEMTColors
import org.emt.emttranslator.ui.theme.paletteForId

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val app = application as EMTApplication
        val bridge = PythonBridge(app.dataRoot, app.seedRoot)

        setContent {
            var themeId by remember { mutableStateOf("emilia") }
            var versionText by remember { mutableStateOf("2.0.0") }

            LaunchedEffect(Unit) {
                val boot = bridge.getBootstrapState()
                if (boot.optBoolean("ok", false)) {
                    themeId = boot.optString("ui_theme", "emilia")
                    versionText = boot.optString("version", "2.0.0")
                }
            }

            val palette = paletteForId(themeId)
            SideEffect {
                val barStyle = if (palette.isLight) {
                    SystemBarStyle.light(android.graphics.Color.TRANSPARENT, android.graphics.Color.TRANSPARENT)
                } else {
                    SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
                }
                enableEdgeToEdge(statusBarStyle = barStyle, navigationBarStyle = barStyle)
            }

            EMTTheme(themeId = themeId) {
                EMTRootShell(versionText = versionText)
            }
        }
    }
}

@Composable
private fun EMTRootShell(versionText: String) {
    val c = LocalEMTColors.current
    var activeTab by remember { mutableStateOf(MainTab.TRANSLATE) }
    val snackbarHostState = remember { SnackbarHostState() }
    val imeVisible = WindowInsets.ime.getBottom(LocalDensity.current) > 0

    Scaffold(
        containerColor = c.bg,
        snackbarHost = { SnackbarHost(snackbarHostState) },
        bottomBar = {
            if (!imeVisible) {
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
                    val spec = tween<Float>(160, easing = FastOutSlowInEasing)
                    val slideSpec = tween<androidx.compose.ui.unit.IntOffset>(160, easing = FastOutSlowInEasing)
                    (fadeIn(spec) + slideInHorizontally(slideSpec) { if (forward) 28 else -28 }) togetherWith
                        (fadeOut(tween(110)) + slideOutHorizontally(slideSpec) { if (forward) -20 else 20 })
                },
                label = "mainTab",
            ) { tab ->
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    Text(
                        text = "${tab.label} · EMT v$versionText",
                        color = c.text,
                    )
                }
            }
        }
    }
}
