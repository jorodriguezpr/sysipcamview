// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.io.Closeable
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CopyOnWriteArrayList

/**
 * Local RTSP relay that repairs camera firmware quirks Media3 rejects.
 *
 * Some cheap cameras (e.g. "gvminirtsp" / Happytimesoft firmware) end some SDP lines with
 * a bare LF instead of CRLF ("a=rtpmap:8 PCMA/8000/1\n"). Media3 splits the SDP on CRLF
 * only, so it sees "a=rtpmap:8 PCMA/8000/1\na=recvonly" as one line and fails with
 * "Malformed SDP line". The desktop app (FFmpeg) accepts it.
 *
 * The player connects to 127.0.0.1:<port>; requests go to the camera unchanged. Camera ->
 * player: RTSP responses are parsed, an SDP body gets its line endings normalised to CRLF
 * (and Content-Length fixed); interleaved RTP/RTCP frames ('$' + channel + length) pass
 * through untouched. Requires RTP over TCP (CameraSession forces it).
 */
class RtspFixProxy(
    private val targetHost: String,
    private val targetPort: Int,
    username: String = "",
    password: String = "",
    /** Optional diagnostics: request lines and response status lines (never credentials). */
    private val log: ((String) -> Unit)? = null,
    /**
     * Optional per-connection target (host, port), called on the connection thread; may block
     * (e.g. resolve and check the camera address). Default: targetHost:targetPort.
     */
    private val resolve: (() -> Target)? = null,
) : Closeable {

    /** Where one connection goes; [newSocket] lets the caller choose how the socket is made. */
    class Target(val host: String, val port: Int, val newSocket: () -> Socket = { Socket() })

    /**
     * Pre-emptive "Authorization: Basic" for cameras that answer 403 instead of the
     * 401 + WWW-Authenticate challenge Media3 waits for (seen on "gvminirtsp" firmware:
     * DESCRIBE is open, SETUP is 403 without credentials, FFmpeg sends them up front).
     * Requests that already carry Authorization (Media3 after a real 401) are untouched.
     */
    private val basicAuth: String? = if (username.isEmpty()) null else
        "Basic " + base64("$username:$password".toByteArray(Charsets.UTF_8))

    // Explicit IPv4 loopback: on Android InetAddress.getLoopbackAddress() is ::1 (IPv6),
    // while the player is given 127.0.0.1 -> "connection refused".
    private val server = ServerSocket(0, 8, InetAddress.getByAddress(byteArrayOf(127, 0, 0, 1)))
    private val sockets = CopyOnWriteArrayList<Socket>()
    @Volatile private var closed = false

    val port: Int get() = server.localPort

    init {
        Thread({ acceptLoop() }, "rtsp-fix-accept").apply { isDaemon = true; start() }
    }

    private fun acceptLoop() {
        while (!closed) {
            val client = try { server.accept() } catch (e: IOException) { break }
            sockets += client
            Thread({ handle(client) }, "rtsp-fix-conn").apply { isDaemon = true; start() }
        }
    }

    private fun handle(client: Socket) {
        var cam = Socket()
        try {
            val t = resolve?.invoke() ?: Target(targetHost, targetPort)
            if (t.host != targetHost || t.port != targetPort) log?.invoke("route -> ${t.host}:${t.port}")
            cam = t.newSocket()
            sockets += cam
            cam.connect(InetSocketAddress(t.host, t.port), CONNECT_TIMEOUT_MS)
            cam.tcpNoDelay = true
            client.tcpNoDelay = true
            // player -> camera: requests get pre-emptive auth when configured
            Thread({
                try {
                    relayRequests(BufferedInputStream(client.getInputStream()), cam.getOutputStream(), basicAuth, log)
                } catch (e: Exception) { log?.invoke("up closed: ${e.message}") }
                closeQuietly(cam)
            }, "rtsp-fix-up").apply { isDaemon = true; start() }
            // camera -> player: repair SDP
            relayResponses(BufferedInputStream(cam.getInputStream(), 64 * 1024), client.getOutputStream(), log)
        } catch (e: Exception) {
            // camera unreachable / connection closed: the player reports the error
            log?.invoke("down closed: ${e.message}")
        } finally {
            closeQuietly(cam)
            closeQuietly(client)
            sockets -= cam
            sockets -= client
        }
    }

    private fun pipe(input: InputStream, out: OutputStream) {
        val buf = ByteArray(16 * 1024)
        try {
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                out.write(buf, 0, n)
                out.flush()
            }
        } catch (e: IOException) { /* closed */ }
    }

    override fun close() {
        closed = true
        closeQuietly(server)
        sockets.forEach { closeQuietly(it) }
        sockets.clear()
    }

    companion object {
        private const val CONNECT_TIMEOUT_MS = 8_000
        private const val MAX_HEADER = 64 * 1024
        private const val MAX_BODY = 1024 * 1024

        private fun closeQuietly(c: Closeable) = try { c.close() } catch (e: IOException) {}

        private const val B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"

        /** Standard base64 with padding (java.util.Base64 needs API 26, minSdk is 24). */
        fun base64(data: ByteArray): String {
            val sb = StringBuilder((data.size + 2) / 3 * 4)
            var i = 0
            while (i < data.size) {
                val b0 = data[i].toInt() and 0xff
                val b1 = if (i + 1 < data.size) data[i + 1].toInt() and 0xff else 0
                val b2 = if (i + 2 < data.size) data[i + 2].toInt() and 0xff else 0
                sb.append(B64[b0 shr 2])
                sb.append(B64[((b0 and 3) shl 4) or (b1 shr 4)])
                sb.append(if (i + 1 < data.size) B64[((b1 and 15) shl 2) or (b2 shr 6)] else '=')
                sb.append(if (i + 2 < data.size) B64[b2 and 63] else '=')
                i += 3
            }
            return sb.toString()
        }

        /**
         * Camera -> player stream: interleaved frames pass through, RTSP messages are
         * re-emitted with SDP bodies normalised. Public for unit tests.
         */
        fun relayResponses(input: InputStream, out: OutputStream, log: ((String) -> Unit)? = null) {
            var frames = 0L
            val h264Types = mutableSetOf<Int>()                       // RTP payload types announced as H264
            val repack = mutableMapOf<Int, H264Repacketizer>()         // per interleaved channel
            while (true) {
                input.mark(1)
                val first = input.read()
                if (first < 0) return
                if (first == '$'.code) {
                    val hdr = ByteArray(3)
                    readFully(input, hdr)
                    val len = ((hdr[1].toInt() and 0xff) shl 8) or (hdr[2].toInt() and 0xff)
                    val payload = ByteArray(len)
                    readFully(input, payload)
                    val channel = hdr[0].toInt() and 0xff
                    val isH264 = channel % 2 == 0 && h264Types.isNotEmpty() &&
                        H264Repacketizer.headerLength(payload) != null &&
                        H264Repacketizer.payloadType(payload) in h264Types
                    val packets = if (isH264) repack.getOrPut(channel) { H264Repacketizer() }.process(payload)
                                  else listOf(payload)
                    for (p in packets) {
                        out.write(first)
                        out.write(channel)
                        out.write(p.size shr 8)
                        out.write(p.size and 0xff)
                        out.write(p)
                    }
                    if (input.available() == 0) out.flush()
                    frames++
                    if (log != null && (frames == 1L || frames % 500 == 0L)) {
                        log("<- interleaved frame #$frames (channel ${hdr[0].toInt() and 0xff}, $len bytes)")
                    }
                    continue
                }
                input.reset()
                val head = readHeader(input)
                log?.invoke("<- " + head.lineSequence().first().trim() +
                    head.lineSequence().filter { it.startsWith("Transport", true) || it.startsWith("WWW-Auth", true) }
                        .joinToString("") { " | " + it.trim() })
                val contentLength = Regex("(?im)^content-length:\\s*(\\d+)\\s*$")
                    .find(head)?.groupValues?.get(1)?.toIntOrNull() ?: 0
                require(contentLength in 0..MAX_BODY) { "RTSP body too large" }
                var body = ByteArray(contentLength)
                readFully(input, body)
                var headOut = head
                if (Regex("(?im)^content-type:\\s*application/sdp").containsMatchIn(head)) {
                    body = normaliseLineEndings(body)
                    Regex("(?im)^a=rtpmap:(\\d+)\\s+H264/").findAll(String(body, Charsets.ISO_8859_1))
                        .forEach { h264Types += it.groupValues[1].toInt() }
                    headOut = head.replace(
                        Regex("(?im)^(content-length:\\s*)\\d+(\\s*)$"), "$1${body.size}$2"
                    )
                }
                out.write(headOut.toByteArray(Charsets.ISO_8859_1))
                out.write(body)
                out.flush()
            }
        }

        /**
         * Player -> camera stream: adds [authorization] to every RTSP request that has no
         * Authorization header; interleaved frames (RTCP receiver reports) pass through.
         * Public for unit tests.
         */
        fun relayRequests(
            input: InputStream, out: OutputStream, authorization: String?,
            log: ((String) -> Unit)? = null,
        ) {
            while (true) {
                input.mark(1)
                val first = input.read()
                if (first < 0) return
                if (first == '$'.code) {
                    val hdr = ByteArray(3)
                    readFully(input, hdr)
                    val len = ((hdr[1].toInt() and 0xff) shl 8) or (hdr[2].toInt() and 0xff)
                    val payload = ByteArray(len)
                    readFully(input, payload)
                    out.write(first); out.write(hdr); out.write(payload)
                    out.flush()
                    continue
                }
                input.reset()
                var head = readHeader(input)
                val contentLength = Regex("(?im)^content-length:\\s*(\\d+)\\s*$")
                    .find(head)?.groupValues?.get(1)?.toIntOrNull() ?: 0
                require(contentLength in 0..MAX_BODY) { "RTSP body too large" }
                val body = ByteArray(contentLength)
                readFully(input, body)
                val hasAuth = Regex("(?im)^authorization:").containsMatchIn(head)
                log?.invoke("-> " + head.lineSequence().first().trim() +
                    head.lineSequence().filter { it.startsWith("Transport", true) }.joinToString("") { " | " + it.trim() } +
                    (if (hasAuth) " | auth: player" else if (authorization != null) " | auth: added" else ""))
                if (authorization != null && !hasAuth) {
                    val eol = if (head.endsWith("\r\n\r\n")) "\r\n" else "\n"
                    head = head.removeSuffix(eol) + "Authorization: $authorization$eol$eol"
                }
                out.write(head.toByteArray(Charsets.ISO_8859_1))
                out.write(body)
                out.flush()
            }
        }

        /** Reads one RTSP start line + headers, up to and including the blank line. */
        private fun readHeader(input: InputStream): String {
            val buf = ByteArrayOutputStream()
            var last4 = 0
            while (true) {
                val b = input.read()
                if (b < 0) throw IOException("connection closed in RTSP header")
                buf.write(b)
                last4 = (last4 shl 8) or b
                val s = buf.size()
                if (s > MAX_HEADER) throw IOException("RTSP header too large")
                // end of header: CRLFCRLF, or LFLF from sloppy firmware
                if (last4 == 0x0d0a0d0a || (last4 and 0xffff) == 0x0a0a) break
            }
            return buf.toString(Charsets.ISO_8859_1.name())
        }

        /** Every line ending (CRLF, bare LF or bare CR) becomes CRLF. */
        fun normaliseLineEndings(body: ByteArray): ByteArray {
            val out = ByteArrayOutputStream(body.size + 16)
            var i = 0
            while (i < body.size) {
                val b = body[i].toInt()
                when (b) {
                    '\r'.code -> {
                        out.write('\r'.code); out.write('\n'.code)
                        if (i + 1 < body.size && body[i + 1].toInt() == '\n'.code) i++
                    }
                    '\n'.code -> { out.write('\r'.code); out.write('\n'.code) }
                    else -> out.write(b)
                }
                i++
            }
            return out.toByteArray()
        }

        private fun readFully(input: InputStream, dst: ByteArray) {
            var off = 0
            while (off < dst.size) {
                val n = input.read(dst, off, dst.size - off)
                if (n < 0) throw IOException("connection closed")
                off += n
            }
        }
    }
}
