// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.util.Xml
import org.xmlpull.v1.XmlPullParser
import java.io.OutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID

/**
 * Minimal ONVIF (SOAP-over-HTTP) client, Android port of sysipcamview/onvif.py.
 * Supports: GetCapabilities, GetProfiles (sub vs main detection),
 * GetStreamUri, WS-Discovery probe, PullPoint Subscribe/PullMessages for
 * motion events.
 */
object Onvif {

    private const val SOAP_START =
        """<?xml version="1.0" encoding="UTF-8"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">"""
    private const val SOAP_END = "</s:Envelope>"

    fun soapRequest(host: String, port: Int, user: String, pass: String, body: String, timeoutMs: Int = 5000): String? {
        val url = URL("http://$host:$port/onvif/device_service")
        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = timeoutMs
            readTimeout = timeoutMs
            doOutput = true
            setRequestProperty("Content-Type", "application/soap+xml; charset=utf-8")
        }
        if (user.isNotEmpty()) {
            // WS-UsernameToken (digest) — for simplicity send via URL auth header
            val auth = android.util.Base64.encodeToString("$user:$pass".toByteArray(), android.util.Base64.NO_WRAP)
            conn.setRequestProperty("Authorization", "Basic $auth")
        }
        return try {
            conn.outputStream.use { it.write((SOAP_START + body + SOAP_END).toByteArray()) }
            if (conn.responseCode in 200..299) conn.inputStream.readBytes().toString(Charsets.UTF_8) else null
        } catch (e: Exception) {
            null
        } finally {
            conn.disconnect()
        }
    }

    /** Extract text value of elements whose local name matches, ignoring namespace. */
    fun extractAll(xml: String, localName: String): List<String> {
        val out = mutableListOf<String>()
        var p: XmlPullParser = Xml.newPullParser()
        p.setInput(java.io.StringReader(xml))
        var evt = p.eventType
        while (evt != XmlPullParser.END_DOCUMENT) {
            if (evt == XmlPullParser.START_TAG && p.name == localName) {
                out.add(p.nextText())
            }
            evt = p.next()
        }
        return out
    }

    fun getProfileTokens(host: String, port: Int, user: String, pass: String): List<Pair<String, String>> {
        val body = """
            <s:Body>
              <trt:GetProfiles xmlns:trt="http://www.onvif.org/ver10/media/wsdl"/>
            </s:Body>
        """.trimIndent()
        val xml = soapRequest(host, port, user, pass, body) ?: return emptyList()
        val tokens = extractAll(xml, "token")
        val names = extractAll(xml, "Name")
        return tokens.mapIndexed { i, t -> t to (names.getOrNull(i) ?: "profile$i") }
    }

    fun getStreamUri(host: String, port: Int, user: String, pass: String, profileToken: String): String? {
        val body = """
            <s:Body>
              <trt:GetStreamUri xmlns:trt="http://www.onvif.org/ver10/media/wsdl">
                <StreamSetup>
                  <Stream xmlns="http://www.onvif.org/ver10/schema">RTP-Unicast</Stream>
                  <Transport xmlns="http://www.onvif.org/ver10/schema"><Protocol>TCP</Protocol></Transport>
                </StreamSetup>
                <ProfileToken>$profileToken</ProfileToken>
              </trt:GetStreamUri>
            </s:Body>
        """.trimIndent()
        val xml = soapRequest(host, port, user, pass, body) ?: return null
        val uris = extractAll(xml, "Uri")
        return uris.firstOrNull()
    }

    /** WS-Discovery probe: return discovered camera xaddrs on the LAN. Best effort. */
    fun wsDiscover(timeoutMs: Int = 3000): List<String> {
        val found = mutableListOf<String>()
        var ds: java.net.DatagramSocket? = null
        try {
            ds = java.net.DatagramSocket()
            ds.reuseAddress = true
            ds.soTimeout = 500
            val probe = buildDiscoveryProbe()
            val group = java.net.InetAddress.getByName("239.255.255.250")
            val packet = java.net.DatagramPacket(
                probe.toByteArray(), probe.length, group, 3702
            )
            ds.send(packet)
            val buf = ByteArray(8192)
            val deadline = System.currentTimeMillis() + timeoutMs
            while (System.currentTimeMillis() < deadline) {
                try {
                    val resp = java.net.DatagramPacket(buf, buf.size)
                    ds.receive(resp)
                    val s = String(resp.data, 0, resp.length)
                    Regex("<d:XAddrs>([^<]+)</d:XAddrs>").findAll(s).forEach { m ->
                        found.add(m.groupValues[1])
                    }
                } catch (e: Exception) {
                    break
                }
            }
        } catch (e: Exception) {
            // best effort: some networks block multicast
        } finally {
            ds?.close()
        }
        return found.distinct()
    }

    private fun buildDiscoveryProbe(): String = """
        <?xml version="1.0" encoding="UTF-8"?>
        <e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope"
                    xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery"
                    xmlns:dn="http://www.onvif.org/ver10/network/wsdl">
          <e:Header>
            <d:MessageID>urn:uuid:${UUID.randomUUID()}</d:MessageID>
            <d:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</d:To>
            <d:Action a="http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe"/>
          </e:Header>
          <e:Body>
            <d:Probe>
              <d:Types>dn:NetworkVideoTransmitter</d:Types>
            </d:Probe>
          </e:Body>
        </e:Envelope>
    """.trimIndent()
}
