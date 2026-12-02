package io.github.tushar0905.laptopmonitor

import android.app.AlertDialog
import android.content.Intent
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.InputType
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import io.github.tushar0905.laptopmonitor.core.DataCap
import io.github.tushar0905.laptopmonitor.core.Device
import io.github.tushar0905.laptopmonitor.core.Format
import io.github.tushar0905.laptopmonitor.core.Linking
import io.github.tushar0905.laptopmonitor.core.NetModel
import io.github.tushar0905.laptopmonitor.core.NetSnapshot
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors

/**
 * The Network tab: the home Wi-Fi as the laptop sees it (link, internet quality, devices, its own usage) plus this
 * phone's own Wi-Fi / mobile data usage. Polls /api/network every 5 s while visible; phone stats every 60 s.
 */
class NetworkPage(private val a: MainActivity) {
    private val pal = a.pal
    private val main = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()
    private val phone = PhoneStats(a)
    @Volatile private var inflight = false
    private var visible = false
    private var fails = 0
    private var net: NetSnapshot? = null
    private var phoneRes: PhoneStats.Result? = null
    private var phoneAt = 0L
    private var showOffline = false
    var lastError: String? = null; private set
    var lastOkAt = 0L; private set
    var onStatus: (() -> Unit)? = null

    val view: LinearLayout = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }

    private lateinit var wifiBox: LinearLayout
    private lateinit var cycleBox: LinearLayout
    private lateinit var cycleCard: View
    private lateinit var cycleChart: BarChart
    private lateinit var cycleSel: TextView
    private var cycleStart: Long? = null
    private lateinit var inetBox: LinearLayout
    private lateinit var latency: LineChart
    private lateinit var liveBox: LinearLayout
    private lateinit var liveChart: LineChart
    private val rangeBtns = mutableMapOf<Int, TextView>()
    private lateinit var laptopUse: LinearLayout
    private lateinit var laptopBars: BarChart
    private lateinit var laptopSel: TextView
    private lateinit var phoneUse: LinearLayout
    private lateinit var phoneBars: BarChart
    private lateinit var phoneSel: TextView
    private lateinit var appsBox: LinearLayout
    private lateinit var devBox: LinearLayout

    init { build() }

    fun show() { visible = true; tick(); phoneTick(force = phoneRes?.access != phone.hasUsageAccess()) }
    fun hide() { visible = false; main.removeCallbacksAndMessages(null) }
    fun destroy() { io.shutdownNow() }

    // ------------------------------------------------------------------ polling
    private fun tick() {
        if (!visible || inflight) return
        val l = a.laptop; val days = a.prefs.netDays
        if (l.unlinked) { lastError = Linking.unlinkedText(l.name); onStatus?.invoke(); return }
        inflight = true
        io.execute {
            val r = Api.fetchNetwork(l, days)
            main.post {
                inflight = false
                when (r) {
                    is NetFetch.Ok -> {
                        net = r.net; fails = 0; lastError = null; lastOkAt = System.currentTimeMillis(); render()
                        r.net.cycle?.let { cy -> io.execute { Notifier.dataCap(a, l, cy) } }
                    }
                    is NetFetch.Err -> { fails++; lastError = r.message }
                }
                onStatus?.invoke()
                if (visible) main.postDelayed(::tick, if (fails == 0) 5000L else minOf(30_000L, 5000L shl minOf(fails, 3)))
            }
        }
    }

    private val phoneRunnable = Runnable { phoneTick() }

    private fun phoneTick(force: Boolean = false) {
        if (!visible) return
        main.removeCallbacks(phoneRunnable)
        main.postDelayed(phoneRunnable, 60_000)
        val now = System.currentTimeMillis()
        if (!force && now - phoneAt < 55_000) { renderPhone(); return }
        phoneAt = now
        val days = a.prefs.netDays; val cycleStart = net?.cycle?.startMs
        io.execute {
            val r = phone.collect(days, cycleStart)
            main.post { phoneRes = r; renderPhone(); renderApps(); renderWifi(); renderCycle() }
        }
    }

    private fun setDays(d: Int) {
        a.prefs.netDays = d
        rangeBtns.forEach { (k, b) -> a.segStyle(b, k == d) }
        laptopSel.text = LAPTOP_HINT; phoneSel.text = PHONE_HINT
        main.removeCallbacksAndMessages(null); inflight = false
        tick(); phoneTick(force = true)
    }

    // ------------------------------------------------------------------ rendering
    private fun render() {
        renderCycle(); renderWifi(); renderInternet(); renderLive(); renderLaptopUsage(); renderApps(); renderDevices()
    }

    private fun renderCycle() {
        val n = net ?: return
        // Optional feature: the card exists only while the laptop reports a data cap (off by default).
        val c = n.cycle ?: run { cycleCard.visibility = View.GONE; cycleBox.removeAllViews(); return }
        cycleCard.visibility = View.VISIBLE
        if (cycleStart != c.startMs) { cycleStart = c.startMs; if (phoneRes?.access != false) phoneTick(force = true) }
        cycleBox.removeAllViews()
        val lv = DataCap.level(c)
        val color = if (lv == 0) pal.ink else pal.levelColor(lv)
        cycleBox.addView(a.text("${DataCap.gb(c.usedGb)} of ${DataCap.gb(c.capGb)}", 24f, color, bold = true))
        val df = SimpleDateFormat("EEE d MMM", Locale.getDefault())
        val left = (c.endMs - n.serverTime) / 86_400_000.0
        cycleBox.addView(a.muted("Billing cycle ${SimpleDateFormat("d MMM", Locale.getDefault()).format(Date(c.startMs))} – ${df.format(Date(c.endMs - 1))} · " +
            "resets in ${if (left < 1) "under a day" else "%.0f days".format(left)}"))
        val bar = BarView(a, pal).apply { value = c.usedGb / c.capGb * 100; this.color = if (lv == 0) pal.c1 else pal.levelColor(lv) }
        cycleBox.addView(bar, a.lp(top = 10))
        cycleBox.addView(a.muted("Alert at ${DataCap.gb(c.alertGb)} (${"%.0f".format(c.alertGb / c.capGb * 100)}% of the cap) · ${DataCap.remaining(c)}").apply { setPadding(0, a.dpi(6), 0, 0) })
        cycleBox.addView(a.row3("Per day" to (c.perDayGb?.let { DataCap.gb(it) } ?: "—"), "Projected" to (c.projectedGb?.let { DataCap.gb(it) } ?: "—"),
            "Measured since" to (c.measuredFromMs?.let { SimpleDateFormat("d MMM", Locale.getDefault()).format(Date(it)) } ?: "—")).first)

        cycleBox.addView(a.heading("Where it went"))
        val used = (c.usedGb * 1e9).coerceAtLeast(1.0)
        val laptop = c.laptopBytes ?: 0.0
        cycleBox.addView(a.meter("This laptop", gbBytes(laptop), laptop / used * 100, 0))
        c.containerBytes?.takeIf { it > 1e8 }?.let { cycleBox.addView(a.meter("  of which Docker containers", gbBytes(it), it / used * 100, 0)) }
        val pw = phoneRes?.cycleWifi?.total
        when {
            pw != null -> cycleBox.addView(a.meter("This phone (all Wi-Fi, not counted above)", gbBytes(pw), pw / used * 100, 0))
            phoneRes?.access == false -> cycleBox.addView(a.listRow("This phone", "needs usage access", null))
        }
        cycleBox.addView(a.listRow("Other devices", "only the router counts these", null))
        c.beforeTrackingBytes?.takeIf { it > 1e9 }?.let {
            cycleBox.addView(a.muted("${gbBytes(it)} of the laptop's total happened before tracking started (counted from the laptop's own counters since it last booted" +
                (c.measuredFromMs?.let { m -> ", ${SimpleDateFormat("d MMM HH:mm", Locale.getDefault()).format(Date(m))}" } ?: "") + "). Earlier days of this cycle weren't measured.").apply { setPadding(0, a.dpi(6), 0, 0) })
        }
        if (c.apps.isNotEmpty()) {
            cycleBox.addView(a.heading("Laptop: apps and services this cycle (since tracking)"))
            val top = c.apps.first().let { it.rx + it.tx }.coerceAtLeast(1.0)
            c.apps.take(8).forEach { x -> cycleBox.addView(a.meter(x.name, "↓ ${Format.bytes(x.rx)} · ↑ ${Format.bytes(x.tx)}", (x.rx + x.tx) / top * 100, 0)) }
        }
        if (c.days.size > 1) {
            cycleBox.addView(a.heading("Laptop per day (tracked)"))
            cycleChart.set(c.days.map { it.second to 0.0 }, c.days.map { it.first.takeLast(2).trimStart('0') }, pal.c1 to pal.c2, "Laptop data per day this cycle")
            cycleChart.onSelect = { i -> c.days.getOrNull(i)?.let { cycleSel.text = "${dayLabel(it.first)} · ${gbBytes(it.second)}" } }
            (cycleChart.parent as? ViewGroup)?.removeView(cycleChart); (cycleSel.parent as? ViewGroup)?.removeView(cycleSel)
            cycleBox.addView(cycleChart, a.lp(top = 4)); cycleBox.addView(cycleSel, a.lp(top = 4))
        }
        cycleBox.addView(a.muted("Counted in decimal GB. Cap ${DataCap.gb(c.capGb)}, alert ${DataCap.gb(c.alertGb)} and billing day are set on the laptop " +
            "(Settings: data_cap_gb, data_alert_gb, billing_day).").apply { setPadding(0, a.dpi(10), 0, 0) })
    }

    private fun gbBytes(b: Double) = if (b >= 1e9) DataCap.gb(b / 1e9) else Format.bytes(b)

    private fun renderWifi() {
        val n = net ?: return
        val w = n.wifi
        wifiBox.removeAllViews()
        if (!w.connected) {
            wifiBox.addView(a.muted("The laptop is not connected to Wi-Fi" + (w.ip?.let { " (wired, $it)" } ?: "") + "."))
        } else {
            wifiBox.addView(a.text(w.ssid ?: "Hidden network", 20f, pal.ink, bold = true))
            val bits = listOfNotNull(w.band, w.channel?.let { "channel $it" }, w.standard, w.widthMhz?.let { "$it MHz" })
            wifiBox.addView(a.muted(bits.joinToString(" · ")))
            wifiBox.addView(a.meter("Laptop signal", "${Format.signal(w.signalDbm)} · ${w.signalDbm?.toInt() ?: "—"} dBm",
                Format.signalPct(w.signalDbm), signalLevel(w.signalDbm)), a.lp(top = 8))
        }
        val p = phoneRes?.wifi
        if (p != null) {
            val band = if (p.freqMhz in 1..2999) "2.4 GHz" else if (p.freqMhz < 5925) "5 GHz" else "6 GHz"
            wifiBox.addView(a.meter("This phone's signal", "${Format.signal(p.rssi.toDouble())} · ${p.rssi} dBm · $band",
                Format.signalPct(p.rssi.toDouble()), signalLevel(p.rssi.toDouble())))
        } else wifiBox.addView(a.muted("This phone is not on Wi-Fi right now.").apply { setPadding(0, a.dpi(2), 0, a.dpi(6)) })
        val link = if (w.rxMbps != null || w.txMbps != null) "${w.rxMbps?.toInt() ?: "—"} / ${w.txMbps?.toInt() ?: "—"} Mbps" else "—"
        val phoneLink = p?.let { (it.rxMbps ?: it.linkMbps).toString() + " / " + (it.txMbps ?: it.linkMbps) + " Mbps" } ?: "—"
        wifiBox.addView(a.row3("Laptop link ↓/↑" to link, "Phone link ↓/↑" to phoneLink, "Router" to (w.gateway ?: "—")).first)
    }

    private fun renderInternet() {
        val q = net?.quality ?: return
        inetBox.removeAllViews()
        val (word, color) = when {
            q.internetLoss == null && q.gatewayLoss == null -> "Not checked yet" to pal.muted
            (q.gatewayLoss ?: 0.0) >= 100 -> "Router not answering" to pal.bad
            (q.internetLoss ?: 0.0) >= 100 -> "Internet down" to pal.bad
            (q.internetLoss10m ?: 0.0) >= 5 || (q.internetMs ?: 0.0) > 150 -> "Unstable" to pal.warn
            else -> "Online" to pal.ok
        }
        inetBox.addView(a.text("● $word", 16f, color, bold = true))
        inetBox.addView(a.row3("Router ping" to Format.ms(q.gatewayMs), "Internet ping" to Format.ms(q.internetMs),
            "Loss (10 min)" to Format.pct(q.internetLoss10m, 1)).first)
        latency.set(listOf(q.series.map { it.gw } to pal.c1, q.series.map { it.inet } to pal.c3), 20.0, { Format.ms(it) },
            "Ping to the router and to the internet, last 2 hours")
    }

    private fun renderLive() {
        val n = net ?: return
        liveBox.removeAllViews()
        liveBox.addView(a.row3("Download" to Format.rate(n.rxBps), "Upload" to Format.rate(n.txBps), "Interface" to (n.wifi.iface ?: "—")).first)
        liveChart.set(listOf(n.live.map { it.rx } to pal.c1, n.live.map { it.tx } to pal.c2), 50_000.0, { Format.rate(it) },
            "Laptop download and upload speed, last 5 minutes")
    }

    private fun renderLaptopUsage() {
        val u = net?.usage ?: return
        val d = a.prefs.netDays
        val tot = when (d) { 7 -> u.week; 30 -> u.month; else -> u.today }
        laptopUse.removeAllViews()
        laptopUse.addView(a.row3("Downloaded" to Format.bytes(tot.rx), "Uploaded" to Format.bytes(tot.tx), "Total" to Format.bytes(tot.total)).first)
        if (d == 1) {
            val hours = u.hours
            laptopBars.set(hours.map { it.rx to it.tx }, hours.map { hourLabel(it.hourMs) }, pal.c1 to pal.c2, "Laptop data per hour today")
            laptopBars.onSelect = { i -> hours.getOrNull(i)?.let { laptopSel.text = "${hourLabel(it.hourMs)}:00 · ↓ ${Format.bytes(it.rx)} · ↑ ${Format.bytes(it.tx)}" } }
        } else {
            val days = u.days.takeLast(d)
            laptopBars.set(days.map { it.rx to it.tx }, days.map { it.day.takeLast(2).trimStart('0') }, pal.c1 to pal.c2, "Laptop data per day")
            laptopBars.onSelect = { i -> days.getOrNull(i)?.let { laptopSel.text = "${dayLabel(it.day)} · ↓ ${Format.bytes(it.rx)} · ↑ ${Format.bytes(it.tx)}" } }
        }
        u.trackingSince?.let { since ->
            if (System.currentTimeMillis() - since < 30L * 86_400_000)
                laptopUse.addView(a.muted("Counting since ${SimpleDateFormat("d MMM, HH:mm", Locale.getDefault()).format(Date(since))}.").apply { setPadding(0, a.dpi(6), 0, 0) })
        }
    }

    private fun renderPhone() {
        val r = phoneRes ?: return
        phoneUse.removeAllViews()
        if (!r.access) {
            phoneBars.visibility = View.GONE
            phoneUse.addView(a.muted("To show this phone's Wi-Fi and mobile data, Android needs \"Usage access\" for Laptop Monitor. The data stays on the phone."))
            phoneUse.addView(Button(a).apply {
                text = "Allow usage access"
                setOnClickListener { try { a.startActivity(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS)) } catch (e: Exception) { } }
            }, a.lp(top = 6))
            return
        }
        phoneBars.visibility = View.VISIBLE
        val w = r.wifiUse?.total; val m = r.mobileUse?.total
        phoneUse.addView(a.row3("Wi-Fi" to Format.bytes(w), "Mobile data" to Format.bytes(m),
            "Total" to Format.bytes(if (w == null && m == null) null else (w ?: 0.0) + (m ?: 0.0))).first)
        phoneBars.set(r.days.map { it.wifi to it.mobile }, r.days.map { SimpleDateFormat("d", Locale.getDefault()).format(Date(it.startMs)) },
            pal.c1 to pal.c3, "This phone's data per day, last 14 days")
        phoneBars.onSelect = { i -> r.days.getOrNull(i)?.let {
            phoneSel.text = "${SimpleDateFormat("EEE d MMM", Locale.getDefault()).format(Date(it.startMs))} · Wi-Fi ${Format.bytes(it.wifi)} · mobile ${Format.bytes(it.mobile)}"
        } }
    }

    private fun renderApps() {
        appsBox.removeAllViews()
        appsBox.addView(a.heading("On this phone"))
        val r = phoneRes
        when {
            r == null -> appsBox.addView(a.muted("Loading…"))
            !r.access -> appsBox.addView(a.muted("Needs usage access (see Data usage above)."))
            r.apps.isEmpty() -> appsBox.addView(a.muted("No data used in this period."))
            else -> {
                val top = r.apps.first().total.coerceAtLeast(1.0)
                r.apps.forEach { x ->
                    val split = listOfNotNull(if (x.wifi > 0) "Wi-Fi ${Format.bytes(x.wifi)}" else null, if (x.mobile > 0) "mobile ${Format.bytes(x.mobile)}" else null)
                    appsBox.addView(a.meter(x.label, split.joinToString(" · "), x.total / top * 100, 0))
                }
            }
        }
        appsBox.addView(a.heading("On the laptop"))
        val apps = net?.apps.orEmpty()
        if (apps.isEmpty()) appsBox.addView(a.muted(if (net == null) "Loading…" else "Nothing counted yet in this period."))
        else {
            val top = apps.first().let { it.rx + it.tx }.coerceAtLeast(1.0)
            apps.forEach { x ->
                val now = if ((x.rxBps ?: 0.0) + (x.txBps ?: 0.0) > 512) " · now ${Format.rate((x.rxBps ?: 0.0) + (x.txBps ?: 0.0))}" else ""
                appsBox.addView(a.meter(x.name, "↓ ${Format.bytes(x.rx)} · ↑ ${Format.bytes(x.tx)}$now", (x.rx + x.tx) / top * 100, 0))
            }
        }
        appsBox.addView(a.muted("Laptop apps: TCP traffic only, so video calls and some browser traffic (UDP / QUIC) are not counted.").apply { setPadding(0, a.dpi(4), 0, 0) })
    }

    private fun renderDevices() {
        val n = net ?: return
        val d = n.devices
        devBox.removeAllViews()
        val scanned = d.scannedAt?.let { "scanned ${Format.ago(it, n.serverTime)}" } ?: "first scan running…"
        devBox.addView(a.text("${d.online} online", 20f, pal.ink, bold = true))
        devBox.addView(a.muted(listOfNotNull(scanned, d.subnet, d.error).joinToString(" · ")))
        val online = d.list.filter { it.online }; val offline = d.list.filter { !it.online }
        online.forEach { devBox.addView(deviceRow(it, d.list, n.serverTime)) }
        if (offline.isNotEmpty()) {
            devBox.addView(a.text(if (showOffline) "Hide ${offline.size} offline" else "Show ${offline.size} offline / seen before", 14f, pal.c1).apply {
                setPadding(0, a.dpi(10), 0, a.dpi(4)); isClickable = true
                setOnClickListener { showOffline = !showOffline; renderDevices() }
            })
            if (showOffline) offline.forEach { devBox.addView(deviceRow(it, d.list, n.serverTime)) }
        }
        devBox.addView(a.muted("Tap a device to name it (saved on this phone). \"Private address\" means a phone, tablet or laptop that hides its real hardware ID, so its maker can't be shown.").apply { setPadding(0, a.dpi(8), 0, 0) })
    }

    private fun deviceRow(dv: Device, all: List<Device>, now: Long): View {
        val nick = a.prefs.nickname(dv.mac)
        val row = LinearLayout(a).apply {
            gravity = Gravity.CENTER_VERTICAL; setPadding(0, a.dpi(8), 0, a.dpi(8)); isClickable = true
            setOnClickListener { rename(dv) }
        }
        row.addView(a.text("● ", 13f, if (dv.online) pal.ok else pal.line))
        val col = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }
        col.addView(a.text(NetModel.deviceName(dv, nick), 14.5f, pal.ink).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END })
        val isNew = NetModel.isNew(dv, all, now)
        val sub = listOfNotNull(dv.ip, dv.vendor?.let { NetModel.shortVendor(it) }.takeIf { !dv.isGateway }, if (dv.privateMac) "private address" else null,
            if (!nick.isNullOrBlank() && !dv.hostname.isNullOrBlank()) dv.hostname else null)
        col.addView(a.text(sub.joinToString(" · "), 12.5f, pal.muted).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END })
        row.addView(col, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        val right = when {
            isNew -> "new · " + if (dv.online) "online" else Format.ago(dv.lastSeen, now)
            dv.online -> "online"
            else -> "seen " + Format.ago(dv.lastSeen, now)
        }
        row.addView(a.text(right, 12.5f, if (isNew) pal.warn else pal.muted).apply { setPadding(a.dpi(8), 0, 0, 0) })
        return row
    }

    private fun rename(dv: Device) {
        val input = EditText(a).apply {
            setText(a.prefs.nickname(dv.mac) ?: ""); hint = NetModel.deviceName(dv, null); setSingleLine()
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_WORDS
        }
        val box = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL; setPadding(a.dpi(20), a.dpi(8), a.dpi(20), 0) }
        box.addView(input)
        box.addView(a.muted(listOfNotNull("MAC ${dv.mac}", dv.vendor, dv.hostname?.let { "calls itself $it" },
            "first seen ${SimpleDateFormat("d MMM yyyy, HH:mm", Locale.getDefault()).format(Date(dv.firstSeen))}").joinToString("\n")).apply { setPadding(0, a.dpi(8), 0, 0) })
        AlertDialog.Builder(a).setTitle("Name this device").setView(box)
            .setPositiveButton("Save") { _, _ -> a.prefs.setNickname(dv.mac, input.text.toString()); renderDevices() }
            .setNeutralButton("Clear") { _, _ -> a.prefs.setNickname(dv.mac, null); renderDevices() }
            .setNegativeButton("Cancel", null).show()
    }

    private fun signalLevel(dbm: Double?) = when { dbm == null -> 0; dbm < -75 -> 2; dbm < -67 -> 1; else -> 0 }
    private fun hourLabel(ms: Long) = Calendar.getInstance().apply { timeInMillis = ms }.get(Calendar.HOUR_OF_DAY).toString()
    private fun dayLabel(day: String) = try {
        SimpleDateFormat("EEE d MMM", Locale.getDefault()).format(SimpleDateFormat("yyyy-MM-dd", Locale.US).parse(day)!!)
    } catch (e: Exception) { day }

    private fun legend(vararg items: Pair<String, Int>) = LinearLayout(a).apply { items.forEach { (n, c) -> addView(a.text("━ $n   ", 12f, c)) } }

    // ------------------------------------------------------------------ layout
    private fun build() {
        val cyc = a.card("Data cap"); cycleBox = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }; cyc.addView(cycleBox)
        cycleBox.addView(a.muted("Loading…"))
        cycleChart = BarChart(a, pal, 100); cycleSel = a.muted("Tap a bar for details.")
        cycleCard = cyc.parent as View; cycleCard.visibility = View.GONE
        view.addView(cycleCard, a.lp(top = 12))

        val wifi = a.card("Wi-Fi"); wifiBox = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }; wifi.addView(wifiBox)
        wifiBox.addView(a.muted("Loading…"))
        view.addView(wifi.parent as View, a.lp(top = 12))

        val inet = a.card("Internet")
        inetBox = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }; inet.addView(inetBox)
        inet.addView(legend("Router" to pal.c1, "Internet (1.1.1.1)" to pal.c3), a.lp(top = 10))
        latency = LineChart(a, pal, 90).also { inet.addView(it, a.lp(top = 4)) }
        inet.addView(a.muted("Ping from the laptop every 30 s, last 2 hours.").apply { setPadding(0, a.dpi(6), 0, 0) })
        view.addView(inet.parent as View, a.lp(top = 12))

        val live = a.card("Laptop traffic now")
        liveBox = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }; live.addView(liveBox)
        live.addView(legend("Download" to pal.c1, "Upload" to pal.c2), a.lp(top = 10))
        liveChart = LineChart(a, pal, 90).also { live.addView(it, a.lp(top = 4)) }
        view.addView(live.parent as View, a.lp(top = 12))

        val use = a.card("Data usage")
        val seg = LinearLayout(a).apply { background = rounded(pal.card, a.dp(9f), pal.line, a.dpi(1)) }
        listOf(1 to "Today", 7 to "7 days", 30 to "30 days").forEach { (d, label) ->
            val b = a.segBtn(label) { setDays(d) }; rangeBtns[d] = b; seg.addView(b)
            a.segStyle(b, d == a.prefs.netDays)
        }
        use.addView(seg, a.lp(bottom = 4).apply { width = ViewGroup.LayoutParams.WRAP_CONTENT })
        use.addView(a.heading("Laptop"))
        laptopUse = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }; use.addView(laptopUse)
        use.addView(legend("Download" to pal.c1, "Upload" to pal.c2), a.lp(top = 10))
        laptopBars = BarChart(a, pal).also { use.addView(it, a.lp(top = 4)) }
        laptopSel = a.muted(LAPTOP_HINT).also { use.addView(it, a.lp(top = 4)) }
        use.addView(a.heading("This phone"))
        phoneUse = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }; use.addView(phoneUse)
        phoneUse.addView(a.muted("Loading…"))
        phoneBars = BarChart(a, pal).also { use.addView(it, a.lp(top = 10)) }
        phoneSel = a.muted(PHONE_HINT).also { use.addView(it, a.lp(top = 4)) }
        view.addView(use.parent as View, a.lp(top = 12))

        val apps = a.card("Apps using data"); appsBox = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }; apps.addView(appsBox)
        view.addView(apps.parent as View, a.lp(top = 12))

        val dev = a.card("Devices on the Wi-Fi"); devBox = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }; dev.addView(devBox)
        devBox.addView(a.muted("Loading…"))
        view.addView(dev.parent as View, a.lp(top = 12))

        val per = a.card("Data used by each device")
        per.addView(a.muted("Only the router counts how much each device downloads; a Wi-Fi client like the laptop can see who is connected but not their traffic. " +
            "Your router's admin page may show it."))
        view.addView(per.parent as View, a.lp(top = 12))
    }

    private companion object {
        const val LAPTOP_HINT = "Tap a bar for details."
        const val PHONE_HINT = "Last 14 days: Wi-Fi (blue) and mobile data (orange). Tap a bar."
    }
}
