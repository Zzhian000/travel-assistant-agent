package com.tripassistant.app.data

import com.tripassistant.app.data.demo.DemoFixtures
import com.tripassistant.app.data.local.StateFileStore
import com.tripassistant.app.data.local.StateKeyProvider
import com.tripassistant.app.data.local.StateLoadResult
import com.tripassistant.app.data.local.StatePayloadCipher
import com.tripassistant.app.domain.model.MemoryItem
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

class StateFileStoreTest {
    @get:Rule
    val temporaryFolder = TemporaryFolder()

    private class TestKeyProvider : StateKeyProvider {
        var key: SecretKey? = null
            private set
        var deleteCount = 0
            private set

        override fun getOrCreateKey(): SecretKey {
            return key ?: KeyGenerator.getInstance("AES").apply { init(256) }.generateKey().also { key = it }
        }

        override fun deleteKey() {
            deleteCount++
            key = null
        }

        override fun hasKey(): Boolean = key != null
    }

    @Test
    fun `whole state is authenticated ciphertext and survives restart`() = runTest {
        val directory = temporaryFolder.newFolder("encrypted-state")
        val provider = TestKeyProvider()
        val store = StateFileStore(directory, provider)
        val secret = "UNIQUE_PRIVATE_MEMORY_7d30f2"
        val state = DemoFixtures.initialState().copy(
            showConsentPrompt = false,
            memories = listOf(
                MemoryItem(
                    id = "mem_secret",
                    kind = "preference",
                    title = "私密偏好标题",
                    content = secret,
                    source = "用户手动添加",
                    createdAt = "2026-12-25T10:00:00Z",
                    updatedAt = "2026-12-25T10:00:00Z",
                    confidence = 0.9,
                    consent = true,
                    status = "active",
                    isDemoSeed = false,
                ),
            ),
        )

        store.save(state)
        val encryptedFile = File(directory, StateFileStore.ENCRYPTED_FILE)
        val firstCiphertext = encryptedFile.readBytes()
        val asText = firstCiphertext.toString(Charsets.ISO_8859_1)
        assertTrue(encryptedFile.exists())
        assertEquals("TAE1", firstCiphertext.copyOfRange(0, 4).toString(Charsets.US_ASCII))
        assertFalse(asText.contains(secret))
        assertFalse(asText.contains("\"memories\""))
        assertFalse(asText.contains("私密偏好标题"))
        assertFalse(File(directory, "assistant_state.json").exists())
        assertFalse(File(directory, "assistant_state.enc.tmp").exists())
        assertFalse(File(directory, "assistant_state.enc.bak").exists())

        // A fresh repository instance simulates process restart and decrypts with the same Keystore key.
        val restarted = StateFileStore(directory, provider).load()
        assertTrue(restarted is StateLoadResult.Loaded)
        val restored = (restarted as StateLoadResult.Loaded).state
        assertEquals(state.tripIdForTest(), restored.tripIdForTest())
        assertEquals(secret, restored.memories.single().content)
        assertEquals("私密偏好标题", restored.memories.single().title)

        store.save(state.copy(globalMessage = "second write"))
        val secondCiphertext = encryptedFile.readBytes()
        assertFalse(firstCiphertext.contentEquals(secondCiphertext))
        // Header + IV + tag guarantee two encryptions of the same body differ.
        assertEquals("TAE1", secondCiphertext.copyOfRange(0, 4).toString(Charsets.US_ASCII))
        assertTrue((store.load() as StateLoadResult.Loaded).state.globalMessage == "second write")
    }

    @Test
    fun `corrupt ciphertext or missing key resets explicitly and next save creates new key`() = runTest {
        val directory = temporaryFolder.newFolder("corrupt-state")
        val provider = TestKeyProvider()
        val store = StateFileStore(directory, provider)
        val state = DemoFixtures.initialState().copy(showConsentPrompt = false)
        store.save(state)
        val oldKey = provider.key
        val target = File(directory, StateFileStore.ENCRYPTED_FILE)
        target.writeBytes(byteArrayOf(1, 2, 3, 4, 5, 6, 7))

        val result = store.load()
        assertTrue(result is StateLoadResult.Corrupt)
        assertTrue((result as StateLoadResult.Corrupt).reason.contains("安全重置"))
        assertFalse(target.exists())
        assertNull(provider.key)
        assertEquals(1, provider.deleteCount)

        store.save(state.copy(globalMessage = "recovered"))
        assertNotNull(provider.key)
        assertNotEquals(oldKey, provider.key)
        val reloaded = store.load() as StateLoadResult.Loaded
        assertEquals("recovered", reloaded.state.globalMessage)
    }

    @Test
    fun `backup recovers interrupted atomic replacement`() = runTest {
        val directory = temporaryFolder.newFolder("backup-state")
        val provider = TestKeyProvider()
        val store = StateFileStore(directory, provider)
        val state = DemoFixtures.initialState().copy(showConsentPrompt = false, globalMessage = "safe backup")
        store.save(state)
        val target = File(directory, StateFileStore.ENCRYPTED_FILE)
        val backup = File(directory, "assistant_state.enc.bak")
        target.copyTo(backup, overwrite = true)
        target.writeBytes(byteArrayOf(9, 9, 9))

        val result = store.load()
        assertTrue(result is StateLoadResult.Loaded)
        assertEquals("safe backup", (result as StateLoadResult.Loaded).state.globalMessage)
        assertTrue(target.exists())
        assertFalse(backup.exists())
    }

    @Test
    fun `legacy plaintext cache is deleted and never migrated as trusted state`() = runTest {
        val directory = temporaryFolder.newFolder("legacy-state")
        val provider = TestKeyProvider()
        val legacy = File(directory, "assistant_state.json")
        legacy.writeText("""{"memories":[{"content":"PLAINTEXT_SHOULD_DISAPPEAR"}]}""")

        val result = StateFileStore(directory, provider).load()
        assertTrue(result is StateLoadResult.Corrupt)
        assertTrue((result as StateLoadResult.Corrupt).reason.contains("旧版明文缓存"))
        assertFalse(legacy.exists())
        assertNull(provider.key)
        assertEquals(0, directory.listFiles()?.size ?: 0)
    }

    @Test
    fun `clearing memories rotates key so old ciphertext is unrecoverable`() = runTest {
        val directory = temporaryFolder.newFolder("rotate-state")
        val provider = TestKeyProvider()
        val store = StateFileStore(directory, provider)
        val state = DemoFixtures.initialState().copy(showConsentPrompt = false)
        store.save(state)
        val target = File(directory, StateFileStore.ENCRYPTED_FILE)
        val oldCiphertext = target.readBytes()
        val oldKey = provider.key

        store.rotateKeyAndSave(state.copy(memories = emptyList(), memoryConsent = state.memoryConsent.copy(granted = false)))

        assertNotNull(provider.key)
        assertNotEquals(oldKey, provider.key)
        assertFalse(oldCiphertext.contentEquals(target.readBytes()))
        assertTrue(runCatching { StatePayloadCipher(provider).decrypt(oldCiphertext) }.isFailure)
        val loaded = store.load() as StateLoadResult.Loaded
        assertTrue(loaded.state.memories.isEmpty())

        store.clear()
        assertFalse(target.exists())
        assertFalse(File(directory, "assistant_state.enc.tmp").exists())
        assertFalse(File(directory, "assistant_state.enc.bak").exists())
        assertNull(provider.key)
        assertTrue(store.load() is StateLoadResult.Empty)
    }

    private fun com.tripassistant.app.domain.model.AppState.tripIdForTest(): String? =
        currentTrip?.tripId
}
