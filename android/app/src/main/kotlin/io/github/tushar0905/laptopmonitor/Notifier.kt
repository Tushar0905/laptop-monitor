package io.github.tushar0905.laptopmonitor

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.drawable.Icon
import io.github.tushar0905.laptopmonitor.core.AlertEvent
import io.github.tushar0905.laptopmonitor.core.Laptop
import io.github.tushar0905.laptopmonitor.core.Linking

object Notifier {
    const val CH_STATUS = "status"
    const val CH_ALERTS = "alerts"
    const val CH_TRANSFER = "transfer"
    const val CH_TRANSFER_DONE = "transfer_done"
    const val ID_STATUS = 1
    const val ID_TRANSFER = 10
    /** Notification id of every alert; the tag ("<laptop id>:<alert key>") tells them apart. */
    const val ID_ALERT = 2
    /** Notification id of the one-time "was unlinked" notice (tag "unlinked:<laptop id>"). */
    const val ID_UNLINKED = 3

    fun channels(ctx: Context) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CH_STATUS, "Live laptop status", NotificationManager.IMPORTANCE_LOW).apply {
            description = "The always-on notification with CPU, temperature, memory and battery."
            setShowBadge(false)
        })
        nm.createNotificationChannel(NotificationChannel(CH_TRANSFER, "File transfers", NotificationManager.IMPORTANCE_LOW).apply {
            description = "Progress of files being sent to or fetched from the laptop."
            setShowBadge(false)
        })
        nm.createNotificationChannel(NotificationChannel(CH_TRANSFER_DONE, "File transfer results", NotificationManager.IMPORTANCE_DEFAULT).apply {
            description = "One notification per file sent or downloaded, or why it failed."
        })
        nm.createNotificationChannel(NotificationChannel(CH_ALERTS, "Laptop alerts", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "A laptop offline, too hot, low on disk or battery, internet down, a new device on the Wi-Fi."
        })
    }

    fun transfer(ctx: Context, title: String, text: String, done: Long, total: Long, cancel: PendingIntent? = null): Notification =
        Notification.Builder(ctx, CH_TRANSFER)
            .apply { if (cancel != null) addAction(Notification.Action.Builder(Icon.createWithResource(ctx, R.drawable.ic_notify), "Cancel", cancel).build()) }
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle(title)
            .setContentText(text)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setProgress(if (total > 0) 1000 else 0, if (total > 0) (done * 1000 / total).toInt().coerceIn(0, 1000) else 0, total <= 0)
            .setContentIntent(openApp(ctx))
            .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
            .build()

    private fun openApp(ctx: Context): PendingIntent = PendingIntent.getActivity(ctx, 0,
        Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    fun status(ctx: Context, title: String, text: String): Notification =
        Notification.Builder(ctx, CH_STATUS)
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setShowWhen(true)
            .setContentIntent(openApp(ctx))
            .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
            .build()

    /** Data-cap alerts (only when the laptop has a cap set) from any sync, shown once per level per cycle and laptop. */
    @Synchronized
    fun dataCap(ctx: Context, laptop: Laptop, cycle: io.github.tushar0905.laptopmonitor.core.Cycle?) {
        if (cycle == null) return
        if (!ctx.getSystemService(NotificationManager::class.java).areNotificationsEnabled()) return   // retry once allowed
        val prefs = Prefs(ctx)
        val set = prefs.capNotified(laptop.id).toMutableSet()
        val before = set.toSet()
        val ev = io.github.tushar0905.laptopmonitor.core.DataCap.events(cycle, set)
        if (set != before) prefs.setCapNotified(laptop.id, set)
        apply(ctx, Linking.prefix(ev, laptop))
    }

    /** One notification when a laptop stops accepting this phone (not repeated: see [Laptops.markUnlinked]). */
    fun unlinked(ctx: Context, l: Laptop) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        if (!nm.areNotificationsEnabled()) return
        nm.notify("unlinked:${l.id}", ID_UNLINKED, Notification.Builder(ctx, CH_ALERTS)
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle("${l.name} was unlinked")
            .setContentText("Open the app and link it again.")
            .setAutoCancel(true).setContentIntent(openApp(ctx)).build())
    }

    /** Drops everything shown for a laptop that was removed on this phone or linked again. */
    fun forget(ctx: Context, laptopId: String) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        try {
            nm.cancel("unlinked:$laptopId", ID_UNLINKED)
            nm.activeNotifications.filter { it.id == ID_ALERT && it.tag?.startsWith("$laptopId:") == true }.forEach { nm.cancel(it.tag, it.id) }
        } catch (e: Exception) { /* best effort; the service's cleanup retries on its next poll */ }
    }

    fun apply(ctx: Context, events: List<AlertEvent>) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        for (e in events) when (e) {
            is AlertEvent.Show -> nm.notify(e.key, ID_ALERT, Notification.Builder(ctx, CH_ALERTS)
                .setSmallIcon(R.drawable.ic_notify)
                .setContentTitle(e.title)
                .setContentText(e.text)
                .setStyle(Notification.BigTextStyle().bigText(e.text))
                .setCategory(if (e.urgent) Notification.CATEGORY_ERROR else Notification.CATEGORY_STATUS)
                .setAutoCancel(true)
                .setContentIntent(openApp(ctx))
                .build())
            is AlertEvent.Clear -> nm.cancel(e.key, ID_ALERT)
        }
    }
}
