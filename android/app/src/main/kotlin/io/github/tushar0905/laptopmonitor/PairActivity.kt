package io.github.tushar0905.laptopmonitor

import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import io.github.tushar0905.laptopmonitor.core.LinkResult
import io.github.tushar0905.laptopmonitor.core.Linking
import io.github.tushar0905.laptopmonitor.core.PairLink
import java.util.concurrent.Executors

/** Opened by `laptopmonitor://pair?...` (the QR code): shows what will be linked, and links on confirm. */
class PairActivity : LinkActivity() {
    private val io = Executors.newSingleThreadExecutor()
    private var busy = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Laptops.init(this)
        frame()
        when (val r = Linking.parseLink(intent?.dataString)) {
            is LinkResult.Bad -> showError(r.message)
            is LinkResult.Ok -> showConfirm(r.link)
        }
    }

    override fun onDestroy() { super.onDestroy(); io.shutdownNow() }

    private fun showError(msg: String) {
        box.removeAllViews()
        box.addView(text("Can't use this link", 22f, bold = true))
        box.addView(text(msg, 14.5f, pal.bad), lp(top = 10))
        box.addView(button("Close") { finish() }, lp(top = 16))
    }

    private fun showConfirm(link: PairLink) {
        box.removeAllViews()
        val known = Laptops.list().any { it.baseUrl == link.baseUrl }
        // The name in a link is chosen by whoever made the link: the address is what identifies the laptop.
        box.addView(text("Link this laptop?", 22f, bold = true))
        box.addView(text("Laptop address", 12.5f, pal.muted), lp(top = 10))
        box.addView(text(link.baseUrl, 16f, bold = true).apply { typeface = android.graphics.Typeface.create(android.graphics.Typeface.MONOSPACE, android.graphics.Typeface.BOLD); setTextIsSelectable(true) })
        link.name?.let { box.addView(muted("The link calls it “$it”."), lp(top = 4)) }
        if (known) box.addView(muted("This laptop is already linked. Linking again replaces the old link."), lp(top = 6))
        box.addView(muted("Check that this address is the one shown on your laptop (dashboard, Phones, Link a phone). Anyone on a shared tailnet can make a link like this. " +
            "A linked laptop sees the files you send it and the name of this phone, and the app shows what it reports. Only link a laptop that is yours."), lp(top = 10))
        box.addView(text("This phone's name (shown on the laptop)", 12.5f, pal.muted), lp(top = 16))
        val nameF: EditText = field(Build.MODEL ?: "Phone", Build.MODEL ?: "Phone")
        box.addView(nameF)
        val msg = text("", 14f, pal.bad)
        val link1 = button("Link") {}
        val cancel = button("Cancel") { finish() }
        link1.setOnClickListener {
            if (busy) return@setOnClickListener
            busy = true; link1.isEnabled = false; link1.text = "Linking…"; msg.text = ""
            val phone = Linking.cleanName(nameF.text.toString(), "Phone") ?: "Phone"
            io.execute {
                val r = Linker.pair(link, phone)
                runOnUiThread { done(r, link, link1, msg) }
            }
        }
        box.addView(link1, lp(top = 12)); box.addView(cancel); box.addView(msg, lp(top = 8))
    }

    private fun done(r: PairResult, link: PairLink, btn: Button, msg: TextView) {
        busy = false
        when (r) {
            is PairResult.Err -> { btn.isEnabled = true; btn.text = "Try again"; msg.text = r.message }
            is PairResult.Ok -> {
                val name = Linking.cleanName(r.laptopName, Linking.cleanName(link.name, link.host)) ?: link.host
                try { Laptops.add(name, link.baseUrl, r.token) } catch (e: Exception) {
                    btn.isEnabled = true; btn.text = "Try again"
                    msg.text = "This phone could not store the link securely (Android Keystore: ${e.javaClass.simpleName}). Restart the phone, then make a new code on the laptop and link again."
                    return
                }
                startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK))
                finish()
            }
        }
    }
}
