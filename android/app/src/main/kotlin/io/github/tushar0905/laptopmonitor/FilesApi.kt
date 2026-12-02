package io.github.tushar0905.laptopmonitor

import android.content.ContentResolver
import android.content.ContentValues
import android.net.Uri
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.webkit.MimeTypeMap
import io.github.tushar0905.laptopmonitor.core.FileListing
import io.github.tushar0905.laptopmonitor.core.Files
import io.github.tushar0905.laptopmonitor.core.Json
import io.github.tushar0905.laptopmonitor.core.Laptop
import io.github.tushar0905.laptopmonitor.core.Linking
import io.github.tushar0905.laptopmonitor.core.num
import io.github.tushar0905.laptopmonitor.core.str
import java.io.IOException
import java.net.ConnectException
import java.net.HttpURLConnection
import java.net.SocketTimeoutException
import java.net.UnknownHostException

sealed class ListFetch {
    data class Ok(val listing: FileListing) : ListFetch()
    data class Err(val message: String) : ListFetch()
}

/** Thrown with a message that is already fit for the user. */
class TransferException(message: String) : Exception(message)

/** The user cancelled the transfer (no error notification for this). */
class CancelledException : Exception("Cancelled")

/**
 * Cancellation token of one transfer. [cancel] may be called from any thread: it sets the flag and closes the
 * live connection so a read or write blocked on a slow network fails at once instead of after the timeout.
 */
class Cancel {
    @Volatile var cancelled = false; private set
    @Volatile internal var conn: HttpURLConnection? = null
    fun cancel() {
        cancelled = true
        conn?.let { c -> Thread { try { c.disconnect() } catch (e: Exception) { } }.start() }   // no socket work on the main thread
    }
    fun check() { if (cancelled) throw CancelledException() }
}

/** Blocking calls of the laptop's file-sharing API. Background threads only. */
object FilesApi {
    private const val BUF = 64 * 1024
    private const val CONNECT_MS = 10_000
    private const val READ_MS = 60_000
    private const val MAX_LIST_BYTES = 4 * 1024 * 1024

    fun list(l: Laptop, path: String): ListFetch {
        var c: HttpURLConnection? = null
        return try {
            c = open(l, "/api/files?path=${Files.queryEncode(path)}", 15_000)
            c.setRequestProperty("Accept", "application/json")
            val code = c.responseCode
            if (code != 200) return ListFetch.Err(httpMessage(l, code, false, readSmall(c.errorStream)))
            val body = c.inputStream.use { s ->
                val out = java.io.ByteArrayOutputStream(); val b = ByteArray(8192); var n: Int
                while (s.read(b).also { n = it } >= 0) { out.write(b, 0, n); if (out.size() > MAX_LIST_BYTES) throw IOException("response too large") }
                out.toString("UTF-8")
            }
            try { ListFetch.Ok(Files.parseListing(body)) } catch (e: Exception) { ListFetch.Err("The laptop sent a file list this app can't read.") }
        } catch (e: Exception) { ListFetch.Err(describe(e)) } finally { c?.disconnect() }
    }

    private fun open(l: Laptop, path: String, readMs: Int) = Net.open(l.baseUrl, path).apply {
        connectTimeout = CONNECT_MS; readTimeout = readMs
        setRequestProperty("Authorization", "Bearer ${l.token}")
    }

    /** 401 = the laptop no longer knows this phone: remember it and give the text the UI shows. */
    private fun httpMessage(l: Laptop, code: Int, upload: Boolean, body: String?): String {
        if (code == 401) { Laptops.markUnlinked(l); return Linking.unlinkedText(l.name) }
        return Files.httpError(code, upload, Files.errorField(body))
    }

    private fun readSmall(s: java.io.InputStream?): String? = try {
        s?.use { val b = ByteArray(2048); val n = it.read(b); if (n > 0) String(b, 0, n, Charsets.UTF_8) else null }
    } catch (e: Exception) { null }

    fun describe(e: Exception): String = when (e) {
        is CancelledException -> "Cancelled."
        is TransferException -> e.message ?: "Transfer failed."
        is NotTailnetException -> Linking.NOT_TAILNET
        is UnknownHostException -> Linking.UNREACHABLE
        is ConnectException -> "Laptop not reachable. It may be asleep, off or offline."
        is SocketTimeoutException -> "The laptop did not answer in time. It may be asleep or the network is slow."
        is IOException -> "The connection to the laptop broke off. Check that Tailscale is connected and try again."
        else -> "Connection problem: ${e.javaClass.simpleName}${e.message?.let { ": $it" } ?: ""}"
    }

    /** Display name and size (-1 if unknown) of a content URI, from OpenableColumns. */
    fun describeUri(cr: ContentResolver, uri: Uri): Pair<String, Long> {
        var name: String? = null; var size = -1L
        try {
            cr.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
                if (c.moveToFirst()) {
                    val ni = c.getColumnIndex(OpenableColumns.DISPLAY_NAME); val si = c.getColumnIndex(OpenableColumns.SIZE)
                    if (ni >= 0 && !c.isNull(ni)) name = c.getString(ni)
                    if (si >= 0 && !c.isNull(si)) size = c.getLong(si)
                }
            }
        } catch (e: Exception) { /* fall through to the fallbacks */ }
        return (name ?: uri.lastPathSegment ?: "upload") to size
    }

    /** Streams [uri] to the laptop. Returns the name the laptop saved it as. */
    fun upload(l: Laptop, cr: ContentResolver, uri: Uri, name: String, size: Long, cancel: Cancel, onProgress: (Long) -> Unit): String {
        var c: HttpURLConnection? = null
        try {
            c = open(l, "/api/files/upload?name=${Files.queryEncode(name)}", READ_MS).apply {
                requestMethod = "POST"; doOutput = true
                setRequestProperty("Content-Type", "application/octet-stream")
                setRequestProperty("Accept", "application/json")
                if (size >= 0) setFixedLengthStreamingMode(size) else setChunkedStreamingMode(BUF)
            }
            cancel.conn = c; cancel.check()
            var sent = 0L
            try {
                val input = cr.openInputStream(uri) ?: throw TransferException("Can't read this file on the phone.")
                input.use { i -> c.outputStream.use { o ->
                    val buf = ByteArray(BUF); var n: Int
                    while (i.read(buf).also { n = it } >= 0) { cancel.check(); o.write(buf, 0, n); sent += n; onProgress(sent) }
                } }
            } catch (e: TransferException) { throw e
            } catch (e: IOException) {
                cancel.check()
                // The laptop may have refused mid-stream (too large, no space) and closed the connection: its reply is the real reason.
                val code = try { c.responseCode } catch (x: Exception) { -1 }
                if (code > 0 && code != 200) throw TransferException(httpMessage(l, code, true, readSmall(c.errorStream)))
                throw e
            }
            val code = try { c.responseCode } catch (e: IOException) { cancel.check(); throw e }
            if (code != 200) throw TransferException(httpMessage(l, code, true, readSmall(c.errorStream)))
            return Json.parse(readSmall(c.inputStream) ?: "{}").str("saved_as") ?: name
        } finally { cancel.conn = null; c?.disconnect() }
    }

    /** Streams a laptop file into Download/Laptop/ through MediaStore. Returns the saved content URI. */
    fun download(l: Laptop, cr: ContentResolver, path: String, name: String, knownSize: Long, cancel: Cancel, onProgress: (done: Long, total: Long) -> Unit): Uri {
        var c: HttpURLConnection? = null
        var item: Uri? = null
        try {
            c = open(l, "/api/files/download?path=${Files.queryEncode(path)}", READ_MS)
            cancel.conn = c; cancel.check()
            val code = try { c.responseCode } catch (e: IOException) { cancel.check(); throw e }
            if (code != 200) throw TransferException(httpMessage(l, code, false, readSmall(c.errorStream)))
            val total = c.contentLengthLong.takeIf { it >= 0 } ?: knownSize
            val local = Files.safeLocalName(name)
            val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(local.substringAfterLast('.', "").lowercase()) ?: "application/octet-stream"
            val values = ContentValues().apply {
                put(MediaStore.MediaColumns.DISPLAY_NAME, local)
                put(MediaStore.MediaColumns.MIME_TYPE, mime)
                put(MediaStore.MediaColumns.RELATIVE_PATH, "Download/Laptop/")
                put(MediaStore.MediaColumns.IS_PENDING, 1)
            }
            val uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: throw TransferException("The phone would not create the file in Downloads.")
            item = uri
            var done = 0L
            try {
                (cr.openOutputStream(uri) ?: throw TransferException("The phone would not open the file for writing.")).use { o ->
                    c.inputStream.use { i ->
                        val buf = ByteArray(BUF); var n: Int
                        while (i.read(buf).also { n = it } >= 0) { cancel.check(); o.write(buf, 0, n); done += n; onProgress(done, total) }
                    }
                }
            } catch (e: IOException) {
                cancel.check()
                if (e.message?.contains("ENOSPC") == true || e.message?.contains("space", true) == true) throw TransferException("Not enough free space on the phone.")
                throw e
            }
            if (total > 0 && done < total) throw TransferException("The download was cut short. Try again.")
            cr.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
            item = null
            return uri
        } finally {
            cancel.conn = null
            c?.disconnect()
            item?.let { try { cr.delete(it, null, null) } catch (e: Exception) { } }   // never leave a half-written pending file
        }
    }
}
