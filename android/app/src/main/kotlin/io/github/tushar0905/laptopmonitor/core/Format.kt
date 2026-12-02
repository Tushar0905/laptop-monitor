package io.github.tushar0905.laptopmonitor.core

import kotlin.math.abs
import kotlin.math.roundToLong

object Format {
    const val DASH = "—"

    fun bytes(n: Double?): String {
        if (n == null) return DASH
        val u = arrayOf("B", "KB", "MB", "GB", "TB")
        var v = n; var i = 0
        while (abs(v) >= 1024 && i < u.size - 1) { v /= 1024; i++ }
        return (if (v >= 100 || i == 0) "%.0f" else "%.1f").format(v) + " " + u[i]
    }

    fun rate(n: Double?) = if (n == null) DASH else bytes(n) + "/s"

    fun pct(n: Double?, decimals: Int = 0) = if (n == null) DASH else "%.${decimals}f%%".format(n)

    fun temp(c: Double?) = if (c == null) DASH else "${c.roundToLong()}°C"

    fun duration(seconds: Double?): String {
        if (seconds == null || seconds < 0) return DASH
        val s = seconds.toLong()
        val d = s / 86400; val h = s % 86400 / 3600; val m = s % 3600 / 60
        return when { d > 0 -> "${d}d ${h}h"; h > 0 -> "${h}h ${m}m"; else -> "${m}m" }
    }

    fun ago(thenMs: Long, nowMs: Long): String {
        val s = ((nowMs - thenMs) / 1000).coerceAtLeast(0)
        return when { s < 60 -> "${s}s ago"; s < 3600 -> "${s / 60}m ago"; s < 86400 -> "${s / 3600}h ago"; else -> "${s / 86400}d ago" }
    }

    fun compact(n: Double?): String = when {
        n == null -> DASH
        n >= 1e9 -> "%.1fB".format(n / 1e9)
        n >= 1e6 -> "%.1fM".format(n / 1e6)
        n >= 1e3 -> "%.1fk".format(n / 1e3)
        else -> n.roundToLong().toString()
    }

    fun money(n: Double?) = if (n == null) DASH else "$%.2f".format(n)

    fun ms(v: Double?) = if (v == null) DASH else if (v < 10) "%.1f ms".format(v) else "%.0f ms".format(v)

    fun mbps(v: Double?) = if (v == null) DASH else "%.0f Mbps".format(v)

    /** Wi-Fi signal in words (dBm thresholds commonly used for Wi-Fi). */
    fun signal(dbm: Double?) = when {
        dbm == null -> DASH
        dbm >= -55 -> "Excellent"
        dbm >= -67 -> "Good"
        dbm >= -75 -> "Fair"
        else -> "Weak"
    }

    /** Signal strength as 0-100 for a bar: -100 dBm = 0, -50 dBm or better = 100. */
    fun signalPct(dbm: Double?) = if (dbm == null) 0.0 else (2 * (dbm + 100)).coerceIn(0.0, 100.0)

    /** One line for the always-on notification. */
    fun statusLine(s: Snapshot): String {
        val parts = mutableListOf("CPU ${pct(s.cpuPct)}", temp(s.tempC), "Mem ${pct(s.memPct)}")
        s.battery?.let { b -> parts += "Bat ${pct(b.percent)}" + if (b.acOnline) "⚡" else "" }
        s.storage.firstOrNull { it.mount == "/" }?.let { parts += "/ ${bytes(it.free)} free" }
        s.lan?.cycle?.let { parts += "Data ${"%,.0f".format(it.usedGb)}/${"%,.0f".format(it.capGb)} GB" }
        return parts.joinToString(" · ")
    }
}
