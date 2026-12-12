package org.emt.emttranslator.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.OpenInNew
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.DeleteOutline
import androidx.compose.material.icons.automirrored.outlined.MenuBook
import androidx.compose.material.icons.outlined.MoreVert
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.emt.emttranslator.state.EMTViewModel
import org.emt.emttranslator.state.LibraryChapterItem
import org.emt.emttranslator.ui.components.CompactPillButton
import org.emt.emttranslator.ui.components.EMTTopBar
import org.emt.emttranslator.ui.components.ThinDivider
import org.emt.emttranslator.ui.components.UnderlinedFilterRow
import org.emt.emttranslator.ui.theme.LocalEMTColors
import org.emt.emttranslator.ui.theme.PlusJakartaSans

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun LibraryScreen(
    vm: EMTViewModel,
    onOpenSettings: () -> Unit,
    onOpenExternalFile: (String) -> Unit,
    onOpenReader: (String) -> Unit,
    onShareFile: (String) -> Unit,
) {
    val c = LocalEMTColors.current
    var menuItem by remember { mutableStateOf<LibraryChapterItem?>(null) }
    var showOmnibusSheet by remember { mutableStateOf(false) }

    Column(modifier = Modifier.fillMaxSize()) {
        EMTTopBar(
            title = "Kütüphane",
            onOpenSettings = onOpenSettings,
            trailing = {
                CompactPillButton(
                    text = "Omnibus",
                    icon = Icons.Outlined.Add,
                    filled = false,
                    onClick = { showOmnibusSheet = true },
                )
            },
        )

        // Search row
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 20.dp, vertical = 4.dp)
                .height(40.dp)
                .clip(RoundedCornerShape(12.dp))
                .background(c.surface)
                .border(1.dp, c.divider, RoundedCornerShape(12.dp))
                .padding(horizontal = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                imageVector = Icons.Outlined.Search,
                contentDescription = null,
                tint = c.textMuted,
                modifier = Modifier.size(18.dp),
            )
            Spacer(Modifier.width(8.dp))
            Box(Modifier.weight(1f)) {
                if (vm.libraryQuery.isEmpty()) {
                    Text("Kütüphanede ara…", color = c.textMuted, fontFamily = PlusJakartaSans, fontSize = 13.sp)
                }
                BasicTextField(
                    value = vm.libraryQuery,
                    onValueChange = { vm.setLibrarySearchQuery(it) },
                    singleLine = true,
                    textStyle = TextStyle(color = c.text, fontFamily = PlusJakartaSans, fontSize = 13.sp),
                    cursorBrush = SolidColor(c.accent),
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }

        UnderlinedFilterRow(
            items = listOf(
                "all" to "Tümü (${vm.libraryTotalCount})",
                "unread" to "Okunmadı (${vm.libraryUnreadCount})",
                "incomplete" to "Yarım (${vm.libraryIncompleteCount})",
                "omnibus" to "Omnibus (${vm.libraryOmnibusCount})",
            ),
            selectedKey = vm.libraryFilter,
            onSelect = { vm.setLibraryFilterMode(it) },
        )
        ThinDivider()

        if (vm.libraryLoading && vm.libraryItems.isEmpty()) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(color = c.accent, strokeWidth = 2.dp)
            }
        } else if (vm.libraryItems.isEmpty()) {
            Box(Modifier.fillMaxSize().padding(32.dp), contentAlignment = Alignment.Center) {
                Text(
                    text = "Bu filtrede kayıtlı bölüm yok",
                    color = c.textSub,
                    fontFamily = PlusJakartaSans,
                    fontSize = 14.sp,
                )
            }
        } else {
            LazyColumn(
                modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(bottom = 24.dp),
            ) {
                items(vm.libraryItems, key = { it.chapterId }) { item ->
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable {
                                if (item.isOmnibus) {
                                    if (item.epubPath.isNotBlank()) onOpenExternalFile(item.epubPath)
                                } else if (item.isComplete) {
                                    if (item.epubPath.isNotBlank()) {
                                        onOpenExternalFile(item.epubPath)
                                    } else {
                                        vm.exportChapterEpub(item.chapterId, silent = true) { path ->
                                            onOpenExternalFile(path)
                                        }
                                    }
                                } else {
                                    onOpenReader(item.chapterId)
                                }
                            }
                            .padding(horizontal = 20.dp, vertical = 14.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Box(
                            modifier = Modifier
                                .size(40.dp)
                                .clip(RoundedCornerShape(10.dp))
                                .background(if (item.isRead) c.surfaceAlt else c.accentSoft),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                text = item.chapterKey.take(4),
                                color = if (item.isRead) c.textMuted else c.accent,
                                fontFamily = PlusJakartaSans,
                                fontWeight = FontWeight.Bold,
                                fontSize = 13.sp,
                            )
                        }
                        Spacer(Modifier.width(12.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = item.title,
                                color = c.text,
                                fontFamily = PlusJakartaSans,
                                fontWeight = FontWeight.SemiBold,
                                fontSize = 14.sp,
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis,
                            )
                            Spacer(Modifier.height(3.dp))
                            val meta = if (item.isOmnibus) {
                                "EPUB · ${item.sizeMb} MB"
                            } else if (!item.isComplete) {
                                "Arc ${item.arcNumber} · Yarım %${item.progressPercent} (${item.currentIndex}/${item.totalParagraphs})"
                            } else if (item.isRead) {
                                "Arc ${item.arcNumber} · ✓ Okundu"
                            } else if (item.readPercent > 0) {
                                "Arc ${item.arcNumber} · %${item.readPercent} okundu"
                            } else {
                                "Arc ${item.arcNumber} · Okunmadı"
                            }
                            Text(
                                text = meta,
                                color = if (item.isComplete && !item.isRead) c.accent else c.textSub,
                                fontFamily = PlusJakartaSans,
                                fontWeight = FontWeight.Medium,
                                fontSize = 12.sp,
                            )
                        }
                        IconButton(onClick = { menuItem = item }) {
                            Icon(
                                imageVector = Icons.Outlined.MoreVert,
                                contentDescription = "Seçenekler",
                                tint = c.textMuted,
                                modifier = Modifier.size(20.dp),
                            )
                        }
                    }
                    ThinDivider(Modifier.padding(horizontal = 20.dp))
                }
            }
        }
    }

    menuItem?.let { item ->
        ModalBottomSheet(
            onDismissRequest = { menuItem = null },
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
            containerColor = c.surface,
        ) {
            Column(Modifier.padding(bottom = 28.dp)) {
                Text(
                    text = item.title,
                    color = c.text,
                    fontFamily = PlusJakartaSans,
                    fontWeight = FontWeight.Bold,
                    fontSize = 15.sp,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 10.dp),
                )
                ThinDivider()
                SheetActionRow(
                    icon = Icons.AutoMirrored.Outlined.OpenInNew,
                    label = "Harici Uygulamada Aç",
                    onClick = {
                        menuItem = null
                        if (item.epubPath.isNotBlank()) {
                            onOpenExternalFile(item.epubPath)
                        } else if (!item.isOmnibus) {
                            vm.exportChapterEpub(item.chapterId, silent = true) { path ->
                                onOpenExternalFile(path)
                            }
                        }
                    },
                )
                if (!item.isOmnibus) {
                    SheetActionRow(
                        icon = Icons.AutoMirrored.Outlined.MenuBook,
                        label = "Yerel Okuyucuda Aç",
                        onClick = {
                            menuItem = null
                            onOpenReader(item.chapterId)
                        },
                    )
                    SheetActionRow(
                        icon = Icons.Outlined.CheckCircle,
                        label = if (item.isRead) "Okunmadı olarak işaretle" else "Okundu olarak işaretle",
                        onClick = {
                            menuItem = null
                            vm.toggleReadStatus(item.chapterId)
                        },
                    )
                }
                SheetActionRow(
                    icon = Icons.Outlined.Share,
                    label = "EPUB Paylaş",
                    onClick = {
                        menuItem = null
                        if (item.isOmnibus) {
                            if (item.epubPath.isNotBlank()) onShareFile(item.epubPath)
                        } else {
                            vm.exportChapterEpub(item.chapterId, silent = true) { path -> onShareFile(path) }
                        }
                    },
                )
                SheetActionRow(
                    icon = Icons.Outlined.DeleteOutline,
                    label = if (item.isOmnibus) "Omnibus Dosyasını Sil" else "Bölüm Kaydını Sil",
                    danger = true,
                    onClick = {
                        menuItem = null
                        if (item.isOmnibus) {
                            vm.deleteOmnibus(item.epubPath)
                        } else {
                            vm.deleteChapter(item.chapterId)
                        }
                    },
                )
            }
        }
    }

    if (showOmnibusSheet) {
        var omniSource by remember { mutableStateOf(vm.selectedSource) }
        var omniArc by remember { mutableIntStateOf(vm.selectedArc) }
        ModalBottomSheet(
            onDismissRequest = { showOmnibusSheet = false },
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
            containerColor = c.surface,
        ) {
            Column(Modifier.padding(horizontal = 20.dp, vertical = 12.dp)) {
                Text(
                    text = "Arc Omnibus EPUB Oluştur",
                    color = c.text,
                    fontFamily = PlusJakartaSans,
                    fontWeight = FontWeight.Bold,
                    fontSize = 16.sp,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    text = "Seçilen Arc'taki tamamlanmış tüm bölümleri tek bir EPUB kitabında birleştirir.",
                    color = c.textSub,
                    fontSize = 13.sp,
                )
                Spacer(Modifier.height(14.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf("syosetu" to "Syosetu", "wct" to "WCT").forEach { (k, lbl) ->
                        CompactPillButton(
                            text = lbl,
                            filled = omniSource == k,
                            onClick = { omniSource = k },
                        )
                    }
                }
                Spacer(Modifier.height(12.dp))
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    vm.availableArcs.forEach { a ->
                        CompactPillButton(
                            text = "Arc $a",
                            filled = omniArc == a,
                            onClick = { omniArc = a },
                        )
                    }
                }
                Spacer(Modifier.height(18.dp))
                CompactPillButton(
                    text = "Arc $omniArc Omnibus Oluştur",
                    onClick = {
                        showOmnibusSheet = false
                        vm.buildArcOmnibus(omniSource, omniArc)
                    },
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(20.dp))
            }
        }
    }
}

@Composable
private fun SheetActionRow(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    danger: Boolean = false,
    onClick: () -> Unit,
) {
    val c = LocalEMTColors.current
    val fg = if (danger) c.danger else c.text
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .padding(horizontal = 20.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, contentDescription = null, tint = fg, modifier = Modifier.size(20.dp))
        Spacer(Modifier.width(14.dp))
        Text(
            text = label,
            color = fg,
            fontFamily = PlusJakartaSans,
            fontWeight = FontWeight.Medium,
            fontSize = 14.sp,
        )
    }
}
