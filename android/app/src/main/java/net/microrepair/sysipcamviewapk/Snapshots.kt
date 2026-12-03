// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Environment
import androidx.core.content.FileProvider
import java.io.File
import java.io.FileOutputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Snapshot writer. Saves full-resolution stills, mirrors desktop Pictures\SysIPCamView. */
object Snapshots {

    fun picturesRoot(context: Context): File =
        File(context.getExternalFilesDir(Environment.DIRECTORY_PICTURES), "SysIPCamViewApk").apply {
            if (!exists()) mkdirs()
        }

    fun write(context: Context, camName: String, bitmap: Bitmap): File? {
        val safe = camName.replace(Regex("[^A-Za-z0-9_.-]"), "_")
        val ts = SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(Date())
        val f = File(picturesRoot(context), "${safe}_${ts}.jpg")
        return try {
            FileOutputStream(f).use { bitmap.compress(Bitmap.CompressFormat.JPEG, 92, it) }
            f
        } catch (e: Exception) {
            null
        }
    }

    fun publishToMediaStore(context: Context, file: File) {
        val values = android.content.ContentValues().apply {
            put(android.provider.MediaStore.Images.Media.DISPLAY_NAME, file.name)
            put(android.provider.MediaStore.Images.Media.MIME_TYPE, "image/jpeg")
            if (android.os.Build.VERSION.SDK_INT >= 29) {
                put(
                    android.provider.MediaStore.Images.Media.RELATIVE_PATH,
                    Environment.DIRECTORY_PICTURES + "/SysIPCamViewApk"
                )
                put(android.provider.MediaStore.Images.Media.IS_PENDING, 1)
            }
        }
        try {
            val uri = context.contentResolver.insert(android.provider.MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values) ?: return
            context.contentResolver.openOutputStream(uri)?.use { out ->
                file.inputStream().use { it.copyTo(out) }
            }
            if (android.os.Build.VERSION.SDK_INT >= 29) {
                values.clear()
                values.put(android.provider.MediaStore.Images.Media.IS_PENDING, 0)
                context.contentResolver.update(uri, values, null, null)
            }
        } catch (e: Exception) { /* non-fatal */ }
    }

    /** Share sheet helper (replaces desktop "open the file"). */
    fun share(context: Context, file: File) {
        try {
            val uri: Uri = FileProvider.getUriForFile(
                context, context.packageName + ".fileprovider", file
            )
            val i = android.content.Intent(android.content.Intent.ACTION_SEND).apply {
                type = if (file.extension == "jpg") "image/jpeg" else "video/mp4"
                putExtra(android.content.Intent.EXTRA_STREAM, uri)
                addFlags(android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            context.startActivity(android.content.Intent.createChooser(i, file.name))
        } catch (e: Exception) { /* non-fatal */ }
    }
}
