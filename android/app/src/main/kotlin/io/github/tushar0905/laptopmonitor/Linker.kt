package io.github.tushar0905.laptopmonitor

import io.github.tushar0905.laptopmonitor.core.Json
import io.github.tushar0905.laptopmonitor.core.Linking
import io.github.tushar0905.laptopmonitor.core.PairLink
import io.github.tushar0905.laptopmonitor.core.str
import java.net.HttpURLConnection

sealed class PairResult {
    data class Ok(val token: String, val laptopName: String?) : PairResult()
    data class Err(val message: String) : PairResult()
}

/** POST /api/pair: trades the one-time code for this phone's device token. Blocking; background thread only. */
object Linker {
    fun pair(link: PairLink, phoneName: String): PairResult {
        var c: HttpURLConnection? = null
        return try {
            c = Net.open(link.baseUrl, "/api/pair").apply {
                requestMethod = "POST"; doOutput = true
                connectTimeout = 10_000; readTimeout = 15_000
                setRequestProperty("Content-Type", "application/json")
                setRequestProperty("Accept", "application/json")
            }
            val body = "{\"code\":${quote(link.code)},\"name\":${quote(phoneName)}}".toByteArray(Charsets.UTF_8)
            c.setFixedLengthStreamingMode(body.size)
            c.outputStream.use { it.write(body) }
            val code = c.responseCode
            val text = read(if (code == 200) c.inputStream else c.errorStream)
            if (code != 200) {
                val msg = try { Json.parse(text).str("error") } catch (e: Exception) { null }
                return PairResult.Err(Linking.pairError(code, msg, c.getHeaderField("Retry-After")?.trim()?.toIntOrNull()))
            }
            val j = try { Json.parse(text) } catch (e: Exception) { null }
            val token = j.str("token")?.takeIf { it.length in 20..200 }
                ?: return PairResult.Err("The laptop's answer was not understood. Update the app and the laptop agent.")
            PairResult.Ok(token, j.str("laptop_name"))
        } catch (e: NotTailnetException) {
            PairResult.Err(Linking.NOT_TAILNET)
        } catch (e: java.io.IOException) {
            PairResult.Err(Linking.UNREACHABLE)
        } catch (e: Exception) {
            PairResult.Err("Couldn't link: ${e.javaClass.simpleName}")
        } finally { c?.disconnect() }
    }

    private fun read(s: java.io.InputStream?): String = try {
        s?.use { val b = ByteArray(16 * 1024); val n = it.read(b); if (n > 0) String(b, 0, n, Charsets.UTF_8) else "" } ?: ""
    } catch (e: Exception) { "" }

    private fun quote(s: String): String {
        val sb = StringBuilder("\"")
        for (ch in s) when {
            ch == '"' -> sb.append("\\\""); ch == '\\' -> sb.append("\\\\")
            ch.code < 32 -> sb.append("\\u%04x".format(ch.code))
            else -> sb.append(ch)
        }
        return sb.append('"').toString()
    }
}
