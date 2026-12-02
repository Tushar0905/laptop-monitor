package io.github.tushar0905.laptopmonitor

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.ClipData
import android.content.ContentResolver
import android.content.ContentUris
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.provider.MediaStore
import android.util.Log
import io.github.tushar0905.laptopmonitor.core.Files
import io.github.tushar0905.laptopmonitor.core.Linking
import java.util.concurrent.Executors

/** In-memory state of the transfers, shown by the Files tab. All access on the main thread. */
object Transfers {
    enum class St { QUEUED, ACTIVE, DONE, FAILED, CANCELLED }
    class Row(val name: String, var st: St = St.QUEUED, var done: Long = 0, var total: Long = 0, var uri: Uri? = null, var msg: String? = null, val upload: Boolean = false) {
        val running get() = st == St.QUEUED || st == St.ACTIVE
        val finished get() = st == St.DONE || st == St.FAILED || st == St.CANCELLED
    }

    val downloads = HashMap<String, Row>()      // key(laptop id, laptop relative path) -> state
    fun key(laptopId: String, path: String) = "$laptopId|$path"
    val uploads = ArrayList<Row>()              // newest last, capped
    var listener: (() -> Unit)? = null

    fun changed() { listener?.invoke() }
    fun clearFinishedUploads() { uploads.removeAll { it.finished }; changed() }
}

/**
 * Foreground service (dataSync) that runs uploads and downloads one after another, shows a progress notification
 * (with Cancel) and a result notification per file, and stops itself when the queue is empty.
 */
class TransferService : Service() {
    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    /** Queued + running transfers, in order. Main thread only. Key: "d:<path>" or "u:<n>". */
    private class Job(val key: String, val row: Transfers.Row) { val cancel = Cancel() }
    private val jobs = LinkedHashMap<String, Job>()
    private var foreground = false
    private var lastStartId = 0

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate(); Laptops.init(this); Notifier.channels(this)
        io.execute { sweepPending() }   // runs before any transfer of this instance
    }

    override fun onDestroy() { jobs.values.forEach { it.cancel.cancel() }; io.shutdownNow(); super.onDestroy() }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        lastStartId = startId
        if (intent?.action == ACTION_CANCEL) {
            val path = intent.getStringExtra(EXTRA_PATH)
            val dk = "d:" + Transfers.key(intent.getStringExtra(EXTRA_LAPTOP) ?: "", path ?: "")
            for (j in jobs.values.toList()) if (path == null || j.key == dk) {
                j.cancel.cancel()
                if (j.row.st == Transfers.St.QUEUED) { j.row.st = Transfers.St.CANCELLED; j.row.msg = null }
            }
            Transfers.changed(); finishIfIdle()
            return START_NOT_STICKY
        }
        val added = ArrayList<Pair<Job, () -> Unit>>()
        val laptopId = intent?.getStringExtra(EXTRA_LAPTOP) ?: ""
        when (intent?.action) {
            ACTION_UPLOAD -> {
                val clip = intent.clipData
                for (k in 0 until (clip?.itemCount ?: 0)) {
                    val u = clip!!.getItemAt(k).uri ?: continue
                    val (name, size) = FilesApi.describeUri(contentResolver, u)
                    val row = Transfers.Row(name, total = size.coerceAtLeast(0), upload = true)
                    Transfers.uploads.add(row)
                    while (Transfers.uploads.size > 30) { val i = Transfers.uploads.indexOfFirst { it.finished }; if (i < 0) break; Transfers.uploads.removeAt(i) }
                    val job = Job("u:${seq++}", row)
                    added += job to { runUpload(job, laptopId, u, name, size) }
                }
            }
            ACTION_DOWNLOAD -> {
                val path = intent.getStringExtra(EXTRA_PATH) ?: ""; val name = intent.getStringExtra(EXTRA_NAME) ?: path
                val size = intent.getLongExtra(EXTRA_SIZE, -1)
                val dkey = Transfers.key(laptopId, path)
                if (!jobs.containsKey("d:$dkey")) {   // a second tap / intent for the same file while it is queued or running: ignore
                    val row = Transfers.downloads.getOrPut(dkey) { Transfers.Row(name) }
                    row.st = Transfers.St.QUEUED; row.done = 0; row.total = size.coerceAtLeast(0); row.msg = null; row.uri = null
                    val job = Job("d:$dkey", row)
                    added += job to { runDownload(job, laptopId, path, name, size) }
                }
            }
        }
        if (!foreground) {   // always, even with nothing to do: startForegroundService() requires it
            try {
                startForeground(Notifier.ID_TRANSFER, Notifier.transfer(this, added.firstOrNull()?.first?.row?.name ?: "Laptop Monitor", "Starting…", 0, 0, cancelIntent(this)),
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
                foreground = true
            } catch (e: Exception) {
                Log.w(TAG, "startForeground refused", e)
                for ((j, _) in added) { j.row.st = Transfers.St.FAILED; j.row.msg = "Android did not let the transfer start. Open the app and try again." }
                added.clear()
            }
        }
        for ((j, run) in added) { jobs[j.key] = j; io.execute(run) }
        Transfers.changed()
        finishIfIdle()
        return START_NOT_STICKY
    }

    /** Stops only if no newer start request is on its way (stopSelfResult with the latest id), so a share that
     *  arrives just as the queue empties is never dropped. */
    private fun finishIfIdle() {
        if (jobs.isNotEmpty()) return
        if (stopSelfResult(lastStartId) && foreground) { stopForeground(STOP_FOREGROUND_REMOVE); foreground = false }
    }

    private fun post(block: () -> Unit) = main.post(block)

    /** Main thread. */
    private fun update(row: Transfers.Row, verb: String) {
        if (!foreground) return
        getSystemService(NotificationManager::class.java).notify(Notifier.ID_TRANSFER,
            Notifier.transfer(this, row.name, Files.progressLine(verb, row.done, row.total, jobs.size - 1), row.done, row.total, cancelIntent(this)))
    }

    /** Common frame of a transfer on the io thread: state changes, throttled progress, result, queue bookkeeping. */
    private fun runJob(job: Job, verb: String, work: (progress: (Long, Long) -> Unit) -> Unit) {
        val row = job.row
        var lastUi = 0L
        try {
            job.cancel.check()
            post { row.st = Transfers.St.ACTIVE; Transfers.changed(); update(row, verb) }
            work { done, total ->
                val now = System.currentTimeMillis()
                if (now - lastUi > 500) { lastUi = now; post { row.done = done; if (total > 0) row.total = total; Transfers.changed(); update(row, verb) } }
            }
        } catch (e: Exception) {
            val cancelled = e is CancelledException || job.cancel.cancelled
            val msg = if (cancelled) null else FilesApi.describe(e)
            post {
                row.st = if (cancelled) Transfers.St.CANCELLED else Transfers.St.FAILED; row.msg = msg; Transfers.changed()
                if (msg != null) result(if (row.upload) "Couldn't send ${row.name}" else "Couldn't download ${row.name}", msg, null, false)
            }
        } finally {
            post { jobs.remove(job.key); Transfers.changed(); finishIfIdle() }
        }
    }

    private fun laptop(id: String) = Laptops.get(id) ?: throw TransferException("That laptop is no longer linked on this phone.")

    private fun runUpload(job: Job, laptopId: String, uri: Uri, name: String, size: Long) = runJob(job, "Sending to laptop") { progress ->
        val l = laptop(laptopId)
        if (l.unlinked) throw TransferException(Linking.unlinkedText(l.name))
        val saved = FilesApi.upload(l, contentResolver, uri, name, size, job.cancel) { sent -> progress(sent, size) }
        val row = job.row
        post { row.st = Transfers.St.DONE; row.done = row.total; row.msg = if (saved != name) "saved as $saved" else null; Transfers.changed()
            result("Sent to laptop", saved, null, true) }
    }

    private fun runDownload(job: Job, laptopId: String, path: String, name: String, size: Long) = runJob(job, "Downloading") { progress ->
        val l = laptop(laptopId)
        if (l.unlinked) throw TransferException(Linking.unlinkedText(l.name))
        val uri = FilesApi.download(l, contentResolver, path, name, size, job.cancel, progress)
        val row = job.row
        post { row.st = Transfers.St.DONE; row.uri = uri; row.done = row.total; row.msg = null; Transfers.changed(); result("Saved to Download/Laptop", name, uri, true) }
    }

    /** Deletes half-written files of ours that a killed process left pending in Download/Laptop/ (only this app can see them). */
    private fun sweepPending() {
        try {
            val base = MediaStore.Downloads.EXTERNAL_CONTENT_URI
            val args = Bundle().apply {
                putInt(MediaStore.QUERY_ARG_MATCH_PENDING, MediaStore.MATCH_ONLY)
                putString(ContentResolver.QUERY_ARG_SQL_SELECTION, "${MediaStore.MediaColumns.RELATIVE_PATH}=?")
                putStringArray(ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS, arrayOf("Download/Laptop/"))
            }
            contentResolver.query(base, arrayOf(MediaStore.MediaColumns._ID), args, null)?.use { c ->
                while (c.moveToNext()) contentResolver.delete(ContentUris.withAppendedId(base, c.getLong(0)), null, null)
            }
        } catch (e: Exception) { Log.w(TAG, "pending sweep failed", e) }
    }

    private fun result(title: String, text: String, open: Uri?, ok: Boolean) {
        val nm = getSystemService(NotificationManager::class.java)
        if (!nm.areNotificationsEnabled()) return
        val pi = if (open != null) PendingIntent.getActivity(this, nextId.get(), viewIntent(this, open),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        else PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        nm.notify(nextId.getAndIncrement(), Notification.Builder(this, Notifier.CH_TRANSFER_DONE)
            .setSmallIcon(R.drawable.ic_notify).setContentTitle(title).setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setCategory(if (ok) Notification.CATEGORY_STATUS else Notification.CATEGORY_ERROR)
            .setAutoCancel(true).setContentIntent(pi).build())
    }

    companion object {
        private const val TAG = "TransferService"
        private val nextId = java.util.concurrent.atomic.AtomicInteger(100)   // process-wide so a new service instance never overwrites an old result
        const val ACTION_UPLOAD = "io.github.tushar0905.laptopmonitor.UPLOAD"
        const val ACTION_DOWNLOAD = "io.github.tushar0905.laptopmonitor.DOWNLOAD"
        const val ACTION_CANCEL = "io.github.tushar0905.laptopmonitor.CANCEL"
        private var seq = 0
        const val EXTRA_PATH = "path"; const val EXTRA_NAME = "name"; const val EXTRA_SIZE = "size"; const val EXTRA_LAPTOP = "laptop"

        /** Queue uploads. The URIs travel in ClipData with a read grant, so the service may read them after the caller is gone. */
        fun upload(ctx: Context, laptopId: String, uris: List<Uri>) {
            if (uris.isEmpty()) return
            val clip = ClipData.newRawUri("files", uris[0]).also { c -> uris.drop(1).forEach { c.addItem(ClipData.Item(it)) } }
            val i = Intent(ctx, TransferService::class.java).setAction(ACTION_UPLOAD).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                .putExtra(EXTRA_LAPTOP, laptopId)
            i.clipData = clip
            ctx.startForegroundService(i)
        }

        fun download(ctx: Context, laptopId: String, path: String, name: String, size: Long) {
            ctx.startForegroundService(Intent(ctx, TransferService::class.java).setAction(ACTION_DOWNLOAD)
                .putExtra(EXTRA_LAPTOP, laptopId).putExtra(EXTRA_PATH, path).putExtra(EXTRA_NAME, name).putExtra(EXTRA_SIZE, size))
        }

        /** Cancel one queued/running download (by laptop path) from the Files tab. */
        fun cancelDownload(ctx: Context, laptopId: String, path: String) {
            ctx.startService(Intent(ctx, TransferService::class.java).setAction(ACTION_CANCEL).putExtra(EXTRA_LAPTOP, laptopId).putExtra(EXTRA_PATH, path))
        }

        /** "Cancel" on the progress notification: stops everything queued or running. */
        fun cancelIntent(ctx: Context): PendingIntent = PendingIntent.getService(ctx, 1,
            Intent(ctx, TransferService::class.java).setAction(ACTION_CANCEL), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

        fun viewIntent(ctx: Context, uri: Uri): Intent {
            val mime = ctx.contentResolver.getType(uri) ?: "*/*"
            return Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        }
    }
}
