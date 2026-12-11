package org.emt.emttranslator.state

data class ResumeInfo(
    val source: String = "syosetu",
    val arc: Int = 10,
    val chapterKey: String = "1",
    val hasHistory: Boolean = false,
    val lastCompletedArc: Int? = null,
    val lastCompletedKey: String? = null,
    val reason: String = "",
)

data class TranslationProgressInfo(
    val isRunning: Boolean = false,
    val status: String = "Hazır",
    val badge: String = "HAZIR",
    val percent: Int = 0,
    val detail: String = "",
)

data class TocChapterItem(
    val chapterKey: String,
    val chapterId: String,
    val title: String,
    val status: String, // "completed", "partial", "pending"
    val progressPercent: Int,
    val isRead: Boolean,
)

data class LibraryChapterItem(
    val chapterId: String,
    val chapterKey: String,
    val arcNumber: Int,
    val sourceType: String,
    val title: String,
    val isComplete: Boolean,
    val isRead: Boolean,
    val readPercent: Int,
    val progressPercent: Int,
    val currentIndex: Int,
    val totalParagraphs: Int,
    val epubPath: String,
    val isOmnibus: Boolean = false,
    val sizeMb: Double = 0.0,
)

data class ReaderBlock(
    val kind: String, // "text" or "sep"
    val text: String,
)

data class ReaderChapterState(
    val chapterId: String = "",
    val chapterKey: String = "",
    val arcNumber: Int = 10,
    val sourceType: String = "syosetu",
    val title: String = "",
    val isRead: Boolean = false,
    val savedBlockIndex: Int = 0,
    val savedProgress: Float = 0f,
    val nextChapterId: String = "",
    val epubPath: String = "",
    val blocks: List<ReaderBlock> = emptyList(),
    val isLoading: Boolean = false,
)

data class GalleryItem(
    val id: String,
    val volume: String,
    val caption: String,
    val thumbUrl: String,
    val fullUrl: String,
    val thumbPath: String,
    val fullPath: String,
)

data class GlossaryEntryItem(
    val src: String,
    val tr: String,
    val category: String,
    val isCustom: Boolean,
)

data class MaskedApiKey(
    val index: Int,
    val label: String,
    val requests: Int,
    val dailyLimit: Int,
    val tokens: Int,
)

data class IntervalOption(
    val hours: Int,
    val label: String,
)

data class SettingsState(
    val version: String = "2.0.0",
    val uiTheme: String = "emilia",
    val uiReaderTheme: String = "same",
    val uiReaderFontSize: Int = 16,
    val rpm: Int = 12,
    val updateCheckIntervalHours: Int = 0,
    val updateCheckIntervalLabel: String = "Kapalı",
    val intervalOptions: List<IntervalOption> = emptyList(),
    val apiKeys: List<MaskedApiKey> = emptyList(),
    val models: List<String> = emptyList(),
    val isLoading: Boolean = false,
)
