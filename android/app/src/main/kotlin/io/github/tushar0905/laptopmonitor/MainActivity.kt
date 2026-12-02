package io.github.tushar0905.laptopmonitor

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.Settings
import android.text.InputType
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import io.github.tushar0905.laptopmonitor.core.DataCap
import io.github.tushar0905.laptopmonitor.core.Format
import io.github.tushar0905.laptopmonitor.core.Laptop
import io.github.tushar0905.laptopmonitor.core.Linking
import io.github.tushar0905.laptopmonitor.core.Proc
import io.github.tushar0905.laptopmonitor.core.Snapshot
import java.util.concurrent.Executors

/** Live dashboard (polls every 3 s while visible) plus the monitoring settings. */
class MainActivity : Activity() {
    internal lateinit var pal: Palette
    internal lateinit var prefs: Prefs
    private val main = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()
    @Volatile private var inflight = false
    private var visible = false
    private var last: Snapshot? = null
    private var lastOkAt = 0L
    private var lastError: String? = null
    private var fails = 0
    private var byCpu = true
    private var laptopLine = "connecting…"   // subtitle of the Laptop and Network tabs (host · uptime)

    // views updated on every poll
    private lateinit var hostTv: TextView
    private lateinit var liveTv: TextView
    private lateinit var banner: TextView
    private val tiles = mutableMapOf<String, Triple<TextView, TextView, BarView>>()
    private lateinit var spark: SparkView
    private lateinit var swapTv: TextView
    private lateinit var netTv: TextView
    private lateinit var dioTv: TextView
    private lateinit var claudeBox: LinearLayout
    private lateinit var claudeCard: View
    private lateinit var planBox: LinearLayout
    private lateinit var planCard: View
    private lateinit var storageBox: LinearLayout
    private lateinit var procBox: LinearLayout
    private lateinit var cpuBtn: TextView
    private lateinit var memBtn: TextView
    private lateinit var footer: TextView
    private lateinit var monSwitch: Switch
    private lateinit var batteryBtn: Button
    private val intervalBtns = mutableMapOf<Int, TextView>()
    private lateinit var titleTv: TextView
    private lateinit var laptopPage: LinearLayout
    private lateinit var netPage: NetworkPage
    private lateinit var filesPage: FilesPage
    private lateinit var tabFiles: TextView
    private lateinit var tabLaptop: TextView
    private lateinit var tabNet: TextView
    private lateinit var scroll: ScrollView
    private var tab = 0
    private lateinit var laptopId: String
    private lateinit var switcher: TextView
    private lateinit var laptopsBox: LinearLayout

    /** The laptop shown now. Read it fresh: its "unlinked" flag can change while a request is running. */
    internal val laptop: Laptop get() = Laptops.get(laptopId) ?: Laptops.selected() ?: throw IllegalStateException("no laptop linked")

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Laptops.init(this)
        val sel = Laptops.selected()
        if (sel == null) { startActivity(Intent(this, OnboardActivity::class.java)); finish(); return }   // first run: nothing linked yet
        laptopId = sel.id
        actionBar?.hide()
        pal = Palette(this); prefs = Prefs(this)
        Notifier.channels(this)
        window.statusBarColor = pal.bg; window.navigationBarColor = pal.bg
        if (!pal.dark) window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR or View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
        setContentView(build())
        // Data-cap and other alerts need notifications even when background monitoring is off.
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        // Monitoring was on before an update/reinstall but the service isn't running: bring it back.
        if (prefs.monitoring) MonitorService.start(this)
    }

    override fun onResume() {
        super.onResume()
        if (!::laptopId.isInitialized) return
        val sel = Laptops.selected()
        if (sel == null) { startActivity(Intent(this, OnboardActivity::class.java)); finish(); return }
        if (sel.id != laptopId) { recreate(); return }   // e.g. a laptop was just linked: show it
        visible = true; refreshSettings(); renderLaptops(); showTab(tab)
    }
    override fun onPause() { super.onPause(); if (!::laptopId.isInitialized) return; visible = false; main.removeCallbacksAndMessages(null); netPage.hide(); filesPage.hide() }
    override fun onDestroy() { super.onDestroy(); if (!::laptopId.isInitialized) return; io.shutdownNow(); netPage.destroy(); filesPage.destroy() }

    override fun onNewIntent(intent: Intent) { super.onNewIntent(intent); setIntent(intent) }

    @Suppress("OVERRIDE_DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == FilesPage.REQ_PICK) filesPage.onPicked(resultCode, data) else super.onActivityResult(requestCode, resultCode, data)
    }

    @Suppress("OVERRIDE_DEPRECATION")
    override fun onBackPressed() { if (tab == 2 && filesPage.canGoUp()) filesPage.goUp() else if (tab != 0) showTab(0) else super.onBackPressed() }

    private fun showTab(t: Int) {
        tab = t
        segStyle(tabLaptop, t == 0); segStyle(tabNet, t == 1); segStyle(tabFiles, t == 2)
        titleTv.text = when (t) { 0 -> "Laptop"; 1 -> "Network"; else -> "Files" }
        hostTv.text = if (t == 2) filesPage.headerLine() else laptopLine
        laptopPage.visibility = if (t == 0) View.VISIBLE else View.GONE
        netPage.view.visibility = if (t == 1) View.VISIBLE else View.GONE
        filesPage.view.visibility = if (t == 2) View.VISIBLE else View.GONE
        main.removeCallbacksAndMessages(null)
        if (t == 0) { netPage.hide(); filesPage.hide(); if (visible) tick() }
        else if (t == 1) { filesPage.hide(); if (visible) netPage.show() }
        else { netPage.hide(); if (visible) filesPage.show() }
        status()
    }

    // ------------------------------------------------------------------ polling
    private fun tick() {
        if (!visible || inflight || tab != 0) return
        val l = laptop
        if (l.unlinked) { lastError = Linking.unlinkedText(l.name); status(); return }
        inflight = true
        io.execute {
            val r = Api.fetch(l)
            main.post {
                inflight = false
                when (r) {
                    is Fetch.Ok -> {
                        last = r.snap; lastOkAt = System.currentTimeMillis(); fails = 0; lastError = null; render(r.snap)
                        val cy = r.snap.lan?.cycle; if (cy != null) io.execute { Notifier.dataCap(this, l, cy) }
                    }
                    is Fetch.Err -> { fails++; lastError = r.message }
                }
                status()
                if (visible && tab == 0) main.postDelayed(::tick, if (fails == 0) 3000L else minOf(30_000L, 3000L shl minOf(fails, 4)))
            }
        }
    }

    private fun status() {
        val now = System.currentTimeMillis()
        val s = last
        if (tab == 2) hostTv.text = filesPage.headerLine()
        if (tab == 1 || tab == 2) {
            val err = if (tab == 1) netPage.lastError else filesPage.lastError; val ok = if (tab == 1) netPage.lastOkAt else filesPage.lastOkAt
            when {
                err != null -> {
                    liveTv.text = if (ok > 0) "● offline · ${Format.ago(ok, now)}" else "● offline"; liveTv.setTextColor(pal.bad)
                    banner.visibility = View.VISIBLE; banner.text = err + if (ok > 0) "\nShowing the last data from ${Format.ago(ok, now)}." else ""
                }
                ok > 0 -> { liveTv.text = "● live"; liveTv.setTextColor(pal.ok); banner.visibility = View.GONE }
                else -> { liveTv.text = "● …"; liveTv.setTextColor(pal.muted); banner.visibility = View.GONE }
            }
            return
        }
        when {
            lastError != null -> {
                liveTv.text = if (lastOkAt > 0) "● offline · ${Format.ago(lastOkAt, now)}" else "● offline"
                liveTv.setTextColor(pal.bad)
                banner.visibility = View.VISIBLE
                banner.text = lastError + if (lastOkAt > 0) "\nShowing the last data from ${Format.ago(lastOkAt, now)}." else ""
            }
            s != null && s.stale -> {
                liveTv.text = "● stale"; liveTv.setTextColor(pal.warn)
                banner.visibility = View.VISIBLE; banner.text = "The laptop answers, but its metric sampler stopped updating."
            }
            s != null -> { liveTv.text = "● live"; liveTv.setTextColor(pal.ok); banner.visibility = View.GONE }
        }
    }

    // ------------------------------------------------------------------ rendering
    private fun render(s: Snapshot) {
        laptopLine = (s.host ?: "Laptop") + " · up " + Format.duration(s.uptimeS)
        if (tab != 2) hostTv.text = laptopLine
        tile("cpu", Format.pct(s.cpuPct), "load " + (s.load.takeIf { it.isNotEmpty() }?.joinToString(" ") { "%.2f".format(it) } ?: "—"),
            s.cpuPct, pal.level(s.cpuPct, 70.0, 90.0))
        val tl = pal.level(s.tempC, 80.0, 92.0).let { if (it == 0 && s.throttling) 1 else it }
        tile("temp", Format.temp(s.tempC), if (s.throttling) "throttling" else s.freqMhz?.let { "%.2f GHz".format(it / 1000) } ?: "", s.tempC, tl)
        tile("mem", Format.pct(s.memPct), "${Format.bytes(s.memUsed)} of ${Format.bytes(s.memTotal)}", s.memPct, pal.level(s.memPct, 80.0, 92.0))
        val b = s.battery
        if (b != null) {
            var sub = if (b.acOnline) (if (b.status == "Charging") "charging" else "plugged in")
                      else b.secondsRemaining?.let { Format.duration(it) + " left" } ?: "on battery"
            b.healthPct?.let { sub += " · health ${it.toInt()}%" }
            val lv = if (b.acOnline) 0 else when { (b.percent ?: 100.0) <= 10 -> 2; (b.percent ?: 100.0) <= 25 -> 1; else -> 0 }
            tile("bat", Format.pct(b.percent), sub, b.percent, lv)
        } else tile("bat", "—", "no battery", 0.0, 0)

        spark.points = s.series
        swapTv.text = if ((s.swapTotal ?: 0.0) > 0) "${Format.pct(s.swapPct)} · ${Format.bytes(s.swapUsed)}" else "none"
        netTv.text = "${Format.rate(s.netRx)}\n${Format.rate(s.netTx)}"; netTv.maxLines = 2
        dioTv.text = "${Format.rate(s.diskRead)}\n${Format.rate(s.diskWrite)}"; dioTv.maxLines = 2

        renderPlan(s)
        renderClaude(s)
        storageBox.removeAllViews()
        for (m in s.storage) {
            val lv = pal.level(m.percent, 85.0, 95.0)
            storageBox.addView(meter(m.mount + if (m.removable) " (removable)" else "", "${Format.bytes(m.free)} free of ${Format.bytes(m.total)}", m.percent, lv))
        }
        if (s.storage.isEmpty()) storageBox.addView(muted("No mounts reported."))
        renderProcs(s)
        footer.text = "Updated ${java.text.DateFormat.getTimeInstance().format(java.util.Date(lastOkAt))} · read-only"
    }

    private fun renderPlan(s: Snapshot) {
        planBox.removeAllViews()
        val c = s.lan?.cycle ?: run { planCard.visibility = View.GONE; return }
        planCard.visibility = View.VISIBLE
        val lv = DataCap.level(c)
        val df = java.text.SimpleDateFormat("d MMM", java.util.Locale.getDefault())
        val days = ((c.endMs - s.serverTime) / 86_400_000.0).coerceAtLeast(0.0)
        planBox.addView(meter("${DataCap.gb(c.usedGb)} of ${DataCap.gb(c.capGb)}",
            "resets ${df.format(java.util.Date(c.endMs))} (${if (days < 1) "<1" else "%.0f".format(days)} d)", c.usedGb / c.capGb * 100, lv))
        planBox.addView(muted("Alert at ${DataCap.gb(c.alertGb)} · projected ${c.projectedGb?.let { DataCap.gb(it) } ?: "—"} · " +
            "cycle ${df.format(java.util.Date(c.startMs))} – ${df.format(java.util.Date(c.endMs - 1))}. Measured on the laptop; details in the Network tab."))
    }

    private fun renderClaude(s: Snapshot) {
        claudeBox.removeAllViews()
        // Optional module: the laptop reports it only when Claude Code is used there.
        val ai = s.ai ?: run { claudeCard.visibility = View.GONE; return }
        claudeCard.visibility = View.VISIBLE
        for (l in ai.limits) {
            val right = if (l.usedPct == null) "not available" else Format.pct(l.usedPct) + " used" +
                (l.resetsAtMs?.let { " · resets in " + Format.duration((it - s.serverTime) / 1000.0) } ?: "")
            claudeBox.addView(meter(l.label, right, l.usedPct ?: 0.0, pal.level(l.usedPct, 75.0, 90.0)))
        }
        claudeBox.addView(row3("Today est. cost" to Format.money(ai.costUsd), "Requests" to Format.compact(ai.requests), "Tokens" to Format.compact(ai.tokens)).first)
        ai.topModel?.let { claudeBox.addView(muted("Top model this week: $it").apply { setPadding(0, dpi(8), 0, 0) }) }
        claudeBox.addView(heading("Active sessions"))
        if (ai.sessions.isEmpty()) claudeBox.addView(muted("No Claude Code session running."))
        ai.sessions.forEach { claudeBox.addView(listRow(it.project + if (it.status != null) "  ·  ${it.status}" else "", it.model?.removePrefix("claude-") ?: "", null)) }
        claudeBox.addView(heading("Alerts"))
        if (ai.alerts.isEmpty()) claudeBox.addView(muted("No active alerts."))
        ai.alerts.forEach {
            val dot = when (it.severity) { "critical" -> pal.bad; "warning" -> pal.warn; else -> pal.c1 }
            claudeBox.addView(listRow(it.title, Format.ago(it.createdAt, s.serverTime), dot))
        }
    }

    private fun renderProcs(s: Snapshot) {
        procBox.removeAllViews()
        val list: List<Proc> = if (byCpu) s.topCpu else s.topMem
        if (list.isEmpty()) procBox.addView(muted("No process data."))
        list.forEach { p ->
            val right = if (byCpu) "${Format.pct(p.cpu)} · ${Format.bytes(p.rss)}" else "${Format.bytes(p.rss)} · ${Format.pct(p.cpu)}"
            procBox.addView(listRow(p.name + (p.category?.let { "  ·  $it" } ?: ""), right, null))
        }
        segStyle(cpuBtn, byCpu); segStyle(memBtn, !byCpu)
    }

    private fun tile(key: String, value: String, sub: String, barPct: Double?, level: Int) {
        val (v, s, bar) = tiles.getValue(key)
        v.text = value; v.setTextColor(if (level == 0) pal.ink else pal.levelColor(level))
        s.text = sub
        bar.value = barPct ?: 0.0; bar.color = pal.levelColor(level)
    }

    // ------------------------------------------------------------------ settings
    private fun refreshSettings() {
        monSwitch.setOnCheckedChangeListener(null)
        monSwitch.isChecked = prefs.monitoring
        monSwitch.setOnCheckedChangeListener { _, on -> setMonitoring(on) }
        intervalBtns.forEach { (sec, b) -> segStyle(b, sec == prefs.intervalSec) }
        val ignoring = getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName)
        batteryBtn.text = if (ignoring) "Battery: unrestricted ✓" else "Allow running in background"
        batteryBtn.isEnabled = !ignoring
    }

    private fun setMonitoring(on: Boolean) {
        prefs.monitoring = on
        if (on) {
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
                requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
            MonitorService.start(this)
        } else MonitorService.stop(this)
    }

    @Suppress("BatteryLife")
    private fun askBatteryExemption() {
        try {
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        } catch (e: Exception) {
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        }
    }

    // ------------------------------------------------------------------ layout
    private fun build(): View {
        val outer = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dpi(16), dpi(12), dpi(16), dpi(24)) }

        val header = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL }
        val titles = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        titleTv = text("Laptop", 22f, pal.ink, bold = true).also { titles.addView(it) }
        hostTv = text(laptopLine, 13f, pal.muted).apply { isSingleLine = true; ellipsize = TextUtils.TruncateAt.START }.also { titles.addView(it) }
        header.addView(titles, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        liveTv = text("● …", 13f, pal.muted).also { header.addView(it) }
        outer.addView(header)

        switcher = text("", 14f, pal.c1, bold = true).apply {
            setPadding(dpi(12), dpi(8), dpi(12), dpi(8)); isClickable = true; isSingleLine = true; ellipsize = TextUtils.TruncateAt.END
            background = rounded(pal.card, dp(10f), pal.line, dpi(1))
            setOnClickListener { chooseLaptop() }
        }
        outer.addView(switcher, lp(top = 10))

        banner = text("", 14f, pal.ink).apply {
            visibility = View.GONE; setPadding(dpi(12), dpi(10), dpi(12), dpi(10))
            background = rounded(withAlpha(pal.warn, 0x29), dp(10f), withAlpha(pal.warn, 0x73), dpi(1))
        }
        outer.addView(banner, lp(top = 10))

        val tabs = LinearLayout(this).apply { background = rounded(pal.card, dp(10f), pal.line, dpi(1)); setPadding(dpi(3), dpi(3), dpi(3), dpi(3)) }
        tabLaptop = segBtn("Laptop") { showTab(0); scroll.scrollTo(0, 0) }.apply { gravity = Gravity.CENTER }
        tabNet = segBtn("Network") { showTab(1); scroll.scrollTo(0, 0) }.apply { gravity = Gravity.CENTER }
        tabs.addView(tabLaptop, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        tabs.addView(tabNet, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        tabFiles = segBtn("Files") { showTab(2); scroll.scrollTo(0, 0) }.apply { gravity = Gravity.CENTER }
        tabs.addView(tabFiles, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        outer.addView(tabs, lp(top = 12))

        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        laptopPage = root
        outer.addView(root)
        netPage = NetworkPage(this).also { it.onStatus = { status() }; it.view.visibility = View.GONE; outer.addView(it.view) }
        filesPage = FilesPage(this).also { it.onStatus = { status() }; it.view.visibility = View.GONE; outer.addView(it.view) }

        val grid = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        listOf(listOf("cpu" to "CPU", "temp" to "CPU temp"), listOf("mem" to "Memory", "bat" to "Battery")).forEach { pair ->
            val row = LinearLayout(this)
            pair.forEachIndexed { i, (key, label) ->
                val t = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dpi(12), dpi(12), dpi(12), dpi(12)); background = cardBg() }
                t.addView(label(label))
                val v = text("—", 28f, pal.ink, bold = true).also { t.addView(it) }
                val s = text("", 12.5f, pal.muted).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END }.also { t.addView(it) }
                val bar = BarView(this, pal).also { t.addView(it, lp(top = 8)) }
                tiles[key] = Triple(v, s, bar)
                row.addView(t, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { if (i == 0) marginEnd = dpi(10) })
            }
            grid.addView(row, lp(top = 10))
        }
        root.addView(grid, lp(top = 2))

        // 5-minute chart
        val chart = card("Last 5 min")
        chart.addView(LinearLayout(this).apply {
            listOf("CPU %" to pal.c1, "Memory %" to pal.c2, "Temp °C" to pal.c3).forEach { (n, c) -> addView(text("━ $n   ", 12f, c)) }
        })
        spark = SparkView(this, pal).also { chart.addView(it, lp(top = 6)) }
        val r3 = row3("Swap" to "—", "Network ↓ / ↑" to "—", "Disk R / W" to "—")
        swapTv = r3.second[0]; netTv = r3.second[1]; dioTv = r3.second[2]
        chart.addView(r3.first)
        root.addView(chart.parent as View, lp(top = 12))

        val plan = card("Data cap"); planBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }; plan.addView(planBox)
        planCard = plan.parent as View
        planCard.visibility = View.GONE
        root.addView(planCard, lp(top = 12))

        val claude = card("Claude"); claudeBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }; claude.addView(claudeBox)
        claudeCard = claude.parent as View; claudeCard.visibility = View.GONE
        root.addView(claudeCard, lp(top = 12))

        val storage = card("Storage"); storageBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }; storage.addView(storageBox)
        root.addView(storage.parent as View, lp(top = 12))

        val procs = card("Top processes")
        val seg = LinearLayout(this).apply { background = rounded(pal.card, dp(9f), pal.line, dpi(1)) }
        cpuBtn = segBtn("CPU") { byCpu = true; last?.let(::renderProcs) }.also { seg.addView(it) }
        memBtn = segBtn("Memory") { byCpu = false; last?.let(::renderProcs) }.also { seg.addView(it) }
        procs.addView(seg, lp(top = 0, bottom = 4).apply { width = ViewGroup.LayoutParams.WRAP_CONTENT })
        procBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }; procs.addView(procBox)
        procs.addView(muted("CPU % is per core (100% = one full core).").apply { setPadding(0, dpi(8), 0, 0) })
        root.addView(procs.parent as View, lp(top = 12))

        root.addView(buildSettings().parent as View, lp(top = 12))
        val lap = card("Laptops"); laptopsBox = lap
        root.addView(lap.parent as View, lp(top = 12))

        footer = text("", 12.5f, pal.muted).apply { gravity = Gravity.CENTER }
        root.addView(footer, lp(top = 12))

        return ScrollView(this).apply { setBackgroundColor(pal.bg); isFillViewport = true; addView(outer) }.also { scroll = it }
    }

    private fun buildSettings(): LinearLayout {
        val box = card("Monitoring")
        monSwitch = Switch(this).apply {
            text = "Always-on monitoring"; textSize = 15f; setTextColor(pal.ink)
        }
        box.addView(monSwitch)
        box.addView(muted("Keeps a live status notification and alerts you if the laptop goes offline, gets too hot, or runs low on disk or battery, the internet goes down, or a new device joins the Wi-Fi."))
        box.addView(heading("Check every"))
        val seg = LinearLayout(this).apply { background = rounded(pal.card, dp(9f), pal.line, dpi(1)) }
        Prefs.INTERVALS.forEach { sec ->
            val b = segBtn(if (sec < 60) "${sec}s" else "${sec / 60} min") {
                prefs.intervalSec = sec; refreshSettings(); if (prefs.monitoring) MonitorService.start(this)
            }
            intervalBtns[sec] = b; seg.addView(b)
        }
        box.addView(seg, lp().apply { width = ViewGroup.LayoutParams.WRAP_CONTENT })
        box.addView(muted("While the phone sleeps, Android only allows checks about every 10-15 minutes.").apply { setPadding(0, dpi(6), 0, 0) })
        batteryBtn = Button(this).apply { setOnClickListener { askBatteryExemption() } }
        box.addView(batteryBtn, lp(top = 8))

        box.addView(muted("Needs the Tailscale app connected on this phone. Tip: in Android's VPN settings you can make Tailscale always-on.").apply { setPadding(0, dpi(6), 0, 0) })
        return box
    }

    // ------------------------------------------------------------------ laptops
    private fun switcherLabel(l: Laptop): String = l.name + if (l.unlinked) "  (unlinked)" else ""

    private fun renderLaptops() {
        val all = Laptops.list()
        switcher.text = switcherLabel(laptop) + if (all.size > 1) "  ▾" else ""
        switcher.visibility = if (all.size > 1) View.VISIBLE else View.GONE
        laptopsBox.removeAllViews()
        all.forEach { l ->
            val row = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL; setPadding(0, dpi(6), 0, dpi(6)) }
            val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
            col.addView(text(l.name + if (l.id == laptopId) "  ·  shown" else "", 14.5f, pal.ink, bold = true))
            col.addView(muted(l.host + " · linked " + java.text.DateFormat.getDateInstance(java.text.DateFormat.MEDIUM).format(java.util.Date(l.addedMs)) +
                if (l.unlinked) " · unlinked on the laptop, link it again" else ""))
            row.addView(col, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            row.addView(Button(this).apply { text = "Unlink"; setOnClickListener { confirmUnlink(l) } })
            laptopsBox.addView(row)
        }
        laptopsBox.addView(Button(this).apply { text = "Add laptop"; setOnClickListener { addLaptop() } }, lp(top = 6))
        laptopsBox.addView(muted("Unlink only forgets the laptop on this phone. To cut its access for good, also remove this phone on the laptop: dashboard, Phones page.").apply { setPadding(0, dpi(8), 0, 0) })
    }

    private fun addLaptop() = startActivity(Intent(this, OnboardActivity::class.java).putExtra(OnboardActivity.EXTRA_ADDING, true))

    private fun chooseLaptop() {
        val all = Laptops.list()
        val names = all.map { switcherLabel(it) } + "Add laptop…"
        android.app.AlertDialog.Builder(this).setTitle("Laptops")
            .setItems(names.toTypedArray()) { _, i ->
                if (i == all.size) addLaptop()
                else if (all[i].id != laptopId) { Laptops.select(all[i].id); recreate() }
            }.show()
    }

    private fun confirmUnlink(l: Laptop) {
        android.app.AlertDialog.Builder(this).setTitle("Unlink ${l.name}?")
            .setMessage("This phone forgets the laptop and stops alerting about it. The laptop still lists this phone until you also remove it on the laptop: dashboard, Phones page.")
            .setPositiveButton("Unlink") { _, _ ->
                try { Laptops.remove(l.id) } catch (e: Exception) { android.widget.Toast.makeText(this, "Couldn't update the laptop list: ${e.javaClass.simpleName}", android.widget.Toast.LENGTH_LONG).show(); return@setPositiveButton }
                if (Laptops.list().isEmpty()) { MonitorService.stop(this); prefs.monitoring = false }
                if (l.id == laptopId) recreate() else renderLaptops()
            }.setNegativeButton("Cancel", null).show()
    }

    // ------------------------------------------------------------------ small view helpers
    internal fun lp(top: Int = 0, bottom: Int = 0) = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        .apply { topMargin = dpi(top); bottomMargin = dpi(bottom) }

    internal fun cardBg() = rounded(pal.card, dp(14f), pal.line, dpi(1))

    /** A titled card; returns the inner content container (its parent is the card itself). */
    internal fun card(title: String): LinearLayout {
        val outer = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dpi(14), dpi(14), dpi(14), dpi(14)); background = cardBg() }
        outer.addView(text(title, 16f, pal.ink, bold = true), lp(bottom = 8))
        val inner = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        outer.addView(inner)
        return inner
    }

    internal fun text(s: String, size: Float, color: Int, bold: Boolean = false) = TextView(this).apply {
        text = s; textSize = size; setTextColor(color); if (bold) typeface = Typeface.DEFAULT_BOLD
    }

    internal fun label(s: String) = text(s.uppercase(), 12f, pal.muted).apply { letterSpacing = 0.04f }
    internal fun muted(s: String) = text(s, 13f, pal.muted)
    internal fun heading(s: String) = label(s).apply { setPadding(0, dpi(14), 0, dpi(4)) }

    internal fun row3(vararg items: Pair<String, String>): Pair<LinearLayout, List<TextView>> {
        val row = LinearLayout(this).apply { setPadding(0, dpi(10), 0, 0) }
        val values = items.map { (k, v) ->
            val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
            col.addView(label(k))
            val tv = text(v, 13.5f, pal.ink, bold = true).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END }; col.addView(tv)
            row.addView(col, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            tv
        }
        return row to values
    }

    internal fun meter(left: String, right: String, pct: Double, level: Int): View {
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(0, dpi(4), 0, dpi(8)) }
        val top = LinearLayout(this)
        top.addView(text(left, 14f, pal.ink).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END },
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        top.addView(text(right, 13f, pal.muted))
        box.addView(top)
        box.addView(BarView(this, pal).apply { value = pct; color = pal.levelColor(level) }, lp(top = 5))
        return box
    }

    internal fun listRow(left: String, right: String, dot: Int?): View {
        val row = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL; setPadding(0, dpi(7), 0, dpi(7)) }
        if (dot != null) row.addView(text("● ", 13f, dot))
        row.addView(text(left, 14f, pal.ink).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END },
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        row.addView(text(right, 13f, pal.muted).apply { setPadding(dpi(10), 0, 0, 0) })
        return row
    }

    internal fun segBtn(s: String, onClick: () -> Unit) = text(s, 13.5f, pal.muted).apply {
        setPadding(dpi(14), dpi(7), dpi(14), dpi(7)); isClickable = true; setOnClickListener { onClick() }
    }

    internal fun segStyle(tv: TextView, on: Boolean) {
        tv.setTextColor(if (on) pal.ink else pal.muted)
        tv.typeface = if (on) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
        tv.background = if (on) rounded(pal.track, dp(8f)) else null
    }

    /** Colour with a new alpha (0-255). */
    internal fun withAlpha(color: Int, alpha: Int) = (color and 0x00FFFFFF) or (alpha shl 24)
}
