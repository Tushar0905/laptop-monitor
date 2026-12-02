package io.github.tushar0905.laptopmonitor

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import android.util.Log
import io.github.tushar0905.laptopmonitor.core.Laptop
import io.github.tushar0905.laptopmonitor.core.Linking
import java.security.KeyStore
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * AES-GCM with a non-exportable Android Keystore key. The whole laptop list (it contains the device tokens) is
 * stored only in this encrypted form. If the key is gone (e.g. the phone's lock screen was reset) the list can't be
 * decrypted and reads as empty: the user links again, nothing else is lost.
 */
object Vault {
    private const val ALIAS = "laptop_monitor_tokens"
    private const val ANDROID_KS = "AndroidKeyStore"

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance(ANDROID_KS).apply { load(null) }
        (ks.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        val g = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KS)
        g.init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setKeySize(256).build())
        return g.generateKey()
    }

    fun encrypt(plain: String): String {
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key()) }
        val ct = c.doFinal(plain.toByteArray(Charsets.UTF_8))
        return Base64.encodeToString(c.iv + ct, Base64.NO_WRAP)
    }

    fun decrypt(blob: String): String? = try {
        val raw = Base64.decode(blob, Base64.NO_WRAP)
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, raw, 0, 12)) }
        String(c.doFinal(raw, 12, raw.size - 12), Charsets.UTF_8)
    } catch (e: Exception) { Log.w("Vault", "cannot decrypt the laptop list: ${e.javaClass.simpleName}"); null }
}

/** The linked laptops (app-private storage, tokens encrypted by [Vault]) and which one is selected. */
object Laptops {
    private lateinit var app: Context
    private val lock = Any()

    fun init(ctx: Context) { if (!::app.isInitialized) app = ctx.applicationContext }

    private val sp get() = app.getSharedPreferences("laptops", Context.MODE_PRIVATE)

    fun list(): List<Laptop> = synchronized(lock) { Linking.deserialize(sp.getString("blob", null)?.let { Vault.decrypt(it) }) }

    private fun save(l: List<Laptop>) {
        sp.edit().putString("blob", Vault.encrypt(Linking.serialize(l))).apply()
    }

    fun get(id: String?): Laptop? = if (id == null) null else list().firstOrNull { it.id == id }

    /** The laptop shown in the app: the saved choice, else the first one. */
    fun selected(): Laptop? {
        val l = list()
        val id = sp.getString("selected", null)
        return l.firstOrNull { it.id == id } ?: l.firstOrNull()
    }

    fun select(id: String) { sp.edit().putString("selected", id).apply() }

    /** Last laptop a shared file was sent to (the share sheet asks which one when there are several). */
    var lastShare: String?
        get() = sp.getString("last_share", null)
        set(v) { sp.edit().putString("last_share", v).apply() }

    /** Adds (or re-links, if the address is already known) and selects it. */
    fun add(name: String, baseUrl: String, token: String): Laptop = synchronized(lock) {
        val cur = list()
        val l = Laptop(UUID.randomUUID().toString().take(8), Linking.uniqueName(name, baseUrl, cur), baseUrl, token, System.currentTimeMillis())
        val all = Linking.upsert(cur, l)
        save(all)
        val saved = all.first { it.baseUrl == baseUrl }
        select(saved.id)
        Notifier.forget(app, saved.id)   // linked again: the "was unlinked" notice is obsolete
        saved
    }

    /** Forgets a laptop on this phone only (the laptop keeps the device in its list until it is revoked there). */
    fun remove(id: String) = synchronized(lock) {
        val all = list().filter { it.id != id }
        save(all)
        Notifier.forget(app, id)
        if (sp.getString("selected", null) == id) sp.edit().remove("selected").apply()
        app.getSharedPreferences("settings", Context.MODE_PRIVATE).edit().remove("cap_notified_$id").apply()
    }

    /**
     * The laptop rejected our token (401). Remembered so the app stops polling and shows "link again".
     * Returns true only the first time, so the caller can post a single notification.
     */
    fun markUnlinked(l: Laptop): Boolean = synchronized(lock) {
        val updated = Linking.markUnlinked(list(), l.id, l.token) ?: return false
        save(updated)
        Notifier.unlinked(app, l)
        true
    }
}
