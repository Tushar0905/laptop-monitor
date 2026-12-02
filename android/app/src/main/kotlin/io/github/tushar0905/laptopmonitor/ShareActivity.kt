package io.github.tushar0905.laptopmonitor

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.widget.Toast
import io.github.tushar0905.laptopmonitor.core.Files
import io.github.tushar0905.laptopmonitor.core.Laptop

/** Share-sheet entry "Send to laptop": picks the laptop (asks if there are several), hands the files to [TransferService], closes. */
class ShareActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Laptops.init(this)
        val uris = LinkedHashSet<Uri>()
        // The typed getParcelableExtra(name, Class) is API 33+; minSdk is 31, so the older calls are used.
        @Suppress("DEPRECATION")
        when (intent?.action) {
            Intent.ACTION_SEND -> (intent.getParcelableExtra<android.os.Parcelable>(Intent.EXTRA_STREAM) as? Uri)?.let { uris.add(it) }
            Intent.ACTION_SEND_MULTIPLE -> intent.getParcelableArrayListExtra<android.os.Parcelable>(Intent.EXTRA_STREAM)?.forEach { (it as? Uri)?.let { u -> uris.add(u) } }
        }
        intent?.clipData?.let { c -> for (i in 0 until c.itemCount) c.getItemAt(i).uri?.let { uris.add(it) } }
        val ok = uris.filter { it.scheme == "content" }
        val laptops = Laptops.list().filter { !it.unlinked }
        when {
            ok.isEmpty() -> end("Nothing to send: only files can be sent to the laptop.")
            Laptops.list().isEmpty() -> { startActivity(Intent(this, OnboardActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); end("Link a laptop first.") }
            laptops.isEmpty() -> end("Your laptop was unlinked. Open Laptop Monitor and link it again.")
            laptops.size == 1 -> confirm(laptops[0], ok)
            else -> ask(laptops, ok)
        }
    }

    /**
     * This activity is exported, so any app can start it, not only the share sheet. Nothing is sent without a tap
     * here that names the files and the laptop: another app must not push files to the laptop silently.
     */
    private fun what(uris: List<Uri>): String {
        val names = uris.take(3).map { "“" + Files.safeLocalName(FilesApi.describeUri(contentResolver, it).first, 60) + "”" }
        return if (uris.size <= 3) names.joinToString(", ") else names.joinToString(", ") + " and ${uris.size - 3} more"
    }

    private fun confirm(l: Laptop, uris: List<Uri>) {
        AlertDialog.Builder(this).setTitle(if (uris.size == 1) "Send this file to ${l.name}?" else "Send ${uris.size} files to ${l.name}?")
            .setMessage(what(uris) + "\n\n" + l.host)
            .setPositiveButton("Send") { _, _ -> send(l, uris) }
            .setNegativeButton("Cancel") { _, _ -> finish() }
            .setOnCancelListener { finish() }
            .show()
    }

    private fun ask(laptops: List<Laptop>, uris: List<Uri>) {
        // The last laptop used comes first.
        val sorted = laptops.sortedByDescending { it.id == Laptops.lastShare }
        AlertDialog.Builder(this).setTitle("Send ${what(uris)} to which laptop?")
            .setItems(sorted.map { it.name + "\n" + it.host }.toTypedArray()) { _, i -> send(sorted[i], uris) }
            .setOnCancelListener { finish() }
            .show()
    }

    private fun send(l: Laptop, ok: List<Uri>) {
        Laptops.lastShare = l.id
        try {
            // Share-intent URI grants belong to this activity: re-grant them to the service through ClipData.
            TransferService.upload(this, l.id, ok)
            Toast.makeText(this, if (ok.size == 1) "Sending to ${l.name}…" else "Sending ${ok.size} files to ${l.name}…", Toast.LENGTH_SHORT).show()
        } catch (e: SecurityException) {
            Toast.makeText(this, "Android did not give this app access to the shared file.", Toast.LENGTH_LONG).show()
        } catch (e: Exception) {
            Toast.makeText(this, "Couldn't start the transfer: ${e.message}", Toast.LENGTH_LONG).show()
        }
        finish()
    }

    private fun end(msg: String) { Toast.makeText(this, msg, Toast.LENGTH_LONG).show(); finish() }
}
