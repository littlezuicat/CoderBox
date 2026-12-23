package cn.zuicat.majing.ui.component

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Typeface
import android.text.Editable
import android.text.InputType
import android.text.Spanned
import android.text.TextWatcher
import android.text.style.ForegroundColorSpan
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.VelocityTracker
import android.view.ViewConfiguration
import android.widget.EditText
import android.widget.OverScroller
import cn.zuicat.majing.core.Highlighter
import java.util.concurrent.Executors
import kotlin.math.abs

/** 看和改代码的输入框：行号、着色、惯性滚动，不折行。只给屏幕附近的字上色，文件大也不卡。 */
@SuppressLint("ViewConstructor")
class CodeEdit(context: Context, private val fileName: String) : EditText(context) {
    private class Tint(color: Int) : ForegroundColorSpan(color)

    private val pool = Executors.newSingleThreadExecutor { Thread(it, "highlight").apply { isDaemon = true } }
    private val number = Paint(Paint.ANTI_ALIAS_FLAG).apply { typeface = Typeface.MONOSPACE; textAlign = Paint.Align.RIGHT }
    private val scroller: OverScroller? = OverScroller(context)      // 父类构造时会先调到 onScrollChanged，那时它还是空的
    private val vc = ViewConfiguration.get(context)
    private var velocity: VelocityTracker? = null
    private var tokens: Highlighter.Tokens? = null
    private var version = 0
    private var painted = 0..-1
    private var ready = false
    private var dark = false
    private var digits = 0
    var onEdit: (() -> Unit)? = null

    private val dp = resources.displayMetrics.density
    private val scan = Runnable {
        val v = version
        val s = text.toString()
        pool.execute {
            val t = if (tooWide(s)) Highlighter.Tokens(IntArray(0), 0) else Highlighter.tokens(fileName, s)
            post { if (v == version) { tokens = t; painted = 0..-1; paintVisible() } }
        }
    }

    /** 有特别长的行（压缩过的 js、整行的 json）就不上色，排版已经够慢了。 */
    private fun tooWide(s: String): Boolean {
        var start = 0
        while (start < s.length) {
            val e = s.indexOf('\n', start).let { if (it < 0) s.length else it }
            if (e - start > 4000) return true
            start = e + 1
        }
        return false
    }

    init {
        background = null
        typeface = Typeface.MONOSPACE
        gravity = Gravity.TOP or Gravity.START
        inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
        typeface = Typeface.MONOSPACE
        setHorizontallyScrolling(true)
        includeFontPadding = false
        setLineSpacing(0f, 1.25f)
        isVerticalScrollBarEnabled = true
        imeOptions = android.view.inputmethod.EditorInfo.IME_FLAG_NO_EXTRACT_UI or android.view.inputmethod.EditorInfo.IME_FLAG_NO_FULLSCREEN
        addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
            override fun afterTextChanged(s: Editable) {
                if (!ready) return
                version++
                removeCallbacks(scan)
                postDelayed(scan, 150)
                gutter()
                onEdit?.invoke()
            }
        })
        ready = true
    }

    fun open(content: String, editable: Boolean) {
        ready = false
        setText(content)
        ready = true
        if (!editable) {
            keyListener = null
            setTextIsSelectable(true)
            setHorizontallyScrolling(true)
        }
        version++
        gutter()
        setSelection(0)
        post(scan)
    }

    fun style(isDark: Boolean, sizeSp: Int, textColor: Int) {
        if (isDark == dark && textSize == TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, sizeSp.toFloat(), resources.displayMetrics) && currentTextColor == textColor) return
        dark = isDark
        setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp.toFloat())
        setTextColor(textColor)
        number.textSize = textSize * 0.88f
        number.color = if (isDark) 0xFF6E7681.toInt() else 0xFF9AA1A9.toInt()
        digits = 0
        gutter()
        painted = 0..-1
        post { paintVisible() }
    }

    fun toEnd() = post { layout?.let { scrollTo(0, (it.height - height + totalPaddingTop + totalPaddingBottom).coerceAtLeast(0)) } }

    private fun gutter() {
        val d = maxOf(2, lineCount.coerceAtLeast(text.count { it == '\n' } + 1).toString().length)
        if (d == digits && paddingLeft > 0) return
        digits = d
        setPadding((number.measureText("0".repeat(d)) + 22 * dp).toInt(), (8 * dp).toInt(), (16 * dp).toInt(), (24 * dp).toInt())
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val l = layout ?: return
        val first = l.getLineForVertical(scrollY - totalPaddingTop)
        val last = l.getLineForVertical(scrollY + height - totalPaddingTop)
        val x = scrollX + paddingLeft - 12 * dp
        for (i in first..last) canvas.drawText("${i + 1}", x, (l.getLineBaseline(i) + totalPaddingTop).toFloat(), number)
    }

    private fun paintVisible() {
        val t = tokens ?: return
        val l = layout ?: return
        val e = text ?: return
        val top = l.getLineForVertical(scrollY - totalPaddingTop)
        val bottom = l.getLineForVertical(scrollY + height - totalPaddingTop)
        if (top >= painted.first && bottom <= painted.last) return
        val from = (top - 80).coerceAtLeast(0)
        val to = (bottom + 80).coerceAtMost(l.lineCount - 1)
        painted = (if (from == 0) 0 else from)..(if (to == l.lineCount - 1) Int.MAX_VALUE else to)
        val a = l.getLineStart(from)
        val b = l.getLineEnd(to)
        e.getSpans(0, e.length, Tint::class.java).forEach { e.removeSpan(it) }
        var lo = 0
        var hi = t.size
        while (lo < hi) { val m = (lo + hi) / 2; if (t.end(m) <= a) lo = m + 1 else hi = m }
        while (lo < t.size && t.start(lo) < b) {
            val s = maxOf(t.start(lo), a)
            val z = minOf(t.end(lo), b, e.length)
            if (z > s) e.setSpan(Tint(Highlighter.color(t.kind(lo), dark)), s, z, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            lo++
        }
    }

    override fun onScrollChanged(l: Int, t: Int, ol: Int, ot: Int) {
        super.onScrollChanged(l, t, ol, ot)
        if (scroller != null && t != ot) paintVisible()
    }

    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) {
        super.onSizeChanged(w, h, ow, oh)
        post { paintVisible() }
    }

    // 系统的 EditText 松手就停，这里补上惯性
    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(e: MotionEvent): Boolean {
        val vt = velocity ?: VelocityTracker.obtain().also { velocity = it }
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                scroller?.abortAnimation()
                vt.clear()
                parent?.requestDisallowInterceptTouchEvent(true)
            }
        }
        vt.addMovement(e)
        val r = super.onTouchEvent(e)
        if (e.actionMasked == MotionEvent.ACTION_UP || e.actionMasked == MotionEvent.ACTION_CANCEL) {
            if (e.actionMasked == MotionEvent.ACTION_UP && !hasSelection()) {
                vt.computeCurrentVelocity(1000, vc.scaledMaximumFlingVelocity.toFloat())
                var vx = -vt.xVelocity
                var vy = -vt.yVelocity
                if (abs(vx) > abs(vy) * 1.5f) vy = 0f else vx = 0f       // 竖着划就别往旁边飘
                if (abs(vx) > vc.scaledMinimumFlingVelocity || abs(vy) > vc.scaledMinimumFlingVelocity) layout?.let { l ->
                    var wide = 0f
                    for (i in l.getLineForVertical(scrollY - totalPaddingTop)..l.getLineForVertical(scrollY + height - totalPaddingTop)) wide = maxOf(wide, l.getLineRight(i))
                    val maxX = (wide - (width - totalPaddingLeft - totalPaddingRight)).toInt().coerceAtLeast(0)
                    val maxY = (l.height - (height - totalPaddingTop - totalPaddingBottom)).coerceAtLeast(0)
                    scroller?.fling(scrollX, scrollY, vx.toInt(), vy.toInt(), 0, maxOf(maxX, scrollX), 0, maxY)
                    postInvalidateOnAnimation()
                }
            }
            vt.recycle()
            velocity = null
        }
        return r
    }

    override fun computeScroll() {
        super.computeScroll()
        if (scroller != null && scroller.computeScrollOffset()) {
            scrollTo(scroller.currX, scroller.currY)
            postInvalidateOnAnimation()
        }
    }

    fun close() {
        removeCallbacks(scan)
        pool.shutdownNow()
    }
}
