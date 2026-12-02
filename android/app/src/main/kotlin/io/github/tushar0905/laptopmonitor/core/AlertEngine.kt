package io.github.tushar0905.laptopmonitor.core

data class Thresholds(
    val offlineAfterMs: Long = 3 * 60_000L,
    val tempC: Double = 92.0, val tempClearC: Double = 85.0,
    val memPct: Double = 92.0, val memClearPct: Double = 85.0,
    val diskFreeBytes: Double = 2.0 * 1024 * 1024 * 1024, val diskClearBytes: Double = 3.0 * 1024 * 1024 * 1024,
    val batteryPct: Double = 20.0, val batteryClearPct: Double = 30.0,
    val claudePct: Double = 90.0, val claudeClearPct: Double = 80.0,
    /** Consecutive bad samples before temperature / memory / internet alerts fire (filters one-off spikes). */
    val sustain: Int = 2,
    /** More new devices than this in one check are reported as one summary notification. */
    val newDeviceBurst: Int = 3,
)

sealed class AlertEvent {
    /** Post (or replace) a notification identified by [key]. */
    data class Show(val key: String, val title: String, val text: String, val urgent: Boolean) : AlertEvent()
    /** The condition behind [key] has cleared: remove its notification. */
    data class Clear(val key: String) : AlertEvent()
}

/**
 * Turns successive poll results into notifications. Pure logic, no Android code.
 * Each rule has hysteresis: it fires once when the condition starts and stays quiet until the value has
 * recovered past the separate "clear" threshold, so a value hovering at the limit never spams.
 */
class AlertEngine(private val t: Thresholds = Thresholds()) {
    private val active = mutableSetOf<String>()
    private val streak = mutableMapOf<String, Int>()
    private var lastOkMs: Long? = null
    private var firstFailMs: Long? = null
    private var lastServerAlertMs: Long? = null
    private var lastDeviceSeenMs: Long? = null

    fun isActive(key: String) = key in active

    fun onFailure(nowMs: Long, reason: String): List<AlertEvent> {
        if (firstFailMs == null) firstFailMs = nowMs
        val since = lastOkMs ?: firstFailMs!!
        if (nowMs - since >= t.offlineAfterMs && active.add(OFFLINE)) {
            val text = if (lastOkMs != null) "No contact for ${Format.duration((nowMs - since) / 1000.0)}. $reason" else reason
            return listOf(AlertEvent.Show(OFFLINE, "Laptop unreachable", text, urgent = true))
        }
        return emptyList()
    }

    fun onSuccess(s: Snapshot, nowMs: Long): List<AlertEvent> {
        val out = mutableListOf<AlertEvent>()
        firstFailMs = null
        if (active.remove(OFFLINE)) {
            out += AlertEvent.Clear(OFFLINE)
            out += AlertEvent.Show(BACK_ONLINE, "Laptop back online", Format.statusLine(s), urgent = false)
        }
        lastOkMs = nowMs

        rule(out, STALE, s.stale, !s.stale, 1, "Laptop metrics stopped updating",
            "The laptop answers, but its system sampler is not producing new readings.")

        val tc = s.tempC
        rule(out, TEMP, tc != null && tc >= t.tempC, tc == null || tc < t.tempClearC, t.sustain,
            "Laptop is hot: ${Format.temp(tc)}", if (s.throttling) "The CPU is throttling." else "CPU package temperature.")

        val mp = s.memPct
        rule(out, MEM, mp != null && mp >= t.memPct, mp == null || mp < t.memClearPct, t.sustain,
            "Laptop memory at ${Format.pct(mp)}", "${Format.bytes(s.memUsed)} of ${Format.bytes(s.memTotal)} in use.")

        for (m in s.storage.filter { !it.removable }) {
            val key = "$DISK:${m.mount}"
            val low = m.free < t.diskFreeBytes
            val recovered = m.free > t.diskClearBytes
            rule(out, key, low, recovered, 1,
                "Disk ${m.mount} almost full", "Only ${Format.bytes(m.free)} free of ${Format.bytes(m.total)}.")
        }
        // A mount that disappeared from the report can no longer be judged: clear it.
        val mounts = s.storage.map { "$DISK:${it.mount}" }.toSet()
        active.filter { it.startsWith("$DISK:") && it !in mounts }.forEach { active.remove(it); out += AlertEvent.Clear(it) }

        val b = s.battery
        val low = b != null && !b.acOnline && (b.percent ?: 100.0) <= t.batteryPct
        val okBat = b == null || b.acOnline || (b.percent ?: 100.0) > t.batteryClearPct
        rule(out, BATTERY, low, okBat, 1, "Laptop battery low: ${Format.pct(b?.percent)}", "It is not plugged in.")

        val five = s.ai?.limits?.firstOrNull { it.key == "five_hour" }?.usedPct
        rule(out, CLAUDE, five != null && five >= t.claudePct, five == null || five < t.claudeClearPct, 1,
            "Claude 5-hour limit at ${Format.pct(five)}",
            s.ai?.limits?.firstOrNull { it.key == "five_hour" }?.resetsAtMs?.let { "Resets in ${Format.duration((it - s.serverTime) / 1000.0)}." } ?: "")

        lanRules(out, s.lan)

        // Alerts raised by the Command Center itself: notify only ones newer than what we've already seen.
        val alerts = s.ai?.alerts.orEmpty()
        val newest = alerts.maxOfOrNull { it.createdAt }
        val seen = lastServerAlertMs
        if (seen == null) {
            lastServerAlertMs = newest ?: 0L   // first contact: remember, don't replay history
        } else {
            alerts.filter { it.createdAt > seen && (it.severity == "warning" || it.severity == "critical") && it.rule != "data_cap" }   // data cap: DataCap below
                .sortedBy { it.createdAt }
                .forEach { out += AlertEvent.Show("$SERVER:${it.createdAt}", "Command Center: ${it.severity}", it.title, it.severity == "critical") }
            if (newest != null && newest > seen) lastServerAlertMs = newest
        }
        return out
    }

    private fun lanRules(out: MutableList<AlertEvent>, lan: LanBrief?) {
        if (lan == null) return
        val il = lan.internetLoss; val gl = lan.gatewayLoss
        // The router answers but the internet doesn't: the home connection is down (laptop's own view).
        rule(out, INTERNET, il != null && il >= 100.0 && gl != null && gl < 100.0, il == null || il < 50.0, t.sustain,
            "Home internet is down", "The laptop reaches the router${lan.ssid?.let { " ($it)" } ?: ""}, but nothing on the internet answers.")

        // Devices that joined the Wi-Fi for the first time ever.
        if (lan.devices.isEmpty()) return            // no scan yet: don't take this as the baseline
        val newest = lan.devices.maxOf { it.firstSeen }
        val seen = lastDeviceSeenMs
        if (seen == null) { lastDeviceSeenMs = newest; return }   // first contact: remember, don't replay history
        val fresh = lan.devices.filter { it.firstSeen > seen }.sortedBy { it.firstSeen }
        if (fresh.size > t.newDeviceBurst) {
            out += AlertEvent.Show("$NEW_DEVICE:burst:$newest", "${fresh.size} new devices on your Wi-Fi",
                fresh.joinToString(", ") { it.name ?: it.ip ?: it.mac }, urgent = false)
        } else fresh.forEach {
            val what = it.name ?: if (it.privateMac) "A phone, tablet or laptop" else "An unknown device"
            out += AlertEvent.Show("$NEW_DEVICE:${it.mac}", "New device on your Wi-Fi",
                "$what joined${lan.ssid?.let { s -> " $s" } ?: ""}${it.ip?.let { ip -> " as $ip" } ?: ""}.", urgent = true)
        }
        if (newest > seen) lastDeviceSeenMs = newest
    }

    private fun rule(out: MutableList<AlertEvent>, key: String, bad: Boolean, clear: Boolean, sustain: Int, title: String, text: String) {
        if (bad) {
            val n = (streak[key] ?: 0) + 1
            streak[key] = n
            if (n >= sustain && active.add(key)) out += AlertEvent.Show(key, title, text, urgent = true)
        } else {
            streak[key] = 0
            if (clear && active.remove(key)) out += AlertEvent.Clear(key)
        }
    }

    companion object {
        const val OFFLINE = "offline"; const val BACK_ONLINE = "back_online"; const val STALE = "stale"
        const val TEMP = "temp"; const val MEM = "mem"; const val DISK = "disk"; const val BATTERY = "battery"
        const val CLAUDE = "claude"; const val SERVER = "server"; const val INTERNET = "internet"; const val NEW_DEVICE = "newdev"
    }
}
