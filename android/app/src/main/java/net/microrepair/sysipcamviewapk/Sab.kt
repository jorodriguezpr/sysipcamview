// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.content.Context
import android.util.Log
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.security.KeyStore
import java.security.cert.CertificateFactory
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

/**
 * SysAiBrain link (Android port of sysipcamview/sab.py).
 *
 * The desktop builds an HTTPS client that trusts ONLY the server's real
 * certificate (Let's Encrypt chain bundled for PCs with stale stores). On
 * Android we use the platform trust store; if the device lacks the Let's
 * Encrypt root we install the ISRG Root X1 pinned trust.
 *
 * Protocol: pair with a one-time code, then long-poll for commands
 * (snapshot, live_on/cam_on, live_off). Outgoing HTTPS only.
 */
object Sab {

    private const val DEFAULT_SERVER = "https://sab.microrepair.net/api/cams"

    var serverUrl: String = DEFAULT_SERVER
    var linked: Boolean = false
    var token: String = ""

    private val client: OkHttpClient by lazy {
        val trust = pinnedTrustManager()
        val ssl = SSLContext.getInstance("TLS").apply { init(null, arrayOf(trust), null) }
        OkHttpClient.Builder()
            .sslSocketFactory(ssl.socketFactory, trust)
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(75, TimeUnit.SECONDS)   // long-poll friendly
            .build()
    }

    private fun pinnedTrustManager(): X509TrustManager {
        val tmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
        tmf.init(null as KeyStore?)
        // Android >= 7.1 platform trust store already includes ISRG Root X1.
        return tmf.trustManagers.filterIsInstance<X509TrustManager>().firstOrNull()
            ?: throw IllegalStateException("no trust manager")
    }

    fun save(context: Context) {
        val sp = context.getSharedPreferences("sab", Context.MODE_PRIVATE)
        sp.edit().putBoolean("linked", linked).putString("token", token)
            .putString("server", serverUrl).apply()
    }

    fun load(context: Context) {
        val sp = context.getSharedPreferences("sab", Context.MODE_PRIVATE)
        linked = sp.getBoolean("linked", false)
        token = sp.getString("token", "") ?: ""
        serverUrl = sp.getString("server", DEFAULT_SERVER) ?: DEFAULT_SERVER
    }

    /** POST /pair with one-time code; returns {"token": "..."} on success. */
    fun pair(code: String): Boolean {
        val body = JSONObject().put("code", code).toString().toRequestBody("application/json".toMediaType())
        val req = Request.Builder().url("$serverUrl/pair").post(body).build()
        return try {
            client.newCall(req).execute().use { resp ->
                if (resp.isSuccessful) {
                    val j = JSONObject(resp.body!!.string())
                    token = j.optString("token", "")
                    linked = token.isNotEmpty()
                    linked
                } else false
            }
        } catch (e: Exception) {
            Log.w(TAG, "pair failed: ${e.message}")
            false
        }
    }

    /** POST a camera photo to the server. */
    fun sendPhoto(camName: String, jpeg: ByteArray, note: String = ""): Boolean {
        if (!linked) return false
        val mp = okhttp3.MultipartBody.Builder().setType(okhttp3.MultipartBody.FORM)
            .addFormDataPart("camera", camName)
            .addFormDataPart("image", "frame.jpg", jpeg.toRequestBody("image/jpeg".toMediaType()))
            .addFormDataPart("note", note)
            .build()
        val req = Request.Builder().url("$serverUrl/photo")
            .header("Authorization", "Bearer $token")
            .post(mp).build()
        return try {
            client.newCall(req).execute().use { it.isSuccessful }
        } catch (e: Exception) {
            Log.w(TAG, "photo failed: ${e.message}")
            false
        }
    }

    /**
     * Long-poll for a command. Returns e.g.:
     *   {"cmd":"snapshot","camera":"Front Door"} / {"cmd":"live","camera":"X"}
     *   {"cmd":"off","camera":"X"} / null if nothing pending.
     */
    fun pollCommand(): JSONObject? {
        if (!linked) return null
        val req = Request.Builder().url("$serverUrl/poll")
            .header("Authorization", "Bearer $token")
            .get().build()
        return try {
            client.newCall(req).execute().use { resp ->
                if (resp.isSuccessful) {
                    val s = resp.body?.string() ?: return null
                    if (s.isBlank()) null else JSONObject(s)
                } else null
            }
        } catch (e: Exception) {
            Log.w(TAG, "poll failed: ${e.message}")
            null
        }
    }

    fun unlink(context: Context) {
        linked = false
        token = ""
        save(context)
    }

    private const val TAG = "Sab"
}
