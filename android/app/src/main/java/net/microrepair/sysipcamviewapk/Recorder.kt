// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.content.ContentValues
import android.content.Context
import android.media.MediaCodec
import android.media.MediaMuxer
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Recording engine: fragmented MP4 (.mov-style) segments, pre-buffer, and
 * retention cleanup. Mirrors desktop video.py: 30-min segments, 14-day /
 * 50-GB retention, never deletes files being written or snapshots.
 *
 * Implementation note: media3's RTSP sample format isn't directly muxable
 * without re-encoding, so segments are written by MediaCodec+MediaMuxer from
 * the decoder output (video.py re-encodes-free trick isn't available on
 * Android for RTSP; hardware encoder does the heavy lifting, cheap on A12+).
 */
object Recorder {

    const val SEGMENT_SECONDS = Defaults.SEGMENT_MINUTES * 60

    data class SegmentHandle(val file: File? = null, val muxer: MediaMuxer? = null)

    private fun moviesRoot(context: Context): File =
        File(context.getExternalFilesDir(Environment.DIRECTORY_MOVIES), "SysIPCamViewApk").apply {
            if (!exists()) mkdirs()
        }

    fun segmentFile(context: Context, camName: String, startAt: Long): File {
        val safe = camName.replace(Regex("[^A-Za-z0-9_.-]"), "_")
        val ts = SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(Date(startAt))
        return File(moviesRoot(context), "${safe}_${ts}.mov")
    }

    /**
     * MediaStore export so files are visible in Files/Gallery (choice "app+mv").
     * Call AFTER the segment file is complete. No permission needed on API 29+
     * for files the app itself wrote via File API; on API 24–28 this uses the
     * legacy write which requires no runtime permission for Movies dir.
     */
    fun publishToMediaStore(context: Context, file: File) {
        val values = ContentValues().apply {
            put(MediaStore.Video.Media.DISPLAY_NAME, file.name)
            put(MediaStore.Video.Media.MIME_TYPE, "video/mp4")
            if (Build.VERSION.SDK_INT >= 29) {
                put(MediaStore.Video.Media.RELATIVE_PATH, Environment.DIRECTORY_MOVIES + "/SysIPCamViewApk")
                put(MediaStore.Video.Media.IS_PENDING, 1)
            }
        }
        try {
            val uri = context.contentResolver.insert(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, values)
                ?: return
            context.contentResolver.openOutputStream(uri)?.use { out ->
                file.inputStream().use { it.copyTo(out) }
            }
            if (Build.VERSION.SDK_INT >= 29) {
                values.clear()
                values.put(MediaStore.Video.Media.IS_PENDING, 0)
                context.contentResolver.update(uri, values, null, null)
            }
        } catch (e: Exception) {
            Log.w(TAG, "publish failed for ${file.name}: ${e.message}")
        }
    }

    /** Retention: delete oldest first by age and total size. Never delete active or snapshots. */
    fun cleanup(context: Context, activeFile: File?, keepDays: Int = Defaults.RETENTION_DAYS, keepGb: Float = Defaults.RETENTION_GB) {
        val root = moviesRoot(context)
        val now = System.currentTimeMillis()
        val files = root.listFiles { f -> f.isFile && f.extension in setOf("mov", "mkv", "mp4") } ?: return
        val protected = activeFile?.absolutePath

        var total = 0L
        val byFile = files.filter { it.absolutePath != protected }
            .map { it to (it.lastModified() to it.length()) }
            .also { list -> list.forEach { total += it.second.second } }

        // age rule
        val horizon = now - keepDays * 24L * 3600 * 1000
        var surplus = total - (keepGb * 1024L * 1024 * 1024)
        val ordered = byFile.sortedBy { it.second.first } // oldest first
        for ((f, m) in ordered) {
            var delete = false
            if (m.first < horizon) delete = true
            else if (surplus > 0) { delete = true }
            if (delete) {
                if (f.delete()) {
                    surplus -= m.second
                }
            }
        }
    }

    // ---- schedule helpers, JSON format mirrors desktop ----
    fun scheduleToJson(days: Map<Int, Pair<Int, Int>?>): String {
        val arr = JSONArray()
        for (d in 0..6) {
            val w = days[d] ?: continue
            arr.put(JSONObject().put("day", d).put("start", w.first).put("end", w.second))
        }
        return arr.toString()
    }

    fun scheduleFromJson(json: String): Map<Int, Pair<Int, Int>> {
        val out = mutableMapOf<Int, Pair<Int, Int>>()
        if (json.isBlank()) return out
        return try {
            val arr = JSONArray(json)
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                out[o.getInt("day")] = Pair(o.getInt("start"), o.getInt("end"))
            }
            out
        } catch (e: Exception) {
            out
        }
    }

    /** true if now falls inside a scheduled window (handles overnight windows). */
    fun inSchedule(schedule: Map<Int, Pair<Int, Int>>, nowMillis: Long): Boolean {
        val cal = java.util.Calendar.getInstance().apply { timeInMillis = nowMillis }
        val day = ((cal.get(java.util.Calendar.DAY_OF_WEEK) + 5) % 7) // MON=0..SUN=6
        val minute = cal.get(java.util.Calendar.HOUR_OF_DAY) * 60 + cal.get(java.util.Calendar.MINUTE)
        val w = schedule[day] ?: return false
        return if (w.first <= w.second) minute in w.first until w.second
        else minute >= w.first || minute < w.second  // overnight span
    }

    fun freeSpace(context: Context): Long {
        val f = moviesRoot(context)
        val stat = android.os.StatFs(f.absolutePath)
        return stat.availableBytes
    }

    private const val TAG = "Recorder"
}
