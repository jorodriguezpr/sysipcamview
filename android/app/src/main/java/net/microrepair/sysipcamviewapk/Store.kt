// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.content.Context
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

/**
 * Camera/settings model + encrypted storage.
 *
 * Mirrors the desktop config.json: per camera — name, host, port, stream paths,
 * credentials, motion settings, alarm settings. Credential material is stored via
 * EncryptedSharedPreferences (AES-256 GCM master key in Android Keystore — the
 * Android analog of Windows DPAPI on the desktop version).
 */
data class Camera(
    val id: Long,
    var name: String,
    var host: String,
    var rtspPort: Int,
    var onvifPort: Int,
    var username: String,
    var password: String,
    var mainPath: String,
    var subPath: String,
    var motionEnabled: Boolean,
    var motionSensitivity: Int,      // 1-10, 10 = most sensitive
    var alarmSound: String,          // "alarm_clock" | "siren" | "triple_beep" | "chime" | custom uri
    var alarmVolume: Float,          // 0.0 - 1.0
    var alarmRepeat: Boolean,
    var alarmAutoStopSeconds: Int,
    var alarmStartMinutes: Int,      // quiet window start, -1 = all-day (e.g. 22:00)
    var alarmEndMinutes: Int,        // quiet window end (e.g. 7*60)
    var autoRecord: Boolean,
    var preBufferSeconds: Int,       // default 5
    var postRecordSeconds: Int,      // default 20
    var scheduleJson: String,        // per-day window schedule, see ScheduleStore
    var enabled: Boolean = true,     // false = never connects (no stream, no motion, no data use)
    var audioEnabled: Boolean = false, // play the camera's microphone sound
) {
    fun rtspUrl(preferSub: Boolean): String = buildUrl(preferSub, withPassword = true)

    /** Same URL with the password hidden, for logs. */
    fun safeUrl(preferSub: Boolean): String = buildUrl(preferSub, withPassword = false)

    /** Camera host without scheme, path or port, as typed by the user. */
    fun cleanHost(): String {
        var h = host.trim()
            .removePrefix("rtsp://").removePrefix("http://").removePrefix("https://")
            .substringBefore('/')
        if (h.count { it == ':' } == 1) h = h.substringBefore(':')
        return h
    }

    /** URL pointing at a local relay (RtspFixProxy) instead of the camera. */
    fun rtspUrlVia(relayHost: String, relayPort: Int, preferSub: Boolean): String =
        buildUrl(preferSub, withPassword = true, hostPort = "$relayHost:$relayPort")

    private fun buildUrl(preferSub: Boolean, withPassword: Boolean, hostPort: String? = null): String = buildString {
        append("rtsp://")
        val user = username.trim()
        if (user.isNotEmpty()) {
            // escape user/password: '@', ':', '#', '/', '?' or '%' in them would break the URL
            append(android.net.Uri.encode(user))
            if (password.isNotEmpty()) {
                append(':').append(if (withPassword) android.net.Uri.encode(password) else "***")
            }
            append('@')
        }
        // the user may type "192.168.1.20:554" or "rtsp://…" in the host field
        append(hostPort ?: "${cleanHost()}:$rtspPort")
        val path = (if (preferSub && subPath.isNotBlank()) subPath else mainPath).trim()
        if (path.isNotEmpty() && !path.startsWith("/")) append('/')
        append(path)
    }
}

object Defaults {
    const val MAIN_PATH = "/h264"
    const val SUB_PATH = "/h264_sub"
    const val RTSP_PORT = 554
    const val ONVIF_PORT = 80
    const val PRE_BUFFER = 5
    const val POST_RECORD = 20
    const val SEGMENT_MINUTES = 30
    const val RETENTION_DAYS = 14
    const val RETENTION_GB = 50f
}

class Store(private val context: Context) {

    private val prefs by lazy {
        val masterKey = MasterKey.Builder(context)
            .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
            .build()
        EncryptedSharedPreferences.create(
            context,
            "sysipcamviewapk_config",
            masterKey,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
        )
    }

    fun saveCamera(c: Camera) {
        val key = "cam_${c.id}"
        prefs.edit()
            .putString("$key.name", c.name)
            .putString("$key.host", c.host)
            .putInt("$key.rtspPort", c.rtspPort)
            .putInt("$key.onvifPort", c.onvifPort)
            .putString("$key.user", c.username)
            .putString("$key.pass", c.password)
            .putString("$key.main", c.mainPath)
            .putString("$key.sub", c.subPath)
            .putBoolean("$key.motion", c.motionEnabled)
            .putInt("$key.sens", c.motionSensitivity)
            .putString("$key.alarmSound", c.alarmSound)
            .putFloat("$key.alarmVol", c.alarmVolume)
            .putBoolean("$key.alarmRepeat", c.alarmRepeat)
            .putInt("$key.alarmStop", c.alarmAutoStopSeconds)
            .putInt("$key.alarmStart", c.alarmStartMinutes)
            .putInt("$key.alarmEnd", c.alarmEndMinutes)
            .putBoolean("$key.autoRec", c.autoRecord)
            .putInt("$key.preBuf", c.preBufferSeconds)
            .putInt("$key.postRec", c.postRecordSeconds)
            .putString("$key.schedule", c.scheduleJson)
            .putBoolean("$key.enabled", c.enabled)
            .putBoolean("$key.audio", c.audioEnabled)
            .putStringSet(
                "cam_ids",
                prefs.getStringSet("cam_ids", emptySet()).orEmpty().toSet() + c.id.toString()
            )
            .apply()
    }

    fun deleteCamera(id: Long) {
        val key = "cam_$id"
        val ids = prefs.getStringSet("cam_ids", emptySet()).orEmpty().toMutableSet()
        ids.remove(id.toString())
        prefs.edit()
            .putStringSet("cam_ids", ids)
            .remove("$key.name").remove("$key.host").remove("$key.rtspPort")
            .remove("$key.onvifPort").remove("$key.user").remove("$key.pass")
            .remove("$key.main").remove("$key.sub").remove("$key.motion")
            .remove("$key.sens").remove("$key.alarmSound").remove("$key.alarmVol")
            .remove("$key.alarmRepeat").remove("$key.alarmStop").remove("$key.alarmStart")
            .remove("$key.alarmEnd").remove("$key.autoRec").remove("$key.preBuf")
            .remove("$key.postRec").remove("$key.schedule").remove("$key.enabled").remove("$key.audio")
            .apply()
    }

    fun cameras(): List<Camera> {
        val ids = prefs.getStringSet("cam_ids", emptySet()).orEmpty()
        return ids.mapNotNull { camIdStr ->
            val key = "cam_$camIdStr"
            val name = prefs.getString("$key.name", null) ?: return@mapNotNull null
            Camera(
                id = camIdStr.toLong(),
                name = name,
                host = prefs.getString("$key.host", "") ?: "",
                rtspPort = prefs.getInt("$key.rtspPort", Defaults.RTSP_PORT),
                onvifPort = prefs.getInt("$key.onvifPort", Defaults.ONVIF_PORT),
                username = prefs.getString("$key.user", "") ?: "",
                password = prefs.getString("$key.pass", "") ?: "",
                mainPath = prefs.getString("$key.main", Defaults.MAIN_PATH) ?: Defaults.MAIN_PATH,
                subPath = prefs.getString("$key.sub", Defaults.SUB_PATH) ?: Defaults.SUB_PATH,
                motionEnabled = prefs.getBoolean("$key.motion", true),
                motionSensitivity = prefs.getInt("$key.sens", 5),
                alarmSound = prefs.getString("$key.alarmSound", "siren") ?: "siren",
                alarmVolume = prefs.getFloat("$key.alarmVol", 1.0f),
                alarmRepeat = prefs.getBoolean("$key.alarmRepeat", false),
                alarmAutoStopSeconds = prefs.getInt("$key.alarmStop", 60),
                alarmStartMinutes = prefs.getInt("$key.alarmStart", -1),
                alarmEndMinutes = prefs.getInt("$key.alarmEnd", -1),
                autoRecord = prefs.getBoolean("$key.autoRec", true),
                preBufferSeconds = prefs.getInt("$key.preBuf", Defaults.PRE_BUFFER),
                postRecordSeconds = prefs.getInt("$key.postRec", Defaults.POST_RECORD),
                scheduleJson = prefs.getString("$key.schedule", "") ?: "",
                enabled = prefs.getBoolean("$key.enabled", true),   // cameras saved before this setting: enabled
                audioEnabled = prefs.getBoolean("$key.audio", false),
            )
        }.sortedBy { it.id }
    }

    /** Turn one camera on/off without touching its other settings. */
    fun setEnabled(id: Long, enabled: Boolean) {
        prefs.edit().putBoolean("cam_$id.enabled", enabled).apply()
    }

    /** Sound on/off for one camera without touching its other settings. */
    fun setAudio(id: Long, on: Boolean) {
        prefs.edit().putBoolean("cam_$id.audio", on).apply()
    }

    fun nextId(): Long = prefs.getLong("next_cam_id", 1L).also {
        prefs.edit().putLong("next_cam_id", it + 1).apply()
    }

    var kioskEnabled: Boolean
        get() = prefs.getBoolean("kiosk_enabled", false)
        set(v) = prefs.edit().putBoolean("kiosk_enabled", v).apply()

    var kioskPinHash: String?
        get() = prefs.getString("kiosk_pin_hash", null)
        set(v) = prefs.edit().putString("kiosk_pin_hash", v).apply()


    /** Motion alarm armed (sound + notification on motion, per camera "Motion alarm"). */
    var alarmArmed: Boolean
        get() = prefs.getBoolean("alarm_armed", true)
        set(v) = prefs.edit().putBoolean("alarm_armed", v).apply()

    var keepScreenOn: Boolean
        get() = prefs.getBoolean("keep_screen_on", true)
        set(v) = prefs.edit().putBoolean("keep_screen_on", v).apply()
}
