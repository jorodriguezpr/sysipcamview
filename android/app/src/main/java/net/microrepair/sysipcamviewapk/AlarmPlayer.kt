// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.content.Context
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.net.Uri
import android.util.Log
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.ConcurrentHashMap

/**
 * Alarm sound player. Mirrors desktop alarm.py: built-in tones (alarm clock,
 * siren, triple beep, chime) generated as WAV files at first use, per-camera
 * volume, repeat-until-stopped with an auto-stop limit.
 */
object AlarmPlayer {

    private val players = ConcurrentHashMap<Long, MediaPlayer>()

    private object TagHolder { const val TAG = "AlarmPlayer" }

    enum class Builtin(val label: String) {
        ALARM_CLOCK("alarm_clock"),
        SIREN("siren"),
        TRIPLE_BEEP("triple_beep"),
        CHIME("chime");
    }

    private fun builtinFile(context: Context, b: Builtin): File {
        val dir = File(context.filesDir, "tones").apply { if (!exists()) mkdirs() }
        val f = File(dir, "${b.name}.wav")
        if (f.exists() && f.length() > 0) return f
        writeWave(f, synthSamples(b, 8000))
        return f
    }

    private fun synthSamples(b: Builtin, sampleRate: Int): ShortArray {
        val dur = when (b) {
            Builtin.ALARM_CLOCK -> 2.0
            Builtin.SIREN -> 2.4
            Builtin.TRIPLE_BEEP -> 1.2
            Builtin.CHIME -> 2.0
        }
        val n = (dur * sampleRate).toInt()
        val out = ShortArray(n)
        for (i in 0 until n) {
            val t = i.toDouble() / sampleRate
            val amp: Double
            val freq: Double
            when (b) {
                Builtin.ALARM_CLOCK -> {
                    val seg = (t / 0.4).toInt() % 4
                    val inSeg = (t % 0.4) < 0.3
                    amp = if (inSeg) 0.9 else 0.05
                    freq = 800.0 + seg * 200
                }
                Builtin.SIREN -> {
                    amp = 0.9
                    freq = 600 + 700 * (0.5 + 0.5 * Math.sin(t * Math.PI * 2 / 1.2))
                }
                Builtin.TRIPLE_BEEP -> {
                    val inSeg = (t % 0.4) < 0.25
                    amp = if (inSeg) 0.9 else 0.0
                    freq = 1000.0
                }
                Builtin.CHIME -> {
                    amp = Math.exp(-2.0 * (t % (dur / 3)))
                    freq = when (((t / (dur / 3)).toInt())) {
                        0 -> 880.0; 1 -> 659.0; else -> 523.0
                    }
                }
            }
            val v = (Math.sin(2 * Math.PI * freq * t) * amp * Short.MAX_VALUE * 0.8).toInt()
            out[i] = v.toShort()
        }
        return out
    }

    private fun writeWave(file: File, samples: ShortArray) {
        val sampleRate = 8000
        val len = samples.size * 2
        val header = ByteArray(44)
        fun putInt(off: Int, v: Int) {
            header[off] = (v and 0xff).toByte(); header[off + 1] = ((v shr 8) and 0xff).toByte()
            header[off + 2] = ((v shr 16) and 0xff).toByte(); header[off + 3] = ((v shr 24) and 0xff).toByte()
        }
        fun putShort(off: Int, v: Int) {
            header[off] = (v and 0xff).toByte(); header[off + 1] = ((v shr 8) and 0xff).toByte()
        }
        header[0] = 'R'.code.toByte(); header[1] = 'I'.code.toByte(); header[2] = 'F'.code.toByte(); header[3] = 'F'.code.toByte()
        putInt(4, 36 + len)
        header[8] = 'W'.code.toByte(); header[9] = 'A'.code.toByte(); header[10] = 'V'.code.toByte(); header[11] = 'E'.code.toByte()
        header[12] = 'f'.code.toByte(); header[13] = 'm'.code.toByte(); header[14] = 't'.code.toByte(); header[15] = ' '.code.toByte()
        putInt(16, 16); putShort(20, 1); putShort(22, 1)
        putInt(24, sampleRate); putInt(28, sampleRate * 2); putShort(32, 2); putShort(34, 16)
        header[36] = 'd'.code.toByte(); header[37] = 'a'.code.toByte(); header[38] = 't'.code.toByte(); header[39] = 'a'.code.toByte()
        putInt(40, len)
        FileOutputStream(file).use { out ->
            out.write(header)
            val buf = ByteArray(samples.size * 2)
            for (i in samples.indices) {
                buf[i * 2] = (samples[i].toInt() and 0xff).toByte()
                buf[i * 2 + 1] = ((samples[i].toInt() shr 8) and 0xff).toByte()
            }
            out.write(buf)
        }
    }

    /** Called on the main thread whenever the set of ringing cameras changes (UI banner). */
    var onChange: ((Set<Long>) -> Unit)? = null

    fun ringing(): Set<Long> = players.keys.toSet()

    private val main = android.os.Handler(android.os.Looper.getMainLooper())
    private fun changed() = main.post { onChange?.invoke(ringing()) }

    /**
     * Rings for [camId] on the ALARM stream at [volume] (of the phone's alarm volume; the phone
     * volume itself is not changed). [repeat] = loop until stopped or [autoStopSeconds]
     * (0 = until stopped); no repeat = about 10 s.
     */
    fun play(
        context: Context,
        camId: Long,
        alarmSound: String,
        volume: Float,
        repeat: Boolean,
        autoStopSeconds: Int,
    ) {
        stop(camId)
        val uri: Uri = if (alarmSound.startsWith("content:") || alarmSound.startsWith("file:")) {
            Uri.parse(alarmSound)
        } else {
            val builtin = try { Builtin.valueOf(alarmSound.uppercase()) } catch (e: Exception) { Builtin.SIREN }
            Uri.fromFile(builtinFile(context, builtin))
        }
        try {
            val p = MediaPlayer()
            p.setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build()
            )
            p.setDataSource(context, uri)
            p.isLooping = true
            val v = volume.coerceIn(0.05f, 1f)
            p.setVolume(v, v)
            p.prepare()
            p.start()
            players[camId] = p
            changed()
            val limitS = if (repeat) autoStopSeconds else 10
            if (limitS > 0) main.postDelayed({ if (players[camId] === p) stop(camId) }, limitS * 1000L)
        } catch (e: Exception) {
            Log.w(TagHolder.TAG, "alarm play failed: ${e.message}")
        }
    }

    fun stop(camId: Long) {
        players.remove(camId)?.let {
            try { if (it.isPlaying) it.stop() } catch (e: Exception) {}
            it.release()
            changed()
        }
    }

    fun stopAll() {
        players.keys.forEach { stop(it) }
    }
}
