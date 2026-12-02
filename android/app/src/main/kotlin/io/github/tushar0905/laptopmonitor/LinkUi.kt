package io.github.tushar0905.laptopmonitor

import android.app.Activity
import android.graphics.Typeface
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** Shared look of the linking screens (onboarding, pairing): same palette as the dashboard, built in code. */
abstract class LinkActivity : Activity() {
    protected lateinit var pal: Palette
    protected lateinit var box: LinearLayout

    protected fun frame() {
        pal = Palette(this)
        actionBar?.hide()
        window.statusBarColor = pal.bg; window.navigationBarColor = pal.bg
        if (!pal.dark) window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR or View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
        box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dpi(16), dpi(20), dpi(16), dpi(24)) }
        setContentView(ScrollView(this).apply { setBackgroundColor(pal.bg); isFillViewport = true; addView(box) })
    }

    protected fun lp(top: Int = 0) = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = dpi(top) }

    protected fun text(s: String, size: Float = 14f, color: Int = pal.ink, bold: Boolean = false) = TextView(this).apply {
        text = s; textSize = size; setTextColor(color); if (bold) typeface = Typeface.DEFAULT_BOLD
    }

    protected fun muted(s: String) = text(s, 13.5f, pal.muted)

    protected fun card(title: String, vararg views: View): LinearLayout {
        val c = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dpi(14), dpi(14), dpi(14), dpi(14)); background = rounded(pal.card, dp(14f), pal.line, dpi(1)) }
        c.addView(text(title, 16f, bold = true))
        views.forEach { c.addView(it, lp(top = 6)) }
        return c
    }

    protected fun button(s: String, onClick: () -> Unit) = Button(this).apply { text = s; isAllCaps = false; setOnClickListener { onClick() } }

    protected fun field(hint: String, value: String = "", singleLine: Boolean = true) = EditText(this).apply {
        this.hint = hint; setText(value); textSize = 14f; setTextColor(pal.ink); setHintTextColor(pal.muted)
        if (singleLine) setSingleLine()
        inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
    }
}
