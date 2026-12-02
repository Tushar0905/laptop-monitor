package io.github.tushar0905.laptopmonitor

import android.content.ActivityNotFoundException
import android.content.ClipboardManager
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.View
import android.widget.LinearLayout
import io.github.tushar0905.laptopmonitor.core.LinkResult
import io.github.tushar0905.laptopmonitor.core.Linking

/** First run (no laptop linked) and "Add laptop": three steps, plus a manual fallback for the QR link. */
class OnboardActivity : LinkActivity() {
    private var adding = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Laptops.init(this)
        adding = intent.getBooleanExtra(EXTRA_ADDING, false)
        frame()
        box.addView(text(if (adding) "Add a laptop" else "Link your laptop", 24f, bold = true))
        box.addView(muted("Laptop Monitor talks straight to your own laptop through Tailscale. There is no account and no server of ours in between."), lp(top = 4))

        box.addView(card("1. Install Tailscale",
            muted("Install the Tailscale app on this phone and on the laptop, and sign in to the same account on both."),
            button("Open Tailscale in Play Store") { openTailscale() }), lp(top = 16))

        box.addView(card("2. Show the link on the laptop",
            muted("On the laptop, install the Laptop Monitor agent (https://github.com/Tushar0905/laptop-monitor), then open its dashboard: Phones, Link a phone. A QR code appears.")), lp(top = 12))

        val manual = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; visibility = View.GONE }
        box.addView(card("3. Scan the QR code",
            muted("Point this phone's camera at the QR code and tap the link it shows: it opens this app. If that does not work, link by hand:"),
            button("Paste link") { showPaste(manual) },
            button("Enter code") { showCode(manual) },
            manual), lp(top = 12))
    }

    override fun onResume() {
        super.onResume()
        if (!adding && Laptops.list().isNotEmpty()) { startActivity(Intent(this, MainActivity::class.java)); finish() }
    }

    private fun openTailscale() {
        try { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=$TAILSCALE_PKG"))) }
        catch (e: ActivityNotFoundException) {
            try { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://play.google.com/store/apps/details?id=$TAILSCALE_PKG"))) }
            catch (x: ActivityNotFoundException) { toast("No app can open the Play Store link. Install Tailscale from tailscale.com/download.") }
        }
    }

    private fun toast(s: String) = android.widget.Toast.makeText(this, s, android.widget.Toast.LENGTH_LONG).show()

    private fun showPaste(into: LinearLayout) {
        into.removeAllViews(); into.visibility = View.VISIBLE
        val f = field("laptopmonitor://pair?u=…")
        val msg = text("", 13.5f, pal.bad)
        into.addView(f, lp(top = 8))
        into.addView(button("Paste from clipboard") {
            val cm = getSystemService(ClipboardManager::class.java)
            f.setText(cm.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(this)?.toString() ?: "")
        })
        into.addView(button("Continue") { go(Linking.parseLink(f.text.toString()), msg) })
        into.addView(msg)
    }

    private fun showCode(into: LinearLayout) {
        into.removeAllViews(); into.visibility = View.VISIBLE
        val addr = field("Laptop address, e.g. my-laptop.tail1234.ts.net")
        val code = field("8-character code").apply { filters = arrayOf(android.text.InputFilter.LengthFilter(12)) }
        val msg = text("", 13.5f, pal.bad)
        into.addView(addr, lp(top = 8)); into.addView(code)
        into.addView(button("Continue") { go(Linking.fromManual(addr.text.toString(), code.text.toString()), msg) })
        into.addView(muted("The address and the code are shown on the laptop under Phones, Link a phone. Add https:// in front if your laptop uses HTTPS."))
        into.addView(msg)
    }

    /** Hands a checked link to the same confirm screen the QR code opens. */
    private fun go(r: LinkResult, msg: android.widget.TextView) {
        when (r) {
            is LinkResult.Bad -> msg.text = r.message
            is LinkResult.Ok -> startActivity(Intent(this, PairActivity::class.java).setData(Uri.parse(Linking.buildLink(r.link))))
        }
    }

    companion object {
        const val EXTRA_ADDING = "adding"
        const val TAILSCALE_PKG = "com.tailscale.ipn"
    }
}
