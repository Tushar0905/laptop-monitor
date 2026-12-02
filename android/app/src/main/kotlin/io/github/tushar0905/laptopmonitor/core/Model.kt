package io.github.tushar0905.laptopmonitor.core

/** One /api/mobile response from the laptop's Command Center. Every metric may be null (not measurable). */
data class Snapshot(
    val serverTime: Long,
    val stale: Boolean,
    val host: String?,
    val uptimeS: Double?,
    val cpuPct: Double?,
    val load: List<Double>,
    val freqMhz: Double?,
    val tempC: Double?,
    val throttling: Boolean,
    val memPct: Double?,
    val memUsed: Double?,
    val memTotal: Double?,
    val swapPct: Double?,
    val swapUsed: Double?,
    val swapTotal: Double?,
    val battery: Battery?,
    val netRx: Double?,
    val netTx: Double?,
    val diskRead: Double?,
    val diskWrite: Double?,
    val storage: List<Mount>,
    val series: List<Point>,
    val topCpu: List<Proc>,
    val topMem: List<Proc>,
    val ai: Ai?,
    val lan: LanBrief? = null,
)

data class Battery(val percent: Double?, val status: String?, val acOnline: Boolean, val healthPct: Double?, val secondsRemaining: Double?)
data class Mount(val mount: String, val free: Double, val total: Double, val percent: Double, val removable: Boolean)
data class Point(val t: Long, val cpu: Double?, val mem: Double?, val temp: Double?)
data class Proc(val name: String, val cpu: Double?, val rss: Double?, val category: String?)
data class Limit(val key: String, val label: String, val usedPct: Double?, val resetsAtMs: Long?)
data class Session(val project: String, val status: String?, val model: String?)
data class ServerAlert(val severity: String, val title: String, val createdAt: Long, val rule: String? = null)
data class Ai(
    val costUsd: Double?, val requests: Double?, val tokens: Double?, val topModel: String?,
    val limits: List<Limit>, val sessions: List<Session>, val alerts: List<ServerAlert>,
)

object Model {
    fun parse(text: String): Snapshot {
        val d = Json.parse(text) as? Map<*, *> ?: throw Json.ParseException("not an object")
        val cpu = d.obj("cpu"); val mem = d.obj("mem"); val bat = d.obj("battery")
        val battery = if (bat?.bool("present") == true)
            Battery(bat.num("percent"), bat.str("status"), bat.bool("ac_online") == true, bat.num("health_pct"), bat.num("seconds_remaining"))
        else null
        return Snapshot(
            serverTime = d.num("server_time")?.toLong() ?: 0L,
            stale = d.bool("stale") ?: true,
            host = d.str("host"),
            uptimeS = d.num("uptime_s"),
            cpuPct = cpu.num("total"),
            load = cpu.list("load").mapNotNull { it as? Double },
            freqMhz = cpu.num("freq_mhz"),
            tempC = cpu.num("temp_c"),
            throttling = cpu.bool("throttling") == true,
            memPct = mem.num("percent"), memUsed = mem.num("used"), memTotal = mem.num("total"),
            swapPct = mem.num("swap_percent"), swapUsed = mem.num("swap_used"), swapTotal = mem.num("swap_total"),
            battery = battery,
            netRx = d.obj("net").num("rx_bps"), netTx = d.obj("net").num("tx_bps"),
            diskRead = d.obj("disk_io").num("read_bps"), diskWrite = d.obj("disk_io").num("write_bps"),
            storage = d.list("storage").mapNotNull { m ->
                val mount = m.str("mount") ?: return@mapNotNull null
                Mount(mount, m.num("free") ?: return@mapNotNull null, m.num("total") ?: return@mapNotNull null,
                    m.num("percent") ?: 0.0, m.bool("removable") == true)
            },
            series = d.list("series").mapNotNull { p ->
                Point(p.num("t")?.toLong() ?: return@mapNotNull null, p.num("cpu"), p.num("mem"), p.num("temp"))
            },
            topCpu = procs(d.list("top_cpu")),
            topMem = procs(d.list("top_mem")),
            ai = d.obj("ai")?.let { ai(it) },
            lan = NetModel.lan(d.obj("lan")),
        )
    }

    private fun procs(l: List<Any?>) = l.mapNotNull { p -> Proc(p.str("name") ?: return@mapNotNull null, p.num("cpu"), p.num("rss"), p.str("category")) }

    private fun ai(a: Map<String, Any?>): Ai {
        val today = a.obj("today"); val lim = a.obj("limits")
        return Ai(
            costUsd = today.num("cost_usd"), requests = today.num("requests"), tokens = today.num("total"),
            topModel = a.obj("top_model").str("display_name"),
            limits = listOf("five_hour" to "5-hour limit", "seven_day" to "Weekly limit").map { (k, label) ->
                val w = lim.obj(k); Limit(k, label, w.num("used_pct"), w.num("resets_at_ms")?.toLong())
            },
            sessions = a.list("sessions").map { s -> Session(s.str("project") ?: "session", s.str("status"), s.str("model")) },
            alerts = a.list("alerts").mapNotNull { x ->
                ServerAlert(x.str("severity") ?: "info", x.str("title") ?: return@mapNotNull null, x.num("created_at")?.toLong() ?: 0L, x.str("rule"))
            },
        )
    }
}
