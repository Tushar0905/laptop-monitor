package io.github.tushar0905.laptopmonitor.core

/** One /api/network response: the laptop's view of the Wi-Fi network. */
data class NetSnapshot(
    val serverTime: Long,
    val wifi: WifiLink,
    val quality: Quality,
    val rxBps: Double?, val txBps: Double?,
    val live: List<Rate>,
    val usage: Usage,
    val appsDays: Int,
    val apps: List<AppUse>,
    val devices: Devices,
    val notes: List<String>,
    val cycle: Cycle? = null,
)

/** The ISP billing cycle as tracked by the laptop (decimal GB, like the ISP). */
data class Cycle(
    val startMs: Long, val endMs: Long, val capGb: Double, val alertGb: Double, val usedGb: Double, val projectedGb: Double?,
    val perDayGb: Double? = null, val laptopBytes: Double? = null, val beforeTrackingBytes: Double? = null, val measuredFromMs: Long? = null,
    val containerBytes: Double? = null, val apps: List<AppUse> = emptyList(), val days: List<Pair<String, Double>> = emptyList(),
    val scope: String = "laptop",
)

data class WifiLink(
    val connected: Boolean, val ssid: String?, val bssid: String?, val band: String?, val channel: Int?, val freqMhz: Double?,
    val signalDbm: Double?, val qualityPct: Double?, val rxMbps: Double?, val txMbps: Double?, val widthMhz: Int?, val standard: String?,
    val iface: String?, val ip: String?, val gateway: String?,
)
data class QPoint(val t: Long, val gw: Double?, val inet: Double?, val loss: Double?, val signal: Double?)
data class Quality(val gatewayMs: Double?, val gatewayLoss: Double?, val internetMs: Double?, val internetLoss: Double?,
                   val internetLoss10m: Double?, val target: String?, val checkedAt: Long?, val series: List<QPoint>)
data class Rate(val t: Long, val rx: Double?, val tx: Double?)
data class Bytes(val rx: Double, val tx: Double) { val total get() = rx + tx }
data class DayUse(val day: String, val rx: Double, val tx: Double)
data class HourUse(val hourMs: Long, val rx: Double, val tx: Double)
data class Usage(val today: Bytes, val yesterday: Bytes?, val week: Bytes, val month: Bytes, val days: List<DayUse>, val hours: List<HourUse>,
                 val trackingSince: Long?)
data class AppUse(val name: String, val rx: Double, val tx: Double, val rxBps: Double?, val txBps: Double?)
data class Device(val mac: String, val ip: String?, val hostname: String?, val vendor: String?, val privateMac: Boolean, val online: Boolean,
                  val firstSeen: Long, val lastSeen: Long, val isGateway: Boolean, val isSelf: Boolean)
data class Devices(val scannedAt: Long?, val subnet: String?, val error: String?, val online: Int, val list: List<Device>)

/** The small "lan" block inside /api/mobile, used by the background alerts. */
data class LanBrief(val ssid: String?, val gatewayLoss: Double?, val internetLoss: Double?, val internetMs: Double?, val checkedAt: Long?,
                    val online: Int, val scannedAt: Long?, val devices: List<NewDevice>, val cycle: Cycle? = null)
data class NewDevice(val mac: String, val ip: String?, val name: String?, val firstSeen: Long, val privateMac: Boolean)

object NetModel {
    fun parse(text: String): NetSnapshot {
        val d = Json.parse(text) as? Map<*, *> ?: throw Json.ParseException("not an object")
        val w = d.obj("wifi"); val q = d.obj("quality"); val live = d.obj("live"); val u = d.obj("usage")
        val dv = d.obj("devices"); val apps = d.obj("apps")
        return NetSnapshot(
            serverTime = d.num("server_time")?.toLong() ?: 0L,
            wifi = WifiLink(w.bool("connected") == true, w.str("ssid"), w.str("bssid"), w.str("band"), w.num("channel")?.toInt(), w.num("freq_mhz"),
                w.num("signal_dbm"), w.num("quality_pct"), w.num("rx_mbps"), w.num("tx_mbps"), w.num("width_mhz")?.toInt(), w.str("standard"),
                w.str("iface"), w.str("ip"), w.str("gateway")),
            quality = Quality(q.num("gateway_ms"), q.num("gateway_loss"), q.num("internet_ms"), q.num("internet_loss"), q.num("internet_loss_10m"),
                q.str("target"), q.num("checked_at")?.toLong(),
                q.list("series").mapNotNull { p -> QPoint(p.num("t")?.toLong() ?: return@mapNotNull null, p.num("gw"), p.num("inet"), p.num("loss"), p.num("signal")) }),
            rxBps = live.num("rx_bps"), txBps = live.num("tx_bps"),
            live = live.list("series").mapNotNull { p -> Rate(p.num("t")?.toLong() ?: return@mapNotNull null, p.num("rx"), p.num("tx")) },
            usage = Usage(bytes(u.obj("today")) ?: Bytes(0.0, 0.0), bytes(u.obj("yesterday")), bytes(u.obj("week")) ?: Bytes(0.0, 0.0),
                bytes(u.obj("month")) ?: Bytes(0.0, 0.0),
                u.list("days").mapNotNull { x -> DayUse(x.str("day") ?: return@mapNotNull null, x.num("rx") ?: 0.0, x.num("tx") ?: 0.0) },
                u.list("hours").mapNotNull { x -> HourUse(x.num("hour_ms")?.toLong() ?: return@mapNotNull null, x.num("rx") ?: 0.0, x.num("tx") ?: 0.0) },
                u.num("tracking_since")?.toLong()),
            appsDays = apps.num("days")?.toInt() ?: 1,
            apps = apps.list("list").mapNotNull { a -> AppUse(a.str("name") ?: return@mapNotNull null, a.num("rx") ?: 0.0, a.num("tx") ?: 0.0, a.num("rx_bps"), a.num("tx_bps")) },
            devices = Devices(dv.num("scanned_at")?.toLong(), dv.str("subnet"), dv.str("error"), dv.num("online")?.toInt() ?: 0,
                dv.list("list").mapNotNull { x ->
                    Device(x.str("mac") ?: return@mapNotNull null, x.str("ip"), x.str("hostname"), x.str("vendor"), x.bool("private_mac") == true,
                        x.bool("online") == true, x.num("first_seen")?.toLong() ?: 0L, x.num("last_seen")?.toLong() ?: 0L,
                        x.bool("is_gateway") == true, x.bool("is_self") == true)
                }),
            notes = d.list("notes").mapNotNull { it as? String },
            cycle = cycle(d.obj("cycle")),
        )
    }

    fun cycle(c: Map<String, Any?>?): Cycle? {
        if (c == null) return null
        val start = c.num("start_ms")?.toLong() ?: return null
        val laptop = c.obj("laptop"); val cont = c.obj("containers")
        // The data cap is an optional laptop setting (off = 0): no cap, no cycle.
        val cap = c.num("cap_gb")?.takeIf { it > 0 } ?: return null
        val alert = c.num("alert_gb")?.takeIf { it > 0 } ?: cap
        return Cycle(start, c.num("end_ms")?.toLong() ?: return null, cap, alert,
            c.num("used_gb") ?: return null, c.num("projected_gb"), c.num("per_day_gb"),
            laptop?.let { (it.num("rx") ?: 0.0) + (it.num("tx") ?: 0.0) }, c.obj("before_tracking").num("bytes"), c.num("measured_from_ms")?.toLong(),
            cont?.let { (it.num("rx") ?: 0.0) + (it.num("tx") ?: 0.0) },
            c.list("apps").mapNotNull { a -> AppUse(a.str("name") ?: return@mapNotNull null, a.num("rx") ?: 0.0, a.num("tx") ?: 0.0, null, null) },
            c.list("days").mapNotNull { x -> (x.str("day") ?: return@mapNotNull null) to (x.num("bytes") ?: 0.0) },
            c.str("scope") ?: "laptop")
    }

    fun lan(l: Map<String, Any?>?): LanBrief? = l?.let {
        LanBrief(it.str("ssid"), it.num("gateway_loss"), it.num("internet_loss"), it.num("internet_ms"), it.num("checked_at")?.toLong(),
            it.num("online")?.toInt() ?: 0, it.num("scanned_at")?.toLong(),
            it.list("devices").mapNotNull { x ->
                NewDevice(x.str("mac") ?: return@mapNotNull null, x.str("ip"), x.str("name"), x.num("first_seen")?.toLong() ?: 0L, x.bool("private_mac") == true)
            }, cycle(it.obj("cycle")))
    }

    private fun bytes(m: Map<String, Any?>?): Bytes? = m?.let { Bytes(it.num("rx") ?: 0.0, it.num("tx") ?: 0.0) }

    /** Display name for a LAN device: the owner's nickname, then its own name, then a description. */
    fun deviceName(d: Device, nickname: String?): String = when {
        !nickname.isNullOrBlank() -> nickname
        d.isSelf -> "This laptop" + (d.hostname?.let { " ($it)" } ?: "")
        d.isGateway -> "Router" + (d.vendor?.let { " · ${shortVendor(it)}" } ?: "")
        !d.hostname.isNullOrBlank() -> d.hostname.replace('-', ' ').replace('_', ' ')
        d.vendor != null -> shortVendor(d.vendor) + " device"
        d.privateMac -> "Phone, tablet or laptop"
        else -> "Unknown device"
    }

    /** "New" = first seen in the last 24 h, but not in the very first scan (everything is new then). */
    fun isNew(d: Device, all: List<Device>, now: Long): Boolean {
        if (d.isSelf || d.isGateway || now - d.firstSeen > 86_400_000) return false
        val start = all.minOfOrNull { it.firstSeen } ?: return false
        return d.firstSeen - start > 3_600_000
    }

    /** "Hangzhou Hikvision Digital Technology" -> "Hikvision", "Amazon Technologies" -> "Amazon". */
    fun shortVendor(v: String): String {
        val drop = setOf("hangzhou", "shenzhen", "shanghai", "beijing", "guangdong", "technologies", "technology", "digital", "corporate",
            "corporation", "corp", "inc", "inc.", "co", "co.", "ltd", "ltd.", "limited", "electronics", "communications", "international", "mobile")
        val words = v.split(' ', ',').filter { it.isNotBlank() && it.lowercase() !in drop }
        return words.take(2).joinToString(" ").ifBlank { v }
    }
}
