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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.DeleteOutline
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.Sync
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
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
import org.emt.emttranslator.ui.components.CompactPillButton
import org.emt.emttranslator.ui.components.EMTTopBar
import org.emt.emttranslator.ui.components.ThinDivider
import org.emt.emttranslator.ui.components.UnderlinedFilterRow
import org.emt.emttranslator.ui.theme.LocalEMTColors
import org.emt.emttranslator.ui.theme.PlusJakartaSans

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun GlossaryScreen(
    vm: EMTViewModel,
    onOpenSettings: () -> Unit,
) {
    val c = LocalEMTColors.current
    var showAddSheet by remember { mutableStateOf(false) }
    var editSrc by remember { mutableStateOf("") }
    var editTr by remember { mutableStateOf("") }

    Column(modifier = Modifier.fillMaxSize()) {
        EMTTopBar(
            title = "Sözlük",
            onOpenSettings = onOpenSettings,
            trailing = {
                CompactPillButton(
                    text = "Ekle",
                    icon = Icons.Outlined.Add,
                    filled = true,
                    onClick = {
                        editSrc = ""
                        editTr = ""
                        showAddSheet = true
                    },
                )
            },
        )

        // Compact auto-sync strip
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 20.dp, vertical = 4.dp)
                .clip(RoundedCornerShape(12.dp))
                .background(c.surface)
                .border(1.dp, c.divider, RoundedCornerShape(12.dp))
                .padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                text = vm.glossarySyncSummary,
                color = c.textSub,
                fontFamily = PlusJakartaSans,
                fontSize = 12.sp,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            Spacer(Modifier.width(8.dp))
            Row(
                modifier = Modifier
                    .clip(RoundedCornerShape(12.dp))
                    .background(c.accentSoft)
                    .clickable(enabled = !vm.glossarySyncing) { vm.syncGlossaryNow() }
                    .padding(horizontal = 10.dp, vertical = 5.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Outlined.Sync, contentDescription = null, tint = c.accent, modifier = Modifier.size(14.dp))
                Spacer(Modifier.width(4.dp))
                Text(
                    text = if (vm.glossarySyncing) "Taranıyor…" else "Tara",
                    color = c.accent,
                    fontFamily = PlusJakartaSans,
                    fontWeight = FontWeight.SemiBold,
                    fontSize = 12.sp,
                )
            }
        }

        // Search
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 20.dp, vertical = 6.dp)
                .height(40.dp)
                .clip(RoundedCornerShape(12.dp))
                .background(c.surface)
                .border(1.dp, c.divider, RoundedCornerShape(12.dp))
                .padding(horizontal = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Outlined.Search, contentDescription = null, tint = c.textMuted, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(8.dp))
            Box(Modifier.weight(1f)) {
                if (vm.glossaryQuery.isEmpty()) {
                    Text("Terim ara (JP / EN / TR)…", color = c.textMuted, fontFamily = PlusJakartaSans, fontSize = 13.sp)
                }
                BasicTextField(
                    value = vm.glossaryQuery,
                    onValueChange = { vm.setGlossarySearchQuery(it) },
                    singleLine = true,
                    textStyle = TextStyle(color = c.text, fontFamily = PlusJakartaSans, fontSize = 13.sp),
                    cursorBrush = SolidColor(c.accent),
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }

        UnderlinedFilterRow(
            items = listOf(
                "all" to "Tümü (${vm.glossaryTotalAll})",
                "custom" to "Özel (${vm.glossaryCustomCount})",
                "base" to "Temel",
            ),
            selectedKey = vm.glossaryFilter,
            onSelect = { vm.setGlossaryFilterMode(it) },
        )
        ThinDivider()

        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(bottom = 24.dp),
        ) {
            items(vm.glossaryItems, key = { "${it.src}_${it.isCustom}" }) { item ->
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable {
                            editSrc = item.src
                            editTr = item.tr
                            showAddSheet = true
                        }
                        .padding(horizontal = 20.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = item.src,
                            color = c.text,
                            fontFamily = PlusJakartaSans,
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 14.sp,
                        )
                        Spacer(Modifier.height(2.dp))
                        Text(
                            text = "${item.tr} · ${item.category}",
                            color = if (item.isCustom) c.accent else c.textSub,
                            fontFamily = PlusJakartaSans,
                            fontSize = 12.sp,
                        )
                    }
                    if (item.isCustom) {
                        IconButton(onClick = { vm.deleteGlossaryTerm(item.src) }) {
                            Icon(
                                imageVector = Icons.Outlined.DeleteOutline,
                                contentDescription = "Sil",
                                tint = c.danger,
                                modifier = Modifier.size(18.dp),
                            )
                        }
                    }
                }
                ThinDivider(Modifier.padding(horizontal = 20.dp))
            }
        }
    }

    if (showAddSheet) {
        ModalBottomSheet(
            onDismissRequest = { showAddSheet = false },
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
            containerColor = c.surface,
        ) {
            Column(Modifier.padding(horizontal = 20.dp, vertical = 12.dp)) {
                Text(
                    text = "Terim Ekle / Düzenle",
                    color = c.text,
                    fontFamily = PlusJakartaSans,
                    fontWeight = FontWeight.Bold,
                    fontSize = 16.sp,
                )
                Spacer(Modifier.height(14.dp))
                OutlinedTextField(
                    value = editSrc,
                    onValueChange = { editSrc = it },
                    label = { Text("Kaynak Terim (JP / EN)") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(10.dp))
                OutlinedTextField(
                    value = editTr,
                    onValueChange = { editTr = it },
                    label = { Text("Türkçe Karşılık") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(16.dp))
                CompactPillButton(
                    text = "Kaydet",
                    onClick = {
                        vm.upsertGlossaryTerm(editSrc, editTr)
                        showAddSheet = false
                    },
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(24.dp))
            }
        }
    }
}
