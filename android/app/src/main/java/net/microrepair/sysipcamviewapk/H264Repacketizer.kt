// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import java.io.ByteArrayOutputStream

/**
 * Repairs H.264 RTP streams from cameras that pack several NAL units into ONE
 * fragmented unit (FU-A) with Annex-B start codes inside.
 *
 * Seen on "macro-video" firmware: every ~2 s it sends an FU-A labelled type 7 (SPS)
 * that really holds SPS + 00 00 01 + PPS + 00 00 01 + IDR. FFmpeg copes; Media3 sees
 * no type-5 (IDR) unit, never gets a keyframe and shows nothing.
 *
 * For one RTP stream (one interleaved channel): FU-A fragments are buffered until the
 * end fragment; if the reassembled unit contains start codes it is split into its real
 * NAL units and re-sent as standard RTP packets (single-NAL or FU-A), same timestamp/SSRC.
 * Sequence numbers of all later packets are shifted so the stream stays continuous.
 * Units without embedded start codes are forwarded byte-identical (plus the shift).
 */
class H264Repacketizer(private val maxPayload: Int = 1400) {

    private var seqOffset = 0
    private val pending = mutableListOf<ByteArray>()   // buffered FU-A packets (original RTP)

    /** Returns the RTP packets to forward (possibly none while a unit is buffered). */
    fun process(rtp: ByteArray): List<ByteArray> {
        val hdrLen = headerLength(rtp) ?: return flushPending() + listOf(shift(rtp))
        if (rtp.size < hdrLen + 2) return flushPending() + listOf(shift(rtp))
        val nalType = rtp[hdrLen].toInt() and 0x1f
        if (nalType != 28) {                            // not FU-A
            return flushPending() + listOf(shift(rtp))
        }
        val fuHeader = rtp[hdrLen + 1].toInt() and 0xff
        val start = fuHeader and 0x80 != 0
        val end = fuHeader and 0x40 != 0
        val out = mutableListOf<ByteArray>()
        if (start) out += flushPending()
        else if (pending.isEmpty()) return listOf(shift(rtp))   // middle of a unit we did not see start: pass
        else if (!sameTimestamp(pending[0], rtp)) { out += flushPending(); return out + listOf(shift(rtp)) }
        pending += rtp
        if (end) out += finishUnit()
        else if (pending.size > 400) out += flushPending()   // safety: never buffer unbounded
        return out
    }

    private fun finishUnit(): List<ByteArray> {
        val pkts = pending.toList()
        pending.clear()
        val first = pkts[0]
        val h = headerLength(first)!!
        val indicator = first[h].toInt() and 0xff
        val origType = first[h + 1].toInt() and 0x1f
        val nal = ByteArrayOutputStream()
        nal.write((indicator and 0xe0) or origType)
        for (p in pkts) {
            val ph = headerLength(p)!!
            nal.write(p, ph + 2, p.size - ph - 2)
        }
        val units = splitAnnexB(nal.toByteArray())
        if (units.size <= 1) return pkts.map { shift(it) }   // normal FU-A: unchanged

        // Re-packetize the real NAL units.
        val header = first.copyOfRange(0, 12)               // V/P/X/CC, M/PT, seq, ts, SSRC (no CSRC/ext kept)
        header[0] = (header[0].toInt() and 0xc0).toByte()    // drop padding/extension/CSRC count
        val lastHadMarker = pkts.last()[1].toInt() and 0x80 != 0
        val payloads = mutableListOf<ByteArray>()
        for (u in units) {
            if (u.size <= maxPayload) {
                payloads += u
            } else {
                val ind = (u[0].toInt() and 0xe0) or 28
                val type = u[0].toInt() and 0x1f
                var off = 1
                while (off < u.size) {
                    val n = minOf(maxPayload - 2, u.size - off)
                    val fu = ByteArray(2 + n)
                    fu[0] = ind.toByte()
                    var fh = type
                    if (off == 1) fh = fh or 0x80
                    if (off + n >= u.size) fh = fh or 0x40
                    fu[1] = fh.toByte()
                    System.arraycopy(u, off, fu, 2, n)
                    payloads += fu
                    off += n
                }
            }
        }
        val firstSeq = seqOf(first)
        val result = payloads.mapIndexed { i, pl ->
            val pkt = ByteArray(12 + pl.size)
            System.arraycopy(header, 0, pkt, 0, 12)
            val seq = (firstSeq + seqOffset + i) and 0xffff
            pkt[2] = (seq shr 8).toByte()
            pkt[3] = seq.toByte()
            val marker = if (i == payloads.size - 1 && lastHadMarker) 0x80 else 0
            pkt[1] = ((header[1].toInt() and 0x7f) or marker).toByte()
            System.arraycopy(pl, 0, pkt, 12, pl.size)
            pkt
        }
        seqOffset = (seqOffset + payloads.size - pkts.size) and 0xffff
        return result
    }

    private fun flushPending(): List<ByteArray> {
        if (pending.isEmpty()) return emptyList()
        val r = pending.map { shift(it) }
        pending.clear()
        return r
    }

    private fun shift(rtp: ByteArray): ByteArray {
        if (seqOffset == 0 || rtp.size < 12) return rtp
        val c = rtp.copyOf()
        val seq = (seqOf(rtp) + seqOffset) and 0xffff
        c[2] = (seq shr 8).toByte()
        c[3] = seq.toByte()
        return c
    }

    companion object {
        fun seqOf(rtp: ByteArray) = ((rtp[2].toInt() and 0xff) shl 8) or (rtp[3].toInt() and 0xff)

        fun payloadType(rtp: ByteArray) = rtp[1].toInt() and 0x7f

        private fun sameTimestamp(a: ByteArray, b: ByteArray) =
            (4..7).all { a[it] == b[it] }

        /** RTP header length incl. CSRC + extension, or null when not a valid RTP v2 packet. */
        fun headerLength(rtp: ByteArray): Int? {
            if (rtp.size < 12 || (rtp[0].toInt() and 0xc0) != 0x80) return null
            var len = 12 + 4 * (rtp[0].toInt() and 0x0f)
            if (rtp[0].toInt() and 0x10 != 0) {
                if (rtp.size < len + 4) return null
                len += 4 + 4 * (((rtp[len + 2].toInt() and 0xff) shl 8) or (rtp[len + 3].toInt() and 0xff))
            }
            return if (len <= rtp.size) len else null
        }

        /**
         * Splits a NAL unit at embedded Annex-B start codes (00 00 01 / 00 00 00 01).
         * Trailing zero bytes before a start code belong to the start code, not the NAL.
         */
        fun splitAnnexB(nal: ByteArray): List<ByteArray> {
            val starts = mutableListOf<Int>()      // index of first byte after each start code
            var i = 0
            while (i + 2 < nal.size) {
                if (nal[i].toInt() == 0 && nal[i + 1].toInt() == 0 && nal[i + 2].toInt() == 1) {
                    starts += i + 3
                    i += 3
                } else i++
            }
            if (starts.isEmpty()) return listOf(nal)
            val units = mutableListOf<ByteArray>()
            var begin = 0
            for (s in starts + (nal.size + 3)) {
                var end = s - 3
                while (end > begin && nal[end - 1].toInt() == 0) end--
                if (end > begin) units += nal.copyOfRange(begin, end)
                begin = s
            }
            return units
        }
    }
}
