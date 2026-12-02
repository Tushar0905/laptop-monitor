package io.github.tushar0905.laptopmonitor

import io.github.tushar0905.laptopmonitor.core.Laptop
import io.github.tushar0905.laptopmonitor.core.Linking
import io.github.tushar0905.laptopmonitor.core.Model
import io.github.tushar0905.laptopmonitor.core.NetModel
import io.github.tushar0905.laptopmonitor.core.NetSnapshot
import io.github.tushar0905.laptopmonitor.core.Snapshot
import java.io.IOException
import java.net.ConnectException
import java.net.HttpURLConnection
import java.net.SocketTimeoutException
import java.net.UnknownHostException

sealed class Fetch {
    data class Ok(val snap: Snapshot) : Fetch()
    /** [unlinked]: the laptop rejected this phone's token (401). */
    data class Err(val message: String, val unlinked: Boolean = false) : Fetch()
}

sealed class NetFetch {
    data class Ok(val net: NetSnapshot) : NetFetch()
    data class Err(val message: String, val unlinked: Boolean = false) : NetFetch()
}

private sealed class Text {
    data class Ok(val body: String) : Text()
    data class Err(val message: String, val unlinked: Boolean = false) : Text()
}

/** Blocking GETs of the laptop's read-only API. Call from a background thread only. */
object Api {
    private const val MAX_BYTES = 512 * 1024

    fun fetch(l: Laptop): Fetch = when (val r = get(l, "/api/mobile")) {
        is Text.Ok -> try { Fetch.Ok(Model.parse(r.body)) } catch (e: Exception) { Fetch.Err("The laptop sent data this app can't read.") }
        is Text.Err -> Fetch.Err(r.message, r.unlinked)
    }

    fun fetchNetwork(l: Laptop, days: Int): NetFetch = when (val r = get(l, "/api/network?days=$days")) {
        is Text.Ok -> try { NetFetch.Ok(NetModel.parse(r.body)) } catch (e: Exception) { NetFetch.Err("The laptop sent network data this app can't read.") }
        is Text.Err -> NetFetch.Err(r.message, r.unlinked)
    }

    /** A GET with the laptop's bearer token. A 401 marks the laptop as unlinked (see [Laptops.markUnlinked]). */
    private fun get(l: Laptop, path: String): Text {
        var c: HttpURLConnection? = null
        return try {
            c = Net.open(l.baseUrl, path).apply {
                connectTimeout = 8000; readTimeout = 8000
                setRequestProperty("Accept", "application/json")
                setRequestProperty("Authorization", "Bearer ${l.token}")
            }
            val code = c.responseCode
            if (code != 200) {
                if (code == 401) { Laptops.markUnlinked(l); return Text.Err(Linking.unlinkedText(l.name), unlinked = true) }
                return Text.Err(when (code) {
                    403 -> "The laptop refused the request (403). Is Tailscale connected on this phone, and remote access on for the laptop?"
                    404 -> "The laptop's agent is too old for this app (no ${path.substringBefore('?')})."
                    502, 503, 504 -> "Tailscale reached the laptop, but the dashboard service is not running ($code)."
                    else -> "The laptop answered with HTTP $code."
                })
            }
            val bytes = c.inputStream.use { s ->
                val buf = java.io.ByteArrayOutputStream(); val chunk = ByteArray(8192); var n: Int
                while (s.read(chunk).also { n = it } >= 0) {
                    buf.write(chunk, 0, n)
                    if (buf.size() > MAX_BYTES) throw IOException("response too large")
                }
                buf.toByteArray()
            }
            Text.Ok(String(bytes, Charsets.UTF_8))
        } catch (e: NotTailnetException) {
            Text.Err(Linking.NOT_TAILNET)
        } catch (e: UnknownHostException) {
            Text.Err(Linking.UNREACHABLE)
        } catch (e: ConnectException) {
            Text.Err("Laptop not reachable. It may be asleep, off or offline, or Tailscale is off.")
        } catch (e: SocketTimeoutException) {
            Text.Err("The laptop did not answer in time. It may be asleep or the network is slow.")
        } catch (e: Exception) {
            Text.Err("Connection problem: ${e.javaClass.simpleName}${e.message?.let { ": $it" } ?: ""}")
        } finally {
            c?.disconnect()
        }
    }
}
