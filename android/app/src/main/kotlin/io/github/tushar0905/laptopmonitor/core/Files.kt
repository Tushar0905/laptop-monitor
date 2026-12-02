package io.github.tushar0905.laptopmonitor.core

/** One entry of a laptop folder listing (/api/files). */
data class FileEntry(val name: String, val isDir: Boolean, val size: Long, val mtimeMs: Long)

data class FileListing(val root: String, val path: String, val freeBytes: Long?, val uploadMaxBytes: Long?, val entries: List<FileEntry>)

/** Pure logic of the Files tab: listing JSON, formatting, paths, error text. */
object Files {
    fun parseListing(body: String): FileListing {
        val j = Json.parse(body)
        val entries = j.list("entries").mapNotNull { e ->
            val name = e.str("name")?.takeIf { it.isNotEmpty() } ?: return@mapNotNull null
            val dir = e.str("type") == "dir"
            FileEntry(name, dir, if (dir) 0L else (e.num("size")?.toLong() ?: 0L), e.num("mtime")?.toLong() ?: 0L)
        }
        return FileListing(rootName(j.str("root")), j.str("path") ?: "", j.num("free_bytes")?.toLong(), j.num("upload_max_bytes")?.toLong(), entries)
    }

    /** Folder name shown for the laptop's shared folder ("root" of /api/files, the agent's share_dir), cleaned. */
    const val UNKNOWN_ROOT = "Shared folder"
    fun rootName(raw: String?): String = Linking.cleanName(raw?.trim('/', '\\'), null)?.takeIf { it.isNotBlank() } ?: UNKNOWN_ROOT

    /** Title of the Files tab's top card: "Laptop Downloads", "Laptop Shared" … */
    fun cardTitle(root: String?): String = if (root == null || root == UNKNOWN_ROOT) "Laptop shared folder" else "Laptop $root"

    /** Where sent files land: the agent stores them in "<root>/From Phone". */
    fun uploadHint(root: String?): String =
        "Files you send land in “$UPLOAD_SUBDIR” inside " + (if (root == null || root == UNKNOWN_ROOT) "the shared folder" else root) +
            " on the laptop. You can also use Share → Send to laptop from any app."

    fun emptyText(root: String?, atRoot: Boolean): String =
        if (!atRoot) "This folder is empty." else "Nothing in " + (if (root == null || root == UNKNOWN_ROOT) "the shared folder" else root) + " yet."

    const val UPLOAD_SUBDIR = "From Phone"

    /** Relative modification time: "just now", "5m ago", "3d ago", "2w ago", "4mo ago". */
    fun when_(thenMs: Long, nowMs: Long): String {
        val s = ((nowMs - thenMs) / 1000).coerceAtLeast(0)
        val d = s / 86400
        return when {
            thenMs <= 0 -> Format.DASH
            s < 60 -> "just now"
            d < 14 -> Format.ago(thenMs, nowMs)
            d < 60 -> "${d / 7}w ago"
            else -> "${d / 30}mo ago"
        }
    }

    fun size(n: Long?): String = if (n == null || n < 0) Format.DASH else Format.bytes(n.toDouble())

    fun sizeLine(e: FileEntry, nowMs: Long): String =
        (if (e.isDir) "Folder" else size(e.size)) + " · " + when_(e.mtimeMs, nowMs)

    fun progressText(done: Long, total: Long): String =
        if (total > 0) "${size(done)} of ${size(total)} · ${(done * 100 / total).coerceIn(0, 100)}%" else size(done)

    /** Subtitle under the screen title on the Files tab: "Downloads/a/b · 12 GB free on laptop". */
    fun headerLine(root: String, path: String, freeBytes: Long?): String =
        (if (path.isEmpty()) root else "$root/$path") + (freeBytes?.takeIf { it >= 0 }?.let { " · ${size(it)} free on laptop" } ?: "")

    /** Text line of the progress notification: "Downloading · 1.0 MB of 4.0 MB · 25% · 2 more queued". */
    fun progressLine(verb: String, done: Long, total: Long, more: Int): String =
        verb + (if (total > 0 || done > 0) " · " + progressText(done, total) else "") + (if (more > 0) " · $more more queued" else "")

    /** Percent-encode for a URL query value (UTF-8, space as %20). */
    fun queryEncode(s: String): String {
        val sb = StringBuilder()
        for (b in s.toByteArray(Charsets.UTF_8)) {
            val c = b.toInt() and 0xFF
            val ch = c.toChar()
            if (c < 128 && (ch in 'A'..'Z' || ch in 'a'..'z' || ch in '0'..'9' || ch == '-' || ch == '.' || ch == '_' || ch == '~')) sb.append(ch)
            else sb.append('%').append("0123456789ABCDEF"[c shr 4]).append("0123456789ABCDEF"[c and 15])
        }
        return sb.toString()
    }

    fun child(path: String, name: String) = if (path.isEmpty()) name else "$path/$name"
    fun parent(path: String) = path.substringBeforeLast('/', "")

    /**
     * A file name that is safe for MediaStore.DISPLAY_NAME: no separators or control characters, no leading/trailing
     * dots or spaces, at most [max] characters (the extension is kept).
     */
    fun safeLocalName(name: String?, max: Int = 120): String {
        var n = (name ?: "").map { c -> if (c == '/' || c == '\\' || c == ':' || c == '*' || c == '?' || c == '"' || c == '<' || c == '>' || c == '|' || c.code < 32 || c.code == 127) '_' else c }
            .joinToString("").trim().trim('.').trim()
        if (n.isEmpty() || n.all { it == '_' }) return "download"
        if (n.length > max) {
            val dot = n.lastIndexOf('.')
            val ext = if (dot > 0 && n.length - dot <= 12) n.substring(dot) else ""
            n = n.substring(0, max - ext.length).trimEnd() + ext
        }
        return n
    }

    /** Plain-language text for an HTTP error status of the files API. [serverMsg] is the "error" field of the reply, if any. */
    fun httpError(code: Int, upload: Boolean, serverMsg: String? = null): String = when {
        upload && code == 403 -> "Sending files is turned off for this phone. Turn it on in the laptop dashboard, Phones page."
        upload && code == 409 -> "The laptop's upload folder has a problem" + (serverMsg?.let { ": $it" } ?: ".")
        upload && code == 413 -> "This file is larger than the laptop accepts."
        code == 507 -> "Not enough free space on the laptop."
        code == 499 -> "The transfer was cancelled."
        code == 401 -> "This phone is no longer linked to the laptop. Link it again."
        code == 403 -> "The laptop refused the request (403). Is Tailscale connected on this phone, and remote access on for the laptop?"
        code == 404 && !upload -> "That file or folder is no longer on the laptop."
        code == 404 -> "The laptop's dashboard is too old for file sharing."
        code == 400 -> "The laptop rejected the name or path" + (serverMsg?.let { " ($it)" } ?: ".")
        code == 502 || code == 503 || code == 504 -> "Tailscale reached the laptop, but the dashboard service is not running ($code)."
        else -> "The laptop answered with HTTP $code" + (serverMsg?.let { ": $it" } ?: ".")
    }

    /** Pulls {"error": "..."} out of an error body; null when it is not that. */
    fun errorField(body: String?): String? = try { Json.parse(body ?: return null).str("error") } catch (e: Exception) { null }
}
