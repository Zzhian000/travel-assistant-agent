package com.tripassistant.app.data.local

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import com.tripassistant.app.domain.model.AppState
import com.tripassistant.app.security.KeystoreAliases
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import java.io.File
import java.io.FileOutputStream
import java.nio.file.AtomicMoveNotSupportedException
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

interface StateKeyProvider {
    fun getOrCreateKey(): SecretKey
    fun deleteKey()
    fun hasKey(): Boolean = false
}

class AndroidKeystoreStateKeyProvider : StateKeyProvider {
    override fun getOrCreateKey(): SecretKey {
        val keyStore = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        (keyStore.getKey(KeystoreAliases.LOCAL_STATE, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE)
        generator.init(
            KeyGenParameterSpec.Builder(
                KeystoreAliases.LOCAL_STATE,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .setRandomizedEncryptionRequired(true)
                .build(),
        )
        return generator.generateKey()
    }

    override fun deleteKey() {
        val keyStore = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        if (keyStore.containsAlias(KeystoreAliases.LOCAL_STATE)) {
            keyStore.deleteEntry(KeystoreAliases.LOCAL_STATE)
        }
        check(!keyStore.containsAlias(KeystoreAliases.LOCAL_STATE)) { "无法删除本机状态密钥" }
    }

    override fun hasKey(): Boolean = runCatching {
        KeyStore.getInstance(KEYSTORE).apply { load(null) }.containsAlias(KeystoreAliases.LOCAL_STATE)
    }.getOrDefault(true)

    private companion object {
        const val KEYSTORE = "AndroidKeyStore"
    }
}

sealed interface StateLoadResult {
    data object Empty : StateLoadResult
    data class Loaded(val state: AppState) : StateLoadResult
    data class Corrupt(val reason: String) : StateLoadResult
}

class StatePayloadCipher(
    private val keyProvider: StateKeyProvider,
) {
    fun encrypt(plaintext: ByteArray): ByteArray {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        // Android Keystore generates and enforces a fresh random IV in ENCRYPT_MODE.
        cipher.init(Cipher.ENCRYPT_MODE, keyProvider.getOrCreateKey())
        cipher.updateAAD(MAGIC)
        val iv = cipher.iv
        require(iv.size == IV_BYTES) { "AES-GCM provider returned an unexpected IV size" }
        val ciphertextAndTag = cipher.doFinal(plaintext)
        return ByteArray(MAGIC.size + 1 + IV_BYTES + ciphertextAndTag.size).also { output ->
            MAGIC.copyInto(output, 0)
            output[MAGIC.size] = FORMAT_VERSION.toByte()
            iv.copyInto(output, MAGIC.size + 1)
            ciphertextAndTag.copyInto(output, MAGIC.size + 1 + IV_BYTES)
        }
    }

    fun decrypt(payload: ByteArray): ByteArray {
        val minimum = MAGIC.size + 1 + IV_BYTES + TAG_BITS / 8
        if (payload.size < minimum) throw StateDecryptionException("密文结构不完整")
        val magic = payload.copyOfRange(0, MAGIC.size)
        if (!magic.contentEquals(MAGIC)) throw StateDecryptionException("文件头不识别")
        if (payload[MAGIC.size].toInt() != FORMAT_VERSION) throw StateDecryptionException("密文版本不受支持")
        val iv = payload.copyOfRange(MAGIC.size + 1, MAGIC.size + 1 + IV_BYTES)
        val ciphertext = payload.copyOfRange(MAGIC.size + 1 + IV_BYTES, payload.size)
        return try {
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, keyProvider.getOrCreateKey(), GCMParameterSpec(TAG_BITS, iv))
            cipher.updateAAD(MAGIC)
            cipher.doFinal(ciphertext)
        } catch (error: Exception) {
            throw StateDecryptionException("认证标签校验失败或 Keystore 密钥不可用", error)
        }
    }

    companion object {
        const val KEY_ALIAS = KeystoreAliases.LOCAL_STATE
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val TAG_BITS = 128
        private const val IV_BYTES = 12
        private const val FORMAT_VERSION = 1
        private val MAGIC = byteArrayOf(0x54, 0x41, 0x45, 0x31) // "TAE1"
    }
}

class StateDecryptionException(message: String, cause: Throwable? = null) : Exception(message, cause)

/**
 * Serializes the complete AppState into one authenticated AES-GCM ciphertext.
 * No memory, draft, identity or token field is persisted in plaintext.
 */
class StateFileStore(
    private val directory: File,
    private val keyProvider: StateKeyProvider,
) {
    constructor(context: Context) : this(
        directory = context.filesDir,
        keyProvider = AndroidKeystoreStateKeyProvider(),
    )

    private val target = File(directory, ENCRYPTED_FILE)
    private val temp = File(directory, "$ENCRYPTED_FILE.tmp")
    private val backup = File(directory, "$ENCRYPTED_FILE.bak")
    private val legacyPlaintext = File(directory, LEGACY_PLAINTEXT_FILE)
    private val cipher = StatePayloadCipher(keyProvider)
    private val json = Json {
        ignoreUnknownKeys = true
        encodeDefaults = true
        explicitNulls = false
    }

    suspend fun load(): StateLoadResult = withContext(Dispatchers.IO) {
        directory.mkdirs()
        if (legacyPlaintext.exists()) {
            overwriteAndDelete(legacyPlaintext)
            deletePayloadFiles()
            runCatching { keyProvider.deleteKey() }
            return@withContext StateLoadResult.Corrupt("检测到旧版明文缓存，已删除并重建加密状态")
        }
        if (!target.exists() && backup.exists()) {
            runCatching { restoreBackup() }
        }
        if (!target.exists()) {
            temp.delete()
            return@withContext StateLoadResult.Empty
        }
        val primary = runCatching { decryptFile(target) }
        if (primary.isSuccess) return@withContext StateLoadResult.Loaded(primary.getOrThrow())

        if (backup.exists()) {
            val recovered = runCatching {
                val state = decryptFile(backup)
                target.delete()
                moveAtomically(backup, target)
                state
            }
            if (recovered.isSuccess) return@withContext StateLoadResult.Loaded(recovered.getOrThrow())
        }
        val reason = primary.exceptionOrNull()?.message ?: "加密状态无法读取"
        deletePayloadFiles()
        runCatching { keyProvider.deleteKey() }
        StateLoadResult.Corrupt("本地加密状态损坏或密钥已失效（$reason），已清除旧状态并安全重置")
    }

    suspend fun save(state: AppState) = withContext(Dispatchers.IO) {
        directory.mkdirs()
        writeEncryptedAtomically(json.encodeToString(state).toByteArray(Charsets.UTF_8))
    }

    /**
     * Destroys all ciphertext material and the state key, then writes a fresh ciphertext
     * under a newly generated key. Used after clearing all memories or a session.
     */
    suspend fun rotateKeyAndSave(state: AppState) = withContext(Dispatchers.IO) {
        directory.mkdirs()
        deletePayloadFiles()
        keyProvider.deleteKey()
        writeEncryptedAtomically(json.encodeToString(state).toByteArray(Charsets.UTF_8))
    }

    suspend fun clear() = withContext(Dispatchers.IO) {
        overwriteAndDelete(legacyPlaintext, strict = true)
        deletePayloadFiles(strict = true)
        keyProvider.deleteKey()
        check(!keyProvider.hasKey()) { "无法确认本机状态密钥已销毁" }
        check(listOf(target, temp, backup, legacyPlaintext).none(File::exists)) {
            "无法确认本机加密状态文件已删除"
        }
    }

    private fun writeEncryptedAtomically(plaintext: ByteArray) {
        val encrypted = cipher.encrypt(plaintext)
        check(cipher.decrypt(encrypted).contentEquals(plaintext)) { "密文写入前校验失败" }
        FileOutputStream(temp).use { stream ->
            stream.write(encrypted)
            stream.flush()
            stream.fd.sync()
        }
        check(cipher.decrypt(temp.readBytes()).contentEquals(plaintext)) { "临时密文落盘校验失败" }

        var movedOriginalToBackup = false
        try {
            if (target.exists()) {
                backup.delete()
                moveAtomically(target, backup)
                movedOriginalToBackup = true
            }
            moveAtomically(temp, target)
            backup.delete()
        } catch (error: Exception) {
            if (movedOriginalToBackup && backup.exists() && !target.exists()) {
                runCatching { moveAtomically(backup, target) }
            }
            temp.delete()
            throw error
        }
    }

    private fun decryptFile(file: File): AppState {
        val plaintext = cipher.decrypt(file.readBytes())
        return try {
            json.decodeFromString<AppState>(plaintext.toString(Charsets.UTF_8))
        } catch (error: Exception) {
            throw StateDecryptionException("解密后的状态结构损坏", error)
        }
    }

    private fun restoreBackup() {
        target.delete()
        moveAtomically(backup, target)
    }

    private fun moveAtomically(source: File, destination: File) {
        try {
            Files.move(
                source.toPath(),
                destination.toPath(),
                StandardCopyOption.ATOMIC_MOVE,
                StandardCopyOption.REPLACE_EXISTING,
            )
        } catch (_: AtomicMoveNotSupportedException) {
            Files.move(source.toPath(), destination.toPath(), StandardCopyOption.REPLACE_EXISTING)
        }
    }

    private fun deletePayloadFiles(strict: Boolean = false) {
        listOf(target, temp, backup).forEach { overwriteAndDelete(it, strict) }
    }

    private fun overwriteAndDelete(file: File, strict: Boolean = false) {
        if (!file.exists()) return
        val priorLength = file.length().coerceAtMost(MAX_OVERWRITE_BYTES)
        runCatching {
            FileOutputStream(file, false).use { stream ->
                if (priorLength > 0) stream.write(ByteArray(priorLength.toInt()))
                stream.flush()
                stream.fd.sync()
            }
        }
        file.delete()
        if (strict && file.exists()) throw java.io.IOException("无法删除本机加密状态文件")
    }

    companion object {
        const val ENCRYPTED_FILE = "assistant_state.enc"
        const val LEGACY_PLAINTEXT_FILE = "assistant_state.json"
        private const val MAX_OVERWRITE_BYTES = 4L * 1024 * 1024
    }
}
