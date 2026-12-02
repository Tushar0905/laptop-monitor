// Plain-JVM tests for the pure core (no JUnit needed): run by tools/run-tests.sh.
import io.github.tushar0905.laptopmonitor.core.*
import java.io.File

private var failures = 0
private var passed = 0
private fun check(name: String, cond: Boolean, detail: () -> String = { "" }) {
    if (cond) passed++ else { failures++; println("FAIL $name ${detail()}") }
}
private inline fun throws(name: String, block: () -> Unit) {
    try { block(); failures++; println("FAIL $name: expected an exception") } catch (e: Json.ParseException) { passed++ }
}

const val GB = 1024.0 * 1024 * 1024

fun snap(temp: Double? = 60.0, mem: Double? = 50.0, rootFree: Double = 20 * GB, bat: Battery? = Battery(80.0, "Discharging", false, 49.0, null),
         stale: Boolean = false, five: Double? = 10.0, alerts: List<ServerAlert> = emptyList(), removableFree: Double? = null) = Snapshot(
    serverTime = 1_000_000L, stale = stale, host = "Test", uptimeS = 100.0, cpuPct = 10.0, load = listOf(1.0), freqMhz = 900.0,
    tempC = temp, throttling = false, memPct = mem, memUsed = 8 * GB, memTotal = 16 * GB, swapPct = 0.0, swapUsed = 0.0, swapTotal = 0.0,
    battery = bat, netRx = 0.0, netTx = 0.0, diskRead = 0.0, diskWrite = 0.0,
    storage = listOfNotNull(Mount("/", rootFree, 100 * GB, 50.0, false), removableFree?.let { Mount("/media/x", it, 1000 * GB, 99.0, true) }),
    series = emptyList(), topCpu = emptyList(), topMem = emptyList(),
    ai = Ai(1.0, 2.0, 3.0, "Opus", listOf(Limit("five_hour", "5-hour limit", five, 2_000_000L), Limit("seven_day", "Weekly limit", 1.0, null)), emptyList(), alerts),
)
fun shows(ev: List<AlertEvent>) = ev.filterIsInstance<AlertEvent.Show>().map { it.key }
fun clears(ev: List<AlertEvent>) = ev.filterIsInstance<AlertEvent.Clear>().map { it.key }

fun jsonTests() {
    val v = Json.parse("""{"a":[1,-2.5e3,true,false,null],"s":"x\"\\\u00e9\n","o":{}}""") as Map<*, *>
    check("json array", v["a"] == listOf(1.0, -2500.0, true, false, null))
    check("json string escapes", v["s"] == "x\"\\é\n")
    check("json empty obj", v["o"] == emptyMap<String, Any?>())
    throws("json trailing") { Json.parse("{} x") }
    throws("json unterminated") { Json.parse("{\"a\":") }
    throws("json bad literal") { Json.parse("tru") }
    throws("json raw control char") { Json.parse("\"a\u0001\"") }
    throws("json deep") { Json.parse("[".repeat(100) + "]".repeat(100)) }
    check("json accessors lenient", (null as Any?).num("x") == null && Json.parse("{\"x\":\"1\"}").num("x") == null)
}

fun modelTests() {
    val fx = """{"server_time":1795925720948,"stale":false,"host":"GF63","uptime_s":1951005,
      "cpu":{"total":12.4,"load":[1.27,1.19,1.1],"freq_mhz":875,"temp_c":79.0,"throttling":true},
      "mem":{"total":16601337856,"used":8779653120,"available":1,"percent":52.89,"swap_total":1022357504,"swap_used":1021722624,"swap_percent":99.9},
      "battery":{"present":true,"percent":92,"status":"Not charging","ac_online":true,"health_pct":49.47,"seconds_remaining":null},
      "net":{"rx_bps":9477.9,"tx_bps":6543.0},"disk_io":{"read_bps":0.0,"write_bps":1.5},
      "storage":[{"mount":"/","free":8467447808,"total":116541034496,"percent":92.3,"removable":false},{"mount":"/bad"}],
      "series":[{"t":1,"cpu":1.0,"mem":2.0,"temp":null}],
      "top_cpu":[{"name":"firefox","cpu":60.5,"rss":558104576,"category":"Browser"}],"top_mem":[],
      "ai":{"today":{"cost_usd":0.93,"requests":14,"total":1192174},"top_model":{"display_name":"Claude Opus 5.5"},
        "limits":{"five_hour":{"used_pct":2.0,"resets_at_ms":1795942800000},"seven_day":{"used_pct":null}},
        "sessions":[{"project":"alex","status":"busy","model":"claude-opus-5-5"}],
        "alerts":[{"severity":"warning","title":"Cost spike","created_at":1795680000000}]}}"""
    val s = Model.parse(fx)
    check("model cpu", s.cpuPct == 12.4 && s.load.size == 3 && s.throttling)
    check("model battery", s.battery?.acOnline == true && s.battery?.percent == 92.0)
    check("model storage skips incomplete", s.storage.size == 1 && s.storage[0].mount == "/")
    check("model series null temp", s.series[0].temp == null)
    check("model ai", s.ai?.limits?.get(0)?.usedPct == 2.0 && s.ai?.limits?.get(1)?.usedPct == null && s.ai?.sessions?.size == 1)
    val minimal = Model.parse("""{"server_time":1,"stale":true,"ai":null,"battery":{"present":false}}""")
    check("model minimal", minimal.cpuPct == null && minimal.ai == null && minimal.battery == null && minimal.stale)
    throws("model non-object") { Model.parse("[1]") }
    check("status line", Format.statusLine(s).startsWith("CPU 12% · 79°C · Mem 53% · Bat 92%⚡ · / 7.9 GB free")) { Format.statusLine(s) }

    // Real server output, if the laptop agent is running (captured by run-tests.sh).
    val live = File(System.getProperty("live.json") ?: "")
    if (live.isFile) {
        val r = Model.parse(live.readText())
        check("live payload parses", r.serverTime > 0 && r.memTotal != null && r.storage.isNotEmpty()) { r.toString().take(300) }
        println("  live payload: ${Format.statusLine(r)}")
    } else println("  (no live payload: LM_LIVE_URL not set or agent not reachable, skipped)")
}

fun formatTests() {
    check("bytes", Format.bytes(0.0) == "0 B" && Format.bytes(1536.0) == "1.5 KB" && Format.bytes(200.0 * 1024 * 1024) == "200 MB")
    check("duration", Format.duration(59.0) == "0m" && Format.duration(3700.0) == "1h 1m" && Format.duration(90000.0) == "1d 1h" && Format.duration(-1.0) == "—")
    check("compact", Format.compact(1192174.0) == "1.2M" && Format.compact(999.0) == "999")
    check("ago", Format.ago(0, 30_000) == "30s ago" && Format.ago(0, 7_200_000) == "2h ago")
}

fun alertTests() {
    val e = AlertEngine()
    check("quiet when healthy", e.onSuccess(snap(), 0).isEmpty())
    // temperature: needs 2 consecutive samples, fires once, clears only below 85
    check("temp first sample quiet", shows(e.onSuccess(snap(temp = 95.0), 1)).isEmpty())
    check("temp fires on 2nd", shows(e.onSuccess(snap(temp = 95.0), 2)) == listOf("temp"))
    check("temp no repeat", e.onSuccess(snap(temp = 96.0), 3).isEmpty())
    check("temp hysteresis holds at 88", e.onSuccess(snap(temp = 88.0), 4).isEmpty() && e.isActive("temp"))
    check("temp clears below 85", clears(e.onSuccess(snap(temp = 80.0), 5)) == listOf("temp"))
    check("temp spike filtered", shows(e.onSuccess(snap(temp = 95.0), 6)).isEmpty() && e.onSuccess(snap(temp = 70.0), 7).isEmpty())

    // disk: removable drives are ignored
    check("disk fires", shows(e.onSuccess(snap(rootFree = 1 * GB, removableFree = 0.1 * GB), 8)) == listOf("disk:/"))
    check("disk holds 2.5GB", e.onSuccess(snap(rootFree = 2.5 * GB), 9).isEmpty())
    check("disk clears 4GB", clears(e.onSuccess(snap(rootFree = 4 * GB), 10)) == listOf("disk:/"))

    // battery: only when unplugged
    check("battery plugged quiet", e.onSuccess(snap(bat = Battery(5.0, "Charging", true, null, null)), 11).isEmpty())
    check("battery fires", shows(e.onSuccess(snap(bat = Battery(15.0, "Discharging", false, null, null)), 12)) == listOf("battery"))
    check("battery clears on AC", clears(e.onSuccess(snap(bat = Battery(15.0, "Charging", true, null, null)), 13)) == listOf("battery"))

    check("claude fires", shows(e.onSuccess(snap(five = 91.0), 14)) == listOf("claude"))
    check("claude clears", clears(e.onSuccess(snap(five = 50.0), 15)) == listOf("claude"))
    check("stale fires", shows(e.onSuccess(snap(stale = true), 16)) == listOf("stale"))
    check("stale clears", clears(e.onSuccess(snap(), 17)) == listOf("stale"))
    check("memory fires after 2", e.onSuccess(snap(mem = 95.0), 18).isEmpty() && shows(e.onSuccess(snap(mem = 95.0), 19)) == listOf("mem"))
    e.onSuccess(snap(mem = 50.0), 20)

    // offline: only after 3 minutes without contact, then "back online" once
    val t0 = 1_000_000L
    e.onSuccess(snap(), t0)
    check("offline quiet at 2 min", e.onFailure(t0 + 120_000, "timeout").isEmpty())
    check("offline fires at 3 min", shows(e.onFailure(t0 + 180_000, "timeout")) == listOf("offline"))
    check("offline no repeat", e.onFailure(t0 + 400_000, "timeout").isEmpty())
    val back = e.onSuccess(snap(), t0 + 500_000)
    check("back online", clears(back) == listOf("offline") && shows(back) == listOf("back_online"))
    val e2 = AlertEngine()
    check("never connected: offline after 3 min of failures", e2.onFailure(0, "x").isEmpty() && shows(e2.onFailure(180_000, "x")) == listOf("offline"))

    // server alerts: history is not replayed; only newer warning/critical ones notify
    val e3 = AlertEngine()
    val old = ServerAlert("warning", "old", 100)
    check("server history not replayed", e3.onSuccess(snap(alerts = listOf(old)), 0).isEmpty())
    val ev = e3.onSuccess(snap(alerts = listOf(old, ServerAlert("info", "fyi", 200), ServerAlert("critical", "boom", 300))), 1)
    check("server new critical only", shows(ev) == listOf("server:300"))
    check("server no repeat", e3.onSuccess(snap(alerts = listOf(ServerAlert("critical", "boom", 300))), 2).isEmpty())
}

fun lan(devs: List<NewDevice>, inet: Double? = 0.0, gw: Double? = 0.0) = LanBrief("Home", gw, inet, 7.0, 1L, devs.size, 1L, devs)
fun dev(mac: String, first: Long, name: String? = null, priv: Boolean = false) = NewDevice(mac, "10.20.30.9", name, first, priv)

fun netTests() {
    val fx = """{"server_time":1796058400000,
      "wifi":{"connected":true,"ssid":"HomeWifi_X","bssid":"6e:22","freq_mhz":5300.0,"band":"5 GHz","channel":60,"signal_dbm":-46,"quality_pct":100,
              "rx_mbps":780.0,"tx_mbps":866.7,"width_mhz":160,"standard":"Wi-Fi 5","iface":"wlan0","ip":"10.20.30.18","gateway":"10.20.30.1"},
      "quality":{"gateway_ms":3.8,"gateway_loss":0.0,"internet_ms":7.6,"internet_loss":0.0,"internet_loss_10m":0.0,"target":"1.1.1.1","checked_at":1,
                 "series":[{"t":1,"gw":3.8,"inet":null,"loss":100.0,"signal":-46},{"gw":1}]},
      "live":{"rx_bps":100.0,"tx_bps":null,"series":[{"t":1,"rx":1.0,"tx":2.0}]},
      "usage":{"today":{"rx":3000,"tx":1000},"yesterday":null,"week":{"rx":5,"tx":5},"month":{"rx":9,"tx":9},
               "days":[{"day":"2026-11-30","rx":3000,"tx":1000}],"hours":[{"hour_ms":1796034600000,"rx":3000,"tx":1000}],"tracking_since":1796034600000},
      "apps":{"days":7,"list":[{"name":"chrome","rx":5000,"tx":1000,"rx_bps":null,"tx_bps":null},{"rx":1}]},
      "devices":{"scanned_at":1796058311966,"subnet":"10.20.30.0/24","error":null,"online":2,
                 "list":[{"mac":"34:2e:b7:ca:b8:72","ip":"10.20.30.18","hostname":"alex","vendor":"Intel Corporate","private_mac":false,"online":true,
                          "first_seen":1,"last_seen":2,"is_gateway":false,"is_self":true},
                         {"mac":"e0:ba:ad:fa:ff:94","ip":"10.20.30.6","hostname":null,"vendor":"Hangzhou Hikvision Digital Technology","private_mac":false,
                          "online":true,"first_seen":1,"last_seen":2,"is_gateway":false,"is_self":false},{"ip":"x"}]},
      "notes":["a"]}"""
    val n = NetModel.parse(fx)
    check("net wifi", n.wifi.connected && n.wifi.ssid == "HomeWifi_X" && n.wifi.channel == 60 && n.wifi.signalDbm == -46.0 && n.wifi.widthMhz == 160)
    check("net quality series skips bad", n.quality.series.size == 1 && n.quality.series[0].inet == null && n.quality.internetMs == 7.6)
    check("net usage", n.usage.today.total == 4000.0 && n.usage.yesterday == null && n.usage.days.size == 1 && n.usage.hours.size == 1)
    check("net apps", n.appsDays == 7 && n.apps.size == 1 && n.apps[0].rxBps == null)
    check("net devices skip incomplete", n.devices.list.size == 2 && n.devices.online == 2 && n.devices.list[0].isSelf)
    check("device names", NetModel.deviceName(n.devices.list[0], null) == "This laptop (alex)" &&
        NetModel.deviceName(n.devices.list[1], null) == "Hikvision device" && NetModel.deviceName(n.devices.list[1], "Door camera") == "Door camera")
    val anon = Device("2e:00:00:00:00:01", "10.20.30.8", null, null, true, true, 1, 2, false, false)
    check("private device name", NetModel.deviceName(anon, null) == "Phone, tablet or laptop")
    val first = anon.copy(firstSeen = 1_000_000); val later = anon.copy(mac = "x", firstSeen = 1_000_000 + 7_200_000)
    check("new badge skips first scan", !NetModel.isNew(first, listOf(first, later), 1_000_000 + 7_300_000) &&
        NetModel.isNew(later, listOf(first, later), 1_000_000 + 7_300_000) && !NetModel.isNew(later, listOf(first, later), 1_000_000 + 7_200_000 + 90_000_000))
    check("android hostname tidy", NetModel.deviceName(anon.copy(hostname = "Android_56PYZPXY"), null) == "Android 56PYZPXY")
    check("short vendor", NetModel.shortVendor("Amazon Technologies") == "Amazon" && NetModel.shortVendor("Example Shanghai Bell") == "Example Bell" &&
        NetModel.shortVendor("Tuya Smart") == "Tuya Smart" && NetModel.shortVendor("Intel Corporate") == "Intel")
    throws("net non-object") { NetModel.parse("[]") }
    val empty = NetModel.parse("{}")
    check("net empty payload", !empty.wifi.connected && empty.devices.list.isEmpty() && empty.usage.today.total == 0.0)
    check("signal words", Format.signal(-46.0) == "Excellent" && Format.signal(-60.0) == "Good" && Format.signal(-70.0) == "Fair" && Format.signal(-80.0) == "Weak")
    check("signal pct", Format.signalPct(-46.0) == 100.0 && Format.signalPct(-75.0) == 50.0 && Format.signalPct(null) == 0.0)
    check("ms", Format.ms(3.84) == "3.8 ms" && Format.ms(47.6) == "48 ms" && Format.ms(null) == "—")

    // /api/mobile carries the lan brief
    val m = Model.parse("""{"server_time":1,"lan":{"ssid":"Home","internet_loss":100.0,"gateway_loss":0.0,"online":3,
        "devices":[{"mac":"aa","first_seen":5,"name":"iPad","private_mac":true},{"first_seen":6}]}}""")
    check("mobile lan brief", m.lan?.online == 3 && m.lan?.devices?.size == 1 && m.lan?.devices?.get(0)?.privateMac == true)
    check("mobile without lan", Model.parse("{\"server_time\":1}").lan == null)

    // new devices: first contact is the baseline; later arrivals notify once each; a burst becomes one summary
    val e = AlertEngine()
    check("lan none before scan", e.onSuccess(snap().copy(lan = lan(emptyList())), 0).isEmpty())
    val base = listOf(dev("a", 100), dev("b", 200))
    check("lan baseline quiet", e.onSuccess(snap().copy(lan = lan(base)), 1).isEmpty())
    val ev = e.onSuccess(snap().copy(lan = lan(base + dev("c", 300, "Pixel"))), 2)
    check("new device alert", shows(ev) == listOf("newdev:c") && (ev[0] as AlertEvent.Show).text.startsWith("Pixel joined Home"))
    check("new device no repeat", e.onSuccess(snap().copy(lan = lan(base + dev("c", 300, "Pixel"))), 3).isEmpty())
    val burst = e.onSuccess(snap().copy(lan = lan(base + (1..5).map { dev("n$it", 400L + it) })), 4)
    check("new device burst summarised", shows(burst) == listOf("newdev:burst:405"))
    // internet down: router answers, internet doesn't, 2 samples in a row; clears below 50 % loss
    check("internet 1st quiet", shows(e.onSuccess(snap().copy(lan = lan(base, inet = 100.0)), 5)).isEmpty())
    check("internet down fires", shows(e.onSuccess(snap().copy(lan = lan(base, inet = 100.0)), 6)) == listOf("internet"))
    check("internet not blamed when router down", AlertEngine().let { x ->
        x.onSuccess(snap().copy(lan = lan(base, inet = 100.0, gw = 100.0)), 0); x.onSuccess(snap().copy(lan = lan(base, inet = 100.0, gw = 100.0)), 1).isEmpty() })
    check("internet clears", clears(e.onSuccess(snap().copy(lan = lan(base, inet = 0.0)), 7)) == listOf("internet"))

    val live = File(System.getProperty("net.json") ?: "")
    if (live.isFile) {
        val r = NetModel.parse(live.readText())
        check("live network payload parses", r.serverTime > 0 && r.usage.days.size == 30) { r.toString().take(300) }
        println("  live network: ${r.wifi.ssid} ${r.wifi.signalDbm} dBm, ${r.devices.online} devices online, ping ${Format.ms(r.quality.internetMs)}")
    } else println("  (no live network payload, skipped)")
}

fun cy(used: Double, start: Long = 1000L) = Cycle(start, start + 30L * 86_400_000, 1000.0, 800.0, used, null)

fun capTests() {
    val seen = mutableSetOf<String>()
    check("cap quiet below alert", DataCap.events(cy(799.9), seen).isEmpty())
    val ev = DataCap.events(cy(812.0), seen)
    check("cap alert at 800", shows(ev) == listOf("datacap:alert:1000") && (ev[0] as AlertEvent.Show).title == "812 GB of 1,000 GB used") { ev.toString() }
    check("cap alert once (persisted set)", DataCap.events(cy(900.0), seen).isEmpty() && DataCap.events(cy(900.0), seen.toMutableSet()).isEmpty())
    check("cap reached", shows(DataCap.events(cy(1001.0), seen)) == listOf("datacap:cap:1000"))
    check("cap reached once", DataCap.events(cy(1100.0), seen).isEmpty())
    val fresh = mutableSetOf<String>()
    check("first sync past cap: only cap alert", shows(DataCap.events(cy(1050.0), fresh)) == listOf("datacap:cap:1000") && "datacap:alert:1000" in fresh)
    val next = DataCap.events(cy(10.0, start = 9_000_000_000L), seen)
    check("new cycle resets", next.isEmpty() && seen.none { it.endsWith(":1000") })
    check("cap null", DataCap.events(null, seen).isEmpty())
    check("gb format", DataCap.gb(1201.81) == "1,202 GB" && DataCap.gb(49.8) == "49.8 GB")
    check("cap level", DataCap.level(cy(100.0)) == 0 && DataCap.level(cy(800.0)) == 1 && DataCap.level(cy(1000.0)) == 2)

    val m = Model.parse("""{"server_time":1,"lan":{"online":1,"devices":[],"cycle":{"start_ms":5,"end_ms":9,"cap_gb":1000,"alert_gb":800,
        "used_gb":1201.8,"projected_gb":1493.1,"scope":"laptop"}},
        "ai":{"alerts":[{"severity":"warning","rule":"data_cap","title":"Data usage 812 GB","created_at":50}]}}""")
    check("mobile cycle", m.lan?.cycle?.usedGb == 1201.8 && m.lan?.cycle?.capGb == 1000.0)
    check("status line has data", Format.statusLine(m).contains("Data 1,202/1,000 GB")) { Format.statusLine(m) }
    val e = AlertEngine()
    e.onSuccess(snap(alerts = emptyList()).copy(ai = snap().ai!!.copy(alerts = listOf(ServerAlert("info", "x", 10)))), 0)
    check("server data_cap alert not duplicated", e.onSuccess(snap().copy(ai = snap().ai!!.copy(alerts = listOf(ServerAlert("warning", "Data", 50, "data_cap")))), 1).isEmpty())
    val n = NetModel.parse("""{"cycle":{"start_ms":5,"end_ms":9,"cap_gb":1000,"alert_gb":800,"used_gb":12,"laptop":{"rx":10,"tx":2},
        "before_tracking":{"bytes":7},"containers":{"rx":1,"tx":1},"apps":[{"name":"docker (root)","rx":5,"tx":1}],"days":[{"day":"2026-11-30","bytes":3}]}}""")
    check("network cycle", n.cycle?.laptopBytes == 12.0 && n.cycle?.beforeTrackingBytes == 7.0 && n.cycle?.apps?.get(0)?.name == "docker (root)" &&
        n.cycle?.days?.size == 1 && n.cycle?.containerBytes == 2.0)
    check("network cycle missing", NetModel.parse("{}").cycle == null)
}

fun fileTests() {
    val l = Files.parseListing("""{"root":"Downloads","path":"a/b","free_bytes":5368709120,"upload_max_bytes":4294967296,"entries":[
        {"name":"x.pdf","type":"file","size":2048,"mtime":1000},{"name":"Fold er","type":"dir","size":0,"mtime":2000},{"name":"","type":"file"},{"type":"file"}]}""")
    check("files parse", l.path == "a/b" && l.freeBytes == 5368709120L && l.entries.size == 2 && l.entries[1].isDir && l.entries[0].size == 2048L)
    check("files parse empty", Files.parseListing("{}").entries.isEmpty() && Files.parseListing("{}").freeBytes == null)
    throws("files parse bad") { Files.parseListing("<html>") }
    check("files size", Files.size(1536) == "1.5 KB" && Files.size(null) == Format.DASH && Files.size(0) == "0 B")
    val now = 100L * 86400_000
    check("files when", Files.when_(now - 5_000, now) == "just now" && Files.when_(now - 5 * 60_000, now) == "5m ago" &&
        Files.when_(now - 3 * 3600_000, now) == "3h ago" && Files.when_(now - 3 * 86400_000, now) == "3d ago" &&
        Files.when_(now - 21 * 86400_000, now) == "3w ago" && Files.when_(now - 65 * 86400_000L, now) == "2mo ago") { Files.when_(now - 3 * 86400_000, now) }
    check("files when future/zero", Files.when_(now + 5000, now) == "just now" && Files.when_(0, now) == Format.DASH)
    check("files sizeLine", Files.sizeLine(FileEntry("d", true, 0, now - 60_000), now) == "Folder · 1m ago")
    check("files progress", Files.progressText(512, 2048) == "512 B of 2.0 KB · 25%" && Files.progressText(512, 0) == "512 B")
    check("query encode", Files.queryEncode("a b/ü&=#+.txt") == "a%20b%2F%C3%BC%26%3D%23%2B.txt") { Files.queryEncode("a b/ü&=#+.txt") }
    check("query encode plain", Files.queryEncode("Az09-._~") == "Az09-._~" && Files.queryEncode("") == "")
    check("paths", Files.child("", "a") == "a" && Files.child("a/b", "c") == "a/b/c" && Files.parent("a/b") == "a" && Files.parent("a") == "" && Files.parent("") == "")
    check("safe name basic", Files.safeLocalName("report.pdf") == "report.pdf" && Files.safeLocalName("a/b\\c:d.txt") == "a_b_c_d.txt")
    check("safe name edge", Files.safeLocalName("  ..hidden. ") == "hidden" && Files.safeLocalName("") == "download" && Files.safeLocalName(null) == "download" &&
        Files.safeLocalName("///") == "download" && Files.safeLocalName("a\u0000b\n.txt") == "a_b_.txt")
    check("safe name unicode", Files.safeLocalName("café ✓.png") == "café ✓.png")
    val long = Files.safeLocalName("x".repeat(300) + ".jpeg")
    check("safe name long keeps ext", long.length == 120 && long.endsWith(".jpeg")) { long.length.toString() }
    check("http upload errors", Files.httpError(403, true).contains("Phones page") && Files.httpError(507, true).contains("free space") &&
        Files.httpError(413, true).contains("larger") && Files.httpError(409, true, "x").contains(": x") && Files.httpError(499, true).contains("cancelled"))
    check("http download errors", Files.httpError(404, false).contains("no longer") && Files.httpError(403, false).contains("refused") &&
        Files.httpError(503, false).contains("not running") && Files.httpError(418, false, "tea").endsWith("HTTP 418: tea"))
    check("header line root", Files.headerLine("Downloads", "", 12L * 1024 * 1024 * 1024) == "Downloads · 12.0 GB free on laptop") { Files.headerLine("Downloads", "", 12L * 1024 * 1024 * 1024) }
    check("header line sub/unknown", Files.headerLine("Downloads", "a/b", null) == "Downloads/a/b" && Files.headerLine("Downloads", "", -1) == "Downloads")
    check("progress line", Files.progressLine("Downloading", 512, 2048, 2) == "Downloading · 512 B of 2.0 KB · 25% · 2 more queued") { Files.progressLine("Downloading", 512, 2048, 2) }
    check("progress line start/unknown", Files.progressLine("Sending to laptop", 0, 0, 0) == "Sending to laptop" && Files.progressLine("Downloading", 2048, -1, 0) == "Downloading · 2.0 KB")
    check("error field", Files.errorField("""{"error":"nope"}""") == "nope" && Files.errorField("<x>") == null && Files.errorField(null) == null)
}

// ---------------------------------------------------------------------------------------------- linking
const val OKLINK = "laptopmonitor://pair?u=http%3A%2F%2Fmy-laptop.tail1234.ts.net&c=ABCD2345&n=Work%20Laptop"

fun linkTests() {
    val ok = Linking.parseLink(OKLINK) as? LinkResult.Ok
    check("link parses", ok != null && ok.link.baseUrl == "http://my-laptop.tail1234.ts.net" && ok.link.code == "ABCD2345" && ok.link.name == "Work Laptop" && ok.link.host == "my-laptop.tail1234.ts.net")
    fun bad(name: String, raw: String?) = check("link rejects $name", Linking.parseLink(raw) is LinkResult.Bad) { Linking.parseLink(raw).toString() }
    bad("null", null); bad("empty", ""); bad("other scheme", "https://pair?u=http%3A%2F%2Fa.ts.net&c=ABCD2345")
    bad("other host", "laptopmonitor://other?u=http%3A%2F%2Fa.ts.net&c=ABCD2345")
    bad("host suffix trick", "laptopmonitor://pairx?u=http%3A%2F%2Fa.ts.net&c=ABCD2345")
    bad("no u", "laptopmonitor://pair?c=ABCD2345"); bad("no c", "laptopmonitor://pair?u=http%3A%2F%2Fa.ts.net")
    bad("not ts.net", "laptopmonitor://pair?u=http%3A%2F%2Fexample.com&c=ABCD2345")
    bad("ts.net as a prefix", "laptopmonitor://pair?u=http%3A%2F%2Fa.ts.net.evil.com&c=ABCD2345")
    bad("ts.net in a path", "laptopmonitor://pair?u=http%3A%2F%2Fevil.com%2Fa.ts.net&c=ABCD2345")
    bad("userinfo", "laptopmonitor://pair?u=http%3A%2F%2Fa.ts.net%40evil.com&c=ABCD2345")
    bad("bare ts.net", "laptopmonitor://pair?u=http%3A%2F%2Fts.net&c=ABCD2345")
    bad("ftp", "laptopmonitor://pair?u=ftp%3A%2F%2Fa.ts.net&c=ABCD2345")
    bad("lan ip", "laptopmonitor://pair?u=http%3A%2F%2F192.168.0.5&c=ABCD2345")
    bad("tailnet ip", "laptopmonitor://pair?u=http%3A%2F%2F100.100.1.2&c=ABCD2345")
    bad("loopback", "laptopmonitor://pair?u=http%3A%2F%2F127.0.0.1%3A8765&c=ABCD2345")
    bad("path", "laptopmonitor://pair?u=http%3A%2F%2Fa.ts.net%2Fapi&c=ABCD2345")
    bad("port 0", "laptopmonitor://pair?u=http%3A%2F%2Fa.ts.net%3A0&c=ABCD2345")
    bad("port too big", "laptopmonitor://pair?u=http%3A%2F%2Fa.ts.net%3A99999&c=ABCD2345")
    bad("short code", "laptopmonitor://pair?u=http%3A%2F%2Fa.ts.net&c=ABCD234")
    bad("code with 0/O", "laptopmonitor://pair?u=http%3A%2F%2Fa.ts.net&c=ABCD2O45")
    bad("bad percent", "laptopmonitor://pair?u=http%3A%2F%2Fa.ts.net&c=ABCD2345&n=%zz")
    bad("huge", "laptopmonitor://pair?u=http%3A%2F%2Fa.ts.net&c=ABCD2345&n=" + "x".repeat(3000))
    val l2 = (Linking.parseLink("LAPTOPMONITOR://pair?u=HTTPS%3A%2F%2FA-B.Tail.TS.NET%3A8443&c=abcd-2345") as LinkResult.Ok).link
    check("link normalises case/port/dash", l2.baseUrl == "https://a-b.tail.ts.net:8443" && l2.code == "ABCD2345") { l2.toString() }
    val l3 = (Linking.parseLink("laptopmonitor://pair?u=http%3A%2F%2Fa.ts.net%2F&c=ABCD2345") as LinkResult.Ok).link
    check("link trailing slash ok, no name", l3.baseUrl == "http://a.ts.net" && l3.name == null)
    val l4 = (Linking.parseLink("laptopmonitor://pair?u=http%3A%2F%2Fa.ts.net&c=ABCD2345&n=A%0A%20%20B") as LinkResult.Ok).link
    check("link name cleaned", l4.name == "A B") { l4.name ?: "null" }
    check("link round trip", (Linking.parseLink(Linking.buildLink(l2)) as LinkResult.Ok).link == l2)
    // manual entry
    check("manual ok", (Linking.fromManual("my-laptop.tail1234.ts.net", "abcd 2345") as? LinkResult.Ok)?.link == PairLink("http://my-laptop.tail1234.ts.net", "ABCD2345", null))
    check("manual https", (Linking.fromManual(" https://x.tail.ts.net/ ", "ABCD2345") as? LinkResult.Ok)?.link?.baseUrl == "https://x.tail.ts.net")
    check("manual bad host", Linking.fromManual("example.com", "ABCD2345") is LinkResult.Bad && Linking.fromManual("", "ABCD2345") is LinkResult.Bad)
    check("manual bad code", Linking.fromManual("a.ts.net", "ABC") is LinkResult.Bad && Linking.fromManual("a.ts.net", "ABCD2345X") is LinkResult.Bad)
    check("allowed host", Linking.allowedHost("a.tail1.ts.net") && !Linking.allowedHost("ts.net") && !Linking.allowedHost("a.ts.net.") && !Linking.allowedHost("a_b.ts.net") && !Linking.allowedHost("localhost"))
}

fun laptopListTests() {
    val a = Laptop("id1", "Work \"Laptop\"", "http://a.tail.ts.net", "tok/+=\\x", 1700000000000L)
    val b = Laptop("id2", "Home", "https://b.tail.ts.net:8443", "tok2", 5L, unlinked = true)
    val s = Linking.serialize(listOf(a, b))
    check("list round trip", Linking.deserialize(s) == listOf(a, b)) { s }
    check("list empty", Linking.serialize(emptyList()).let { Linking.deserialize(it).isEmpty() } && Linking.deserialize(null).isEmpty() && Linking.deserialize("").isEmpty())
    check("list garbage", Linking.deserialize("not json").isEmpty() && Linking.deserialize("{\"laptops\":5}").isEmpty())
    val hostile = """{"laptops":[{"id":"x","name":"E","url":"http://evil.com","token":"t","added":1},{"id":"y","name":"G","url":"http://g.ts.net","token":"t","added":1},{"id":"z","name":"NoToken","url":"http://h.ts.net","added":1}]}"""
    check("list drops disallowed hosts and tokenless entries", Linking.deserialize(hostile).map { it.id } == listOf("y"))
    val upd = Linking.upsert(listOf(a, b), b.copy(id = "new", token = "fresh", unlinked = false))
    check("upsert same address keeps id, replaces token, clears flag", upd.size == 2 && upd[1].id == "id2" && upd[1].token == "fresh" && !upd[1].unlinked)
    check("upsert new address appends", Linking.upsert(listOf(a), b).size == 2)
}

fun errorMapTests() {
    check("pair 403 code", Linking.pairError(403, "invalid or expired pairing code", null).startsWith("Code expired or already used"))
    check("pair 403 other", Linking.pairError(403, "remote access requires a Tailscale tailnet identity", null).contains("Tailscale"))
    check("pair 429 minutes", Linking.pairError(429, "x", 540).contains("9 min") && Linking.pairError(429, null, 30).contains("1 min") && Linking.pairError(429, null, 601).contains("11 min")) { Linking.pairError(429, null, 540) }
    check("pair 429 no header", Linking.pairError(429, null, null).contains("10 min"))
    check("pair 404/5xx/other", Linking.pairError(404, null, null).contains("too old") && Linking.pairError(502, null, null).contains("not running") && Linking.pairError(418, "tea", null).endsWith("HTTP 418: tea"))
    check("unreachable text", Linking.UNREACHABLE.startsWith("Can't reach the laptop") && Linking.UNREACHABLE.contains("Tailscale"))
    check("unlinked text", Linking.unlinkedText("Work").contains("Work") && Linking.unlinkedText("Work").contains("Link it again"))
    check("files 401", Files.httpError(401, false).contains("no longer linked") && Files.httpError(403, true).contains("Phones page"))
}

fun prefixTests() {
    val l1 = Laptop("aa", "Work", "http://a.ts.net", "t", 1); val l2 = Laptop("bb", "Home", "http://b.ts.net", "t", 1)
    val ev = listOf(AlertEvent.Show("offline", "Laptop unreachable", "x", true), AlertEvent.Clear("temp"))
    val p = Linking.prefix(ev, l1)
    check("prefix title", (p[0] as AlertEvent.Show).title == "Work: Laptop unreachable" && (p[0] as AlertEvent.Show).text == "x" && (p[0] as AlertEvent.Show).urgent)
    check("prefix keys unique per laptop", (p[0] as AlertEvent.Show).key == "aa:offline" && (p[1] as AlertEvent.Clear).key == "aa:temp" && (Linking.prefix(ev, l2)[0] as AlertEvent.Show).key == "bb:offline")
    // one engine per laptop: one laptop going offline does not raise the other's alert
    val e1 = AlertEngine(); val e2 = AlertEngine()
    e1.onSuccess(snap(), 0L); e2.onSuccess(snap(), 0L)
    e1.onFailure(10_000L, "down"); val out = Linking.prefix(e1.onFailure(200_000L, "down"), l1)
    check("alert engine per laptop, prefixed", shows(out) == listOf("aa:offline") && (out[0] as AlertEvent.Show).title == "Work: Laptop unreachable" && e2.onSuccess(snap(), 200_000L).isEmpty()) { out.toString() }
    // optional data cap: a laptop with the cap off reports cap 0 and gets no cycle at all
    val off = NetModel.parse("""{"cycle":{"start_ms":5,"end_ms":9,"cap_gb":0,"alert_gb":0,"used_gb":12,"cap_enabled":false}}""")
    check("data cap off = no cycle", off.cycle == null)
    val m = Model.parse("""{"server_time":1,"lan":{"online":1,"devices":[],"cycle":{"start_ms":5,"end_ms":9,"cap_gb":0,"alert_gb":0,"used_gb":12}}}""")
    check("mobile cap off = no cycle", m.lan?.cycle == null)
    val alertOnly = NetModel.parse("""{"cycle":{"start_ms":5,"end_ms":9,"cap_gb":500,"alert_gb":0,"used_gb":12}}""").cycle
    check("cap without alert level", alertOnly?.capGb == 500.0 && alertOnly.alertGb == 500.0)
}

fun reviewTests() {
    // device token only over the tunnel: Tailscale address ranges
    fun ip(vararg b: Int) = ByteArray(b.size) { b[it].toByte() }
    check("ts ip v4 in range", Linking.isTailscaleIp(ip(100, 64, 0, 1)) && Linking.isTailscaleIp(ip(100, 127, 255, 254)) && Linking.isTailscaleIp(ip(100, 101, 2, 3)))
    check("ts ip v4 out of range", !Linking.isTailscaleIp(ip(100, 63, 255, 255)) && !Linking.isTailscaleIp(ip(100, 128, 0, 0)) && !Linking.isTailscaleIp(ip(192, 168, 0, 5)) && !Linking.isTailscaleIp(ip(10, 0, 0, 1)) && !Linking.isTailscaleIp(ip(127, 0, 0, 1)))
    val v6 = IntArray(16).also { it[0] = 0xfd; it[1] = 0x7a; it[2] = 0x11; it[3] = 0x5c; it[4] = 0xa1; it[5] = 0xe0; it[15] = 1 }
    check("ts ip v6 in range", Linking.isTailscaleIp(ip(*v6)))
    check("ts ip v6 out of range", !Linking.isTailscaleIp(ip(*v6.copyOf().also { it[5] = 0xe1 })) && !Linking.isTailscaleIp(ip(*IntArray(16).also { it[15] = 1 })) && !Linking.isTailscaleIp(ByteArray(0)))
    // a late 401 of an old token must not mark a laptop that was linked again meanwhile
    val a = Laptop("id1", "Work", "http://a.tail.ts.net", "old-token", 1L)
    val relinked = listOf(a.copy(token = "new-token"))
    check("401 of old token ignored after relink", Linking.markUnlinked(relinked, "id1", "old-token") == null)
    check("401 of current token marks", Linking.markUnlinked(listOf(a), "id1", "old-token")?.single()?.unlinked == true)
    check("401 already unlinked / unknown id = no change", Linking.markUnlinked(listOf(a.copy(unlinked = true)), "id1", "old-token") == null && Linking.markUnlinked(listOf(a), "zz", "old-token") == null)
    // token never in toString
    check("laptop toString hides token", !a.toString().contains("old-token") && a.toString().contains("id1"))
    // a link can't take over the name of another linked laptop
    val b = Laptop("id2", "Home", "http://home.tail.ts.net", "t", 1L)
    check("unique name on clash", Linking.uniqueName("work", "http://evil.tail.ts.net", listOf(a, b)) == "work (evil)") { Linking.uniqueName("work", "http://evil.tail.ts.net", listOf(a, b)) }
    check("unique name: same address or no clash keeps it", Linking.uniqueName("Work", "http://a.tail.ts.net", listOf(a, b)) == "Work" && Linking.uniqueName("Office", "http://c.tail.ts.net", listOf(a, b)) == "Office")
    run {
        val act = setOf("a1"); val un = setOf("u1")
        check("stale: alert of a removed laptop", Linking.staleNotification(2, "gone:offline", 2, 3, act, un))
        check("stale: alert of an active laptop is kept", !Linking.staleNotification(2, "a1:offline", 2, 3, act, un))
        check("stale: unlinked notice of a removed laptop", Linking.staleNotification(3, "unlinked:gone", 2, 3, act, un))
        check("stale: unlinked notice of a still-unlinked laptop is kept", !Linking.staleNotification(3, "unlinked:u1", 2, 3, act, un))
        check("stale: status, transfer and untagged notifications are never touched",
            !Linking.staleNotification(1, null, 2, 3, act, un) && !Linking.staleNotification(100, null, 2, 3, act, un) && !Linking.staleNotification(2, null, 2, 3, act, un))
    }
    val long = Linking.uniqueName("W".repeat(60), "http://x.ts.net", listOf(a.copy(name = "W".repeat(60))))
    check("unique name stays short and distinct", long.length <= Linking.MAX_NAME && long.endsWith(" (x)") && long != "W".repeat(60)) { long }
    // Files tab uses the folder the agent reports
    check("files root from agent", Files.parseListing("""{"root":"Shared","entries":[]}""").root == "Shared" && Files.parseListing("{}").root == Files.UNKNOWN_ROOT && Files.parseListing("""{"root":"/"}""").root == Files.UNKNOWN_ROOT)
    check("files root cleaned", Files.rootName("A\nB") == "A B" && Files.rootName("  ") == Files.UNKNOWN_ROOT)
    check("files card title", Files.cardTitle("Shared") == "Laptop Shared" && Files.cardTitle(null) == "Laptop shared folder" && Files.cardTitle(Files.UNKNOWN_ROOT) == "Laptop shared folder")
    check("files upload hint", Files.uploadHint("Shared").contains("“From Phone” inside Shared") && !Files.uploadHint("Shared").contains("Downloads") && Files.uploadHint(null).contains("the shared folder"))
    check("files empty text", Files.emptyText("Shared", true) == "Nothing in Shared yet." && Files.emptyText("Shared", false) == "This folder is empty.")
    check("not-tailnet text", Linking.NOT_TAILNET.contains("Tailscale"))
}

fun main() {
    jsonTests(); modelTests(); formatTests(); alertTests(); netTests(); capTests(); fileTests(); linkTests(); laptopListTests(); errorMapTests(); prefixTests(); reviewTests()
    println(if (failures == 0) "OK: $passed checks passed" else "FAILED: $failures failed, $passed passed")
    if (failures != 0) kotlin.system.exitProcess(1)
}
