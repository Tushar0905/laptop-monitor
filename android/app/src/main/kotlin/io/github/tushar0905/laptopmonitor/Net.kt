package io.github.tushar0905.laptopmonitor

import io.github.tushar0905.laptopmonitor.core.Linking
import java.io.IOException
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.Proxy
import java.net.URL

/** The laptop's address did not resolve into the tailnet (e.g. Tailscale is off and the network's DNS answered). */
class NotTailnetException : IOException(Linking.NOT_TAILNET)

/** The one place that opens connections to a laptop (pairing, API, files). Blocking: background threads only. */
object Net {
    /**
     * Opens [baseUrl] + [path] with no redirects and no proxy (a device token must go only to the laptop itself, never
     * to a proxy set on the Wi-Fi). Plain-HTTP addresses must resolve only to Tailscale IPs: that traffic is protected by
     * the WireGuard tunnel and by nothing else. HTTPS is protected by the certificate of the laptop's ts.net name.
     */
    fun open(baseUrl: String, path: String): HttpURLConnection {
        val url = URL(baseUrl + path)
        if (!Linking.allowedHost(url.host)) throw IOException("not a Tailscale address")
        if (url.protocol.equals("http", ignoreCase = true)) {
            val addrs = InetAddress.getAllByName(url.host)
            if (addrs.isEmpty() || !addrs.all { Linking.isTailscaleIp(it.address) }) throw NotTailnetException()
        }
        return (url.openConnection(Proxy.NO_PROXY) as HttpURLConnection).apply { instanceFollowRedirects = false; useCaches = false }
    }
}
