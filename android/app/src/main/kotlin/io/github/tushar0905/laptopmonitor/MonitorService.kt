package io.github.tushar0905.laptopmonitor

import android.app.AlarmManager
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import io.github.tushar0905.laptopmonitor.core.AlertEngine
import io.github.tushar0905.laptopmonitor.core.Format
import io.github.tushar0905.laptopmonitor.core.Linking

/**
 * Always-on monitoring: a foreground service whose notification shows the laptop's live status, plus alert
 * notifications from [AlertEngine].
 *
 * Timing: a Handler drives polls while the phone is awake. Deep sleep (Doze) pauses Handler timers, so an
 * inexact while-idle alarm is also set; Android lets those fire roughly every 9-15 minutes in Doze. The app
 * should be exempt from battery optimisation, or Android may cut its network access while the screen is off.
 */
class MonitorService : Service() {
    private lateinit var thread: HandlerThread
    private lateinit var worker: Handler
    private lateinit var wake: PowerManager.WakeLock
    private val engines = HashMap<String, AlertEngine>()   // one alert engine (own hysteresis state) per laptop
    private val lastOk = HashMap<String, Long>()
    private var lastPollAt = 0L
    private var running = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        Laptops.init(this)
        Notifier.channels(this)
        thread = HandlerThread("laptop-poll").also { it.start() }
        worker = Handler(thread.looper)
        wake = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "LaptopMonitor:poll")
            .apply { setReferenceCounted(false) }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            Prefs(this).monitoring = false
            stopEverything()
            return START_NOT_STICKY
        }
        if (!running) {
            try {
                startForeground(Notifier.ID_STATUS, Notifier.status(this, "Laptop Monitor", "Connecting…"),
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
            } catch (e: Exception) {
                Log.w(TAG, "startForeground refused", e); stopSelf(); return START_NOT_STICKY
            }
            running = true
        }
        // Started by the app, the boot receiver or the idle alarm: poll now unless one just ran.
        if (SystemClock.elapsedRealtime() - lastPollAt > 10_000) worker.post(::poll)
        return START_STICKY
    }

    private fun poll() {
        worker.removeCallbacksAndMessages(null)
        val laptops = Laptops.list()
        wake.acquire(20_000L + 12_000L * laptops.size)
        try {
            lastPollAt = SystemClock.elapsedRealtime()
            val now = System.currentTimeMillis()
            val nm = getSystemService(NotificationManager::class.java)
            val active = laptops.filter { !it.unlinked }.map { it.id }.toSet()
            engines.keys.retainAll(active); lastOk.keys.retainAll(active)
            // Alerts of a laptop that was removed or unlinked would otherwise stay up for good (nothing clears them).
            try {
                val unlinkedIds = laptops.filter { it.unlinked }.map { it.id }.toSet()
                nm.activeNotifications.filter { Linking.staleNotification(it.id, it.tag, Notifier.ID_ALERT, Notifier.ID_UNLINKED, active, unlinkedIds) }
                    .forEach { nm.cancel(it.tag, it.id) }
            } catch (e: Exception) { Log.w(TAG, "alert cleanup failed: ${e.javaClass.simpleName}") }
            val lines = ArrayList<String>(); var live = 0; var down = 0
            for (l in laptops) {
                if (l.unlinked) { lines += "${l.name}: unlinked, link it again"; continue }   // already notified once
                val engine = engines.getOrPut(l.id) { AlertEngine() }
                when (val r = Api.fetch(l)) {
                    is Fetch.Ok -> {
                        lastOk[l.id] = now; live++
                        lines += "${l.name}: " + Format.statusLine(r.snap) + if (r.snap.stale) " (stale)" else ""
                        Notifier.apply(this, Linking.prefix(engine.onSuccess(r.snap, now), l))
                        Notifier.dataCap(this, l, r.snap.lan?.cycle)
                    }
                    is Fetch.Err -> {
                        if (r.unlinked) { lines += "${l.name}: unlinked, link it again"; continue }
                        down++
                        val seen = lastOk[l.id]?.let { " Last contact ${Format.ago(it, now)}." } ?: ""
                        lines += "${l.name}: ${r.message}$seen"
                        Notifier.apply(this, Linking.prefix(engine.onFailure(now, r.message), l))
                    }
                }
            }
            val title = when {
                laptops.isEmpty() -> "Laptop Monitor"
                laptops.size == 1 -> if (down > 0) "${laptops[0].name} unreachable" else if (live > 0) "${laptops[0].name} · live" else laptops[0].name
                else -> "$live of ${laptops.size} laptops live"
            }
            val text = if (laptops.size == 1 && live == 1) lines[0].removePrefix("${laptops[0].name}: ") else lines.joinToString("\n").ifEmpty { "No laptop linked." }
            nm.notify(Notifier.ID_STATUS, Notifier.status(this, title, text))
        } catch (e: Exception) {
            Log.w(TAG, "poll failed", e)
        } finally {
            if (running) scheduleNext()
            wake.release()
        }
    }

    private fun scheduleNext() {
        val ms = Prefs(this).intervalSec * 1000L
        worker.postDelayed(::poll, ms)
        getSystemService(AlarmManager::class.java)
            .setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, SystemClock.elapsedRealtime() + ms, alarmIntent())
    }

    private fun alarmIntent(): PendingIntent = PendingIntent.getService(this, 1,
        Intent(this, MonitorService::class.java).setAction(ACTION_POLL), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    private fun stopEverything() {
        running = false
        worker.removeCallbacksAndMessages(null)
        getSystemService(AlarmManager::class.java).cancel(alarmIntent())
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        running = false
        worker.removeCallbacksAndMessages(null)
        thread.quitSafely()
        if (wake.isHeld) wake.release()
        super.onDestroy()
    }

    companion object {
        private const val TAG = "LaptopMonitor"
        const val ACTION_POLL = "io.github.tushar0905.laptopmonitor.POLL"
        const val ACTION_STOP = "io.github.tushar0905.laptopmonitor.STOP"

        fun start(ctx: Context) {
            try { ctx.startForegroundService(Intent(ctx, MonitorService::class.java)) }
            catch (e: Exception) { Log.w(TAG, "could not start monitoring", e) }
        }

        fun stop(ctx: Context) {
            ctx.startService(Intent(ctx, MonitorService::class.java).setAction(ACTION_STOP))
        }
    }
}
