// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream

class H264RepacketizerTest {

    private val ts = byteArrayOf(0x1b, 0xEE.toByte(), 0x01, 0x02)

    private fun rtp(seq: Int, payload: ByteArray, marker: Boolean = false, pt: Int = 96): ByteArray {
        val p = ByteArray(12 + payload.size)
        p[0] = 0x80.toByte()
        p[1] = ((if (marker) 0x80 else 0) or pt).toByte()
        p[2] = (seq shr 8).toByte(); p[3] = seq.toByte()
        System.arraycopy(ts, 0, p, 4, 4)
        p[8] = 1; p[9] = 2; p[10] = 3; p[11] = 4
        System.arraycopy(payload, 0, p, 12, payload.size)
        return p
    }

    /** FU-A fragments of [nal] (first byte = NAL header), [size] payload bytes per fragment. */
    private fun fuA(startSeq: Int, nal: ByteArray, size: Int, marker: Boolean = true): List<ByteArray> {
        val ind = (nal[0].toInt() and 0xe0) or 28
        val type = nal[0].toInt() and 0x1f
        val out = mutableListOf<ByteArray>()
        var off = 1
        var seq = startSeq
        while (off < nal.size) {
            val n = minOf(size, nal.size - off)
            var fh = type
            if (off == 1) fh = fh or 0x80
            val last = off + n >= nal.size
            if (last) fh = fh or 0x40
            out += rtp(seq++, byteArrayOf(ind.toByte(), fh.toByte()) + nal.copyOfRange(off, off + n), last && marker)
            off += n
        }
        return out
    }

    private val sps = byteArrayOf(0x27, 0x4d, 0xe0.toByte(), 0x28, 0x8d.toByte(), 0x68, 0x0a, 0x02, 0x00, 0x00, 0x03, 0x00, 0x10)
    private val pps = byteArrayOf(0x28, 0xee.toByte(), 0x03, 0x12, 0x48)
    private val idr = ByteArray(4000) { if (it == 0) 0x25 else ((it * 7) % 251 + 1).toByte() }

    // What the "macro-video" camera sends: one unit labelled SPS holding SPS+PPS+IDR.
    private val packed = sps + byteArrayOf(0, 0, 0, 1) + pps + byteArrayOf(0, 0, 0, 1) + idr

    /** Reassemble output packets into NAL units (like an RTP depacketizer). */
    private fun depacketize(pkts: List<ByteArray>): List<ByteArray> {
        val units = mutableListOf<ByteArray>()
        var cur: ByteArrayOutputStream? = null
        for (p in pkts) {
            val b = p[12].toInt() and 0xff
            if (b and 0x1f == 28) {
                val fh = p[13].toInt() and 0xff
                if (fh and 0x80 != 0) { cur = ByteArrayOutputStream(); cur.write((b and 0xe0) or (fh and 0x1f)) }
                cur!!.write(p, 14, p.size - 14)
                if (fh and 0x40 != 0) { units += cur.toByteArray(); cur = null }
            } else units += p.copyOfRange(12, p.size)
        }
        return units
    }

    @Test
    fun split_annexb() {
        val u = H264Repacketizer.splitAnnexB(packed)
        assertEquals(3, u.size)
        assertArrayEquals(sps, u[0]); assertArrayEquals(pps, u[1]); assertArrayEquals(idr, u[2])
        assertEquals(1, H264Repacketizer.splitAnnexB(idr).size)
    }

    @Test
    fun packed_unit_is_split_into_sps_pps_idr_with_continuous_sequence() {
        val r = H264Repacketizer()
        val input = fuA(100, packed, 1000) + listOf(rtp(105, byteArrayOf(0x21, 1, 2, 3), marker = true))
        assertEquals(6, input.size)          // 5 fragments (seq 100-104) + 1 P-frame (105)
        val out = input.flatMap { r.process(it) }
        val units = depacketize(out)
        assertEquals(listOf(7, 8, 5, 1), units.map { it[0].toInt() and 0x1f })
        assertArrayEquals(sps, units[0]); assertArrayEquals(pps, units[1]); assertArrayEquals(idr, units[2])
        // sequence numbers continuous from the first original one
        out.forEachIndexed { i, p -> assertEquals(100 + i, H264Repacketizer.seqOf(p)) }
        // timestamp/SSRC kept; marker only on the last packet of the access unit and the P-frame
        out.forEach { p -> assertArrayEquals(ts, p.copyOfRange(4, 8)) }
        // output: SPS, PPS, IDR as 3 FU-A fragments (3999 bytes / 1398), then the P-frame
        val markers = out.map { it[1].toInt() and 0x80 != 0 }
        assertEquals(listOf(false, false, false, false, true, true), markers)
    }

    @Test
    fun more_output_packets_shift_later_sequence_numbers() {
        val r = H264Repacketizer()
        // 2 big input fragments -> SPS + PPS + 3 IDR fragments = 5 output: later packets shift by +3
        val input = fuA(10, packed, 2100) + listOf(rtp(12, byteArrayOf(0x21, 1), true), rtp(13, byteArrayOf(0x21, 2), true))
        assertEquals(4, input.size)
        val out = input.flatMap { r.process(it) }
        assertEquals((10..16).toList(), out.map { H264Repacketizer.seqOf(it) })
    }

    @Test
    fun normal_fu_a_passes_byte_identical() {
        val r = H264Repacketizer()
        val input = fuA(7, idr, 1000)
        val out = input.flatMap { r.process(it) }
        assertEquals(input.size, out.size)
        input.zip(out).forEach { (a, b) -> assertArrayEquals(a, b) }
    }

    @Test
    fun sequence_wraps_at_65535() {
        val r = H264Repacketizer()
        val out = (fuA(65533, packed, 1000) + listOf(rtp(65533 + 5 and 0xffff, byteArrayOf(0x21, 9), true)))
            .flatMap { r.process(it) }
        val seqs = out.map { H264Repacketizer.seqOf(it) }
        assertEquals(listOf(65533, 65534, 65535, 0, 1, 2), seqs)
    }

    @Test
    fun relay_applies_repacketizer_only_to_h264_channels() {
        val sdp = "v=0\r\nm=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\na=control:track1\r\n".toByteArray()
        val resp = "RTSP/1.0 200 OK\r\nCSeq: 2\r\nContent-Type: application/sdp\r\nContent-Length: ${sdp.size}\r\n\r\n".toByteArray() + sdp
        val stream = ByteArrayOutputStream()
        stream.write(resp)
        for (p in fuA(1, packed, 1000)) { stream.write('$'.code); stream.write(0); stream.write(p.size shr 8); stream.write(p.size and 0xff); stream.write(p) }
        // channel 1 (RTCP) is never touched
        val rtcp = byteArrayOf(0x80.toByte(), 200.toByte(), 0, 6) + ByteArray(24)
        stream.write('$'.code); stream.write(1); stream.write(0); stream.write(rtcp.size); stream.write(rtcp)
        val out = ByteArrayOutputStream()
        RtspFixProxy.relayResponses(java.io.BufferedInputStream(stream.toByteArray().inputStream()), out)
        val bytes = out.toByteArray()
        // parse interleaved frames after the RTSP response
        var i = String(bytes, Charsets.ISO_8859_1).indexOf("\r\n\r\n") + 4 + sdp.size
        val ch0 = mutableListOf<ByteArray>(); val ch1 = mutableListOf<ByteArray>()
        while (i < bytes.size) {
            assertEquals('$'.code.toByte(), bytes[i])
            val ch = bytes[i + 1].toInt(); val len = ((bytes[i + 2].toInt() and 0xff) shl 8) or (bytes[i + 3].toInt() and 0xff)
            (if (ch == 0) ch0 else ch1) += bytes.copyOfRange(i + 4, i + 4 + len)
            i += 4 + len
        }
        assertEquals(listOf(7, 8, 5), depacketize(ch0).map { it[0].toInt() and 0x1f })
        assertEquals(1, ch1.size); assertArrayEquals(rtcp, ch1[0])
        assertTrue(ch0.all { it.size <= 12 + 1400 })
    }
}
