// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.content.Context
import android.graphics.Bitmap
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.TextureView
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.rtsp.RtspMediaSource

/**
 * One session per camera: ExoPlayer bound to an RTSP source (TCP), with
 * software motion detection sampled from the render surface. Mirrors
 * sysipcamview/session.py + video.py (RTSP over TCP, low latency, motion
 * score with IR-switch/brightness suppression, sensitivity 1–10).
 */
class CameraSession(
    private val context: Context,
    val camera: Camera,
    private val onMotion: (CameraSession, Boolean) -> Unit,
) {

    var player: ExoPlayer? = null
        private set

    /** TextureView that renders; set by the UI for frame sampling. */
    var textureView: TextureView? = null

    /**
     * Connection status for the UI: null = playing, otherwise a short text
     * ("Connecting…", or the error). Always called on the main thread.
     */
    var onStatus: ((String?) -> Unit)? = null
        set(value) { field = value; value?.invoke(status) }
    var status: String? = null
        private set

    private var motionRunner: Runnable? = null
    private val handler = Handler(Looper.getMainLooper())
    private var lastFrame: Bitmap? = null
    private var lastMotionAt = 0L
    private var inMotion = false
    private val motionCooldownMs = 15_000L
    private var preferSub = true
    private var retryRunner: Runnable? = null
    private var attachedView: androidx.media3.ui.PlayerView? = null
    private var proxy: RtspFixProxy? = null
    private var connectStartedAt = 0L
    private var firstFrameAt = 0L
    private var failures = 0
    private var overThreshold = 0

    companion object {
        const val SAMPLE_MS = 700L
        /** Retry quickly first (Wi-Fi may just have come up), then back off. */
        private val RETRY_STEPS_MS = longArrayOf(1_500, 3_000, 6_000, 10_000)
        /** Frames right after (re)connect are often grey/smeared: no motion verdict meanwhile. */
        private const val MOTION_WARMUP_MS = 4_000L
        private const val TAG = "CameraSession"
    }

    fun connect(preferSub: Boolean = true) {
        disconnect()
        this.preferSub = preferSub
        if (camera.host.isBlank()) {
            setStatus("No host / IP set")
            return
        }
        val renderers = DefaultRenderersFactory(context).setEnableDecoderFallback(true)
        // Live camera: start showing after 250 ms of video instead of Media3's default 2.5 s.
        val loadControl = androidx.media3.exoplayer.DefaultLoadControl.Builder()
            .setBufferDurationsMs(1_000, 3_000, 250, 500)
            .build()
        val p = ExoPlayer.Builder(context, renderers).setLoadControl(loadControl).build()
        connectStartedAt = System.currentTimeMillis()
        firstFrameAt = 0L
        // Local relay repairs camera SDP quirks Media3 rejects (bare-LF lines); see RtspFixProxy.
        val url = try {
            val relay = RtspFixProxy(
                camera.cleanHost(), camera.rtspPort, camera.username.trim(), camera.password,
                log = { Log.d(TAG, "${camera.name} relay $it") },
                // local network cameras only
                resolve = {
                    val addr = try { LocalOnly.resolve(camera.cleanHost()) } catch (e: LocalOnly.NotLocal) {
                        handler.post { setStatus(e.message ?: "Not on the local network") }
                        throw e
                    }
                    RtspFixProxy.Target(addr.hostAddress ?: camera.cleanHost(), camera.rtspPort)
                },
            )
            proxy = relay
            camera.rtspUrlVia("127.0.0.1", relay.port, preferSub)
        } catch (e: Exception) {
            Log.w(TAG, "relay not started, connecting directly", e)
            if (LocalOnly.isLocalLiteral(camera.cleanHost())) camera.rtspUrl(preferSub)
            else "rtsp://127.0.0.1:1/"       // names and non-local addresses only through the checked relay
        }
        val src = RtspMediaSource.Factory()
            .setForceUseRtpTcp(true)          // same as desktop: RTSP over TCP (also required by the relay)
            .setTimeoutMs(8_000)
            .createMediaSource(MediaItem.fromUri(url))
        p.addListener(object : Player.Listener {
            override fun onRenderedFirstFrame() {
                firstFrameAt = System.currentTimeMillis()
                failures = 0
                Log.i(TAG, "${camera.name}: first frame after ${firstFrameAt - connectStartedAt} ms")
                setStatus(null)
            }

            override fun onTracksChanged(tracks: androidx.media3.common.Tracks) {
                tracks.groups.forEach { g ->
                    for (i in 0 until g.length) {
                        val f = g.getTrackFormat(i)
                        Log.i(TAG, "${camera.name}: track ${f.sampleMimeType} ${f.width}x${f.height} " +
                            "codecs=${f.codecs} selected=${g.isTrackSelected(i)} supported=${g.isTrackSupported(i)}")
                    }
                }
            }

            override fun onPlaybackStateChanged(state: Int) {
                Log.i(TAG, "${camera.name}: state $state")
                when (state) {
                    Player.STATE_BUFFERING -> if (status == null) setStatus("Connecting…")
                    Player.STATE_READY -> setStatus(null)
                    Player.STATE_ENDED -> { setStatus("Stream ended"); scheduleRetry() }
                    else -> {}
                }
            }

            override fun onPlayerError(error: PlaybackException) {
                Log.w(TAG, "${camera.name}: ${camera.safeUrl(this@CameraSession.preferSub)}", error)
                setStatus(describe(error))
                scheduleRetry()
            }
        })
        setStatus("Connecting…")
        if (camera.audioEnabled) {
            // per-camera choice: play the camera microphone (usually G.711 PCMA/PCMU)
            p.volume = 1f
        } else {
            p.volume = 0f
            // Video only: the player waits for every selected track before showing anything, and
            // some cameras announce an audio track that sends little or nothing -> stuck "Connecting…".
            p.trackSelectionParameters = p.trackSelectionParameters.buildUpon()
                .setTrackTypeDisabled(androidx.media3.common.C.TRACK_TYPE_AUDIO, true)
                .build()
        }
        p.setMediaSource(src)
        p.prepare()
        p.playWhenReady = true
        player = p
        attachedView?.player = p
        startMotionLoop()
    }

    /** Bind a PlayerView to this session's player and use its TextureView for frame sampling. */
    fun attach(view: androidx.media3.ui.PlayerView) {
        attachedView = view
        view.useController = false
        textureView = view.videoSurfaceView as? TextureView
        if (player == null) connect(preferSub) else view.player = player
    }

    /** Unbind from a PlayerView (tile scrolled away / recycled). */
    fun detach(view: androidx.media3.ui.PlayerView) {
        if (attachedView !== view) return
        view.player = null
        attachedView = null
        textureView = null
        onStatus = null
    }

    private fun setStatus(s: String?) {
        status = s
        onStatus?.invoke(s)
    }

    private fun scheduleRetry() {
        retryRunner?.let { handler.removeCallbacks(it) }
        val r = Runnable {
            retryRunner = null
            val last = status
            connect(preferSub)
            // keep the last error visible while reconnecting
            if (last != null && status == "Connecting…") setStatus("$last — retrying…")
        }
        retryRunner = r
        val delay = RETRY_STEPS_MS[failures.coerceAtMost(RETRY_STEPS_MS.size - 1)]
        failures++
        handler.postDelayed(r, delay)
    }

    private fun describe(e: PlaybackException): String {
        val msg = generateSequence(e as Throwable) { it.cause }
            .mapNotNull { it.message }
            .joinToString(" / ")
        return when {
            msg.contains("401") -> "Wrong username or password (401)"
            msg.contains("403") ->
                if (camera.password.isEmpty()) "Camera needs its password (403): long-press this tile and enter it"
                else "Camera refused the login (403): check username / password"
            msg.contains("404") -> "Stream path not found (404): check main/sub path"
            e.errorCode == PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_FAILED ||
                e.errorCode == PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_TIMEOUT ->
                "Cannot reach ${camera.host}:${camera.rtspPort}"
            e.errorCode == PlaybackException.ERROR_CODE_DECODER_INIT_FAILED ||
                e.errorCode == PlaybackException.ERROR_CODE_DECODING_FORMAT_UNSUPPORTED ->
                "Video format not supported by this phone (try the sub stream / H.264)"
            else -> "${e.errorCodeName}${if (msg.isNotBlank()) ": $msg" else ""}"
        }
    }

    private fun startMotionLoop() {
        stopMotionLoop()
        val r = object : Runnable {
            override fun run() {
                checkMotion()
                handler.postDelayed(this, SAMPLE_MS)
            }
        }
        motionRunner = r
        handler.postDelayed(r, SAMPLE_MS)
    }

    private fun stopMotionLoop() {
        motionRunner?.let { handler.removeCallbacks(it) }
        motionRunner = null
    }

    private fun checkMotion() {
        if (!camera.motionEnabled || player == null) return
        val now = System.currentTimeMillis()
        if (firstFrameAt == 0L || now - firstFrameAt < MOTION_WARMUP_MS) return
        val tv = textureView ?: return
        if (!tv.isAvailable) return
        // small copy is enough for a 16x16 grid (a full 1080p bitmap every 0.7 s is costly)
        val bmp = try { tv.getBitmap(64, 48) } catch (e: Exception) { null } ?: return
        val prev = lastFrame
        lastFrame = bmp
        if (prev == null) return
        val diff = MotionDetector.diffScore(prev, bmp)
        prev.recycle()
        val thr = motionThreshold(camera.motionSensitivity)
        // two samples in a row over the threshold: ignores single compression glitches
        overThreshold = if (diff > thr) overThreshold + 1 else 0
        if (overThreshold >= 2) {
            if (!inMotion && now - lastMotionAt > motionCooldownMs) {
                inMotion = true
                lastMotionAt = now
                onMotion(this, true)
            }
        } else if (inMotion && now - lastMotionAt > 4000) {
            inMotion = false
            onMotion(this, false)
        }
    }

    /** Current frame for snapshot; downscaled to maxWidth. */
    fun captureFrame(maxWidth: Int = 640): Bitmap? {
        val tv = textureView ?: return null
        val b = tv.bitmap ?: return null
        if (b.width <= maxWidth) return b
        val h = b.height * maxWidth / b.width
        val s = Bitmap.createScaledBitmap(b, maxWidth, h, true)
        if (s !== b) b.recycle()
        return s
    }

    private fun motionThreshold(sens: Int): Double {
        // % of grid cells that changed: sensitivity 1 (least) .. 10 (most) => 40 % .. 4 %
        return (44 - sens.coerceIn(1, 10) * 4).toDouble()
    }

    fun disconnect() {
        stopMotionLoop()
        retryRunner?.let { handler.removeCallbacks(it) }
        retryRunner = null
        attachedView?.let { if (it.player === player) it.player = null }
        player?.release()
        player = null
        try { proxy?.close() } catch (e: Exception) {}
        proxy = null
        lastFrame?.recycle()
        lastFrame = null
        overThreshold = 0
        if (inMotion) { inMotion = false; onMotion(this, false) }
    }

    /** Full shutdown: stop the stream and forget the view (session removed from the pool). */
    fun release() {
        disconnect()
        attachedView?.player = null
        attachedView = null
        textureView = null
        onStatus = null
    }
}

/** Software motion: luminance grid diff, brightness-jump (IR switch) suppression. */
object MotionDetector {

    const val GRID = 16

    /**
     * Returns % of cells whose luminance changed >25 steps. Jumps hitting
     * >55% of cells with huge deltas are suppressed (IR switch / exposure jump).
     */
    fun diffScore(a: Bitmap, b: Bitmap): Double {
        return try {
            val w = GRID; val h = GRID
            val la = downsample(a, w, h)
            val lb = downsample(b, w, h)
            var changed = 0
            var strong = 0
            for (i in 0 until w * h) {
                val d = kotlin.math.abs((la[i].toInt() and 0xff) - (lb[i].toInt() and 0xff))
                if (d > 25) changed++
                if (d > 90) strong++
            }
            if (strong > w * h * 55 / 100) 0.0 else (changed * 100.0) / (w * h)
        } catch (e: Exception) {
            0.0
        }
    }

    private fun downsample(src: Bitmap, w: Int, h: Int): ByteArray {
        val small = if (src.width == w && src.height == h) src else Bitmap.createScaledBitmap(src, w, h, true)
        val px = IntArray(w * h)
        small.getPixels(px, 0, w, 0, 0, w, h)
        val bytes = ByteArray(w * h)
        for (i in px.indices) {
            val c = px[i]
            val r = (c shr 16) and 0xff
            val g = (c shr 8) and 0xff
            val bl = c and 0xff
            bytes[i] = ((r * 299 + g * 587 + bl * 114) / 1000).toByte()
        }
        if (small !== src) small.recycle()
        return bytes
    }
}
