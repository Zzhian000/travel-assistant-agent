package com.tripassistant.app.security

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

interface CredentialVault {
    fun save(name: String, plaintext: String)
    fun read(name: String): String?
    fun clear()
}

/**
 * Keeps the anonymous bearer token encrypted at rest with a non-exportable Android Keystore key.
 * Nothing in this class logs token material.
 */
class TokenVault(context: Context) : CredentialVault {
    private val preferences = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    override fun save(name: String, plaintext: String) {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val encrypted = cipher.doFinal(plaintext.toByteArray(Charsets.UTF_8))
        val committed = preferences.edit()
            .putString("${name}_iv", Base64.encodeToString(cipher.iv, Base64.NO_WRAP))
            .putString("${name}_cipher", Base64.encodeToString(encrypted, Base64.NO_WRAP))
            .commit()
        check(committed) { "无法安全保存匿名凭据" }
    }

    override fun read(name: String): String? {
        val iv = preferences.getString("${name}_iv", null) ?: return null
        val encrypted = preferences.getString("${name}_cipher", null) ?: return null
        return runCatching {
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(
                Cipher.DECRYPT_MODE,
                getOrCreateKey(),
                GCMParameterSpec(128, Base64.decode(iv, Base64.NO_WRAP)),
            )
            String(cipher.doFinal(Base64.decode(encrypted, Base64.NO_WRAP)), Charsets.UTF_8)
        }.getOrNull()
    }

    override fun clear() {
        check(preferences.edit().clear().commit()) { "无法删除本机匿名凭据密文" }
        val keyStore = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        listOf(KEY_ALIAS, KeystoreAliases.LOCAL_STATE).forEach { alias ->
            if (keyStore.containsAlias(alias)) keyStore.deleteEntry(alias)
        }
        check(listOf(KEY_ALIAS, KeystoreAliases.LOCAL_STATE).none(keyStore::containsAlias)) {
            "无法删除本机 Keystore 密钥"
        }
    }

    private fun getOrCreateKey(): SecretKey {
        val keyStore = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        (keyStore.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE)
        generator.init(
            KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return generator.generateKey()
    }

    private companion object {
        const val PREFS_NAME = "travel_anonymous_vault"
        const val KEYSTORE = "AndroidKeyStore"
        const val KEY_ALIAS = KeystoreAliases.ANONYMOUS_TOKEN
        const val TRANSFORMATION = "AES/GCM/NoPadding"
    }
}
