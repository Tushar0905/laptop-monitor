package io.github.tushar0905.laptopmonitor

import android.app.AppOpsManager
import android.app.usage.NetworkStats
import android.app.usage.NetworkStatsManager
import android.content.Context
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.wifi.WifiManager
import android.os.Process
import android.util.Log
import java.util.Calendar

/**
 * This phone's own network data, read on the phone: Wi-Fi / mobile data usage (Android's per-app network
 * statistics; needs the "Usage access" permission, granted in Settings) and the current Wi-Fi link.
 * Android records usage in roughly 2-hour buckets, so "today" can lag a little.
 */
class PhoneStats(private val ctx: Context) {
    data class Use(val rx: Double, val tx: Double) { val total get() = rx + tx }
    data class Day(val startMs: Long, val wifi: Double, val mobile: Double)
    data class AppRow(val label: String, val wifi: Double, val mobile: Double) { val total get() = wifi + mobile }
    data class Wifi(val rssi: Int, val linkMbps: Int, val rxMbps: Int?, val txMbps: Int?, val freqMhz: Int)
    data class Result(val access: Boolean, val wifiUse: Use?, val mobileUse: Use?, val days: List<Day>, val apps: List<AppRow>, val wifi: Wifi?,
                      val cycleWifi: Use? = null)

    fun hasUsageAccess(): Boolean {
        val ops = ctx.getSystemService(AppOpsManager::class.java)
        return ops.unsafeCheckOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), ctx.packageName) == AppOpsManager.MODE_ALLOWED
    }

    @Suppress("DEPRECATION")
    fun wifi(): Wifi? = try {
        val info = ctx.applicationContext.getSystemService(WifiManager::class.java).connectionInfo
        if (info == null || info.networkId == -1 && info.rssi <= -127) null
        else Wifi(info.rssi, info.linkSpeed, info.rxLinkSpeedMbps.takeIf { it > 0 }, info.txLinkSpeedMbps.takeIf { it > 0 }, info.frequency)
    } catch (e: Exception) { null }

    /** [days] = 1 (today), 7 or 30 for the totals and the app list; the daily chart always covers the last 14 days. */
    fun collect(days: Int, cycleStartMs: Long? = null): Result {
        val wifi = wifi()
        if (!hasUsageAccess()) return Result(false, null, null, emptyList(), emptyList(), wifi)
        val nsm = ctx.getSystemService(NetworkStatsManager::class.java)
        val now = System.currentTimeMillis()
        val from = midnight(days - 1)
        return try {
            Result(true, device(nsm, ConnectivityManager.TYPE_WIFI, from, now), device(nsm, ConnectivityManager.TYPE_MOBILE, from, now),
                (13 downTo 0).map { i ->
                    val s = midnight(i); val e = if (i == 0) now else midnight(i - 1)
                    Day(s, device(nsm, ConnectivityManager.TYPE_WIFI, s, e)?.total ?: 0.0, device(nsm, ConnectivityManager.TYPE_MOBILE, s, e)?.total ?: 0.0)
                },
                apps(nsm, from, now), wifi,
                cycleStartMs?.let { device(nsm, ConnectivityManager.TYPE_WIFI, it, now) })
        } catch (e: Exception) {
            Log.w("LaptopMonitor", "network stats failed", e)
            Result(true, null, null, emptyList(), emptyList(), wifi)
        }
    }

    private fun device(nsm: NetworkStatsManager, type: Int, start: Long, end: Long): Use? = try {
        val b = nsm.querySummaryForDevice(type, null, start, end)
        Use(b.rxBytes.toDouble(), b.txBytes.toDouble())
    } catch (e: Exception) { null }

    private fun apps(nsm: NetworkStatsManager, start: Long, end: Long): List<AppRow> {
        val byUid = mutableMapOf<Int, DoubleArray>()
        for ((type, slot) in listOf(ConnectivityManager.TYPE_WIFI to 0, ConnectivityManager.TYPE_MOBILE to 1)) {
            val stats: NetworkStats = try { nsm.querySummary(type, null, start, end) } catch (e: Exception) { continue }
            val b = NetworkStats.Bucket()
            stats.use {
                while (it.hasNextBucket()) {
                    it.getNextBucket(b)
                    byUid.getOrPut(b.uid) { DoubleArray(2) }[slot] += (b.rxBytes + b.txBytes).toDouble()
                }
            }
        }
        val merged = mutableMapOf<String, DoubleArray>()
        byUid.forEach { (uid, v) -> merged.getOrPut(label(uid)) { DoubleArray(2) }.let { it[0] += v[0]; it[1] += v[1] } }
        return merged.map { (k, v) -> AppRow(k, v[0], v[1]) }.filter { it.total > 0 }.sortedByDescending { it.total }.take(12)
    }

    private val labels = mutableMapOf<Int, String>()

    private fun label(uid: Int): String = labels.getOrPut(uid) {
        when (uid) {
            NetworkStats.Bucket.UID_REMOVED -> "Uninstalled apps"
            NetworkStats.Bucket.UID_TETHERING -> "Hotspot (devices using this phone)"
            0, Process.SYSTEM_UID -> "Android system"
            else -> {
                val pm = ctx.packageManager
                val pkgs = pm.getPackagesForUid(uid)
                when {
                    pkgs == null || pkgs.isEmpty() -> "Android system"
                    pkgs.size > 1 -> "Android system"
                    else -> try { pm.getApplicationLabel(pm.getApplicationInfo(pkgs[0], 0)).toString() }
                            catch (e: PackageManager.NameNotFoundException) { pkgs[0] }
                }
            }
        }
    }

    private fun midnight(daysBack: Int): Long = Calendar.getInstance().apply {
        add(Calendar.DAY_OF_YEAR, -daysBack); set(Calendar.HOUR_OF_DAY, 0); set(Calendar.MINUTE, 0); set(Calendar.SECOND, 0); set(Calendar.MILLISECOND, 0)
    }.timeInMillis
}
