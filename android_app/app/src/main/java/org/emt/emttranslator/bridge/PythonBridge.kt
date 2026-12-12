package org.emt.emttranslator.bridge

import com.chaquo.python.PyObject
import com.chaquo.python.Python
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

class PythonBridge(
    private val dataRoot: File,
    private val seedRoot: File,
) {
    @Volatile
    private var bridgeObj: PyObject? = null

    private fun ensureBridge(): PyObject {
        bridgeObj?.let { return it }
        synchronized(this) {
            bridgeObj?.let { return it }
            val py = Python.getInstance()
            val mod = py.getModule("src.android_bridge")
            val inst = mod.callAttr("get_bridge", dataRoot.absolutePath, seedRoot.absolutePath)
            bridgeObj = inst
            return inst
        }
    }

    private suspend fun callJson(method: String, vararg args: Any?): JSONObject =
        withContext(Dispatchers.IO) {
            try {
                val raw = ensureBridge().callAttr(method, *args).toString()
                JSONObject(raw)
            } catch (e: Exception) {
                JSONObject().apply {
                    put("ok", false)
                    put("error", e.message ?: "Python köprüsü hatası")
                    put("code", "bridge_error")
                }
            }
        }

    suspend fun getBootstrapState(): JSONObject = callJson("get_bootstrap_state")
    suspend fun getResumeSummary(source: String): JSONObject = callJson("get_resume_summary", source)

    suspend fun startTranslation(
        source: String,
        arc: Int,
        rangeText: String,
        onEvent: (JSONObject) -> Unit,
    ): JSONObject = withContext(Dispatchers.IO) {
        try {
            val py = Python.getInstance()
            val builtins = py.builtins
            val cb = EventCallbackAdapter(onEvent)
            val raw = ensureBridge().callAttr("start_translation", source, arc, rangeText, cb).toString()
            JSONObject(raw)
        } catch (e: Exception) {
            JSONObject().apply {
                put("ok", false)
                put("error", e.message ?: "Çeviri başlatılamadı")
            }
        }
    }

    suspend fun cancelTranslation(): JSONObject = callJson("cancel_translation")
    suspend fun getTranslationProgress(): JSONObject = callJson("get_translation_progress")

    suspend fun getTocChapters(
        source: String,
        arc: Int,
        filterMode: String = "all",
        query: String = "",
    ): JSONObject = callJson("get_toc_chapters", source, arc, filterMode, query)

    suspend fun refreshToc(source: String, arc: Int): JSONObject = callJson("refresh_toc", source, arc)

    suspend fun getLibraryEntries(filterMode: String = "all", query: String = ""): JSONObject =
        callJson("get_library_entries", filterMode, query)

    suspend fun getReaderChapter(chapterId: String): JSONObject =
        callJson("get_reader_chapter", chapterId)

    suspend fun toggleRead(chapterId: String): JSONObject =
        callJson("toggle_read", chapterId)

    suspend fun saveReaderPosition(chapterId: String, blockIndex: Int, progress: Double): JSONObject =
        callJson("save_reader_position", chapterId, blockIndex, progress)

    suspend fun exportEpub(chapterId: String): JSONObject =
        callJson("export_epub", chapterId)

    suspend fun buildOmnibus(source: String, arc: Int): JSONObject =
        callJson("build_omnibus", source, arc)

    suspend fun deleteChapter(chapterId: String): JSONObject =
        callJson("delete_chapter", chapterId)

    suspend fun deleteOmnibus(epubPath: String): JSONObject =
        callJson("delete_omnibus", epubPath)

    suspend fun getGalleryState(arc: Int): JSONObject =
        callJson("get_gallery_state", arc)

    suspend fun refreshGallery(arc: Int): JSONObject =
        callJson("refresh_gallery", arc)

    suspend fun ensureGalleryImage(url: String, tier: String = "thumb"): JSONObject =
        callJson("ensure_gallery_image", url, tier)

    suspend fun getGlossaryEntries(
        filterMode: String = "all",
        query: String = "",
        limit: Int = 120,
        offset: Int = 0,
    ): JSONObject = callJson("get_glossary_entries", filterMode, query, limit, offset)

    suspend fun upsertGlossaryTerm(src: String, tr: String, category: String = "terms"): JSONObject =
        callJson("upsert_glossary_term", src, tr, category)

    suspend fun deleteGlossaryTerm(src: String): JSONObject =
        callJson("delete_glossary_term", src)

    suspend fun getGlossarySyncStatus(): JSONObject =
        callJson("get_glossary_sync_status")

    suspend fun syncGlossaryNow(force: Boolean = true): JSONObject =
        callJson("sync_glossary_now", force)

    suspend fun getSettingsSnapshot(): JSONObject =
        callJson("get_settings_snapshot")

    suspend fun saveSetting(key: String, valueJson: String): JSONObject =
        callJson("save_setting", key, valueJson)

    suspend fun addApiKey(key: String): JSONObject =
        callJson("add_api_key", key)

    suspend fun deleteApiKey(index: Int): JSONObject =
        callJson("delete_api_key", index)

    suspend fun saveModels(models: List<String>): JSONObject {
        val arr = JSONArray()
        models.forEach { arr.put(it) }
        return callJson("save_models", arr.toString())
    }

    suspend fun checkNewChaptersNow(): JSONObject =
        callJson("check_new_chapters_now")

    suspend fun checkAppUpdateNow(force: Boolean = true): JSONObject =
        callJson("check_app_update_now", force)
}

class EventCallbackAdapter(
    private val callback: (JSONObject) -> Unit,
) {
    @Suppress("unused")
    fun onEvent(jsonStr: String) {
        try {
            callback(JSONObject(jsonStr))
        } catch (_: Exception) {
        }
    }

    @Suppress("unused")
    operator fun invoke(jsonStr: String) = onEvent(jsonStr)
}
