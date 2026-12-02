package io.github.tushar0905.laptopmonitor.core

import java.net.URLDecoder
import java.net.URLEncoder

/** One linked laptop. [token] is the per-phone device token; the Android layer encrypts it at rest. */
data class Laptop(val id: String, val name: String, val baseUrl: String, val token: String, val addedMs: Long, val unlinked: Boolean = false) {
    val host: String get() = Linking.hostOf(baseUrl)
    /** Never print the token (a stray log line or crash report must not carry it). */
    override fun toString() = "Laptop(id=$id, name=$name, baseUrl=$baseUrl, unlinked=$unlinked)"
}

/** A validated pairing link (QR code / pasted link / manual entry). */
data class PairLink(val baseUrl: String, val code: String, val name: String?) {
    val host: String get() = Linking.hostOf(baseUrl)
}

sealed class LinkResult {
    data class Ok(val link: PairLink) : LinkResult()
    data class Bad(val message: String) : LinkResult()
}

/** Pure logic of linking: deep-link parsing and validation, list serialisation, error text, alert prefixing. */
object Linking {
    const val SCHEME = "laptopmonitor"
    const val CODE_LEN = 8
    const val MAX_NAME = 60
    /** Same alphabet as the laptop agent (no I, L, O, 0, 1). */
    const val ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

    private val HOST = Regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$")

    /**
     * The only place that decides which hosts the app will link to or send a device token to: Tailscale MagicDNS
     * names (*.ts.net), matching the network security config that allows cleartext only for ts.net.
     */
    fun allowedHost(host: String): Boolean = host.length <= 253 && host.endsWith(".ts.net") && host.length > ".ts.net".length && HOST.matches(host)

    /** "http(s)://host[:port]" from user or link input, or null if it is not an allowed laptop address. */
    fun normalizeBaseUrl(raw: String): String? {
        val s = raw.trim().trimEnd('/')
        val m = Regex("^(https?)://([^/:@?#\\s]+)(?::([0-9]{1,5}))?$", RegexOption.IGNORE_CASE).matchEntire(s) ?: return null
        val host = m.groupValues[2].lowercase()
        if (!allowedHost(host)) return null
        val port = m.groupValues[3]
        if (port.isNotEmpty() && port.toInt() !in 1..65535) return null
        return m.groupValues[1].lowercase() + "://" + host + (if (port.isNotEmpty()) ":$port" else "")
    }

    /** Address typed by hand: "name.tailnet.ts.net" (assumed http, as the tailnet is already encrypted) or a full URL. */
    fun normalizeTypedAddress(raw: String): String? {
        val s = raw.trim()
        if (s.isEmpty()) return null
        return normalizeBaseUrl(if (Regex("^[a-zA-Z][a-zA-Z0-9+.-]*://").containsMatchIn(s)) s else "http://$s")
    }

    fun hostOf(baseUrl: String): String = baseUrl.substringAfter("://").substringBefore(':').substringBefore('/')

    fun normalizeCode(raw: String): String = raw.uppercase().filter { it.isLetterOrDigit() }

    fun validCode(code: String) = code.length == CODE_LEN && code.all { it in ALPHABET }

    fun cleanName(raw: String?, fallback: String? = null): String? {
        val n = (raw ?: "").split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ").filter { !it.isISOControl() }.take(MAX_NAME)
        return n.ifEmpty { fallback }
    }

    private fun query(q: String): Map<String, String> {
        val out = LinkedHashMap<String, String>()
        for (part in q.split('&')) {
            if (part.isEmpty()) continue
            val k = part.substringBefore('=')
            val v = part.substringAfter('=', "")
            val dk = try { URLDecoder.decode(k, "UTF-8") } catch (e: Exception) { continue }
            val dv = try { URLDecoder.decode(v, "UTF-8") } catch (e: Exception) { return mapOf("\u0000bad" to "") }
            if (dk !in out) out[dk] = dv
        }
        return out
    }

    /** Parses and strictly validates `laptopmonitor://pair?u=<url>&c=<code>&n=<name>`. */
    fun parseLink(raw: String?): LinkResult {
        val s = (raw ?: "").trim()
        val prefix = "$SCHEME://pair"
        if (!s.startsWith(prefix, ignoreCase = true) || (s.length > prefix.length && s[prefix.length] != '?' && s[prefix.length] != '/'))
            return LinkResult.Bad("This is not a Laptop Monitor link. Make a new one on the laptop (dashboard, Phones, Link a phone).")
        if (s.length > 2000) return LinkResult.Bad("This link is too long to be a Laptop Monitor link.")
        val q = s.substringAfter('?', "").substringBefore('#')
        val params = query(q)
        if ("\u0000bad" in params) return LinkResult.Bad("The link is damaged. Make a new one on the laptop.")
        val u = params["u"] ?: return LinkResult.Bad("The link has no laptop address. Make a new one on the laptop.")
        val base = normalizeBaseUrl(u)
            ?: return LinkResult.Bad("The laptop address in this link is not a Tailscale address (it must end in .ts.net). Check that remote access is turned on on the laptop.")
        val code = normalizeCode(params["c"] ?: "")
        if (!validCode(code)) return LinkResult.Bad("The pairing code in this link is not valid. Make a new one on the laptop.")
        return LinkResult.Ok(PairLink(base, code, cleanName(params["n"])))
    }

    /** Manual fallback: laptop address + 8-character code, checked by the same rules as a link. */
    fun fromManual(address: String, code: String): LinkResult {
        val base = normalizeTypedAddress(address)
            ?: return LinkResult.Bad("Enter the laptop's Tailscale address, like my-laptop.tail1234.ts.net (it ends in .ts.net).")
        val c = normalizeCode(code)
        if (!validCode(c)) return LinkResult.Bad("The code is 8 letters and digits, shown on the laptop under Phones, Link a phone.")
        return LinkResult.Ok(PairLink(base, c, null))
    }

    fun buildLink(l: PairLink): String =
        "$SCHEME://pair?u=${enc(l.baseUrl)}&c=${enc(l.code)}" + (l.name?.let { "&n=${enc(it)}" } ?: "")

    private fun enc(s: String) = URLEncoder.encode(s, "UTF-8").replace("+", "%20")

    // ------------------------------------------------------------------ pairing errors
    /** Plain-language text for a failed POST /api/pair. [serverMsg] is the "error" field of the reply, [retryAfterS] its Retry-After. */
    fun pairError(status: Int, serverMsg: String?, retryAfterS: Int?): String = when {
        status == 429 -> "Too many wrong codes. Try again in ${minutes(retryAfterS)}, or make a new code on the laptop."
        status == 403 && (serverMsg?.contains("pairing code", true) == true) ->
            "Code expired or already used. Make a new one on the laptop."
        status == 403 -> "The laptop refused the connection. Check that Tailscale is on and that remote access is turned on on the laptop."
        status == 401 -> "The laptop refused the request. Make a new code on the laptop and try again."
        status == 404 -> "That address is not a Laptop Monitor agent (or it is too old to link phones)."
        status == 400 || status == 413 -> "The laptop could not read the request. Update the app and the laptop agent."
        status in 502..504 -> "Tailscale reached the laptop, but the Laptop Monitor service is not running."
        else -> "The laptop answered with HTTP $status" + (serverMsg?.let { ": $it" } ?: ".")
    }

    fun minutes(retryAfterS: Int?): String {
        val m = ((retryAfterS ?: 600) + 59) / 60
        return if (m <= 1) "1 min" else "$m min"
    }

    const val UNREACHABLE = "Can't reach the laptop. Is Tailscale on (on this phone and the laptop)?"

    /** Banner for a laptop whose token the laptop no longer accepts. */
    fun unlinkedText(name: String) = "$name was unlinked on the laptop (or its data was reset). Link it again: Add laptop."

    // ------------------------------------------------------------------ storage format
    fun serialize(list: List<Laptop>): String {
        val sb = StringBuilder("{\"v\":1,\"laptops\":[")
        list.forEachIndexed { i, l ->
            if (i > 0) sb.append(',')
            sb.append("{\"id\":").append(q(l.id)).append(",\"name\":").append(q(l.name)).append(",\"url\":").append(q(l.baseUrl))
                .append(",\"token\":").append(q(l.token)).append(",\"added\":").append(l.addedMs).append(",\"unlinked\":").append(l.unlinked).append('}')
        }
        return sb.append("]}").toString()
    }

    /** Tolerant reader: entries that are damaged or point at a disallowed host are dropped, never half-loaded. */
    fun deserialize(text: String?): List<Laptop> {
        if (text.isNullOrBlank()) return emptyList()
        return try {
            Json.parse(text).list("laptops").mapNotNull { e ->
                val url = normalizeBaseUrl(e.str("url") ?: return@mapNotNull null) ?: return@mapNotNull null
                Laptop(e.str("id")?.takeIf { it.isNotEmpty() } ?: return@mapNotNull null,
                    cleanName(e.str("name"), hostOf(url)) ?: hostOf(url), url,
                    e.str("token")?.takeIf { it.isNotEmpty() } ?: return@mapNotNull null,
                    e.num("added")?.toLong() ?: 0L, e.bool("unlinked") == true)
            }
        } catch (e: Exception) { emptyList() }
    }

    private fun q(s: String): String {
        val sb = StringBuilder("\"")
        for (c in s) when {
            c == '"' -> sb.append("\\\""); c == '\\' -> sb.append("\\\\")
            c == '\n' -> sb.append("\\n"); c == '\r' -> sb.append("\\r"); c == '\t' -> sb.append("\\t")
            c.code < 32 -> sb.append("\\u%04x".format(c.code))
            else -> sb.append(c)
        }
        return sb.append('"').toString()
    }

    /** Adds a laptop, or replaces the entry with the same address (re-linking after an unlink on the laptop). */
    fun upsert(list: List<Laptop>, l: Laptop): List<Laptop> =
        if (list.any { it.baseUrl == l.baseUrl }) list.map { if (it.baseUrl == l.baseUrl) l.copy(id = it.id) else it } else list + l

    /**
     * Tailscale's own address ranges: 100.64.0.0/10 (IPv4) and fd7a:115c:a1e0::/48 (IPv6). A device token is sent over
     * plain HTTP only to an address in these, i.e. through the WireGuard tunnel. Without the check, a hostile Wi-Fi whose
     * DNS answers for *.ts.net while Tailscale is off on the phone would receive the token in cleartext.
     */
    fun isTailscaleIp(a: ByteArray): Boolean = when (a.size) {
        4 -> (a[0].toInt() and 0xFF) == 100 && (a[1].toInt() and 0xC0) == 64
        16 -> (a[0].toInt() and 0xFF) == 0xfd && (a[1].toInt() and 0xFF) == 0x7a && (a[2].toInt() and 0xFF) == 0x11 &&
            (a[3].toInt() and 0xFF) == 0x5c && (a[4].toInt() and 0xFF) == 0xa1 && (a[5].toInt() and 0xFF) == 0xe0
        else -> false
    }

    const val NOT_TAILNET = "The laptop's address did not lead into your tailnet, so nothing was sent. Is Tailscale connected on this phone?"

    /**
     * Name for a newly linked laptop. The name comes from the link / the laptop's answer, so it is not trusted: if another
     * linked laptop (different address) already uses it, the host's first label is added so the two can't be confused
     * in the laptop switcher or the share sheet.
     */
    fun uniqueName(name: String, baseUrl: String, existing: List<Laptop>): String {
        val clash = existing.any { it.baseUrl != baseUrl && it.name.equals(name, ignoreCase = true) }
        if (!clash) return name
        val suffix = " (" + hostOf(baseUrl).substringBefore('.').take(30) + ")"
        return name.take(MAX_NAME - suffix.length).trimEnd() + suffix
    }

    /**
     * The list with laptop [id] marked unlinked, or null if nothing changes. [token] is the token the rejected request
     * used: if the laptop was linked again meanwhile (new token, same id) a late 401 of the old token must not mark it.
     */
    fun markUnlinked(list: List<Laptop>, id: String, token: String): List<Laptop>? {
        val cur = list.firstOrNull { it.id == id } ?: return null
        if (cur.unlinked || cur.token != token) return null
        return list.map { if (it.id == id) it.copy(unlinked = true) else it }
    }

    // ------------------------------------------------------------------ alerts
    /**
     * Whether a notification of this app belongs to a laptop that is gone: an alert (tag "<laptop id>:<key>") of a laptop
     * that is not active any more, or an "unlinked:<laptop id>" notice of a laptop that is no longer in the unlinked state
     * (removed on the phone, or linked again).
     */
    fun staleNotification(id: Int, tag: String?, alertId: Int, unlinkedId: Int, active: Set<String>, unlinked: Set<String>): Boolean {
        val t = tag ?: return false
        val owner = t.substringBefore(':', "").ifEmpty { return false }
        return when (id) {
            alertId -> owner !in active
            unlinkedId -> owner == "unlinked" && t.substringAfter(':') !in unlinked
            else -> false
        }
    }

    /** Background alerts of several laptops share one notification list: names go in the title, keys stay unique per laptop. */
    fun prefix(events: List<AlertEvent>, laptop: Laptop): List<AlertEvent> = events.map {
        when (it) {
            is AlertEvent.Show -> AlertEvent.Show("${laptop.id}:${it.key}", "${laptop.name}: ${it.title}", it.text, it.urgent)
            is AlertEvent.Clear -> AlertEvent.Clear("${laptop.id}:${it.key}")
        }
    }
}
