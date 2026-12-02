package io.github.tushar0905.laptopmonitor.core

/**
 * Minimal strict JSON reader (RFC 8259) producing Map / List / String / Double / Boolean / null.
 * Pure Kotlin so the parsing code is tested on the JVM against real server output
 * (android.jar's org.json is only a stub off-device).
 */
object Json {
    class ParseException(msg: String) : Exception(msg)

    fun parse(text: String): Any? {
        val p = P(text)
        p.ws()
        val v = p.value(0)
        p.ws()
        if (p.i != text.length) throw ParseException("trailing data at ${p.i}")
        return v
    }

    private class P(val s: String) {
        var i = 0
        fun ws() { while (i < s.length && (s[i] == ' ' || s[i] == '\n' || s[i] == '\r' || s[i] == '\t')) i++ }
        fun err(m: String): Nothing = throw ParseException("$m at $i")

        fun value(depth: Int): Any? {
            if (depth > 64) err("nesting too deep")
            if (i >= s.length) err("unexpected end")
            return when (val c = s[i]) {
                '{' -> obj(depth)
                '[' -> arr(depth)
                '"' -> str()
                't' -> lit("true", true)
                'f' -> lit("false", false)
                'n' -> lit("null", null)
                else -> if (c == '-' || c in '0'..'9') num() else err("unexpected '$c'")
            }
        }

        fun lit(w: String, v: Any?): Any? {
            if (!s.startsWith(w, i)) err("bad literal")
            i += w.length; return v
        }

        fun num(): Double {
            val st = i
            if (s[i] == '-') i++
            while (i < s.length && (s[i] in '0'..'9' || s[i] == '.' || s[i] == 'e' || s[i] == 'E' || s[i] == '+' || s[i] == '-')) i++
            return s.substring(st, i).toDoubleOrNull() ?: err("bad number")
        }

        fun str(): String {
            i++ // opening quote
            val b = StringBuilder()
            while (true) {
                if (i >= s.length) err("unterminated string")
                val c = s[i++]
                when {
                    c == '"' -> return b.toString()
                    c == '\\' -> {
                        if (i >= s.length) err("bad escape")
                        when (val e = s[i++]) {
                            '"' -> b.append('"'); '\\' -> b.append('\\'); '/' -> b.append('/')
                            'b' -> b.append('\b'); 'f' -> b.append('\u000C'); 'n' -> b.append('\n')
                            'r' -> b.append('\r'); 't' -> b.append('\t')
                            'u' -> {
                                if (i + 4 > s.length) err("bad unicode escape")
                                b.append(s.substring(i, i + 4).toIntOrNull(16)?.toChar() ?: err("bad unicode escape")); i += 4
                            }
                            else -> err("bad escape '$e'")
                        }
                    }
                    c < ' ' -> err("control character in string")
                    else -> b.append(c)
                }
            }
        }

        fun arr(depth: Int): List<Any?> {
            i++; val out = ArrayList<Any?>(); ws()
            if (i < s.length && s[i] == ']') { i++; return out }
            while (true) {
                ws(); out.add(value(depth + 1)); ws()
                if (i >= s.length) err("unterminated array")
                when (s[i++]) { ',' -> continue; ']' -> return out; else -> err("expected , or ]") }
            }
        }

        fun obj(depth: Int): Map<String, Any?> {
            i++; val out = LinkedHashMap<String, Any?>(); ws()
            if (i < s.length && s[i] == '}') { i++; return out }
            while (true) {
                ws(); if (i >= s.length || s[i] != '"') err("expected key")
                val k = str(); ws()
                if (i >= s.length || s[i++] != ':') err("expected :")
                ws(); out[k] = value(depth + 1); ws()
                if (i >= s.length) err("unterminated object")
                when (s[i++]) { ',' -> continue; '}' -> return out; else -> err("expected , or }") }
            }
        }
    }
}

// ---- typed accessors (lenient: a missing or wrong-typed field reads as null)
@Suppress("UNCHECKED_CAST")
fun Any?.obj(key: String): Map<String, Any?>? = (this as? Map<String, Any?>)?.get(key) as? Map<String, Any?>
@Suppress("UNCHECKED_CAST")
fun Any?.list(key: String): List<Any?> = ((this as? Map<String, Any?>)?.get(key) as? List<Any?>) ?: emptyList()
fun Any?.num(key: String): Double? = ((this as? Map<*, *>)?.get(key) as? Double)?.takeIf { !it.isNaN() }
fun Any?.str(key: String): String? = (this as? Map<*, *>)?.get(key) as? String
fun Any?.bool(key: String): Boolean? = (this as? Map<*, *>)?.get(key) as? Boolean
