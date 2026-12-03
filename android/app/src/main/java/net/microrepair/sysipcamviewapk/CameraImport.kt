// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.net.Uri
import org.json.JSONObject

/**
 * Import of the desktop SysIPCamView export (.sipcv, format "sysipcamview-cameras").
 * The desktop export holds no passwords: an imported camera keeps the password
 * already saved on the phone for the same host, otherwise it stays empty
 * (long-press the tile to add it if the camera needs one).
 */
object CameraImport {

    data class Result(val added: Int, val updated: Int, val skipped: List<String>)

    fun importJson(store: Store, text: String): Result {
        val root = JSONObject(text)
        require(root.optString("format") == "sysipcamview-cameras") {
            "Not a SysIPCamView camera export"
        }
        val list = root.optJSONArray("cameras") ?: return Result(0, 0, emptyList())
        val existing = store.cameras()
        var added = 0
        var updated = 0
        val skipped = mutableListOf<String>()

        for (i in 0 until list.length()) {
            val o = list.getJSONObject(i)
            val name = o.optString("name").ifBlank { "Camera ${i + 1}" }
            val host = o.optString("host").trim()
            val streams = o.optJSONArray("streams")
            val uris = (0 until (streams?.length() ?: 0))
                .mapNotNull { streams!!.optJSONObject(it)?.optString("uri")?.takeIf { u -> u.isNotBlank() } }
            if (host.isEmpty() || uris.isEmpty()) {
                skipped += name
                continue
            }
            val mainIdx = o.optInt("stream_index", 0).coerceIn(0, uris.size - 1)
            val main = Uri.parse(uris[mainIdx])
            // sub stream = the other profile (desktop lists main first, then the small one)
            val sub = uris.indices.firstOrNull { it != mainIdx }?.let { Uri.parse(uris[it]) }

            val old = existing.firstOrNull { it.host.equals(host, ignoreCase = true) }
            val motionOn = o.optBoolean("monitor", true) && o.optString("motion_source", "both") != "off"
            val hoursOnly = o.optBoolean("alarm_hours_only", false)

            val cam = Camera(
                id = old?.id ?: store.nextId(),
                name = name,
                host = host,
                rtspPort = main.port.takeIf { it > 0 } ?: Defaults.RTSP_PORT,
                onvifPort = o.optInt("onvif_port", Defaults.ONVIF_PORT),
                username = o.optString("user", old?.username ?: ""),
                // desktop export: no password (keep the phone's); setup file: has it
                password = o.optString("password", "").ifEmpty { old?.password ?: "" },
                mainPath = pathOf(main),
                subPath = sub?.let { pathOf(it) } ?: "",
                motionEnabled = motionOn,
                motionSensitivity = o.optInt("motion_sensitivity", 5).coerceIn(1, 10),
                alarmSound = o.optString("alarm_sound", "siren").ifBlank { "siren" },
                alarmVolume = (o.optInt("alarm_volume", 100) / 100f).coerceIn(0f, 1f),
                alarmRepeat = o.optBoolean("alarm_repeat", false),
                alarmAutoStopSeconds = o.optInt("alarm_max_minutes", 1).coerceAtLeast(1) * 60,
                alarmStartMinutes = if (hoursOnly) minutes(o.optString("alarm_from")) else -1,
                alarmEndMinutes = if (hoursOnly) minutes(o.optString("alarm_to")) else -1,
                autoRecord = o.optBoolean("motion_record", false),
                preBufferSeconds = old?.preBufferSeconds ?: Defaults.PRE_BUFFER,
                postRecordSeconds = old?.postRecordSeconds ?: Defaults.POST_RECORD,
                scheduleJson = old?.scheduleJson ?: "",
                enabled = old?.enabled ?: true,     // re-import keeps the phone's on/off choice
                audioEnabled = old?.audioEnabled ?: false,
            )
            store.saveCamera(cam)
            if (old == null) added++ else updated++
        }
        return Result(added, updated, skipped)
    }


    /** "/live/ch0" or "/cam/realmonitor?channel=1&subtype=0" (path + query, as sent to the camera). */
    private fun pathOf(u: Uri): String {
        val p = u.encodedPath.orEmpty().ifEmpty { "/" }
        return if (u.encodedQuery.isNullOrEmpty()) p else "$p?${u.encodedQuery}"
    }

    /** "22:00" -> 1320, invalid -> -1. */
    private fun minutes(hhmm: String): Int {
        val parts = hhmm.split(":")
        val h = parts.getOrNull(0)?.toIntOrNull() ?: return -1
        val m = parts.getOrNull(1)?.toIntOrNull() ?: 0
        return if (h in 0..23 && m in 0..59) h * 60 + m else -1
    }
}
