package io.github.tushar0905.laptopmonitor

import android.content.Context
import android.content.res.Configuration
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.drawable.GradientDrawable
import android.util.TypedValue
import android.view.View
import io.github.tushar0905.laptopmonitor.core.Point

/** Colours matching the web phone view, light and dark. */
class Palette(ctx: Context) {
    val dark = (ctx.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES
    val bg = c(dark, "#0E1116", "#F4F5F7")
    val card = c(dark, "#171B22", "#FFFFFF")
    val ink = c(dark, "#E8EAEE", "#14171C")
    val muted = c(dark, "#9AA3AF", "#5D6570")
    val line = c(dark, "#262C36", "#E3E6EA")
    val track = c(dark, "#232934", "#E9ECF0")
    val ok = c(dark, "#3EC486", "#1F8A5B")
    val warn = c(dark, "#E0A63A", "#B7791F")
    val bad = c(dark, "#EF6A6A", "#C43D3D")
    val c1 = c(dark, "#6B9BFF", "#3B6FD8")
    val c2 = c(dark, "#B18CFF", "#8A5CD6")
    val c3 = c(dark, "#FF8A52", "#D4622C")

    private fun c(d: Boolean, dk: String, lt: String) = Color.parseColor(if (d) dk else lt)

    /** 0 = normal, 1 = warning, 2 = bad. */
    fun level(v: Double?, warnAt: Double, badAt: Double) = when { v == null -> 0; v >= badAt -> 2; v >= warnAt -> 1; else -> 0 }
    fun levelColor(l: Int) = when (l) { 2 -> bad; 1 -> warn; else -> ok }
}

fun Context.dp(v: Float) = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, resources.displayMetrics)
fun Context.dpi(v: Int) = dp(v.toFloat()).toInt()

fun rounded(color: Int, radius: Float, stroke: Int? = null, strokeW: Int = 0) = GradientDrawable().apply {
    setColor(color); cornerRadius = radius
    if (stroke != null) setStroke(strokeW, stroke)
}

/** Horizontal progress bar (0-100). */
class BarView(ctx: Context, private val pal: Palette) : View(ctx) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val r = RectF()
    var value: Double = 0.0; set(v) { field = v.coerceIn(0.0, 100.0); invalidate() }
    var color: Int = pal.ok; set(v) { field = v; invalidate() }

    override fun onMeasure(w: Int, h: Int) = setMeasuredDimension(MeasureSpec.getSize(w), context.dpi(6))

    override fun onDraw(c: Canvas) {
        val rad = height / 2f
        paint.color = pal.track; r.set(0f, 0f, width.toFloat(), height.toFloat()); c.drawRoundRect(r, rad, rad, paint)
        if (value > 0) { paint.color = color; r.right = (width * value / 100.0).toFloat().coerceAtLeast(height.toFloat()); c.drawRoundRect(r, rad, rad, paint) }
    }
}

/** CPU / memory / temperature over the last 5 minutes, each on a 0-100 scale. */
class SparkView(ctx: Context, private val pal: Palette) : View(ctx) {
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = ctx.dp(2f); strokeJoin = Paint.Join.ROUND }
    private val grid = Paint().apply { strokeWidth = ctx.dp(1f) }
    var points: List<Point> = emptyList(); set(v) { field = v; contentDescription = "CPU, memory and temperature, last 5 minutes"; invalidate() }

    override fun onMeasure(w: Int, h: Int) = setMeasuredDimension(MeasureSpec.getSize(w), context.dpi(90))

    override fun onDraw(c: Canvas) {
        val w = width.toFloat(); val h = height.toFloat()
        grid.color = pal.line
        for (f in listOf(0.25f, 0.5f, 0.75f)) c.drawLine(0f, h * f, w, h * f, grid)
        if (points.size < 2) return
        val t0 = points.first().t; val span = (points.last().t - t0).coerceAtLeast(1).toFloat()
        val series: List<Pair<(Point) -> Double?, Int>> = listOf({ p: Point -> p.cpu } to pal.c1, { p: Point -> p.mem } to pal.c2, { p: Point -> p.temp } to pal.c3)
        for ((get, color) in series) {
            val path = Path(); var pen = false
            for (p in points) {
                val v = get(p)
                if (v == null) { pen = false; continue }
                val x = (p.t - t0) / span * w
                val y = h - 2 - (v.coerceIn(0.0, 100.0) / 100.0 * (h - 4)).toFloat()
                if (pen) path.lineTo(x, y) else path.moveTo(x, y); pen = true
            }
            line.color = color; c.drawPath(path, line)
        }
    }
}

/** Line chart with several series sharing one auto-scaled Y axis; points are evenly spaced. */
class LineChart(ctx: Context, private val pal: Palette, private val heightDp: Int = 100) : View(ctx) {
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = ctx.dp(2f); strokeJoin = Paint.Join.ROUND }
    private val grid = Paint().apply { strokeWidth = ctx.dp(1f) }
    private val label = Paint(Paint.ANTI_ALIAS_FLAG).apply { textSize = ctx.dp(10.5f) }
    private var series: List<Pair<List<Double?>, Int>> = emptyList()
    private var fmt: (Double) -> String = { "%.0f".format(it) }
    private var minScale = 1.0

    fun set(series: List<Pair<List<Double?>, Int>>, minScale: Double, fmt: (Double) -> String, description: String) {
        this.series = series; this.minScale = minScale; this.fmt = fmt; contentDescription = description; invalidate()
    }

    override fun onMeasure(w: Int, h: Int) = setMeasuredDimension(MeasureSpec.getSize(w), context.dpi(heightDp))

    override fun onDraw(c: Canvas) {
        val w = width.toFloat(); val h = height.toFloat()
        grid.color = pal.line; label.color = pal.muted
        for (f in listOf(0.25f, 0.5f, 0.75f)) c.drawLine(0f, h * f, w, h * f, grid)
        val max = series.flatMap { it.first }.filterNotNull().maxOrNull() ?: 0.0
        val top = maxOf(minScale, max * 1.15)
        c.drawText(fmt(top), dp(2f), label.textSize, label)
        for ((vals, color) in series) {
            if (vals.size < 2) continue
            val path = Path(); var pen = false
            vals.forEachIndexed { i, v ->
                if (v == null) { pen = false; return@forEachIndexed }
                val x = i.toFloat() / (vals.size - 1) * w
                val y = h - 2 - (v / top * (h - 4)).toFloat()
                if (pen) path.lineTo(x, y) else path.moveTo(x, y); pen = true
            }
            line.color = color; c.drawPath(path, line)
        }
    }

    private fun dp(v: Float) = context.dp(v)
}

/** Stacked two-part bar chart (e.g. download + upload per day). Tapping a bar reports its index. */
class BarChart(ctx: Context, private val pal: Palette, private val heightDp: Int = 120) : View(ctx) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val label = Paint(Paint.ANTI_ALIAS_FLAG).apply { textSize = ctx.dp(10.5f) }
    private val r = RectF()
    private var bars: List<Pair<Double, Double>> = emptyList()
    private var labels: List<String> = emptyList()
    private var colors = pal.c1 to pal.c2
    var selected = -1; private set
    var onSelect: ((Int) -> Unit)? = null

    fun set(bars: List<Pair<Double, Double>>, labels: List<String>, colors: Pair<Int, Int>, description: String) {
        this.bars = bars; this.labels = labels; this.colors = colors
        if (selected >= bars.size) selected = -1
        contentDescription = description; invalidate()
    }

    override fun onMeasure(w: Int, h: Int) = setMeasuredDimension(MeasureSpec.getSize(w), context.dpi(heightDp))

    override fun onTouchEvent(e: android.view.MotionEvent): Boolean {
        if (bars.isEmpty()) return false
        if (e.action == android.view.MotionEvent.ACTION_DOWN) { parent?.requestDisallowInterceptTouchEvent(false); return true }
        if (e.action == android.view.MotionEvent.ACTION_UP) {
            selected = (e.x / width * bars.size).toInt().coerceIn(0, bars.size - 1)
            invalidate(); onSelect?.invoke(selected); performClick()
        }
        return true
    }

    override fun performClick(): Boolean { super.performClick(); return true }

    override fun onDraw(c: Canvas) {
        if (bars.isEmpty()) return
        val w = width.toFloat(); val lh = context.dp(14f); val h = height - lh
        val max = bars.maxOf { it.first + it.second }.coerceAtLeast(1.0)
        val slot = w / bars.size; val gap = (slot * 0.22f).coerceAtMost(context.dp(6f)); val rad = context.dp(2.5f)
        bars.forEachIndexed { i, (a, b) ->
            val x0 = i * slot + gap / 2; val x1 = (i + 1) * slot - gap / 2
            val dim = selected >= 0 && i != selected
            val ha = (a / max * (h - 2)).toFloat(); val hb = (b / max * (h - 2)).toFloat()
            paint.color = pal.track; r.set(x0, 0f, x1, h); c.drawRoundRect(r, rad, rad, paint)
            paint.color = fade(colors.first, dim); r.set(x0, h - ha, x1, h); if (ha > 0) c.drawRoundRect(r, rad, rad, paint)
            paint.color = fade(colors.second, dim); r.set(x0, h - ha - hb, x1, h - ha); if (hb > 0) c.drawRoundRect(r, rad, rad, paint)
        }
        label.color = pal.muted
        val idx = if (labels.size <= 8) labels.indices.toList() else listOf(0, labels.size / 2, labels.size - 1)
        for (i in idx) {
            val s = labels.getOrNull(i) ?: continue
            val tw = label.measureText(s)
            val x = (i * slot + slot / 2 - tw / 2).coerceIn(0f, w - tw)
            c.drawText(s, x, height - context.dp(2f), label)
        }
    }

    private fun fade(color: Int, dim: Boolean) = if (dim) (color and 0x00FFFFFF) or (0x66 shl 24) else color
}
