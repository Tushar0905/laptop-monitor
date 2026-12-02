package io.github.tushar0905.laptopmonitor

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.graphics.drawable.InsetDrawable
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import io.github.tushar0905.laptopmonitor.core.FileEntry
import io.github.tushar0905.laptopmonitor.core.FileListing
import io.github.tushar0905.laptopmonitor.core.Files
import io.github.tushar0905.laptopmonitor.core.Format
import io.github.tushar0905.laptopmonitor.core.Linking
import java.util.concurrent.Executors

/** The Files tab: browse the laptop's shared folder (the agent's share_dir, Downloads by default), fetch a file with one tap, send phone files to the laptop. */
class FilesPage(private val a: MainActivity) {
    private val pal = a.pal
    private val main = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()
    private var seq = 0                      // newest listing request; older answers are dropped
    private var visible = false
    private var fails = 0
    private var listing: FileListing? = null
    private var path = ""
    private var root: String? = null          // the laptop's shared folder name, from the last listing (kept while a folder loads)
    var lastError: String? = null; private set
    var lastOkAt = 0L; private set
    var onStatus: (() -> Unit)? = null

    val view: LinearLayout = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }
    private lateinit var headBox: LinearLayout
    private lateinit var upBox: LinearLayout
    private lateinit var sendBox: LinearLayout
    private lateinit var listBox: LinearLayout

    /** Views of the file rows on screen, so transfer progress updates them in place instead of rebuilding the list. */
    private class Holder(val e: FileEntry, val full: String, val sub: TextView, val bar: BarView, val action: TextView)
    private val holders = ArrayList<Holder>()
    private val startedAt = HashMap<String, Long>()   // when each download was tapped: a fast double tap must not hit the "Cancel" that replaced "Download"

    init { build() }

    /** Subtitle under the screen title while this tab is shown. */
    fun headerLine(): String = listing?.let { Files.headerLine(it.root, path, it.freeBytes) } ?: Files.headerLine(root ?: Files.UNKNOWN_ROOT, path, null)

    /** Whether Back should go up a folder instead of leaving the screen. */
    fun canGoUp() = path.isNotEmpty()
    fun goUp() { load(Files.parent(path)) }

    fun show() { visible = true; Transfers.listener = { renderTransfers(); bindRows() }; renderTransfers(); load(path) }
    fun hide() { visible = false; seq++; main.removeCallbacksAndMessages(null); Transfers.listener = null }
    fun destroy() { io.shutdownNow() }

    private fun load(p: String) {
        if (!visible) return
        val my = ++seq
        main.removeCallbacksAndMessages(null)
        if (p != path) { path = p; listing = null; lastError = null; renderList(); onStatus?.invoke() }   // navigating: show "Loading…" at once
        val l = a.laptop
        if (l.unlinked) { lastError = Linking.unlinkedText(l.name); listing = null; renderHead(); renderList(); onStatus?.invoke(); return }
        io.execute {
            val r = FilesApi.list(l, p)
            main.post {
                if (my != seq) return@post   // the user navigated (or left) meanwhile
                when (r) {
                    is ListFetch.Ok -> { listing = r.listing; root = r.listing.root; path = r.listing.path; fails = 0; lastError = null; lastOkAt = System.currentTimeMillis() }
                    is ListFetch.Err -> { fails++; lastError = r.message }
                }
                renderHead(); renderList(); onStatus?.invoke()
                if (visible) main.postDelayed({ load(path) }, if (fails == 0) 15_000L else minOf(60_000L, 5000L shl minOf(fails, 4)))
            }
        }
    }

    // ------------------------------------------------------------------ picking
    fun pick() {
        val i = Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
        try { a.startActivityForResult(i, REQ_PICK) } catch (e: ActivityNotFoundException) { toast("No file picker on this phone.") }
    }

    fun onPicked(resultCode: Int, data: Intent?) {
        if (resultCode != Activity.RESULT_OK || data == null) return
        val uris = LinkedHashSet<Uri>()
        data.data?.let { uris.add(it) }
        data.clipData?.let { c -> for (i in 0 until c.itemCount) c.getItemAt(i).uri?.let { uris.add(it) } }
        if (uris.isEmpty()) return
        try { TransferService.upload(a, a.laptop.id, uris.toList()); toast(if (uris.size == 1) "Sending to laptop…" else "Sending ${uris.size} files to laptop…") }
        catch (e: Exception) { toast("Couldn't start the transfer: ${e.message}") }
    }

    private fun toast(s: String) = Toast.makeText(a, s, Toast.LENGTH_LONG).show()

    // ------------------------------------------------------------------ build / render
    private fun build() {
        val head = a.card(Files.cardTitle(null))
        headBox = head
        view.addView(head.parent as View, a.lp(top = 12))
        sendBox = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL; visibility = View.GONE }
        view.addView(sendBox, a.lp(top = 12))
        upBox = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }
        val list = a.card("Files")
        listBox = list
        list.addView(upBox, 0)
        view.addView(list.parent as View, a.lp(top = 12))
        renderHead()
    }

    private fun renderHead() {
        headBox.removeAllViews()
        ((headBox.parent as? ViewGroup)?.getChildAt(0) as? TextView)?.text = Files.cardTitle(root)
        val l = listing
        val line = when {
            l != null -> l.uploadMaxBytes?.let { "Up to ${Files.size(it)} per file." } ?: ""   // free space is in the subtitle above
            lastError != null -> "Laptop not reachable right now."
            else -> "Loading…"
        }
        if (line.isNotEmpty()) headBox.addView(a.muted(line))
        headBox.addView(Button(a).apply { text = "Send files to laptop"; minHeight = a.dpi(48); setOnClickListener { pick() } }, a.lp(top = 8))
        headBox.addView(a.muted(Files.uploadHint(root)).apply { setPadding(0, a.dpi(6), 0, 0) })
    }

    private fun renderTransfers() {
        sendBox.removeAllViews()
        val ups = Transfers.uploads
        if (ups.isEmpty()) { sendBox.visibility = View.GONE; return }
        sendBox.visibility = View.VISIBLE
        val c = a.card("Sending to laptop")
        for (u in ups.reversed().take(8)) c.addView(transferRow(u))
        if (ups.size > 8) c.addView(a.muted("…and ${ups.size - 8} more"))
        if (ups.any { it.finished })
            c.addView(tapTarget(a.segBtn("Clear finished") { Transfers.clearFinishedUploads() }), a.lp(top = 4).apply { width = ViewGroup.LayoutParams.WRAP_CONTENT })
        sendBox.addView(c.parent as View)
    }

    private fun transferRow(r: Transfers.Row): View {
        val box = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL; setPadding(0, a.dpi(6), 0, a.dpi(6)) }
        box.addView(a.text(r.name, 14f, pal.ink).apply { isSingleLine = true; ellipsize = TextUtils.TruncateAt.MIDDLE })
        val (txt, col) = when (r.st) {
            Transfers.St.QUEUED -> "Waiting…" to pal.muted
            Transfers.St.ACTIVE -> Files.progressText(r.done, r.total) to pal.muted
            Transfers.St.DONE -> ("Sent" + (r.msg?.let { " · $it" } ?: "")) to pal.ok
            Transfers.St.FAILED -> (r.msg ?: "Failed") to pal.bad
            Transfers.St.CANCELLED -> "Cancelled" to pal.muted
        }
        box.addView(a.text(txt, 12.5f, col))
        if (r.st == Transfers.St.ACTIVE && r.total > 0) box.addView(BarView(a, pal).apply { value = r.done * 100.0 / r.total; color = pal.c1 }, a.lp(top = 4))
        return box
    }

    private fun renderList() {
        // keep the path bar (child 0), replace the rest
        while (listBox.childCount > 1) listBox.removeViewAt(1)
        upBox.removeAllViews(); holders.clear()
        val l = listing
        val now = System.currentTimeMillis()
        upBox.addView(LinearLayout(a).apply {
            gravity = Gravity.CENTER_VERTICAL
            if (path.isNotEmpty()) addView(tapTarget(a.segBtn("‹ Up") { goUp() }.apply { background = rounded(pal.track, a.dp(8f)) }))
            addView(a.muted("  " + (listing?.root ?: root ?: Files.UNKNOWN_ROOT) + (if (path.isEmpty()) "" else "/$path")).apply { isSingleLine = true; ellipsize = TextUtils.TruncateAt.START }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(tapTarget(a.segBtn("↻") { load(path) }.apply { contentDescription = "Refresh"; textSize = 17f }))
        })
        if (l == null) {
            if (lastError == null) listBox.addView(a.muted("Loading…").apply { setPadding(0, a.dpi(8), 0, a.dpi(8)) })
            else {
                listBox.addView(a.text("Couldn't load this folder.", 14f, pal.bad).apply { setPadding(0, a.dpi(8), 0, 0) })
                listBox.addView(a.muted("Retrying automatically. The reason is shown at the top."))
                listBox.addView(tapTarget(a.segBtn("Try again") { load(path) }.apply { setTextColor(pal.c1) }), a.lp(top = 4).apply { width = ViewGroup.LayoutParams.WRAP_CONTENT })
            }
            return
        }
        if (lastError != null) listBox.addView(a.muted("Laptop not reachable · showing the list from ${Format.ago(lastOkAt, now)}.").apply { setTextColor(pal.warn); setPadding(0, a.dpi(4), 0, a.dpi(4)) })
        if (l.entries.isEmpty()) listBox.addView(a.muted(Files.emptyText(l.root, path.isEmpty())).apply { setPadding(0, a.dpi(8), 0, a.dpi(8)) })
        l.entries.take(300).forEachIndexed { i, e ->
            if (i > 0) listBox.addView(View(a).apply { setBackgroundColor(pal.line) }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 1))
            listBox.addView(entryRow(e, now))
        }
        if (l.entries.size > 300) listBox.addView(a.muted("Showing the newest 300 of ${l.entries.size}.").apply { setPadding(0, a.dpi(8), 0, 0) })
    }

    /** Pads a small text button to a 48 dp touch target without changing how it looks. */
    private fun tapTarget(v: TextView) = v.apply { minHeight = a.dpi(48); minWidth = a.dpi(48); gravity = Gravity.CENTER }

    private fun entryRow(e: FileEntry, now: Long): View {
        val full = Files.child(path, e.name)
        val row = LinearLayout(a).apply {
            gravity = Gravity.CENTER_VERTICAL; setPadding(0, a.dpi(8), 0, a.dpi(8)); minimumHeight = a.dpi(56)
            background = ripple()
        }
        row.addView(a.text(if (e.isDir) "📁" else "📄", 20f, pal.ink).apply { setPadding(0, 0, a.dpi(10), 0); importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO })
        val mid = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }
        mid.addView(a.text(e.name, 14.5f, pal.ink).apply { isSingleLine = true; ellipsize = TextUtils.TruncateAt.MIDDLE })
        val sub = a.text(Files.sizeLine(e, now), 12.5f, pal.muted).apply { isSingleLine = true; ellipsize = TextUtils.TruncateAt.END }
        mid.addView(sub)
        val bar = BarView(a, pal).apply { color = pal.c1; visibility = View.GONE }
        mid.addView(bar, a.lp(top = 4))
        row.addView(mid, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        val action = a.text("", 13.5f, pal.c1, bold = true).apply {
            gravity = Gravity.CENTER; minHeight = a.dpi(48); minWidth = a.dpi(48); setPadding(a.dpi(12), 0, a.dpi(12), 0)
        }
        row.addView(action, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { marginStart = a.dpi(8) })
        val h = Holder(e, full, sub, bar, action)
        holders += h
        row.setOnClickListener { tap(h, fromAction = false) }
        action.setOnClickListener { tap(h, fromAction = true) }
        bind(h, now)
        return row
    }

    private fun bindRows() { val now = System.currentTimeMillis(); holders.forEach { bind(it, now) } }

    /** Shows a row's transfer state: size line / progress / saved / error, and its action pill. */
    private fun bind(h: Holder, now: Long) {
        val e = h.e
        val st = if (e.isDir) null else Transfers.downloads[Transfers.key(a.laptop.id, h.full)]
        val total = st?.total?.takeIf { it > 0 } ?: e.size
        val (sub, subCol) = when (st?.st) {
            Transfers.St.QUEUED -> "Waiting…" to pal.muted
            Transfers.St.ACTIVE -> Files.progressText(st.done, total) to pal.muted
            Transfers.St.DONE -> "Saved to Download/Laptop" to pal.ok
            Transfers.St.FAILED -> (st.msg ?: "Failed.") to pal.bad
            Transfers.St.CANCELLED -> "Cancelled · " + Files.size(e.size) to pal.muted
            null -> Files.sizeLine(e, now) to pal.muted
        }
        h.sub.text = sub; h.sub.setTextColor(subCol)
        h.sub.maxLines = if (st?.st == Transfers.St.FAILED) 3 else 1
        h.bar.visibility = if (st?.running == true) View.VISIBLE else View.GONE
        h.bar.value = if (st?.st == Transfers.St.ACTIVE && total > 0) st.done * 100.0 / total else 0.0
        val (label, style) = when {
            e.isDir -> "›" to 0
            st?.st == Transfers.St.DONE -> "Open" to 2
            st?.running == true -> "Cancel" to 0
            st?.st == Transfers.St.FAILED -> "Retry" to 1
            else -> "Download" to 1
        }
        h.action.text = label
        h.action.isClickable = !e.isDir
        h.action.contentDescription = if (e.isDir) null else "$label ${e.name}"
        when (style) {
            2 -> { h.action.setTextColor(if (pal.dark) pal.bg else 0xFFFFFFFF.toInt()); h.action.background = pill(pal.c1) }
            1 -> { h.action.setTextColor(pal.c1); h.action.background = pill(a.withAlpha(pal.c1, 0x26)) }
            else -> { h.action.setTextColor(pal.muted); h.action.background = null; h.action.textSize = if (e.isDir) 20f else 13.5f }
        }
        h.action.setPadding(a.dpi(14), 0, a.dpi(14), 0)   // after the background, which resets the padding
    }

    private fun tap(h: Holder, fromAction: Boolean) {
        val e = h.e
        val st = if (e.isDir) null else Transfers.downloads[Transfers.key(a.laptop.id, h.full)]
        when {
            e.isDir -> load(h.full)
            st?.st == Transfers.St.DONE && st.uri != null -> open(st.uri!!)
            st?.running == true -> if (fromAction && SystemClock.elapsedRealtime() - (startedAt[h.full] ?: 0L) > 1000) try { TransferService.cancelDownload(a, a.laptop.id, h.full) } catch (x: Exception) { toast("Couldn't cancel: ${x.message}") }
            else -> {
                val r = Transfers.downloads.getOrPut(Transfers.key(a.laptop.id, h.full)) { Transfers.Row(e.name, total = e.size) }
                r.st = Transfers.St.QUEUED; r.done = 0; r.total = e.size; r.msg = null; r.uri = null
                startedAt[h.full] = SystemClock.elapsedRealtime()
                bind(h, System.currentTimeMillis())
                try { TransferService.download(a, a.laptop.id, h.full, e.name, e.size) } catch (x: Exception) { r.st = Transfers.St.FAILED; r.msg = "Couldn't start: ${x.message}"; bind(h, System.currentTimeMillis()) }
            }
        }
    }

    /** Rounded pill drawn inside a 48 dp tall touch target. */
    private fun pill(color: Int) = InsetDrawable(rounded(color, a.dp(16f)), 0, a.dpi(8), 0, a.dpi(8))

    private fun ripple(): android.graphics.drawable.Drawable? {
        val tv = TypedValue()
        return if (a.theme.resolveAttribute(android.R.attr.selectableItemBackground, tv, true)) a.getDrawable(tv.resourceId) else null
    }

    private fun open(uri: Uri) {
        try { a.startActivity(TransferService.viewIntent(a, uri)) }
        catch (e: ActivityNotFoundException) { toast("No app on this phone can open this file. It is in Downloads/Laptop.") }
        catch (e: SecurityException) { toast("The file was moved or deleted. Download it again.") }
    }

    companion object { const val REQ_PICK = 42 }
}
