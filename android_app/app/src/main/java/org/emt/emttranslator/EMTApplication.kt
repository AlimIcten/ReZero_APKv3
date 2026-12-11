package org.emt.emttranslator

import android.app.Application
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File

class EMTApplication : Application() {
    lateinit var dataRoot: File
        private set
    lateinit var seedRoot: File
        private set

    override fun onCreate() {
        super.onCreate()
        dataRoot = File(filesDir, "emt-data").apply { mkdirs() }
        seedRoot = File(cacheDir, "emt-seed").apply { mkdirs() }
        extractSeedAssets()
        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(this))
        }
    }

    private fun extractSeedAssets() {
        val seedFiles = try {
            assets.list("emt_seed") ?: emptyArray()
        } catch (_: Exception) {
            emptyArray()
        }
        for (name in seedFiles) {
            val outFile = File(seedRoot, name)
            try {
                assets.open("emt_seed/$name").use { input ->
                    outFile.outputStream().use { output ->
                        input.copyTo(output)
                    }
                }
            } catch (_: Exception) {
            }
        }
    }
}
