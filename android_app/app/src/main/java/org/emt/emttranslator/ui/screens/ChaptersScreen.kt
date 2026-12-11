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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.ArrowDownward
import androidx.compose.material.icons.outlined.KeyboardArrowDown
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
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
import kotlinx.coroutines.launch
import org.emt.emttranslator.state.EMTViewModel
import org.emt.emttranslator.ui.components.CompactPillButton
import org.emt.emttranslator.ui.components.EMTTopBar
import org.emt.emttranslator.ui.components.ThinDivider
import org.emt.emttranslator.ui.components.UnderlinedFilterRow
import org.emt.emttranslator.ui.theme.LocalEMTColors
import org.emt.emttranslator.ui.theme.PlusJakartaSans

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ChaptersScreen(
    vm: EMTViewModel,
    onOpenSettings: () -> Unit,
    onOpenExternalFile: (String) -> Unit,
    onNavigateToTranslate: () -> Unit,
) {
    val c = LocalEMTColors.current
    val listState = rememberLazyListState()
    val scope = rememberCoroutineScope()
    var showSelectorSheet by remember { mutableStateOf(false) }

    Column(modifier = Modifier.fillMaxSize()) {
        EMTTopBar(
            title = "Bölümler",
            onOpenSettings = onOpenSettings,
            trailing = {
                Row(
                    modifier = Modifier
                        .height(34.dp)
                        .clip(RoundedCornerShape(17.dp))
                        .background(c.surface)
                        .border(1.dp, c.divider, RoundedCornerShape(17.dp))
                        .clickable { showSelectorSheet = true }
                        .padding(horizontal = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = "${if (vm.selectedSource == "wct") "WCT" else "Syosetu"} · Arc ${vm.selectedArc}",
                        color = c.text,
                        fontFamily = PlusJakartaSans,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 12.sp,
                    )
                    Spacer(Modifier.width(3.dp))
                    Icon(
                        imageVector = Icons.Outlined.KeyboardArrowDown,
                        contentDescription = "Kaynak ve Arc seç",
                        tint = c.textSub,
                        modifier = Modifier.size(15.dp),
                    )
                }
                IconButton(onClick = { vm.fetchTocFromWeb() }) {
                    Icon(
                        imageVector = Icons.Outlined.Refresh,
                        contentDescription = "Listeyi yenile",
                        tint = c.textSub,
                        modifier = Modifier.size(20.dp),
                    )
                }
            },
        )

        // Single-row search + Sona ↓
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 20.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(
                modifier = Modifier
                    .weight(1f)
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
                    if (vm.tocQuery.isEmpty()) {
                        Text(
                            text = "Bölüm ara…",
                            color = c.textMuted,
                            fontFamily = PlusJakartaSans,
                            fontSize = 13.sp,
                        )
                    }
                    BasicTextField(
                        value = vm.tocQuery,
                        onValueChange = { vm.setTocSearchQuery(it) },
                        singleLine = true,
                        textStyle = TextStyle(
                            color = c.text,
                            fontFamily = PlusJakartaSans,
                            fontSize = 13.sp,
                        ),
                        cursorBrush = SolidColor(c.accent),
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
            Row(
                modifier = Modifier
                    .height(40.dp)
                    .clip(RoundedCornerShape(12.dp))
                    .background(c.surface)
                    .border(1.dp, c.divider, RoundedCornerShape(12.dp))
                    .clickable(enabled = vm.tocItems.isNotEmpty()) {
                        scope.launch {
                            listState.animateScrollToItem((vm.tocItems.size - 1).coerceAtLeast(0))
                        }
                    }
                    .padding(horizontal = 11.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = "Sona",
                    color = c.textSub,
                    fontFamily = PlusJakartaSans,
                    fontWeight = FontWeight.SemiBold,
                    fontSize = 12.sp,
                )
                Spacer(Modifier.width(3.dp))
                Icon(
                    imageVector = Icons.Outlined.ArrowDownward,
                    contentDescription = "Sona git",
                    tint = c.textSub,
                    modifier = Modifier.size(14.dp),
                )
            }
        }

        UnderlinedFilterRow(
            items = listOf(
                "all" to "Tümü (${vm.tocTotalCount})",
                "done" to "Çevrildi (${vm.tocDoneCount})",
                "pending" to "Bekliyor (${vm.tocPendingCount})",
            ),
            selectedKey = vm.tocFilter,
            onSelect = { vm.setTocFilterMode(it) },
        )
        ThinDivider()

        if (vm.tocLoading && vm.tocItems.isEmpty()) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(color = c.accent, strokeWidth = 2.dp)
            }
        } else if (vm.tocItems.isEmpty()) {
            Box(Modifier.fillMaxSize().padding(32.dp), contentAlignment = Alignment.Center) {
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    Text(
                        text = "Bu Arc için kayıtlı bölüm bulunamadı",
                        color = c.textSub,
                        fontFamily = PlusJakartaSans,
                        fontSize = 14.sp,
                    )
                    Spacer(Modifier.height(12.dp))
                    CompactPillButton(
                        text = "Listeyi Web'den Al",
                        filled = false,
                        onClick = { vm.fetchTocFromWeb() },
                    )
                }
            }
        } else {
            LazyColumn(
                state = listState,
                modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(bottom = 24.dp),
            ) {
                items(vm.tocItems, key = { "${it.chapterKey}_${it.chapterId}" }) { item ->
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable {
                                if (item.status == "completed" && item.chapterId.isNotBlank()) {
                                    vm.exportChapterEpub(item.chapterId, silent = true) { path ->
                                        onOpenExternalFile(path)
                                    }
                                } else {
                                    vm.rangeInput = item.chapterKey
                                    vm.startTranslation(vm.selectedSource, vm.selectedArc, item.chapterKey)
                                    onNavigateToTranslate()
                                }
                            }
                            .padding(horizontal = 20.dp, vertical = 14.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = item.chapterKey,
                            color = if (item.status == "completed") c.accent else c.textMuted,
                            fontFamily = PlusJakartaSans,
                            fontWeight = FontWeight.Bold,
                            fontSize = 14.sp,
                            modifier = Modifier.width(42.dp),
                        )
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = item.title,
                                color = c.text,
                                fontFamily = PlusJakartaSans,
                                fontWeight = FontWeight.Medium,
                                fontSize = 14.sp,
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis,
                            )
                            Spacer(Modifier.height(3.dp))
                            val statusText = when (item.status) {
                                "completed" -> if (item.isRead) "✓ Okundu" else "✓ Çevrildi"
                                "partial" -> "Yarım · %${item.progressPercent}"
                                else -> "Bekliyor"
                            }
                            val statusColor = when (item.status) {
                                "completed" -> c.success
                                "partial" -> c.warning
                                else -> c.textMuted
                            }
                            Text(
                                text = statusText,
                                color = statusColor,
                                fontFamily = PlusJakartaSans,
                                fontWeight = FontWeight.Medium,
                                fontSize = 12.sp,
                            )
                        }
                        Spacer(Modifier.width(10.dp))
                        if (item.status == "completed" && item.chapterId.isNotBlank()) {
                            CompactPillButton(
                                text = "Oku",
                                filled = false,
                                onClick = {
                                    vm.exportChapterEpub(item.chapterId, silent = true) { path ->
                                        onOpenExternalFile(path)
                                    }
                                },
                            )
                        } else {
                            CompactPillButton(
                                text = "Çevir",
                                filled = true,
                                onClick = {
                                    vm.rangeInput = item.chapterKey
                                    vm.startTranslation(vm.selectedSource, vm.selectedArc, item.chapterKey)
                                    onNavigateToTranslate()
                                },
                            )
                        }
                    }
                    ThinDivider(Modifier.padding(horizontal = 20.dp))
                }
            }
        }
    }

    if (showSelectorSheet) {
        ModalBottomSheet(
            onDismissRequest = { showSelectorSheet = false },
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
            containerColor = c.surface,
        ) {
            Column(Modifier.padding(bottom = 28.dp)) {
                Text(
                    text = "Kaynak & Arc",
                    color = c.text,
                    fontFamily = PlusJakartaSans,
                    fontWeight = FontWeight.Bold,
                    fontSize = 16.sp,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 10.dp),
                )
                Row(
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    listOf("syosetu" to "Syosetu (JP)", "wct" to "WCT (EN)").forEach { (key, label) ->
                        CompactPillButton(
                            text = label,
                            filled = vm.selectedSource == key,
                            onClick = { vm.selectSource(key) },
                        )
                    }
                }
                ThinDivider(Modifier.padding(top = 8.dp))
                vm.availableArcs.forEach { arc ->
                    val active = arc == vm.selectedArc
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable {
                                vm.selectArc(arc)
                                showSelectorSheet = false
                            }
                            .padding(horizontal = 20.dp, vertical = 13.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(
                            text = "Arc $arc",
                            color = if (active) c.accent else c.text,
                            fontFamily = PlusJakartaSans,
                            fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                            fontSize = 15.sp,
                        )
                        if (active) {
                            Text("Seçili", color = c.accent, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                        }
                    }
                }
            }
        }
    }
}
