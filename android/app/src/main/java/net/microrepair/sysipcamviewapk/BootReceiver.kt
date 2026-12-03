// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** Restarts monitoring at boot when "start with device" is enabled (desktop: Start with Windows). */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED) {
            val prefs = context.getSharedPreferences("app_prefs", Context.MODE_PRIVATE)
            val autoStart = prefs.getBoolean("autostart", false)
            if (autoStart && Store(context).cameras().isNotEmpty()) {
                // Android 15 refuses some foreground-service types from BOOT_COMPLETED;
                // never crash the app at boot because of it.
                try {
                    MonitorService.start(context)
                } catch (e: Exception) {
                    android.util.Log.w("BootReceiver", "monitor service not started at boot", e)
                }
            }
        }
    }
}
