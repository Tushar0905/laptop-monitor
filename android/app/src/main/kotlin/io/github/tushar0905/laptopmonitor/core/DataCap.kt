package io.github.tushar0905.laptopmonitor.core

/**
 * Billing-cycle data alerts: once per cycle at the alert level and once at the cap. Both are optional settings on the laptop (off by default);
 * the laptop reports no cycle when no cap is set, and then none of this runs.
 * [notified] holds keys already shown and is persisted by the caller, so an app restart doesn't repeat them;
 * the first successful sync after crossing the level shows the alert (that is "as soon as the app connects").
 */
object DataCap {
    fun events(c: Cycle?, notified: MutableSet<String>): List<AlertEvent> {
        if (c == null) return emptyList()
        val out = mutableListOf<AlertEvent>()
        val scope = if (c.scope == "laptop") " (measured on the laptop)" else ""
        if (c.usedGb >= c.alertGb && notified.add("datacap:alert:${c.startMs}") && c.usedGb < c.capGb) {
            out += AlertEvent.Show("datacap:alert:${c.startMs}", "${gb(c.usedGb)} of ${gb(c.capGb)} used",
                "Data usage passed your ${gb(c.alertGb)} alert level this billing cycle$scope. ${remaining(c)}", urgent = true)
        }
        if (c.usedGb >= c.capGb && notified.add("datacap:cap:${c.startMs}")) {
            notified.add("datacap:alert:${c.startMs}")
            out += AlertEvent.Show("datacap:cap:${c.startMs}", "Data cap reached: ${gb(c.usedGb)} of ${gb(c.capGb)}",
                "The monthly ${gb(c.capGb)} is used up$scope.", urgent = true)
        }
        // forget keys of old cycles
        notified.removeAll { it.startsWith("datacap:") && !it.endsWith(":${c.startMs}") }
        return out
    }

    fun remaining(c: Cycle) = "${gb((c.capGb - c.usedGb).coerceAtLeast(0.0))} left until the cap."

    fun gb(v: Double): String = if (v >= 100) "%,.0f GB".format(v) else "%.1f GB".format(v)

    /** 0 = fine, 1 = past the alert level, 2 = cap reached. */
    fun level(c: Cycle) = when { c.usedGb >= c.capGb -> 2; c.usedGb >= c.alertGb -> 1; else -> 0 }
}
