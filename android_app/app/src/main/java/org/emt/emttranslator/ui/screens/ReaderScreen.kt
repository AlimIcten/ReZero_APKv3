package org.emt.emttranslator.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.automirrored.outlined.ArrowForward
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.Palette
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.emt.emttranslator.state.EMTViewModel
import org.emt.emttranslator.ui.components.ThemeDots
import org.emt.emttranslator.ui.components.ThinDivider
import org.emt.emttranslator.ui.theme.AllCharacterPalettes
import org.emt.emttranslator.ui.theme.EMTTheme
import org.emt.emttranslator.ui.theme.LiterataFont
import org.emt.emttranslator.ui.theme.LocalEMTColors
import org.emt.emttranslator.ui.theme.PlusJakartaSans

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ReaderScreen(
    vm: EMTViewModel,
    onBack: () -> Unit,
) {
    val effectiveTheme = if (vm.readerThemeId == "same") vm.themeId else vm.readerThemeId
    EMTTheme(themeId = effectiveTheme) {
        val c = LocalEMTColors.current
        val state = vm.reader
        val listState = rememberLazyListState()
        var showThemeSheet by remember { mutableStateOf(false) }

        val readPercent by remember(state.blocks.size) {
            derivedStateOf {
                if (state.blocks.isEmpty()) 0
                else {
                    val lastVisible = listState.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: 0
                    (((lastVisible + 1).toFloat() / state.blocks.size) * 100f).toInt().coerceIn(0, 100)
                }
            }
        }

        LaunchedEffect(state.chapterId, state.blocks.size) {
            if (state.blocks.isNotEmpty()) {
                val target = state.savedBlockIndex.coerceIn(0, state.blocks.lastIndex)
                listState.scrollToItem(target)
            } else {
                listState.scrollToItem(0)
            }
        }

        DisposableEffect(state.chapterId) {
            onDispose {
                if (state.chapterId.isNotBlank() && state.blocks.isNotEmpty()) {
                    val idx = listState.firstVisibleItemIndex
                    val prog = ((idx + 1).toFloat() / state.blocks.size).coerceIn(0f, 1f)
                    vm.saveReaderPosition(state.chapterId, idx, prog)
                }
            }
        }

        Box(
            modifier = Modifier
                .fillMaxSize()
                .background(c.bg)
                .statusBarsPadding(),
        ) {
            Column(modifier = Modifier.fillMaxSize()) {
                // Minimal reader top bar
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 8.dp, vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    IconButton(onClick = onBack) {
                        Icon(
                            imageVector = Icons.AutoMirrored.Outlined.ArrowBack,
                            contentDescription = "Geri",
                            tint = c.text,
                        )
                    }
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = "Arc ${state.arcNumber} · Bölüm ${state.chapterKey}",
                            color = c.accent,
                            fontFamily = PlusJakartaSans,
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 11.sp,
                        )
                        Text(
                            text = state.title.ifBlank { "Okuyucu" },
                            color = c.text,
                            fontFamily = PlusJakartaSans,
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 14.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    // A− | A+ controls
                    Row(
                        modifier = Modifier
                            .clip(RoundedCornerShape(16.dp))
                            .background(c.surface)
                            .border(1.dp, c.divider, RoundedCornerShape(16.dp)),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = "A−",
                            color = c.text,
                            fontFamily = PlusJakartaSans,
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 12.sp,
                            modifier = Modifier
                                .clickable { vm.adjustReaderFontSize(-1) }
                                .padding(horizontal = 10.dp, vertical = 6.dp),
                        )
                        Box(Modifier.width(1.dp).height(14.dp).background(c.divider))
                        Text(
                            text = "A+",
                            color = c.text,
                            fontFamily = PlusJakartaSans,
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 12.sp,
                            modifier = Modifier
                                .clickable { vm.adjustReaderFontSize(1) }
                                .padding(horizontal = 10.dp, vertical = 6.dp),
                        )
                    }
                    IconButton(onClick = { showThemeSheet = true }) {
                        Icon(
                            imageVector = Icons.Outlined.Palette,
                            contentDescription = "Okuyucu teması",
                            tint = c.textSub,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                }
                ThinDivider()

                if (state.isLoading) {
                    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        CircularProgressIndicator(color = c.accent, strokeWidth = 2.dp)
                    }
                } else {
                    SelectionContainer {
                        LazyColumn(
                            state = listState,
                            modifier = Modifier.fillMaxSize(),
                            contentPadding = PaddingValues(
                                start = 22.dp,
                                end = 22.dp,
                                top = 22.dp,
                                bottom = 100.dp,
                            ),
                            verticalArrangement = Arrangement.spacedBy(16.dp),
                        ) {
                            item(key = "header") {
                                Column(Modifier.padding(bottom = 12.dp)) {
                                    Text(
                                        text = state.title,
                                        color = c.text,
                                        fontFamily = LiterataFont,
                                        fontWeight = FontWeight.Bold,
                                        fontSize = (vm.readerFontSize + 6).sp,
                                        lineHeight = (vm.readerFontSize + 13).sp,
                                    )
                                    Spacer(Modifier.height(10.dp))
                                    Box(
                                        Modifier
                                            .width(44.dp)
                                            .height(2.dp)
                                            .background(c.accent),
                                    )
                                }
                            }
                            itemsIndexed(state.blocks, key = { idx, _ -> idx }) { _, block ->
                                if (block.kind == "sep") {
                                    Text(
                                        text = block.text,
                                        color = c.textMuted,
                                        fontFamily = LiterataFont,
                                        fontSize = vm.readerFontSize.sp,
                                        textAlign = TextAlign.Center,
                                        modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp),
                                    )
                                } else {
                                    Text(
                                        text = block.text,
                                        color = c.text,
                                        fontFamily = LiterataFont,
                                        fontWeight = FontWeight.Normal,
                                        fontSize = vm.readerFontSize.sp,
                                        lineHeight = (vm.readerFontSize * 1.65f).sp,
                                    )
                                }
                            }
                        }
                    }
                }
            }

            // Floating bottom dock
            Row(
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .navigationBarsPadding()
                    .padding(horizontal = 20.dp, vertical = 14.dp)
                    .shadow(12.dp, RoundedCornerShape(26.dp), ambientColor = Color.Black.copy(alpha = 0.3f))
                    .clip(RoundedCornerShape(26.dp))
                    .background(c.pillBg)
                    .border(1.dp, c.pillBorder, RoundedCornerShape(26.dp))
                    .padding(horizontal = 14.dp, vertical = 9.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                Row(
                    modifier = Modifier
                        .clip(RoundedCornerShape(16.dp))
                        .background(if (state.isRead) c.accentSoft else Color.Transparent)
                        .clickable { vm.toggleReadStatus(state.chapterId) }
                        .padding(horizontal = 8.dp, vertical = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(
                        imageVector = Icons.Outlined.Check,
                        contentDescription = null,
                        tint = if (state.isRead) c.accent else c.textSub,
                        modifier = Modifier.size(16.dp),
                    )
                    Spacer(Modifier.width(4.dp))
                    Text(
                        text = if (state.isRead) "Okundu" else "Okundu işaretle",
                        color = if (state.isRead) c.accent else c.textSub,
                        fontFamily = PlusJakartaSans,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 12.sp,
                    )
                }

                Text(
                    text = "%$readPercent",
                    color = c.text,
                    fontFamily = PlusJakartaSans,
                    fontWeight = FontWeight.Bold,
                    fontSize = 12.sp,
                )

                if (state.nextChapterId.isNotBlank()) {
                    Row(
                        modifier = Modifier
                            .clip(RoundedCornerShape(16.dp))
                            .clickable { vm.openReader(state.nextChapterId) }
                            .padding(horizontal = 6.dp, vertical = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = "Sonraki",
                            color = c.accent,
                            fontFamily = PlusJakartaSans,
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 12.sp,
                        )
                        Spacer(Modifier.width(3.dp))
                        Icon(
                            imageVector = Icons.AutoMirrored.Outlined.ArrowForward,
                            contentDescription = "Sonraki bölüm",
                            tint = c.accent,
                            modifier = Modifier.size(15.dp),
                        )
                    }
                }
            }
        }

        if (showThemeSheet) {
            ModalBottomSheet(
                onDismissRequest = { showThemeSheet = false },
                sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
                containerColor = c.surface,
            ) {
                Column(Modifier.padding(bottom = 28.dp)) {
                    Text(
                        text = "Okuyucu Teması",
                        color = c.text,
                        fontFamily = PlusJakartaSans,
                        fontWeight = FontWeight.Bold,
                        fontSize = 16.sp,
                        modifier = Modifier.padding(horizontal = 20.dp, vertical = 10.dp),
                    )
                    ThinDivider()
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable {
                                vm.setReaderTheme("same")
                                showThemeSheet = false
                            }
                            .padding(horizontal = 20.dp, vertical = 14.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(
                            text = "Uygulama Temasıyla Aynı",
                            color = if (vm.readerThemeId == "same") c.accent else c.text,
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 14.sp,
                        )
                        if (vm.readerThemeId == "same") {
                            Text("Seçili", color = c.accent, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                        }
                    }
                    AllCharacterPalettes.forEach { pal ->
                        val active = vm.readerThemeId == pal.id
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable {
                                    vm.setReaderTheme(pal.id)
                                    showThemeSheet = false
                                }
                                .padding(horizontal = 20.dp, vertical = 14.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween,
                        ) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                ThemeDots(pal.previewDots)
                                Spacer(Modifier.width(12.dp))
                                Column {
                                    Text(
                                        text = pal.title,
                                        color = if (active) c.accent else c.text,
                                        fontWeight = FontWeight.SemiBold,
                                        fontSize = 14.sp,
                                    )
                                    Text(pal.subtitle, color = c.textSub, fontSize = 12.sp)
                                }
                            }
                            if (active) {
                                Text("Seçili", color = c.accent, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                            }
                        }
                    }
                }
            }
        }
    }
}
