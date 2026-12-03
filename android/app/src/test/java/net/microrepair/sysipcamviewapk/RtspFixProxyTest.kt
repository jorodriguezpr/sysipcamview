// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.BufferedInputStream
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.net.ServerSocket
import java.net.Socket

class RtspFixProxyTest {

    // Exact SDP sent by a "gvminirtsp" camera: one line ends with a bare LF.
    private val cameraSdp = (
        "v=0\r\n" +
        "o=- 1796171642 629273 IN IP4 0.0.0.0\r\n" +
        "s=gvminirtsp\r\n" +
        "c=IN IP4 0.0.0.0\r\n" +
        "t=0 0\r\n" +
        "a=range:npt=now-\r\n" +
        "a=recvonly\r\n" +
        "a=control:*\r\n" +
        "m=video 0 RTP/AVP 98\r\n" +
        "a=rtpmap:98 H264/90000\r\n" +
        "a=fmtp:98 packetization-mode=1;profile-level-id=4D001E;sprop-parameter-sets=J00AHudAUBf8snAQIC8AAAMAAQAAAwAoN5A+gF3f/8Cg,KO48gA==\r\n" +
        "a=recvonly\r\n" +
        "a=control:camera\r\n" +
        "m=audio 0 RTP/AVP 8\r\n" +
        "a=rtpmap:8 PCMA/8000/1\n" +
        "a=recvonly\r\n" +
        "a=control:micphone\r\n"
        ).toByteArray(Charsets.ISO_8859_1)

    private fun describeResponse(body: ByteArray): ByteArray =
        ("RTSP/1.0 200 OK\r\nCSeq: 2\r\nContent-Type: application/sdp\r\nContent-Length: ${body.size}\r\n\r\n")
            .toByteArray(Charsets.ISO_8859_1) + body

    private fun relay(input: ByteArray): ByteArray {
        val out = ByteArrayOutputStream()
        RtspFixProxy.relayResponses(BufferedInputStream(ByteArrayInputStream(input)), out)
        return out.toByteArray()
    }

    @Test
    fun cameraSdp_is_408_bytes_like_on_the_wire() {
        assertEquals(408, cameraSdp.size)
    }

    @Test
    fun sdp_bare_lf_becomes_crlf_and_length_is_fixed() {
        val text = String(relay(describeResponse(cameraSdp)), Charsets.ISO_8859_1)
        val (head, body) = text.split("\r\n\r\n", limit = 2)
        assertTrue(head.contains("Content-Length: ${body.length}"))
        assertEquals(409, body.length)
        assertTrue(body.contains("a=rtpmap:8 PCMA/8000/1\r\na=recvonly\r\n"))
        // every LF is preceded by CR
        assertFalse(Regex("(?<!\r)\n").containsMatchIn(body))
        // every line now matches Media3's attribute grammar (no embedded newline)
        body.split("\r\n").filter { it.isNotEmpty() }.forEach {
            assertTrue(it, Regex("^[a-z]=.*$").matches(it))
        }
    }

    @Test
    fun interleaved_frames_and_other_responses_pass_through_unchanged() {
        val frame = byteArrayOf('$'.code.toByte(), 0, 0, 5, 1, 2, 3, '\n'.code.toByte(), 5)
        val setup = "RTSP/1.0 200 OK\r\nCSeq: 3\r\nSession: 12345\r\n\r\n".toByteArray()
        val play = "RTSP/1.0 200 OK\r\nCSeq: 4\r\nContent-Length: 3\r\n\r\na\nb".toByteArray()
        val input = describeResponse(cameraSdp) + setup + frame + play + frame
        val out = relay(input)
        val fixed = relay(describeResponse(cameraSdp))
        // after the fixed DESCRIBE, everything else is byte-identical
        assertArrayEquals(setup + frame + play + frame, out.copyOfRange(fixed.size, out.size))
    }

    @Test
    fun normalise_handles_crlf_lf_and_cr() {
        val r = RtspFixProxy.normaliseLineEndings("a\r\nb\nc\rd".toByteArray())
        assertEquals("a\r\nb\r\nc\r\nd", String(r))
    }

    @Test
    fun end_to_end_through_a_fake_camera() {
        ServerSocket(0).use { fake ->
            val camThread = Thread {
                fake.accept().use { s ->
                    val req = ByteArray(200)
                    val n = s.getInputStream().read(req)
                    assertTrue(String(req, 0, n).startsWith("DESCRIBE rtsp://127.0.0.1:"))
                    s.getOutputStream().write(describeResponse(cameraSdp))
                    s.getOutputStream().write(byteArrayOf('$'.code.toByte(), 1, 0, 2, 7, 8))
                    s.getOutputStream().flush()
                }
            }.apply { start() }
            RtspFixProxy("127.0.0.1", fake.localPort).use { proxy ->
                Socket("127.0.0.1", proxy.port).use { c ->
                    c.soTimeout = 5000
                    c.getOutputStream().write(
                        "DESCRIBE rtsp://127.0.0.1:${proxy.port}/live/ch1 RTSP/1.0\r\nCSeq: 2\r\n\r\n".toByteArray()
                    )
                    val got = c.getInputStream().readBytes()
                    val expected = relay(describeResponse(cameraSdp)) + byteArrayOf('$'.code.toByte(), 1, 0, 2, 7, 8)
                    assertArrayEquals(expected, got)
                }
            }
            camThread.join(5000)
        }
    }

    @Test
    fun base64_matches_the_jdk() {
        listOf("", "a", "ab", "abc", "user:p@ss:wörd", "h33BAh:x").forEach {
            val b = it.toByteArray(Charsets.UTF_8)
            assertEquals(java.util.Base64.getEncoder().encodeToString(b), RtspFixProxy.base64(b))
        }
    }

    private fun relayReq(input: ByteArray, auth: String): String {
        val out = ByteArrayOutputStream()
        RtspFixProxy.relayRequests(BufferedInputStream(ByteArrayInputStream(input)), out, auth)
        return String(out.toByteArray(), Charsets.ISO_8859_1)
    }

    @Test
    fun requests_get_authorization_once_and_bodies_frames_survive() {
        val setup = "SETUP rtsp://127.0.0.1:5/live/ch1/camera RTSP/1.0\r\nCSeq: 3\r\nTransport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n\r\n"
        val already = "PLAY rtsp://127.0.0.1:5/live/ch1 RTSP/1.0\r\nCSeq: 4\r\nAuthorization: Digest x\r\n\r\n"
        val withBody = "SET_PARAMETER rtsp://127.0.0.1:5/live/ch1 RTSP/1.0\r\nCSeq: 5\r\nContent-Length: 4\r\n\r\nab\r\n"
        val frame = String(byteArrayOf('$'.code.toByte(), 1, 0, 3, 'S'.code.toByte(), 'E'.code.toByte(), '\n'.code.toByte()), Charsets.ISO_8859_1)
        val out = relayReq((setup + already + frame + withBody).toByteArray(Charsets.ISO_8859_1), "Basic QQ==")
        assertEquals(
            setup.removeSuffix("\r\n") + "Authorization: Basic QQ==\r\n\r\n" +
                already + frame +
                withBody.replace("Content-Length: 4\r\n\r\n", "Content-Length: 4\r\nAuthorization: Basic QQ==\r\n\r\n"),
            out
        )
    }

    /** Live check against the real camera: run with -Dlive.camera=<camera IP> */
    @Test
    fun live_camera_describe_through_proxy() {
        val host = System.getProperty("live.camera") ?: System.getenv("LIVE_CAMERA")
        assumeTrue("set LIVE_CAMERA to run", !host.isNullOrBlank())
        RtspFixProxy(host!!, 554).use { proxy ->
            Socket("127.0.0.1", proxy.port).use { c ->
                c.soTimeout = 6000
                c.getOutputStream().write(
                    "DESCRIBE rtsp://127.0.0.1:${proxy.port}/live/ch1 RTSP/1.0\r\nCSeq: 2\r\nAccept: application/sdp\r\n\r\n".toByteArray()
                )
                val buf = ByteArrayOutputStream()
                val tmp = ByteArray(4096)
                while (true) {
                    val n = try { c.getInputStream().read(tmp) } catch (e: java.net.SocketTimeoutException) { -1 }
                    if (n < 0) break
                    buf.write(tmp, 0, n)
                    val s = buf.toString("ISO-8859-1")
                    val len = Regex("Content-Length: (\\d+)").find(s)?.groupValues?.get(1)?.toInt()
                    if (len != null && s.substringAfter("\r\n\r\n", "").length >= len) break
                }
                val text = buf.toString("ISO-8859-1")
                println(text)
                assertTrue(text.startsWith("RTSP/1.0 200"))
                val body = text.substringAfter("\r\n\r\n")
                assertFalse("bare LF left in SDP", Regex("(?<!\r)\n").containsMatchIn(body))
                assertTrue(text.contains("Content-Length: ${body.length}"))
            }
        }
    }
}
