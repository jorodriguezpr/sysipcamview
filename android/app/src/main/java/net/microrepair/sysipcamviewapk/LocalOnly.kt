// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import java.io.IOException
import java.net.Inet6Address
import java.net.InetAddress

/**
 * This app connects ONLY to cameras on the local network: private IPv4 (10/8, 172.16/12,
 * 192.168/16), link-local, loopback and IPv6 unique-local / link-local addresses.
 * A camera name is resolved and must give such an address; anything else is refused.
 */
object LocalOnly {

    class NotLocal(host: String) :
        IOException("$host is not on the local network. This app only connects to cameras on your local network.")

    fun isLocal(a: InetAddress): Boolean =
        a.isSiteLocalAddress || a.isLinkLocalAddress || a.isLoopbackAddress ||
            (a is Inet6Address && (a.address[0].toInt() and 0xfe) == 0xfc)

    /** A local address for [host] (blocking DNS lookup for names): call off the main thread. */
    fun resolve(host: String): InetAddress =
        InetAddress.getAllByName(host).firstOrNull { isLocal(it) } ?: throw NotLocal(host)

    /** True when [host] is a numeric local address (no DNS lookup). */
    fun isLocalLiteral(host: String): Boolean =
        Regex("^[0-9.]+$|^[0-9a-fA-F:]+$").matches(host) &&
            try { isLocal(InetAddress.getByName(host)) } catch (_: Exception) { false }
}
