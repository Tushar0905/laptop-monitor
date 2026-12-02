package io.github.tushar0905.laptopmonitor

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** Restarts background monitoring after a reboot or an app update, if the user had it on. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED && intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        Laptops.init(ctx)
        if (Prefs(ctx).monitoring) MonitorService.start(ctx)
    }
}
