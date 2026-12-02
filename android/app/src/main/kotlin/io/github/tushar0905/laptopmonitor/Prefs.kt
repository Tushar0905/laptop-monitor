package io.github.tushar0905.laptopmonitor

import android.content.Context

/** Small settings store (SharedPreferences, private to the app). Laptops and their tokens live in [Laptops]. */
class Prefs(ctx: Context) {
    private val p = ctx.applicationContext.getSharedPreferences("settings", Context.MODE_PRIVATE)

    /** Background monitoring on/off (the always-on notification). */
    var monitoring: Boolean
        get() = p.getBoolean("monitoring", false)
        set(v) = p.edit().putBoolean("monitoring", v).apply()

    var intervalSec: Int
        get() = p.getInt("interval_sec", 60)
        set(v) = p.edit().putInt("interval_sec", v).apply()

    private val names = ctx.applicationContext.getSharedPreferences("device_names", Context.MODE_PRIVATE)

    /** Names the owner gave to devices on the Wi-Fi, keyed by MAC address. Stored only on this phone. */
    fun nickname(mac: String): String? = names.getString(mac.lowercase(), null)
    fun setNickname(mac: String, name: String?) {
        val n = name?.trim()?.take(40)
        names.edit().apply { if (n.isNullOrEmpty()) remove(mac.lowercase()) else putString(mac.lowercase(), n) }.apply()
    }

    /** Data-cap alert keys already shown for one laptop (one per level per billing cycle). */
    fun capNotified(laptopId: String): Set<String> = p.getStringSet("cap_notified_$laptopId", emptySet())?.toSet() ?: emptySet()
    fun setCapNotified(laptopId: String, v: Set<String>) = p.edit().putStringSet("cap_notified_$laptopId", v.toSet()).apply()

    var netDays: Int
        get() = p.getInt("net_days", 1)
        set(v) = p.edit().putInt("net_days", v).apply()

    companion object {
        val INTERVALS = listOf(30, 60, 120, 300)
    }
}
