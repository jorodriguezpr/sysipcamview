// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context

class App : Application() {

    override fun onCreate() {
        super.onCreate()
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.createNotificationChannel(
            NotificationChannel(
                CHANNEL_MONITOR,
                getString(R.string.channel_monitor),
                NotificationManager.IMPORTANCE_LOW
            ).apply { description = getString(R.string.channel_monitor_desc) }
        )
        if (android.os.Build.VERSION.SDK_INT >= 28) {
            nm.createNotificationChannel(
                NotificationChannel(
                    CHANNEL_ALARM,
                    getString(R.string.channel_alarm),
                    NotificationManager.IMPORTANCE_HIGH
                ).apply {
                    description = getString(R.string.channel_alarm_desc)
                    setSound(null, null)
                    enableVibration(true)
                }
            )
        } else {
            nm.createNotificationChannel(
                NotificationChannel(
                    CHANNEL_ALARM,
                    getString(R.string.channel_alarm),
                    NotificationManager.IMPORTANCE_HIGH
                ).apply { description = getString(R.string.channel_alarm_desc) }
            )
        }
    }

    companion object {
        const val CHANNEL_MONITOR = "monitoring"
        const val CHANNEL_ALARM = "motion_alarm"
    }
}
