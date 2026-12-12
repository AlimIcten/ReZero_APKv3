package org.emt.emttranslator.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.ArrowDownward
import androidx.compose.material.icons.outlined.ArrowUpward
import androidx.compose.material.icons.outlined.DeleteOutline
import androidx.compose.material.icons.outlined.KeyboardArrowDown
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.emt.emttranslator.state.EMTViewModel
import org.emt.emttranslator.ui.components.CompactPillButton
import org.emt.emttranslator.ui.components.ThemeDots
import org.emt.emttranslator.ui.components.ThinDivider
import org.emt.emttranslator.ui.theme.AllCharacterPalettes
import org.emt.emttranslator.ui.theme.LocalEMTColors
import org.emt.emttranslator.ui.theme.PlusJakartaSans
import org.emt.emttranslator.ui.theme.paletteForId

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    vm: EMTViewModel,
    onBack: () -> Unit,
    onScheduleUpdateCheck: (Int) -> Unit,
    onRequestBatteryOptimization: () -> Unit,
    onOpenUrl: (String) -> Unit,
) {
    val c = LocalEMTColors.current
    val st = vm.settings
    var showThemeSheet by remember { mutableStateOf(false) }
    var showReaderThemeSheet by remember { mutableStateOf(false) }
    var showIntervalSheet by remember { mutableStateOf(false) }
    var showAddKeySheet by remember { mutableStateOf(false) }
    var newKeyText by remember { mutableStateOf("") }

    LaunchedEffect(Unit) {
        vm.loadSettings()
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg)
            .statusBarsPadding(),
    ) {
        // Contextual back header (no bottom bar)
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 8.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Outlined.ArrowBack, contentDescription = "Geri", tint = c.text)
            }
            Text(
                text = "Ayarlar",
                color = c.text,
                fontFamily = PlusJakartaSans,
                fontWeight = FontWeight.Bold,
                fontSize = 19.sp,
            )
        }
        ThinDivider()

        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(bottom = 40.dp),
        ) {
            // SECTION: GÖRÜNÜM
            SectionHeader("GÖRÜNÜM")

            val activePal = paletteForId(st.uiTheme)
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { showThemeSheet = true }
                    .padding(horizontal = 20.dp, vertical = 14.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text("Karakter Teması", color = c.text, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                    Spacer(Modifier.height(2.dp))
                    Text("${activePal.title} · ${activePal.subtitle}", color = c.textSub, fontSize = 12.sp)
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    ThemeDots(activePal.previewDots)
                    Spacer(Modifier.width(8.dp))
                    Icon(Icons.Outlined.KeyboardArrowDown, contentDescription = null, tint = c.textMuted, modifier = Modifier.size(18.dp))
                }
            }
            ThinDivider(Modifier.padding(horizontal = 20.dp))

            val readerPalLabel = if (st.uiReaderTheme == "same") {
                "Uygulama temasıyla aynı"
            } else {
                val p = paletteForId(st.uiReaderTheme)
                "${p.title} · ${p.subtitle}"
            }
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { showReaderThemeSheet = true }
                    .padding(horizontal = 20.dp, vertical = 14.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text("Okuyucu Teması", color = c.text, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                    Spacer(Modifier.height(2.dp))
                    Text(readerPalLabel, color = c.textSub, fontSize = 12.sp)
                }
                Icon(Icons.Outlined.KeyboardArrowDown, contentDescription = null, tint = c.textMuted, modifier = Modifier.size(18.dp))
            }

            ThinDivider()

            // SECTION: GEMINI API & MODELLER
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(start = 20.dp, end = 20.dp, top = 18.dp, bottom = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Text(
                    text = "GEMINI API ANAHTARLARI",
                    color = c.accent,
                    fontFamily = PlusJakartaSans,
                    fontWeight = FontWeight.SemiBold,
                    fontSize = 11.sp,
                    letterSpacing = 1.sp,
                )
                CompactPillButton(
                    text = "Anahtar Ekle",
                    icon = Icons.Outlined.Add,
                    filled = false,
                    onClick = {
                        newKeyText = ""
                        showAddKeySheet = true
                    },
                )
            }

            if (st.apiKeys.isEmpty()) {
                Text(
                    text = "Henüz kayıtlı API anahtarı yok.",
                    color = c.textMuted,
                    fontSize = 13.sp,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp),
                )
            } else {
                st.apiKeys.forEach { k ->
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 20.dp, vertical = 8.dp),
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween,
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Text(k.label, color = c.text, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                                Text(
                                    text = "Bugün ${k.requests}/${k.dailyLimit} istek · ${k.tokens} token",
                                    color = c.textSub,
                                    fontSize = 12.sp,
                                )
                            }
                            IconButton(onClick = { vm.deleteApiKey(k.index) }) {
                                Icon(Icons.Outlined.DeleteOutline, contentDescription = "Sil", tint = c.danger, modifier = Modifier.size(18.dp))
                            }
                        }
                        Spacer(Modifier.height(4.dp))
                        val frac = if (k.dailyLimit > 0) (k.requests.toFloat() / k.dailyLimit).coerceIn(0f, 1f) else 0f
                        LinearProgressIndicator(
                            progress = { frac },
                            modifier = Modifier.fillMaxWidth().height(3.dp).clip(RoundedCornerShape(2.dp)),
                            color = c.accent,
                            trackColor = c.divider,
                        )
                    }
                }
            }

            ThinDivider(Modifier.padding(horizontal = 20.dp, vertical = 8.dp))

            // RPM Stepper
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 20.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text("İstek Hızı (RPM)", color = c.text, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                    Text("Dakikadaki maksimum API isteği", color = c.textSub, fontSize = 12.sp)
                }
                Row(
                    modifier = Modifier
                        .clip(RoundedCornerShape(16.dp))
                        .background(c.surface)
                        .border(1.dp, c.divider, RoundedCornerShape(16.dp)),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = "−",
                        color = c.text,
                        fontWeight = FontWeight.Bold,
                        fontSize = 16.sp,
                        modifier = Modifier.clickable { vm.setRpm(st.rpm - 1) }.padding(horizontal = 12.dp, vertical = 6.dp),
                    )
                    Text(
                        text = "${st.rpm}",
                        color = c.accent,
                        fontWeight = FontWeight.Bold,
                        fontSize = 14.sp,
                        modifier = Modifier.padding(horizontal = 6.dp),
                    )
                    Text(
                        text = "+",
                        color = c.text,
                        fontWeight = FontWeight.Bold,
                        fontSize = 16.sp,
                        modifier = Modifier.clickable { vm.setRpm(st.rpm + 1) }.padding(horizontal = 12.dp, vertical = 6.dp),
                    )
                }
            }

            // Models priority
            SectionHeader("MODEL ÖNCELİK SIRASI")
            st.models.forEachIndexed { idx, model ->
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 20.dp, vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    Text(
                        text = "${idx + 1}. $model",
                        color = c.text,
                        fontWeight = if (idx == 0) FontWeight.SemiBold else FontWeight.Normal,
                        fontSize = 13.sp,
                        modifier = Modifier.weight(1f),
                    )
                    Row {
                        IconButton(
                            onClick = { vm.moveModel(idx, -1) },
                            enabled = idx > 0,
                        ) {
                            Icon(
                                Icons.Outlined.ArrowUpward,
                                contentDescription = "Yukarı",
                                tint = if (idx > 0) c.textSub else c.divider,
                                modifier = Modifier.size(18.dp),
                            )
                        }
                        IconButton(
                            onClick = { vm.moveModel(idx, 1) },
                            enabled = idx < st.models.lastIndex,
                        ) {
                            Icon(
                                Icons.Outlined.ArrowDownward,
                                contentDescription = "Aşağı",
                                tint = if (idx < st.models.lastIndex) c.textSub else c.divider,
                                modifier = Modifier.size(18.dp),
                            )
                        }
                    }
                }
            }

            ThinDivider(Modifier.padding(top = 8.dp))

            // SECTION: YENİ BÖLÜM TAKİBİ (Real Bottom Sheet — honest ▾!)
            SectionHeader("YENİ BÖLÜM TAKİBİ")

            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { showIntervalSheet = true }
                    .padding(horizontal = 20.dp, vertical = 14.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text("Kontrol Aralığı", color = c.text, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                    Spacer(Modifier.height(2.dp))
                    Text(st.updateCheckIntervalLabel, color = c.accent, fontWeight = FontWeight.Medium, fontSize = 12.sp)
                }
                Icon(Icons.Outlined.KeyboardArrowDown, contentDescription = "Aralık seç", tint = c.textMuted, modifier = Modifier.size(18.dp))
            }
            ThinDivider(Modifier.padding(horizontal = 20.dp))

            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 20.dp, vertical = 12.dp),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                CompactPillButton(
                    text = if (vm.checkingNewChapters) "Kontrol ediliyor…" else "Şimdi Kontrol Et",
                    filled = false,
                    enabled = !vm.checkingNewChapters,
                    onClick = { vm.checkNewChaptersNow() },
                )
                CompactPillButton(
                    text = "Pil İzni",
                    filled = false,
                    onClick = onRequestBatteryOptimization,
                )
            }

            ThinDivider()

            // SECTION: UYGULAMA
            SectionHeader("UYGULAMA")
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 20.dp, vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Column {
                    Text("EMT Translator", color = c.text, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                    Text("Sürüm v${st.version} · Jetpack Compose", color = c.textSub, fontSize = 12.sp)
                }
                CompactPillButton(
                    text = if (vm.checkingAppUpdate) "Kontrol ediliyor…" else "Güncelleme Kontrolü",
                    filled = false,
                    enabled = !vm.checkingAppUpdate,
                    onClick = {
                        vm.checkAppUpdateNow { _, url -> onOpenUrl(url) }
                    },
                )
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
                    text = "Karakter Teması Seç",
                    color = c.text,
                    fontWeight = FontWeight.Bold,
                    fontSize = 16.sp,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 10.dp),
                )
                ThinDivider()
                AllCharacterPalettes.forEach { pal ->
                    val active = st.uiTheme == pal.id
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable {
                                vm.setAppTheme(pal.id)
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
                                    fontSize = 15.sp,
                                )
                                Text(pal.subtitle, color = c.textSub, fontSize = 12.sp)
                            }
                        }
                        if (active) {
                            Text("Aktif", color = c.accent, fontWeight = FontWeight.SemiBold, fontSize = 12.sp)
                        }
                    }
                }
            }
        }
    }

    if (showReaderThemeSheet) {
        ModalBottomSheet(
            onDismissRequest = { showReaderThemeSheet = false },
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
            containerColor = c.surface,
        ) {
            Column(Modifier.padding(bottom = 28.dp)) {
                Text(
                    text = "Okuyucu Teması",
                    color = c.text,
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
                            showReaderThemeSheet = false
                        }
                        .padding(horizontal = 20.dp, vertical = 14.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    Text(
                        text = "Uygulama Temasıyla Aynı",
                        color = if (st.uiReaderTheme == "same") c.accent else c.text,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 14.sp,
                    )
                    if (st.uiReaderTheme == "same") {
                        Text("Aktif", color = c.accent, fontWeight = FontWeight.SemiBold, fontSize = 12.sp)
                    }
                }
                AllCharacterPalettes.forEach { pal ->
                    val active = st.uiReaderTheme == pal.id
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable {
                                vm.setReaderTheme(pal.id)
                                showReaderThemeSheet = false
                            }
                            .padding(horizontal = 20.dp, vertical = 14.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            ThemeDots(pal.previewDots)
                            Spacer(Modifier.width(12.dp))
                            Column {
                                Text(pal.title, color = if (active) c.accent else c.text, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                                Text(pal.subtitle, color = c.textSub, fontSize = 12.sp)
                            }
                        }
                        if (active) {
                            Text("Aktif", color = c.accent, fontWeight = FontWeight.SemiBold, fontSize = 12.sp)
                        }
                    }
                }
            }
        }
    }

    if (showIntervalSheet) {
        ModalBottomSheet(
            onDismissRequest = { showIntervalSheet = false },
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
            containerColor = c.surface,
        ) {
            Column(Modifier.padding(bottom = 28.dp)) {
                Text(
                    text = "Yeni Bölüm Kontrol Aralığı",
                    color = c.text,
                    fontWeight = FontWeight.Bold,
                    fontSize = 16.sp,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 10.dp),
                )
                ThinDivider()
                val options = st.intervalOptions.ifEmpty {
                    listOf(
                        org.emt.emttranslator.state.IntervalOption(0, "Kapalı"),
                        org.emt.emttranslator.state.IntervalOption(1, "Saatlik"),
                        org.emt.emttranslator.state.IntervalOption(6, "6 Saatte Bir"),
                        org.emt.emttranslator.state.IntervalOption(12, "12 Saatte Bir"),
                        org.emt.emttranslator.state.IntervalOption(24, "Günlük"),
                    )
                }
                options.forEach { opt ->
                    val active = st.updateCheckIntervalHours == opt.hours
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable {
                                vm.setUpdateIntervalHours(opt.hours, onScheduleUpdateCheck)
                                showIntervalSheet = false
                            }
                            .padding(horizontal = 20.dp, vertical = 14.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(
                            text = opt.label,
                            color = if (active) c.accent else c.text,
                            fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                            fontSize = 15.sp,
                        )
                        if (active) {
                            Text("Seçili", color = c.accent, fontWeight = FontWeight.SemiBold, fontSize = 12.sp)
                        }
                    }
                }
            }
        }
    }

    if (showAddKeySheet) {
        ModalBottomSheet(
            onDismissRequest = { showAddKeySheet = false },
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
            containerColor = c.surface,
        ) {
            Column(Modifier.padding(horizontal = 20.dp, vertical = 12.dp)) {
                Text(
                    text = "Gemini API Anahtarı Ekle",
                    color = c.text,
                    fontWeight = FontWeight.Bold,
                    fontSize = 16.sp,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    text = "Anahtarınız Android Keystore ile şifrelenerek saklanır.",
                    color = c.textSub,
                    fontSize = 12.sp,
                )
                Spacer(Modifier.height(14.dp))
                OutlinedTextField(
                    value = newKeyText,
                    onValueChange = { newKeyText = it },
                    label = { Text("AIza…") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(16.dp))
                CompactPillButton(
                    text = "Güvenli Olarak Kaydet",
                    onClick = {
                        vm.addApiKey(newKeyText)
                        showAddKeySheet = false
                    },
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(24.dp))
            }
        }
    }
}

@Composable
private fun SectionHeader(title: String) {
    val c = LocalEMTColors.current
    Text(
        text = title,
        color = c.accent,
        fontFamily = PlusJakartaSans,
        fontWeight = FontWeight.SemiBold,
        fontSize = 11.sp,
        letterSpacing = 1.sp,
        modifier = Modifier.padding(start = 20.dp, end = 20.dp, top = 18.dp, bottom = 6.dp),
    )
}
