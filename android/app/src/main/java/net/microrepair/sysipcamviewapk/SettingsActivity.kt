// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.os.Bundle
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity

/**
 * Settings: general (keep awake, autostart), motion alarm, network note, SysAiBrain link, About.
 */
class SettingsActivity : AppCompatActivity() {

    private fun section(form: LinearLayout, title: String) =
        form.addView(TextView(this).apply { textSize = 18f; text = title; setPadding(0, 32, 0, 8) })

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val store = Store(this)
        val prefs = getSharedPreferences("app_prefs", MODE_PRIVATE)

        val scroll = android.widget.ScrollView(this)
        val form = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 24, 24, 24)
        }

        form.addView(TextView(this).apply { textSize = 18f; text = "General" })
        form.addView(Switch(this).apply {
            text = "Keep screen on while monitoring"
            isChecked = store.keepScreenOn
            setOnCheckedChangeListener { _, v -> store.keepScreenOn = v }
        })
        form.addView(Switch(this).apply {
            text = "Start with device (after boot)"
            isChecked = prefs.getBoolean("autostart", false)
            setOnCheckedChangeListener { _, v -> prefs.edit().putBoolean("autostart", v).apply() }
        })

        // --- motion alarm ------------------------------------------------------------------
        section(form, getString(R.string.alarm_section))
        form.addView(Switch(this).apply {
            text = getString(R.string.alarm_armed_switch)
            isChecked = store.alarmArmed
            setOnCheckedChangeListener { _, v ->
                store.alarmArmed = v
                if (!v) AlarmPlayer.stopAll()
            }
        })
        form.addView(TextView(this).apply { text = getString(R.string.alarm_settings_note) })

        // --- network -------------------------------------------------------------------
        section(form, getString(R.string.network_title))
        form.addView(TextView(this).apply { text = getString(R.string.network_local_only) })

        // --- SysAiBrain --------------------------------------------------------------------
        section(form, "SysAiBrain")
        val sabCode = EditText(this).apply { hint = "One-time link code (10 min)" }
        form.addView(sabCode)
        form.addView(Button(this).apply {
            text = "Link"
            setOnClickListener {
                if (Sab.pair(sabCode.text.toString().trim())) {
                    Sab.save(this@SettingsActivity)
                    Toast.makeText(this@SettingsActivity, "Linked with SysAiBrain", Toast.LENGTH_SHORT).show()
                } else {
                    Toast.makeText(this@SettingsActivity, "Link failed", Toast.LENGTH_SHORT).show()
                }
            }
        })

        // --- About -------------------------------------------------------------------------
        section(form, getString(R.string.about_title))
        val version = try {
            packageManager.getPackageInfo(packageName, 0).versionName ?: ""
        } catch (_: Exception) { "" }
        form.addView(TextView(this).apply {
            text = getString(R.string.about_text, version)
            setTextIsSelectable(true)
            android.text.util.Linkify.addLinks(this,
                android.text.util.Linkify.WEB_URLS or android.text.util.Linkify.EMAIL_ADDRESSES)
        })

        setContentView(scroll.apply { addView(form) })
        MainActivity.padForSystemBars(scroll, base = 0)   // form already has its own padding
    }
}
