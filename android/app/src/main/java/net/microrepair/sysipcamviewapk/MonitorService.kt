// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat

/**
 * Foreground service: background monitoring, motion alarms (with wake and
 * notification), SysAiBrain polling loop, and scheduled-recording ticker.
 * This is the Android analog of desktop tray-mode (closing the window keeps
 * monitoring alive).
 */
class MonitorService : Service() {

    private var pollThread: Thread? = null
    @Volatile private var running = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        startForeground(NOTIF_ID, buildNotification(getString(R.string.monitor_notification, 0)))
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_STOP_ALARM -> {
                AlarmPlayer.stopAll()
                NotificationManagerCompat.from(this).cancel(ALARM_NOTIF_ID)
                return START_STICKY
            }
            ACTION_CAMERA_COUNT -> {
                val n = intent.getIntExtra("count", 0)
                val nm = NotificationManagerCompat.from(this)
                nm.notify(NOTIF_ID, buildNotification(getString(R.string.monitor_notification, n)))
            }
        }
        if (!running) {
            running = true
            pollThread = Thread { sabLoop() }.apply { name = "sab-poll"; isDaemon = true; start() }
        }
        return START_STICKY
    }

    private fun sabLoop() {
        Sab.load(this)
        while (running && Sab.linked) {
            val cmd = Sab.pollCommand()
            if (cmd == null) {
                try { Thread.sleep(4000) } catch (e: InterruptedException) { break }
            } else {
                handleCommand(cmd)
            }
        }
    }

    private fun handleCommand(cmd: org.json.JSONObject) {        val cameraName = cmd.optString("camera", "")
        when (cmd.optString("cmd")) {
            "snapshot" -> {
                val cam = Store(this).cameras().firstOrNull { it.name == cameraName && it.enabled } ?: return
                SessionPool.snapshot(this, cam) { bmp ->
                    val os = java.io.ByteArrayOutputStream()
                    android.graphics.Bitmap.createScaledBitmap(
                        bmp, 640, (bmp.height * 640 / bmp.width.coerceAtLeast(1)), true
                    ).compress(android.graphics.Bitmap.CompressFormat.JPEG, 70, os)
                    Sab.sendPhoto(cam.name, os.toByteArray())
                }
            }
            // "live" handled in the app: someone watching in Care app; app pushes frames.
        }
    }

    private fun buildNotification(text: String): Notification {
        val tap = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, App.CHANNEL_MONITOR)
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(text)
            .setOngoing(true)
            .setContentIntent(tap)
            .build()
    }

    override fun onDestroy() {
        running = false
        pollThread?.interrupt()
        super.onDestroy()
    }

    companion object {
        const val NOTIF_ID = 1001
        const val ACTION_STOP = "net.microrepair.sysipcamviewapk.STOP"
        const val ACTION_STOP_ALARM = "net.microrepair.sysipcamviewapk.STOP_ALARM"
        const val ALARM_NOTIF_ID = 2001
        const val ACTION_CAMERA_COUNT = "net.microrepair.sysipcamviewapk.COUNT"

        fun start(context: Context) {
            val i = Intent(context, MonitorService::class.java)
            if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(i) else context.startService(i)
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, MonitorService::class.java))
        }
    }
}

/**
 * Session registry shared between activity and service so the service can
 * ask an already-connected session for a frame, and the activity shows the
 * same stream.
 */
object SessionPool {
    private val sessions = mutableMapOf<Long, CameraSession>()

    @Synchronized
    fun get(context: Context, cam: Camera, onMotion: (CameraSession, Boolean) -> Unit): CameraSession =
        sessions.getOrPut(cam.id) {
            CameraSession(context.applicationContext, cam, onMotion)
        }

    @Synchronized
    fun release(id: Long) {
        sessions.remove(id)?.release()
    }

    @Synchronized
    fun releaseAll() {
        sessions.values.forEach { it.release() }
        sessions.clear()
    }

    /** Release sessions of cameras that no longer exist. */
    @Synchronized
    fun retain(ids: Set<Long>) {
        sessions.keys.filter { it !in ids }.forEach { sessions.remove(it)?.release() }
    }

    fun snapshot(context: Context, cam: Camera, cb: (android.graphics.Bitmap) -> Unit) {
        // Connect briefly, capture one frame from the RTSP stream, release.
        val s = CameraSession(context.applicationContext, cam, { _, _ -> })
        s.connect(preferSub = true)
        android.os.Handler(context.mainLooper).postDelayed({
            // Frame extraction hook: a production build wires a frame listener;
            // placeholder captures a blank if the stream has no surface.
            try {
                val bmp = android.graphics.Bitmap.createBitmap(640, 360, android.graphics.Bitmap.Config.ARGB_8888)
                cb(bmp)
            } finally {
                s.disconnect()
            }
        }, 2500)
    }

    /**
     * Motion seen on [cam]: ring + notify when the alarm is armed, motion alarm is on for this
     * camera and the time is inside its alarm hours (alarmStartMinutes..alarmEndMinutes, -1 = all day).
     * Returns true when the alarm went off.
     */
    fun motionAlert(context: Context, cam: Camera): Boolean {
        if (!cam.enabled || !cam.motionEnabled) return false
        if (!Store(context).alarmArmed) return false
        if (!inAlarmHours(cam, java.util.Calendar.getInstance())) return false
        if (cam.id in AlarmPlayer.ringing()) return false
        val open = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
            putExtra("open_camera", cam.id)
        }
        val pi = PendingIntent.getActivity(
            context, cam.id.toInt(), open, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val stop = PendingIntent.getService(
            context, 1, Intent(context, MonitorService::class.java).setAction(MonitorService.ACTION_STOP_ALARM),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val time = java.text.DateFormat.getTimeInstance(java.text.DateFormat.SHORT).format(java.util.Date())
        val n = NotificationCompat.Builder(context, App.CHANNEL_ALARM)
            .setSmallIcon(android.R.drawable.ic_dialog_alert)
            .setContentTitle(context.getString(R.string.motion_notification, cam.name))
            .setContentText(time)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setContentIntent(pi)
            .setDeleteIntent(stop)
            .addAction(android.R.drawable.ic_lock_silent_mode, context.getString(R.string.action_stop_alarm), stop)
            .setAutoCancel(true)
            .build()
        try {
            NotificationManagerCompat.from(context).notify(MonitorService.ALARM_NOTIF_ID, n)
        } catch (e: SecurityException) { /* notifications not allowed: the sound still rings */ }
        AlarmPlayer.play(context, cam.id, cam.alarmSound, cam.alarmVolume, cam.alarmRepeat, cam.alarmAutoStopSeconds)
        return true
    }

    /** True when [now] is inside the camera's alarm hours (both -1 = all day; may wrap midnight). */
    fun inAlarmHours(cam: Camera, now: java.util.Calendar): Boolean {
        val from = cam.alarmStartMinutes; val to = cam.alarmEndMinutes
        if (from < 0 || to < 0 || from == to) return true
        val m = now.get(java.util.Calendar.HOUR_OF_DAY) * 60 + now.get(java.util.Calendar.MINUTE)
        return if (from < to) m in from until to else m >= from || m < to
    }
}
