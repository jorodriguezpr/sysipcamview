// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.os.Bundle
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView

/**
 * Main activity. Tabs: Grid (all cameras), Single (one camera big), Events.
 * Mirrors the desktop main window minus tray/kiosk-shell specifics.
 */
class MainActivity : AppCompatActivity() {

    private lateinit var store: Store
    private lateinit var adapter: CameraAdapter
    private lateinit var recyclerView: RecyclerView
    private lateinit var addCameraButton: Button
    private lateinit var settingsButton: Button
    private lateinit var lockButton: Button
    private lateinit var importButton: Button
    private lateinit var alarmBanner: TextView

    /** Android 13+: notifications (motion alarm) need a runtime permission. */
    private val askNotify = registerForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.RequestPermission()
    ) { }

    /** Pick a .sipcv export from the desktop SysIPCamView (Files, Drive, e-mail attachment…). */
    private val pickExport = registerForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.OpenDocument()
    ) { uri -> if (uri != null) importCameras(uri) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 24, 24, 24)
        }
        val title = TextView(this).apply {
            text = getString(R.string.title_grid)
            textSize = 20f
            setTextColor(getColor(R.color.white))   // app background is dark
        }
        recyclerView = RecyclerView(this).apply {
            layoutManager = androidx.recyclerview.widget.GridLayoutManager(this@MainActivity, 2)
        }
        val buttons = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        addCameraButton = Button(this).apply { text = getString(R.string.action_add_camera) }
        settingsButton = Button(this).apply { text = getString(R.string.action_settings) }
        lockButton = Button(this)          // motion alarm on/off (lock mode is not built yet)
        importButton = Button(this).apply { text = getString(R.string.action_import) }
        // 4 buttons share the row equally (fits narrow phones)
        listOf(addCameraButton, importButton, settingsButton, lockButton).forEach {
            it.textSize = 12f
            it.isAllCaps = false
            buttons.addView(it, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        }
        alarmBanner = TextView(this).apply {
            setBackgroundColor(0xFFD32F2F.toInt())
            setTextColor(getColor(R.color.white))
            textSize = 16f
            setPadding(24, 20, 24, 20)
            gravity = android.view.Gravity.CENTER
            visibility = View.GONE
            setOnClickListener { AlarmPlayer.stopAll(); cancelAlarmNotification() }
        }
        root.addView(title)
        root.addView(alarmBanner)
        root.addView(recyclerView, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        root.addView(buttons)
        setContentView(root)
        padForSystemBars(root)

        store = Store(this)
        adapter = CameraAdapter(
            sessionFor = { cam ->
                SessionPool.get(this, cam) { s, active -> onMotion(s.camera, active) }
            },
            onSingle = { cam -> openCameraDialog(cam) },
            onLong = { cam -> openCameraMenu(cam) },
        )
        recyclerView.adapter = adapter

        addCameraButton.setOnClickListener { openCameraEditor(null) }
        settingsButton.setOnClickListener { startActivity(android.content.Intent(this, SettingsActivity::class.java)) }
        lockButton.setOnClickListener {
            store.alarmArmed = !store.alarmArmed
            if (!store.alarmArmed) { AlarmPlayer.stopAll(); cancelAlarmNotification() }
            showAlarmButton()
            Toast.makeText(this, getString(if (store.alarmArmed) R.string.alarm_armed_on else R.string.alarm_armed_off),
                Toast.LENGTH_SHORT).show()
        }
        showAlarmButton()
        if (android.os.Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            askNotify.launch(android.Manifest.permission.POST_NOTIFICATIONS)
        }
        importButton.setOnClickListener { pickExport.launch(arrayOf("*/*")) }
        onBackPressedDispatcher.addCallback(this, closeFullOnBack)

        // start foreground monitor so motion + alarm keep going in background
        try {
            MonitorService.start(this)
        } catch (e: Exception) {
            android.util.Log.w("MainActivity", "monitor service not started", e)
        }
    }

    override fun onStart() {
        super.onStart()
        AlarmPlayer.onChange = { ringing -> showAlarmBanner(ringing) }
        showAlarmBanner(AlarmPlayer.ringing())
        showCameras()
        if (store.cameras().isNotEmpty() && store.keepScreenOn) {
            window.addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        }
        openCameraFromIntent(intent)
    }

    override fun onNewIntent(intent: android.content.Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        openCameraFromIntent(intent)
    }

    /** Tap on a motion notification: show that camera full screen. */
    private fun openCameraFromIntent(i: android.content.Intent?) {
        val id = i?.getLongExtra("open_camera", -1L) ?: -1L
        if (id < 0) return
        i?.removeExtra("open_camera")
        val cam = store.cameras().firstOrNull { it.id == id && it.enabled } ?: return
        recyclerView.post { closeFullScreen(); openCameraDialog(cam) }
    }

    /** Motion started/ended on a camera (any thread): tile badge + alarm. */
    private fun onMotion(cam: Camera, active: Boolean) = runOnUiThread {
        adapter.setMotion(cam.id, active)
        if (active) {
            // settings may have changed since the session started: use the stored camera
            val fresh = store.cameras().firstOrNull { it.id == cam.id } ?: return@runOnUiThread
            SessionPool.motionAlert(this, fresh)
        }
    }

    private fun showAlarmButton() {
        lockButton.text = getString(if (store.alarmArmed) R.string.alarm_button_on else R.string.alarm_button_off)
    }

    private fun showAlarmBanner(ringing: Set<Long>) {
        if (ringing.isEmpty()) { alarmBanner.visibility = View.GONE; return }
        val names = store.cameras().filter { it.id in ringing }.joinToString { it.name }
        alarmBanner.text = getString(R.string.alarm_banner, names)
        alarmBanner.visibility = View.VISIBLE
    }

    private fun cancelAlarmNotification() =
        androidx.core.app.NotificationManagerCompat.from(this).cancel(MonitorService.ALARM_NOTIF_ID)

    override fun onStop() {
        // App in the background: close the RTSP streams (data + battery).
        // They reconnect in onStart.
        closeFullScreen()
        recyclerView.adapter = null
        SessionPool.releaseAll()
        AlarmPlayer.onChange = null
        super.onStop()
    }

    companion object {
        /**
         * Android 15 (targetSdk 35) draws apps edge-to-edge: without this the title sits
         * under the status bar and the buttons under the navigation bar.
         */
        fun padForSystemBars(view: View, base: Int = 24) {
            androidx.core.view.ViewCompat.setOnApplyWindowInsetsListener(view) { v, insets ->
                val bars = insets.getInsets(
                    androidx.core.view.WindowInsetsCompat.Type.systemBars() or
                        androidx.core.view.WindowInsetsCompat.Type.displayCutout()
                )
                v.setPadding(base + bars.left, base + bars.top, base + bars.right, base + bars.bottom)
                insets
            }
        }
    }

    private fun importCameras(uri: android.net.Uri) {
        try {
            val text = contentResolver.openInputStream(uri)?.use { it.readBytes().decodeToString() }
                ?: throw IllegalArgumentException("Cannot read the file")
            if (text.length > 1_000_000) throw IllegalArgumentException("File too large")
            val r = CameraImport.importJson(store, text.removePrefix("﻿"))
            SessionPool.releaseAll()          // reconnect every tile with the imported settings
            recyclerView.adapter = null
            showCameras()
            var msg = getString(R.string.import_done, r.added, r.updated)
            if (r.skipped.isNotEmpty()) msg += "\n" + getString(R.string.import_skipped, r.skipped.joinToString())
            androidx.appcompat.app.AlertDialog.Builder(this)
                .setTitle(R.string.action_import)
                .setMessage(msg + "\n\n" + getString(R.string.import_password_note))
                .setPositiveButton(android.R.string.ok, null)
                .show()
        } catch (e: Exception) {
            Toast.makeText(this, getString(R.string.import_failed, e.message ?: e.javaClass.simpleName), Toast.LENGTH_LONG).show()
        }
    }

    private fun showCameras() {
        val cams = store.cameras()
        // only enabled cameras keep a session (stream); disabled ones are closed here
        SessionPool.retain(cams.filter { it.enabled }.map { it.id }.toSet())
        if (recyclerView.adapter == null) recyclerView.adapter = adapter
        adapter.submit(cams)
    }

    /** Long-press on a tile: quick enable/disable, or edit. */
    private fun openCameraMenu(cam: Camera) {
        val toggle = getString(if (cam.enabled) R.string.action_disable_camera else R.string.action_enable_camera)
        val sound = getString(if (cam.audioEnabled) R.string.action_audio_off else R.string.action_audio_on)
        androidx.appcompat.app.AlertDialog.Builder(this)
            .setTitle(cam.name)
            .setItems(arrayOf(toggle, sound, getString(R.string.edit))) { _, which ->
                when (which) {
                    0 -> setCameraEnabled(cam, !cam.enabled)
                    1 -> {
                        store.setAudio(cam.id, !cam.audioEnabled)
                        SessionPool.release(cam.id)       // reconnect with / without the sound track
                        showCameras()
                        adapter.rebind(cam.id)
                    }
                    2 -> openCameraEditor(cam)
                }
            }
            .show()
    }

    private fun setCameraEnabled(cam: Camera, enabled: Boolean) {
        store.setEnabled(cam.id, enabled)
        SessionPool.release(cam.id)          // stop now (disable) or start fresh (enable)
        adapter.setMotion(cam.id, false)
        showCameras()
        adapter.rebind(cam.id)
    }

    // ---- full screen (double-tap a tile) ----------------------------------------------------

    private var fullScreen: android.widget.FrameLayout? = null
    private var fullSession: CameraSession? = null
    private var fullCameraId: Long = -1

    private val closeFullOnBack = object : androidx.activity.OnBackPressedCallback(false) {
        override fun handleOnBackPressed() = closeFullScreen()
    }

    /**
     * One camera over the whole screen on its MAIN (high-resolution) stream. The tile's own
     * sub-stream is stopped meanwhile so the camera only serves one client.
     * Double-tap or Back returns to the grid.
     */
    private fun openCameraDialog(cam: Camera) {
        if (fullScreen != null || !cam.enabled) return
        SessionPool.release(cam.id)                       // stop the tile stream
        adapter.fullScreenId = cam.id
        adapter.rebind(cam.id)

        val overlay = android.widget.FrameLayout(this).apply {
            setBackgroundColor(android.graphics.Color.BLACK)
            isClickable = true                            // grid underneath gets no touches
        }
        val playerView = androidx.media3.ui.PlayerView(this).apply {
            useController = false
            resizeMode = androidx.media3.ui.AspectRatioFrameLayout.RESIZE_MODE_FIT
            setShutterBackgroundColor(android.graphics.Color.BLACK)
        }
        overlay.addView(playerView, android.widget.FrameLayout.LayoutParams(-1, -1))
        val label = TextView(this).apply {
            text = cam.name
            setTextColor(android.graphics.Color.WHITE)
            setBackgroundColor(0x66000000)
            setPadding(16, 8, 16, 8)
        }
        overlay.addView(label, android.widget.FrameLayout.LayoutParams(-2, -2,
            android.view.Gravity.TOP or android.view.Gravity.START).apply { setMargins(24, 24, 0, 0) })
        val status = TextView(this).apply {
            setTextColor(android.graphics.Color.WHITE)
            gravity = android.view.Gravity.CENTER
            setPadding(32, 32, 32, 32)
        }
        overlay.addView(status, android.widget.FrameLayout.LayoutParams(-1, -2, android.view.Gravity.CENTER))
        val hint = TextView(this).apply {
            text = getString(R.string.fullscreen_hint)
            setTextColor(0xAAFFFFFF.toInt())
            textSize = 12f
        }
        overlay.addView(hint, android.widget.FrameLayout.LayoutParams(-2, -2,
            android.view.Gravity.BOTTOM or android.view.Gravity.CENTER_HORIZONTAL).apply { setMargins(0, 0, 0, 32) })
        // hint fades after 3 s
        hint.postDelayed({ hint.animate().alpha(0f).setDuration(600).start() }, 3000)

        // double-tap anywhere closes
        var lastTap = 0L
        overlay.setOnClickListener {
            val now = System.currentTimeMillis()
            if (now - lastTap < 350) closeFullScreen() else lastTap = now
        }
        playerView.setOnClickListener { overlay.performClick() }

        (findViewById<ViewGroup>(android.R.id.content)).addView(overlay, ViewGroup.LayoutParams(-1, -1))
        fullScreen = overlay
        fullCameraId = cam.id

        // full screen keeps motion detection + alarm for this camera
        val s = CameraSession(applicationContext, cam) { ss, active -> onMotion(ss.camera, active) }
        s.connect(preferSub = false)                      // main stream
        s.attach(playerView)
        s.onStatus = { text ->
            status.text = text ?: ""
            status.visibility = if (text == null) View.GONE else View.VISIBLE
        }
        fullSession = s

        androidx.core.view.WindowCompat.getInsetsController(window, window.decorView).apply {
            hide(androidx.core.view.WindowInsetsCompat.Type.systemBars())
            systemBarsBehavior = androidx.core.view.WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        }
        closeFullOnBack.isEnabled = true
    }

    private fun closeFullScreen() {
        val overlay = fullScreen ?: return
        fullSession?.release()
        fullSession = null
        (overlay.parent as? ViewGroup)?.removeView(overlay)
        fullScreen = null
        closeFullOnBack.isEnabled = false
        androidx.core.view.WindowCompat.getInsetsController(window, window.decorView)
            .show(androidx.core.view.WindowInsetsCompat.Type.systemBars())
        val id = fullCameraId
        fullCameraId = -1
        adapter.fullScreenId = -1
        adapter.setMotion(id, false)
        if (recyclerView.adapter != null) adapter.rebind(id)   // tile reconnects its sub-stream
    }

    private fun openCameraEditor(cam: Camera?) {
        val ctx = this
        val scroll = android.widget.ScrollView(ctx)
        val form = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 24, 24, 24)
        }
        val name = EditText(ctx).apply { hint = "Name"; setText(cam?.name ?: "") }
        val host = EditText(ctx).apply { hint = "Host / IP"; setText(cam?.host ?: "") }
        val rtspPort = EditText(ctx).apply { hint = "RTSP port"; setText(cam?.rtspPort?.toString() ?: "554") }
        val user = EditText(ctx).apply { hint = "Username"; setText(cam?.username ?: "") }
        val pass = EditText(ctx).apply { hint = "Password"; setText(cam?.password ?: "") }
        val main = EditText(ctx).apply { hint = "Main stream path"; setText(cam?.mainPath ?: "/h264") }
        val sub = EditText(ctx).apply { hint = "Sub stream path"; setText(cam?.subPath ?: "/h264_sub") }
        val enabledSwitch = Switch(ctx).apply {
            text = getString(R.string.camera_enabled)
            isChecked = cam?.enabled ?: true
        }
        form.addView(enabledSwitch)
        pass.inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD
        listOf(name, host, rtspPort, user, pass, main, sub).forEach { form.addView(it) }

        val audioSwitch = Switch(ctx).apply {
            text = getString(R.string.camera_audio)
            isChecked = cam?.audioEnabled ?: false
        }
        form.addView(audioSwitch)

        // ---- motion alarm ----
        form.addView(TextView(ctx).apply { text = getString(R.string.alarm_section); textSize = 16f; setPadding(0, 24, 0, 0) })
        val motionSwitch = Switch(ctx).apply {
            text = getString(R.string.motion_alarm_switch)
            isChecked = cam?.motionEnabled ?: true
        }
        form.addView(motionSwitch)
        val sensLabel = TextView(ctx)
        val sens = android.widget.SeekBar(ctx).apply {
            max = 9
            progress = (cam?.motionSensitivity ?: 5).coerceIn(1, 10) - 1
        }
        val showSens = { sensLabel.text = getString(R.string.motion_sensitivity, sens.progress + 1) }
        sens.setOnSeekBarChangeListener(object : android.widget.SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(b: android.widget.SeekBar?, v: Int, u: Boolean) = showSens()
            override fun onStartTrackingTouch(b: android.widget.SeekBar?) {}
            override fun onStopTrackingTouch(b: android.widget.SeekBar?) {}
        })
        showSens()
        form.addView(sensLabel); form.addView(sens)

        val sounds = AlarmPlayer.Builtin.values().map { it.label }
        val soundLabels = listOf(R.string.sound_alarm_clock, R.string.sound_siren, R.string.sound_triple_beep, R.string.sound_chime)
            .map { getString(it) }
        val soundSpin = android.widget.Spinner(ctx).apply {
            adapter = ArrayAdapter(ctx, android.R.layout.simple_spinner_dropdown_item, soundLabels)
            setSelection(sounds.indexOf(cam?.alarmSound ?: "siren").coerceAtLeast(0))
        }
        form.addView(TextView(ctx).apply { text = getString(R.string.alarm_sound) })
        form.addView(soundSpin)
        val volLabel = TextView(ctx)
        val vol = android.widget.SeekBar(ctx).apply { max = 100; progress = ((cam?.alarmVolume ?: 1f) * 100).toInt() }
        val showVol = { volLabel.text = getString(R.string.alarm_volume, vol.progress) }
        vol.setOnSeekBarChangeListener(object : android.widget.SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(b: android.widget.SeekBar?, v: Int, u: Boolean) = showVol()
            override fun onStartTrackingTouch(b: android.widget.SeekBar?) {}
            override fun onStopTrackingTouch(b: android.widget.SeekBar?) {}
        })
        showVol()
        form.addView(volLabel); form.addView(vol)
        val testId = -99L
        form.addView(Button(ctx).apply {
            text = getString(R.string.alarm_test)
            isAllCaps = false
            setOnClickListener {
                if (testId in AlarmPlayer.ringing()) AlarmPlayer.stop(testId)
                else AlarmPlayer.play(ctx, testId, sounds[soundSpin.selectedItemPosition], vol.progress / 100f, false, 0)
            }
        })
        val ringSecs = EditText(ctx).apply {
            hint = getString(R.string.alarm_length_hint)
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
            setText((cam?.alarmAutoStopSeconds ?: 60).toString())
        }
        form.addView(TextView(ctx).apply { text = getString(R.string.alarm_length) })
        form.addView(ringSecs)
        fun hhmm(m: Int) = if (m < 0) "" else "%02d:%02d".format(m / 60, m % 60)
        fun parseHhmm(t: String): Int {
            val m = Regex("^(\\d{1,2}):?(\\d{2})$").find(t.trim()) ?: return -1
            val h = m.groupValues[1].toInt(); val mi = m.groupValues[2].toInt()
            return if (h in 0..23 && mi in 0..59) h * 60 + mi else -1
        }
        form.addView(TextView(ctx).apply { text = getString(R.string.alarm_hours) })
        val hoursRow = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
        val fromT = EditText(ctx).apply { hint = "22:00"; setText(hhmm(cam?.alarmStartMinutes ?: -1)) }
        val toT = EditText(ctx).apply { hint = "07:00"; setText(hhmm(cam?.alarmEndMinutes ?: -1)) }
        hoursRow.addView(fromT, LinearLayout.LayoutParams(0, -2, 1f))
        hoursRow.addView(TextView(ctx).apply { text = "  –  " })
        hoursRow.addView(toT, LinearLayout.LayoutParams(0, -2, 1f))
        form.addView(hoursRow)

        androidx.appcompat.app.AlertDialog.Builder(ctx)
            .setTitle(if (cam == null) R.string.action_add_camera else R.string.edit)
            .setView(scroll.apply { addView(form) })
            .setPositiveButton(R.string.save) { d, _ ->
                val c = Camera(
                    id = cam?.id ?: store.nextId(),
                    name = name.text.toString().ifBlank { "Camera" },
                    host = host.text.toString(),
                    rtspPort = rtspPort.text.toString().toIntOrNull() ?: 554,
                    onvifPort = cam?.onvifPort ?: Defaults.ONVIF_PORT,   // keep imported port (e.g. 8899)
                    username = user.text.toString(),
                    password = pass.text.toString(),
                    mainPath = main.text.toString(),
                    subPath = sub.text.toString(),
                    motionEnabled = motionSwitch.isChecked,
                    motionSensitivity = sens.progress + 1,
                    alarmSound = sounds[soundSpin.selectedItemPosition],
                    alarmVolume = vol.progress / 100f,
                    alarmRepeat = true,         // rings until stopped or the length below
                    alarmAutoStopSeconds = ringSecs.text.toString().toIntOrNull()?.coerceIn(5, 3600) ?: 60,
                    alarmStartMinutes = parseHhmm(fromT.text.toString()).let { f ->
                        if (f >= 0 && parseHhmm(toT.text.toString()) >= 0) f else -1 },
                    alarmEndMinutes = parseHhmm(toT.text.toString()).let { t ->
                        if (t >= 0 && parseHhmm(fromT.text.toString()) >= 0) t else -1 },
                    autoRecord = cam?.autoRecord ?: true,
                    preBufferSeconds = cam?.preBufferSeconds ?: 5,
                    postRecordSeconds = cam?.postRecordSeconds ?: 20,
                    scheduleJson = cam?.scheduleJson ?: "",
                    enabled = enabledSwitch.isChecked,
                    audioEnabled = audioSwitch.isChecked,
                )
                AlarmPlayer.stop(testId)
                store.saveCamera(c)
                SessionPool.release(c.id)   // reconnect with the new settings
                showCameras()
                adapter.rebind(c.id)
                d.dismiss()
            }
            .setNegativeButton(R.string.cancel) { _, _ -> AlarmPlayer.stop(testId) }
            .show()
    }
}
