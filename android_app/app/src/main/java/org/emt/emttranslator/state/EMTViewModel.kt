package org.emt.emttranslator.state

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.launch
import org.emt.emttranslator.bridge.PythonBridge
import org.json.JSONArray
import org.json.JSONObject

class EMTViewModel(
    private val bridge: PythonBridge,
) : ViewModel() {

    private val _toast = MutableSharedFlow<String>(extraBufferCapacity = 8)
    val toast = _toast.asSharedFlow()

    var version by mutableStateOf("2.0.0")
        private set
    var themeId by mutableStateOf("emilia")
        private set
    var readerThemeId by mutableStateOf("same")
        private set
    var readerFontSize by mutableIntStateOf(16)
        private set

    var selectedSource by mutableStateOf("syosetu")
        private set
    var selectedArc by mutableIntStateOf(10)
        private set
    var availableArcs by mutableStateOf((1..10).toList())
        private set
    var apiKeyCount by mutableIntStateOf(0)
        private set
    var resume by mutableStateOf(ResumeInfo())
        private set
    var progress by mutableStateOf(TranslationProgressInfo())
        private set
    var logs by mutableStateOf<List<String>>(emptyList())
        private set
    var rangeInput by mutableStateOf("")

    // Chapters (TOC)
    var tocFilter by mutableStateOf("all")
        private set
    var tocQuery by mutableStateOf("")
        private set
    var tocTotalCount by mutableIntStateOf(0)
        private set
    var tocDoneCount by mutableIntStateOf(0)
        private set
    var tocPendingCount by mutableIntStateOf(0)
        private set
    var tocItems by mutableStateOf<List<TocChapterItem>>(emptyList())
        private set
    var tocLoading by mutableStateOf(false)
        private set

    // Library
    var libraryFilter by mutableStateOf("all")
        private set
    var libraryQuery by mutableStateOf("")
        private set
    var libraryTotalCount by mutableIntStateOf(0)
        private set
    var libraryUnreadCount by mutableIntStateOf(0)
        private set
    var libraryIncompleteCount by mutableIntStateOf(0)
        private set
    var libraryOmnibusCount by mutableIntStateOf(0)
        private set
    var libraryItems by mutableStateOf<List<LibraryChapterItem>>(emptyList())
        private set
    var libraryLoading by mutableStateOf(false)
        private set

    // Reader
    var reader by mutableStateOf(ReaderChapterState())
        private set

    // Gallery
    var galleryArc by mutableIntStateOf(10)
        private set
    var galleryAvailableArcs by mutableStateOf((1..10).toList())
        private set
    var galleryItems by mutableStateOf<List<GalleryItem>>(emptyList())
        private set
    var galleryLoading by mutableStateOf(false)
        private set

    // Glossary
    var glossaryFilter by mutableStateOf("all")
        private set
    var glossaryQuery by mutableStateOf("")
        private set
    var glossaryTotal by mutableIntStateOf(0)
        private set
    var glossaryTotalAll by mutableIntStateOf(0)
        private set
    var glossaryCustomCount by mutableIntStateOf(0)
        private set
    var glossaryItems by mutableStateOf<List<GlossaryEntryItem>>(emptyList())
        private set
    var glossarySyncSummary by mutableStateOf("Otomatik tarama hazır")
        private set
    var glossaryLoading by mutableStateOf(false)
        private set
    var glossarySyncing by mutableStateOf(false)
        private set

    // Settings
    var settings by mutableStateOf(SettingsState())
        private set
    var checkingNewChapters by mutableStateOf(false)
        private set
    var checkingAppUpdate by mutableStateOf(false)
        private set

    fun showMessage(msg: String) {
        emitToast(msg)
    }

    private fun emitToast(msg: String) {
        if (msg.isNotBlank()) _toast.tryEmit(msg)
    }

    fun bootstrap() {
        viewModelScope.launch {
            val res = bridge.getBootstrapState()
            if (!res.optBoolean("ok", false)) {
                emitToast(res.optString("error", "Başlatma hatası"))
                return@launch
            }
            version = res.optString("version", "2.0.0")
            themeId = res.optString("ui_theme", "emilia")
            readerThemeId = res.optString("ui_reader_theme", "same")
            readerFontSize = res.optInt("ui_reader_font_size", 16)
            selectedSource = res.optString("selected_source", "syosetu")
            selectedArc = res.optInt("selected_arc", 10)
            apiKeyCount = res.optInt("api_key_count", 0)
            availableArcs = parseIntList(res.optJSONArray("available_arcs"), (1..10).toList())
            res.optJSONObject("resume")?.let { resume = parseResume(it) }
            res.optJSONObject("progress")?.let { progress = parseProgress(it) }
            logs = parseStringList(res.optJSONArray("logs"))
            if (rangeInput.isBlank()) {
                rangeInput = resume.chapterKey
            }
            refreshTocList()
            refreshLibrary()
            refreshGlossary()
        }
    }

    fun selectSource(source: String) {
        if (source == selectedSource) return
        selectedSource = source
        viewModelScope.launch {
            bridge.saveSetting("ui_selected_source", JSONObject.quote(source))
            val res = bridge.getResumeSummary(source)
            if (res.optBoolean("ok", false)) {
                availableArcs = parseIntList(res.optJSONArray("available_arcs"), (1..10).toList())
                res.optJSONObject("resume")?.let {
                    resume = parseResume(it)
                    if (selectedArc !in availableArcs && availableArcs.isNotEmpty()) {
                        selectedArc = availableArcs.last()
                    }
                    rangeInput = resume.chapterKey
                }
            }
            refreshTocList()
        }
    }

    fun selectArc(arc: Int) {
        selectedArc = arc
        viewModelScope.launch {
            bridge.saveSetting("ui_translate_arc", arc.toString())
            refreshTocList()
        }
    }

    fun startTranslation(source: String = selectedSource, arc: Int = selectedArc, range: String = rangeInput) {
        val cleanRange = range.trim().ifEmpty { resume.chapterKey }
        viewModelScope.launch {
            val res = bridge.startTranslation(source, arc, cleanRange) { event ->
                viewModelScope.launch(Dispatchers.Main) {
                    handleTranslationEvent(event)
                }
            }
            if (!res.optBoolean("ok", false)) {
                emitToast(res.optString("error", "Çeviri başlatılamadı"))
            } else {
                progress = progress.copy(
                    isRunning = true,
                    badge = "ÇEVRİLİYOR",
                    status = "Başlatılıyor: Arc $arc · Bölüm $cleanRange",
                )
            }
        }
    }

    private fun handleTranslationEvent(ev: JSONObject) {
        when (ev.optString("type")) {
            "status" -> progress = progress.copy(status = ev.optString("status", progress.status))
            "progress" -> progress = progress.copy(
                percent = ev.optInt("percent", progress.percent),
                detail = ev.optString("detail", progress.detail),
            )
            "log" -> {
                val msg = ev.optString("message")
                if (msg.isNotBlank()) {
                    logs = (logs + msg).takeLast(200)
                }
            }
            "finished" -> {
                ev.optJSONObject("progress")?.let { progress = parseProgress(it) }
                    ?: run { progress = progress.copy(isRunning = false) }
                refreshResume()
                refreshTocList()
                refreshLibrary()
            }
        }
    }

    fun cancelTranslation() {
        viewModelScope.launch {
            val res = bridge.cancelTranslation()
            if (res.optBoolean("ok", false)) {
                emitToast("Çeviri durduruluyor…")
            }
        }
    }

    private fun refreshResume() {
        viewModelScope.launch {
            val res = bridge.getResumeSummary(selectedSource)
            if (res.optBoolean("ok", false)) {
                res.optJSONObject("resume")?.let { resume = parseResume(it) }
            }
        }
    }

    // ---------------- TOC ----------------

    fun setTocFilterMode(mode: String) {
        tocFilter = mode
        refreshTocList()
    }

    fun setTocSearchQuery(q: String) {
        tocQuery = q
        refreshTocList()
    }

    fun refreshTocList() {
        viewModelScope.launch {
            tocLoading = true
            val res = bridge.getTocChapters(selectedSource, selectedArc, tocFilter, tocQuery)
            tocLoading = false
            if (!res.optBoolean("ok", false)) return@launch
            tocTotalCount = res.optInt("total_count", 0)
            tocDoneCount = res.optInt("done_count", 0)
            tocPendingCount = res.optInt("pending_count", 0)
            availableArcs = parseIntList(res.optJSONArray("available_arcs"), availableArcs)
            val arr = res.optJSONArray("items") ?: JSONArray()
            val list = ArrayList<TocChapterItem>(arr.length())
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                list.add(
                    TocChapterItem(
                        chapterKey = o.optString("chapter_key", ""),
                        chapterId = o.optString("chapter_id", ""),
                        title = o.optString("title", ""),
                        status = o.optString("status", "pending"),
                        progressPercent = o.optInt("progress_percent", 0),
                        isRead = o.optBoolean("is_read", false),
                    )
                )
            }
            tocItems = list
        }
    }

    fun fetchTocFromWeb() {
        viewModelScope.launch {
            tocLoading = true
            val res = bridge.refreshToc(selectedSource, selectedArc)
            tocLoading = false
            if (res.optBoolean("ok", false)) {
                emitToast("Bölüm listesi güncellendi (${res.optInt("fetched", 0)} bölüm)")
                refreshTocList()
            } else {
                emitToast(res.optString("error", "Bölüm listesi alınamadı"))
            }
        }
    }

    // ---------------- LIBRARY & READER ----------------

    fun setLibraryFilterMode(mode: String) {
        libraryFilter = mode
        refreshLibrary()
    }

    fun setLibrarySearchQuery(q: String) {
        libraryQuery = q
        refreshLibrary()
    }

    fun refreshLibrary() {
        viewModelScope.launch {
            libraryLoading = true
            val res = bridge.getLibraryEntries(libraryFilter, libraryQuery)
            libraryLoading = false
            if (!res.optBoolean("ok", false)) return@launch
            libraryTotalCount = res.optInt("total_count", 0)
            libraryUnreadCount = res.optInt("unread_count", 0)
            libraryIncompleteCount = res.optInt("incomplete_count", 0)
            libraryOmnibusCount = res.optInt("omnibus_count", 0)
            val arr = res.optJSONArray("items") ?: JSONArray()
            val list = ArrayList<LibraryChapterItem>(arr.length())
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                if (o.optString("kind") == "omnibus") {
                    list.add(
                        LibraryChapterItem(
                            chapterId = o.optString("epub_path"),
                            chapterKey = "OMN",
                            arcNumber = 0,
                            sourceType = "omnibus",
                            title = o.optString("name", "Omnibus"),
                            isComplete = true,
                            isRead = false,
                            readPercent = 0,
                            progressPercent = 100,
                            currentIndex = 0,
                            totalParagraphs = 0,
                            epubPath = o.optString("epub_path", ""),
                            isOmnibus = true,
                            sizeMb = o.optDouble("size_mb", 0.0),
                        )
                    )
                } else {
                    list.add(
                        LibraryChapterItem(
                            chapterId = o.optString("chapter_id", ""),
                            chapterKey = o.optString("chapter_key", ""),
                            arcNumber = o.optInt("arc_number", 0),
                            sourceType = o.optString("source_type", "syosetu"),
                            title = o.optString("title", ""),
                            isComplete = o.optBoolean("is_complete", false),
                            isRead = o.optBoolean("is_read", false),
                            readPercent = o.optInt("read_percent", 0),
                            progressPercent = o.optInt("progress_percent", 0),
                            currentIndex = o.optInt("current_index", 0),
                            totalParagraphs = o.optInt("total_paragraphs", 0),
                            epubPath = o.optString("epub_path", ""),
                        )
                    )
                }
            }
            libraryItems = list
        }
    }

    fun openReader(chapterId: String) {
        viewModelScope.launch {
            reader = reader.copy(isLoading = true, chapterId = chapterId)
            val res = bridge.getReaderChapter(chapterId)
            if (!res.optBoolean("ok", false)) {
                reader = reader.copy(isLoading = false)
                emitToast(res.optString("error", "Bölüm açılamadı"))
                return@launch
            }
            val blocksArr = res.optJSONArray("blocks") ?: JSONArray()
            val blocks = ArrayList<ReaderBlock>(blocksArr.length())
            for (i in 0 until blocksArr.length()) {
                val b = blocksArr.optJSONObject(i) ?: continue
                blocks.add(ReaderBlock(b.optString("kind", "text"), b.optString("text", "")))
            }
            reader = ReaderChapterState(
                chapterId = res.optString("chapter_id", chapterId),
                chapterKey = res.optString("chapter_key", ""),
                arcNumber = res.optInt("arc_number", 10),
                sourceType = res.optString("source_type", "syosetu"),
                title = res.optString("title", ""),
                isRead = res.optBoolean("is_read", false),
                savedBlockIndex = res.optInt("saved_block_index", 0),
                savedProgress = res.optDouble("saved_progress", 0.0).toFloat(),
                nextChapterId = res.optString("next_chapter_id", ""),
                epubPath = res.optString("epub_path", ""),
                blocks = blocks,
                isLoading = false,
            )
        }
    }

    fun toggleReadStatus(chapterId: String) {
        viewModelScope.launch {
            val res = bridge.toggleRead(chapterId)
            if (res.optBoolean("ok", false)) {
                val newVal = res.optBoolean("is_read", false)
                if (reader.chapterId == chapterId) {
                    reader = reader.copy(isRead = newVal)
                }
                refreshLibrary()
                refreshTocList()
            }
        }
    }

    fun saveReaderPosition(chapterId: String, blockIndex: Int, progress: Float) {
        viewModelScope.launch {
            bridge.saveReaderPosition(chapterId, blockIndex, progress.toDouble())
        }
    }

    fun adjustReaderFontSize(delta: Int) {
        val next = (readerFontSize + delta).coerceIn(13, 24)
        if (next == readerFontSize) return
        readerFontSize = next
        settings = settings.copy(uiReaderFontSize = next)
        viewModelScope.launch {
            bridge.saveSetting("ui_reader_font_size", next.toString())
        }
    }

    fun exportChapterEpub(chapterId: String, silent: Boolean = false, onReady: (String) -> Unit = {}) {
        viewModelScope.launch {
            val res = bridge.exportEpub(chapterId)
            if (res.optBoolean("ok", false)) {
                val path = res.optString("epub_path", "")
                if (!silent) emitToast("EPUB hazır")
                refreshLibrary()
                if (path.isNotBlank()) onReady(path)
            } else {
                emitToast(res.optString("error", "EPUB oluşturulamadı"))
            }
        }
    }

    fun buildArcOmnibus(source: String, arc: Int) {
        viewModelScope.launch {
            val res = bridge.buildOmnibus(source, arc)
            if (res.optBoolean("ok", false)) {
                emitToast("Arc $arc Omnibus oluşturuldu")
                refreshLibrary()
            } else {
                emitToast(res.optString("error", "Omnibus oluşturulamadı"))
            }
        }
    }

    fun deleteChapter(chapterId: String) {
        viewModelScope.launch {
            val res = bridge.deleteChapter(chapterId)
            if (res.optBoolean("ok", false)) {
                emitToast("Bölüm silindi")
                refreshLibrary()
                refreshTocList()
            } else {
                emitToast(res.optString("error", "Silinemedi"))
            }
        }
    }

    fun deleteOmnibus(epubPath: String) {
        viewModelScope.launch {
            val res = bridge.deleteOmnibus(epubPath)
            if (res.optBoolean("ok", false)) {
                emitToast("Omnibus silindi")
                refreshLibrary()
            } else {
                emitToast(res.optString("error", "Omnibus silinemedi"))
            }
        }
    }

    // ---------------- GALLERY ----------------

    fun loadGallery(arc: Int = galleryArc) {
        galleryArc = arc
        viewModelScope.launch {
            galleryLoading = true
            val res = bridge.getGalleryState(arc)
            galleryLoading = false
            if (!res.optBoolean("ok", false)) return@launch
            galleryAvailableArcs = parseIntList(res.optJSONArray("available_arcs"), galleryAvailableArcs)
            val arr = res.optJSONArray("items") ?: JSONArray()
            val list = ArrayList<GalleryItem>(arr.length())
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                list.add(
                    GalleryItem(
                        id = o.optString("id", "$i"),
                        volume = o.optString("volume", ""),
                        caption = o.optString("caption", ""),
                        thumbUrl = o.optString("thumb_url", ""),
                        fullUrl = o.optString("full_url", ""),
                        thumbPath = o.optString("thumb_path", ""),
                        fullPath = o.optString("full_path", ""),
                    )
                )
            }
            galleryItems = list
        }
    }

    fun refreshGalleryFromWeb() {
        viewModelScope.launch {
            galleryLoading = true
            val res = bridge.refreshGallery(galleryArc)
            galleryLoading = false
            if (res.optBoolean("ok", false)) {
                emitToast("Galeri güncellendi")
                loadGallery(galleryArc)
            } else {
                emitToast(res.optString("error", "Galeri yenilenemedi"))
            }
        }
    }

    // ---------------- GLOSSARY ----------------

    fun setGlossaryFilterMode(mode: String) {
        glossaryFilter = mode
        refreshGlossary()
    }

    fun setGlossarySearchQuery(q: String) {
        glossaryQuery = q
        refreshGlossary()
    }

    fun refreshGlossary() {
        viewModelScope.launch {
            glossaryLoading = true
            val res = bridge.getGlossaryEntries(glossaryFilter, glossaryQuery)
            val sync = bridge.getGlossarySyncStatus()
            glossaryLoading = false
            if (res.optBoolean("ok", false)) {
                glossaryTotal = res.optInt("total", 0)
                glossaryTotalAll = res.optInt("total_all", glossaryTotal)
                glossaryCustomCount = res.optInt("custom_count", 0)
                val arr = res.optJSONArray("items") ?: JSONArray()
                val list = ArrayList<GlossaryEntryItem>(arr.length())
                for (i in 0 until arr.length()) {
                    val o = arr.optJSONObject(i) ?: continue
                    list.add(
                        GlossaryEntryItem(
                            src = o.optString("src", ""),
                            tr = o.optString("tr", ""),
                            category = o.optString("category", ""),
                            isCustom = o.optBoolean("is_custom", false),
                        )
                    )
                }
                glossaryItems = list
            }
            if (sync.optBoolean("ok", false)) {
                val st = sync.optJSONObject("status")
                glossarySyncSummary = st?.optString("label")
                    ?.takeIf { it.isNotBlank() }
                    ?: "Otomatik tarama hazır"
            }
        }
    }

    fun upsertGlossaryTerm(src: String, tr: String) {
        viewModelScope.launch {
            val res = bridge.upsertGlossaryTerm(src, tr)
            if (res.optBoolean("ok", false)) {
                emitToast("Terim kaydedildi")
                refreshGlossary()
            } else {
                emitToast(res.optString("error", "Terim kaydedilemedi"))
            }
        }
    }

    fun deleteGlossaryTerm(src: String) {
        viewModelScope.launch {
            val res = bridge.deleteGlossaryTerm(src)
            if (res.optBoolean("ok", false)) {
                emitToast("Terim silindi")
                refreshGlossary()
            }
        }
    }

    fun syncGlossaryNow() {
        if (glossarySyncing) return
        viewModelScope.launch {
            glossarySyncing = true
            emitToast("Sözlük taranıyor…")
            val res = bridge.syncGlossaryNow(true)
            glossarySyncing = false
            if (res.optBoolean("ok", false)) {
                emitToast(res.optString("summary", "Sözlük taraması tamamlandı"))
                refreshGlossary()
            } else {
                emitToast(res.optString("error", "Tarama başarısız"))
            }
        }
    }

    // ---------------- SETTINGS ----------------

    fun loadSettings() {
        viewModelScope.launch {
            settings = settings.copy(isLoading = true)
            val res = bridge.getSettingsSnapshot()
            if (!res.optBoolean("ok", false)) {
                settings = settings.copy(isLoading = false)
                emitToast(res.optString("error", "Ayarlar okunamadı"))
                return@launch
            }
            applySettingsSnapshot(res)
        }
    }

    private fun applySettingsSnapshot(res: JSONObject) {
        val keysArr = res.optJSONArray("api_keys") ?: JSONArray()
        val keys = ArrayList<MaskedApiKey>(keysArr.length())
        for (i in 0 until keysArr.length()) {
            val o = keysArr.optJSONObject(i) ?: continue
            keys.add(
                MaskedApiKey(
                    index = o.optInt("index", i),
                    label = o.optString("label", "Anahtar #${i + 1}"),
                    requests = o.optInt("requests", 0),
                    dailyLimit = o.optInt("daily_limit", 250),
                    tokens = o.optInt("tokens", 0),
                )
            )
        }
        val optArr = res.optJSONArray("interval_options") ?: JSONArray()
        val opts = ArrayList<IntervalOption>(optArr.length())
        for (i in 0 until optArr.length()) {
            val o = optArr.optJSONObject(i) ?: continue
            opts.add(IntervalOption(o.optInt("hours", 0), o.optString("label", "")))
        }
        themeId = res.optString("ui_theme", themeId)
        readerThemeId = res.optString("ui_reader_theme", readerThemeId)
        readerFontSize = res.optInt("ui_reader_font_size", readerFontSize)
        apiKeyCount = keys.size
        settings = SettingsState(
            version = res.optString("version", version),
            uiTheme = themeId,
            uiReaderTheme = readerThemeId,
            uiReaderFontSize = readerFontSize,
            rpm = res.optInt("rpm", 12),
            updateCheckIntervalHours = res.optInt("update_check_interval_hours", 0),
            updateCheckIntervalLabel = res.optString("update_check_interval_label", "Kapalı"),
            intervalOptions = opts,
            apiKeys = keys,
            models = parseStringList(res.optJSONArray("models")),
            isLoading = false,
        )
    }

    fun setAppTheme(id: String) {
        themeId = id
        settings = settings.copy(uiTheme = id)
        viewModelScope.launch {
            bridge.saveSetting("ui_theme", JSONObject.quote(id))
        }
    }

    fun setReaderTheme(id: String) {
        readerThemeId = id
        settings = settings.copy(uiReaderTheme = id)
        viewModelScope.launch {
            bridge.saveSetting("ui_reader_theme", JSONObject.quote(id))
        }
    }

    fun setRpm(newRpm: Int) {
        val clamped = newRpm.coerceIn(1, 60)
        settings = settings.copy(rpm = clamped)
        viewModelScope.launch {
            bridge.saveSetting("rpm", clamped.toString())
        }
    }

    fun setUpdateIntervalHours(hours: Int, onScheduled: (Int) -> Unit = {}) {
        val label = settings.intervalOptions.firstOrNull { it.hours == hours }?.label
            ?: if (hours == 0) "Kapalı" else "$hours saatte bir"
        settings = settings.copy(
            updateCheckIntervalHours = hours,
            updateCheckIntervalLabel = label,
        )
        viewModelScope.launch {
            bridge.saveSetting("update_check_interval_hours", hours.toString())
            onScheduled(hours)
            emitToast("Kontrol aralığı: $label")
        }
    }

    fun addApiKey(key: String) {
        viewModelScope.launch {
            val res = bridge.addApiKey(key)
            if (res.optBoolean("ok", false)) {
                applySettingsSnapshot(res)
                emitToast("API anahtarı güvenli depoya kaydedildi")
            } else {
                emitToast(res.optString("error", "Anahtar eklenemedi"))
            }
        }
    }

    fun deleteApiKey(index: Int) {
        viewModelScope.launch {
            val res = bridge.deleteApiKey(index)
            if (res.optBoolean("ok", false)) {
                applySettingsSnapshot(res)
                emitToast("API anahtarı kaldırıldı")
            } else {
                emitToast(res.optString("error", "Anahtar silinemedi"))
            }
        }
    }

    fun moveModel(index: Int, delta: Int) {
        val list = settings.models.toMutableList()
        val target = index + delta
        if (index !in list.indices || target !in list.indices) return
        val item = list.removeAt(index)
        list.add(target, item)
        settings = settings.copy(models = list)
        viewModelScope.launch {
            bridge.saveModels(list)
        }
    }

    fun checkNewChaptersNow() {
        if (checkingNewChapters) return
        viewModelScope.launch {
            checkingNewChapters = true
            emitToast("Yeni bölümler kontrol ediliyor…")
            val res = bridge.checkNewChaptersNow()
            checkingNewChapters = false
            if (res.optBoolean("ok", false)) {
                emitToast(res.optString("summary", "Bölüm kontrolü tamamlandı"))
                refreshTocList()
            } else {
                emitToast(res.optString("error", "Kontrol başarısız"))
            }
        }
    }

    fun checkAppUpdateNow(onUpdateFound: (String, String) -> Unit = { _, _ -> }) {
        if (checkingAppUpdate) return
        viewModelScope.launch {
            checkingAppUpdate = true
            emitToast("Güncelleme kontrol ediliyor…")
            val res = bridge.checkAppUpdateNow(true)
            checkingAppUpdate = false
            if (!res.optBoolean("ok", false)) {
                emitToast(res.optString("error", "Güncelleme kontrol edilemedi"))
                return@launch
            }
            if (res.optBoolean("has_update", false)) {
                val latest = res.optString("latest_version", "")
                val url = res.optString("release_url", "")
                emitToast("Yeni sürüm mevcut: v$latest")
                if (url.isNotBlank()) onUpdateFound(latest, url)
            } else {
                emitToast("Uygulama güncel (v$version)")
            }
        }
    }

    // ---------------- HELPERS ----------------

    private fun parseIntList(arr: JSONArray?, fallback: List<Int>): List<Int> {
        if (arr == null || arr.length() == 0) return fallback
        return (0 until arr.length()).map { arr.optInt(it) }
    }

    private fun parseStringList(arr: JSONArray?): List<String> {
        if (arr == null) return emptyList()
        return (0 until arr.length()).mapNotNull { arr.optString(it).takeIf { s -> s.isNotBlank() } }
    }

    private fun parseResume(o: JSONObject) = ResumeInfo(
        source = o.optString("source", "syosetu"),
        arc = o.optInt("arc", 10),
        chapterKey = o.optString("chapter_key", "1"),
        hasHistory = o.optBoolean("has_history", false),
        lastCompletedArc = if (o.isNull("last_completed_arc")) null else o.optInt("last_completed_arc"),
        lastCompletedKey = if (o.isNull("last_completed_key")) null else o.optString("last_completed_key"),
        reason = o.optString("reason", ""),
    )

    private fun parseProgress(o: JSONObject) = TranslationProgressInfo(
        isRunning = o.optBoolean("is_running", false),
        status = o.optString("status", "Hazır"),
        badge = o.optString("badge", "HAZIR"),
        percent = o.optInt("percent", 0),
        detail = o.optString("detail", ""),
    )
}
