package org.emt.emttranslator.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.KeyboardArrowDown
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import coil.compose.AsyncImage
import org.emt.emttranslator.state.EMTViewModel
import org.emt.emttranslator.ui.components.CompactPillButton
import org.emt.emttranslator.ui.components.EMTTopBar
import org.emt.emttranslator.ui.components.ThinDivider
import org.emt.emttranslator.ui.theme.LocalEMTColors
import org.emt.emttranslator.ui.theme.PlusJakartaSans
import java.io.File

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun GalleryScreen(
    vm: EMTViewModel,
    onOpenSettings: () -> Unit,
) {
    val c = LocalEMTColors.current
    var showArcSheet by remember { mutableStateOf(false) }
    var fullScreenIndex by remember { mutableStateOf<Int?>(null) }

    LaunchedEffect(Unit) {
        if (vm.galleryItems.isEmpty()) {
            vm.loadGallery(vm.galleryArc)
        }
    }

    Column(modifier = Modifier.fillMaxSize()) {
        EMTTopBar(
            title = "Galeri",
            onOpenSettings = onOpenSettings,
            trailing = {
                Row(
                    modifier = Modifier
                        .height(34.dp)
                        .clip(RoundedCornerShape(17.dp))
                        .background(c.surface)
                        .border(1.dp, c.divider, RoundedCornerShape(17.dp))
                        .clickable { showArcSheet = true }
                        .padding(horizontal = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = "Arc ${vm.galleryArc}",
                        color = c.text,
                        fontFamily = PlusJakartaSans,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 12.sp,
                    )
                    Spacer(Modifier.width(3.dp))
                    Icon(
                        imageVector = Icons.Outlined.KeyboardArrowDown,
                        contentDescription = "Arc seç",
                        tint = c.textSub,
                        modifier = Modifier.size(15.dp),
                    )
                }
                IconButton(onClick = { vm.refreshGalleryFromWeb() }) {
                    Icon(
                        imageVector = Icons.Outlined.Refresh,
                        contentDescription = "Galeriyi yenile",
                        tint = c.textSub,
                        modifier = Modifier.size(20.dp),
                    )
                }
            },
        )
        ThinDivider()

        if (vm.galleryLoading && vm.galleryItems.isEmpty()) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(color = c.accent, strokeWidth = 2.dp)
            }
        } else if (vm.galleryItems.isEmpty()) {
            Box(Modifier.fillMaxSize().padding(32.dp), contentAlignment = Alignment.Center) {
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    Text(
                        text = "Arc ${vm.galleryArc} için illüstrasyon önbelleği boş",
                        color = c.textSub,
                        fontFamily = PlusJakartaSans,
                        fontSize = 14.sp,
                    )
                    Spacer(Modifier.height(12.dp))
                    CompactPillButton(
                        text = "İllüstrasyonları Yükle",
                        filled = false,
                        onClick = { vm.refreshGalleryFromWeb() },
                    )
                }
            }
        } else {
            LazyVerticalGrid(
                columns = GridCells.Fixed(2),
                modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(horizontal = 16.dp, vertical = 14.dp),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                itemsIndexed(vm.galleryItems, key = { idx, item -> "${item.id}_$idx" }) { idx, item ->
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { fullScreenIndex = idx },
                    ) {
                        val model: Any = item.thumbPath.takeIf { it.isNotBlank() && File(it).isFile }
                            ?.let { File(it) }
                            ?: item.thumbUrl.ifBlank { item.fullUrl }
                        AsyncImage(
                            model = model,
                            contentDescription = item.caption,
                            contentScale = ContentScale.Crop,
                            modifier = Modifier
                                .fillMaxWidth()
                                .aspectRatio(0.72f)
                                .clip(RoundedCornerShape(12.dp))
                                .background(c.surface),
                        )
                        if (item.volume.isNotBlank() || item.caption.isNotBlank()) {
                            Spacer(Modifier.height(5.dp))
                            Text(
                                text = item.caption.ifBlank { item.volume },
                                color = c.textSub,
                                fontFamily = PlusJakartaSans,
                                fontWeight = FontWeight.Medium,
                                fontSize = 11.sp,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                }
            }
        }
    }

    if (showArcSheet) {
        ModalBottomSheet(
            onDismissRequest = { showArcSheet = false },
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
            containerColor = c.surface,
        ) {
            Column(Modifier.padding(bottom = 28.dp)) {
                Text(
                    text = "Galeri Arc Seçimi",
                    color = c.text,
                    fontFamily = PlusJakartaSans,
                    fontWeight = FontWeight.Bold,
                    fontSize = 16.sp,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 10.dp),
                )
                ThinDivider()
                vm.galleryAvailableArcs.forEach { arc ->
                    val active = arc == vm.galleryArc
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable {
                                showArcSheet = false
                                vm.loadGallery(arc)
                            }
                            .padding(horizontal = 20.dp, vertical = 13.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(
                            text = "Arc $arc",
                            color = if (active) c.accent else c.text,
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

    fullScreenIndex?.let { startIdx ->
        Dialog(
            onDismissRequest = { fullScreenIndex = null },
            properties = DialogProperties(usePlatformDefaultWidth = false),
        ) {
            val pagerState = rememberPagerState(initialPage = startIdx) { vm.galleryItems.size }
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(Color.Black),
            ) {
                HorizontalPager(
                    state = pagerState,
                    modifier = Modifier.fillMaxSize(),
                ) { page ->
                    val item = vm.galleryItems[page]
                    var scale by remember { mutableFloatStateOf(1f) }
                    val model: Any = item.fullPath.takeIf { it.isNotBlank() && File(it).isFile }
                        ?.let { File(it) }
                        ?: item.fullUrl.ifBlank { item.thumbUrl }
                    Box(
                        modifier = Modifier
                            .fillMaxSize()
                            .pointerInput(page) {
                                detectTransformGestures { _, _, zoom, _ ->
                                    scale = (scale * zoom).coerceIn(1f, 3.5f)
                                }
                            },
                        contentAlignment = Alignment.Center,
                    ) {
                        AsyncImage(
                            model = model,
                            contentDescription = item.caption,
                            contentScale = ContentScale.Fit,
                            modifier = Modifier
                                .fillMaxSize()
                                .graphicsLayer(scaleX = scale, scaleY = scale),
                        )
                    }
                }

                IconButton(
                    onClick = { fullScreenIndex = null },
                    modifier = Modifier
                        .align(Alignment.TopEnd)
                        .statusBarsPadding()
                        .padding(12.dp),
                ) {
                    Icon(Icons.Outlined.Close, contentDescription = "Kapat", tint = Color.White)
                }

                val current = vm.galleryItems.getOrNull(pagerState.currentPage)
                if (current != null) {
                    Text(
                        text = "${pagerState.currentPage + 1}/${vm.galleryItems.size} · ${current.caption.ifBlank { current.volume }}",
                        color = Color.White.copy(alpha = 0.85f),
                        fontFamily = PlusJakartaSans,
                        fontSize = 12.sp,
                        modifier = Modifier
                            .align(Alignment.BottomCenter)
                            .padding(20.dp),
                    )
                }
            }
        }
    }
}
