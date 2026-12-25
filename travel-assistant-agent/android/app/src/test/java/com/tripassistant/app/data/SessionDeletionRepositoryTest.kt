package com.tripassistant.app.data

import com.tripassistant.app.data.demo.DemoFixtures
import com.tripassistant.app.data.local.StateFileStore
import com.tripassistant.app.data.local.StateKeyProvider
import com.tripassistant.app.data.local.StateLoadResult
import com.tripassistant.app.data.local.StatePayloadCipher
import com.tripassistant.app.data.remote.ApiException
import com.tripassistant.app.data.remote.DeletionReceiptDto
import com.tripassistant.app.data.repository.SessionDeletionAttempt
import com.tripassistant.app.data.repository.SessionDeletionRepository
import com.tripassistant.app.data.repository.SessionDeletionService
import com.tripassistant.app.domain.model.AnonymousIdentity
import com.tripassistant.app.domain.model.AppMode
import com.tripassistant.app.domain.model.MemoryItem
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.io.PrintStream
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

class SessionDeletionRepositoryTest {
    @get:Rule
    val temporaryFolder = TemporaryFolder()

    private class TestKeyProvider : StateKeyProvider {
        var key: SecretKey? = null
            private set
        var deleteCount = 0
            private set

        override fun getOrCreateKey(): SecretKey =
            key ?: KeyGenerator.getInstance("AES").apply { init(256) }.generateKey().also { key = it }

        override fun deleteKey() {
            deleteCount++
            key = null
        }

        override fun hasKey(): Boolean = key != null
    }

    private class RecordingService(
        var failures: Int = 0,
        private val receiptFactory: (String) -> DeletionReceiptDto = ::validReceipt,
    ) : SessionDeletionService {
        val calls = mutableListOf<Pair<String, String>>()

        override suspend fun deleteSession(sessionId: String, idempotencyKey: String): DeletionReceiptDto {
            calls += sessionId to idempotencyKey
            if (failures > 0) {
                failures--
                throw IOException("raw network detail must not be persisted")
            }
            return receiptFactory(sessionId)
        }
    }

    private fun fixture(name: String): Fixture {
        val directory = temporaryFolder.newFolder(name)
        val provider = TestKeyProvider()
        val store = StateFileStore(directory, provider)
        val state = DemoFixtures.initialState().copy(
            mode = AppMode.LIVE,
            connection = com.tripassistant.app.domain.model.ConnectionStatus.ONLINE,
            identity = AnonymousIdentity(
                installationId = "7c9e6679-7425-40de-944b-e07fc1f90ae7",
                sessionId = SESSION_ID,
                deviceId = "dsc_private_scope",
                tokenExpiresAt = "2026-12-26T04:00:00Z",
            ),
            memories = listOf(
                MemoryItem(
                    id = "mem_private",
                    kind = "preference",
                    title = "PRIVATE_TITLE_SENTINEL",
                    content = "PRIVATE_MEMORY_SENTINEL",
                    source = "用户手动添加",
                    createdAt = "2026-12-25T09:00:00Z",
                    updatedAt = "2026-12-25T09:00:00Z",
                    confidence = 1.0,
                    consent = true,
                    isDemoSeed = false,
                ),
            ),
            showConsentPrompt = false,
        )
        return Fixture(directory, provider, store, state)
    }

    private data class Fixture(
        val directory: File,
        val provider: TestKeyProvider,
        val store: StateFileStore,
        val state: com.tripassistant.app.domain.model.AppState,
    )

    @Test
    fun `first delete failure persists encrypted pending intent and survives process restart`() = runTest {
        val f = fixture("first-failure")
        val repository = SessionDeletionRepository(
            persist = f.store::save,
            clock = { REQUESTED_AT },
            keyFactory = { IDEMPOTENCY_KEY },
        )
        val prepared = repository.prepare(f.state).getOrThrow()
        assertEquals(com.tripassistant.app.domain.model.SessionDeletionState.PENDING_DELETE, prepared.sessionDeletionState)
        assertEquals(SESSION_ID, prepared.pendingDelete?.sessionId)
        assertEquals(IDEMPOTENCY_KEY, prepared.pendingDelete?.idempotencyKey)
        assertEquals(REQUESTED_AT, prepared.pendingDelete?.requestedAt)

        val service = RecordingService(failures = 1)
        val outcome = repository.retry(prepared, service) { error("must not wipe without receipt") }
        assertTrue(outcome is SessionDeletionAttempt.Pending)
        val pending = (outcome as SessionDeletionAttempt.Pending).state.pendingDelete!!
        assertEquals(1, pending.attempts)
        assertEquals(REQUESTED_AT, pending.lastAttemptAt)
        assertEquals("DELETE_NETWORK_UNAVAILABLE", pending.lastErrorCode)
        assertFalse(pending.lastErrorMessage.orEmpty().contains("raw network detail"))
        assertFalse(pending.lastErrorMessage.orEmpty().contains(SESSION_ID))
        assertFalse(pending.lastErrorMessage.orEmpty().contains(IDEMPOTENCY_KEY))

        val encrypted = File(f.directory, StateFileStore.ENCRYPTED_FILE).readBytes()
        val raw = encrypted.toString(Charsets.ISO_8859_1)
        assertFalse(raw.contains(SESSION_ID))
        assertFalse(raw.contains(IDEMPOTENCY_KEY))
        assertFalse(raw.contains("pendingDelete"))
        assertFalse(raw.contains("PRIVATE_MEMORY_SENTINEL"))

        val restarted = StateFileStore(f.directory, f.provider).load()
        assertTrue(restarted is StateLoadResult.Loaded)
        val restored = (restarted as StateLoadResult.Loaded).state
        assertEquals(SESSION_ID, restored.pendingDelete?.sessionId)
        assertEquals(IDEMPOTENCY_KEY, restored.pendingDelete?.idempotencyKey)
        assertEquals(1, restored.pendingDelete?.attempts)
        assertTrue(restored.isDeleteBlocked)
    }

    @Test
    fun `cold restart retries with the exact same idempotency key`() = runTest {
        val f = fixture("same-key")
        val firstRepository = SessionDeletionRepository(
            persist = f.store::save,
            clock = { REQUESTED_AT },
            keyFactory = { IDEMPOTENCY_KEY },
        )
        val prepared = firstRepository.prepare(f.state).getOrThrow()
        val service = RecordingService(failures = 1)
        firstRepository.retry(prepared, service) { error("no confirmation yet") }

        val loaded = (StateFileStore(f.directory, f.provider).load() as StateLoadResult.Loaded).state
        val restartedRepository = SessionDeletionRepository(
            persist = StateFileStore(f.directory, f.provider)::save,
            clock = { "2026-12-25T09:30:00Z" },
        )
        var confirmed = false
        val outcome = restartedRepository.retry(loaded, service) { confirmed = true }

        assertTrue(outcome is SessionDeletionAttempt.Confirmed)
        assertTrue(confirmed)
        assertEquals(2, service.calls.size)
        assertEquals(SESSION_ID, service.calls[0].first)
        assertEquals(service.calls[0], service.calls[1])
        assertEquals(IDEMPOTENCY_KEY, service.calls[1].second)
    }

    @Test
    fun `confirmed receipt destroys old ciphertext and key before fresh state is written`() = runTest {
        val f = fixture("confirmed-cleanup")
        val repository = SessionDeletionRepository(
            persist = f.store::save,
            clock = { REQUESTED_AT },
            keyFactory = { IDEMPOTENCY_KEY },
        )
        val prepared = repository.prepare(f.state).getOrThrow()
        val target = File(f.directory, StateFileStore.ENCRYPTED_FILE)
        val oldCiphertext = target.readBytes()
        val oldKey = f.provider.key
        var freshStored = false

        val outcome = repository.retry(prepared, RecordingService()) {
            f.store.clear()
            assertFalse(target.exists())
            assertNull(f.provider.key)
            assertTrue(runCatching { StatePayloadCipher(f.provider).decrypt(oldCiphertext) }.isFailure)
            val fresh = DemoFixtures.initialState().copy(pendingDelete = null)
            f.store.save(fresh)
            freshStored = true
        }

        assertTrue(outcome is SessionDeletionAttempt.Confirmed)
        assertTrue(freshStored)
        assertNotNull(f.provider.key)
        assertNotEquals(oldKey, f.provider.key)
        assertFalse(oldCiphertext.contentEquals(target.readBytes()))
        assertTrue(runCatching { StatePayloadCipher(f.provider).decrypt(oldCiphertext) }.isFailure)
        val loaded = (StateFileStore(f.directory, f.provider).load() as StateLoadResult.Loaded).state
        assertNull(loaded.pendingDelete)
        assertFalse(loaded.memories.any { it.content == "PRIVATE_MEMORY_SENTINEL" })
    }

    @Test
    fun `malformed receipt is not accepted as confirmation`() = runTest {
        val f = fixture("bad-receipt")
        val repository = SessionDeletionRepository(
            persist = f.store::save,
            clock = { REQUESTED_AT },
            keyFactory = { IDEMPOTENCY_KEY },
        )
        val prepared = repository.prepare(f.state).getOrThrow()
        var wiped = false
        val service = RecordingService(
            receiptFactory = {
                validReceipt(it).copy(resource_id = "sess_someone_else", cleared_categories = emptyList())
            },
        )

        val outcome = repository.retry(prepared, service) { wiped = true }

        assertTrue(outcome is SessionDeletionAttempt.Pending)
        assertFalse(wiped)
        val pending = (outcome as SessionDeletionAttempt.Pending)
        assertEquals("DELETE_RECEIPT_INVALID", pending.errorCode)
        assertTrue(File(f.directory, StateFileStore.ENCRYPTED_FILE).exists())
        assertTrue(StateFileStore(f.directory, f.provider).load() is StateLoadResult.Loaded)
    }

    @Test
    fun `pending delete diagnostics never echo sensitive identifiers or stdout`() = runTest {
        val f = fixture("redaction")
        val originalOut = System.out
        val originalErr = System.err
        val captured = ByteArrayOutputStream()
        val stream = PrintStream(captured, true, Charsets.UTF_8.name())
        System.setOut(stream)
        System.setErr(stream)
        try {
            val repository = SessionDeletionRepository(
                persist = f.store::save,
                clock = { REQUESTED_AT },
                keyFactory = { IDEMPOTENCY_KEY },
            )
            val prepared = repository.prepare(f.state).getOrThrow()
            val secretMessage = "$SESSION_ID $IDEMPOTENCY_KEY ACCESS_TOKEN_SENTINEL"
            val service = object : SessionDeletionService {
                override suspend fun deleteSession(sessionId: String, idempotencyKey: String): DeletionReceiptDto {
                    throw ApiException(
                        code = "DELETE_SESSION_FAILED",
                        message = secretMessage,
                        httpStatus = 503,
                        retryable = true,
                    )
                }
            }
            val outcome = repository.retry(prepared, service) { error("must not wipe") }
                as SessionDeletionAttempt.Pending
            val diagnostics = Json.encodeToString(outcome.state.pendingDelete)
            assertFalse(diagnostics.contains(secretMessage))
            assertFalse(diagnostics.contains("ACCESS_TOKEN_SENTINEL"))
            assertFalse(outcome.message.contains(SESSION_ID))
            assertFalse(outcome.message.contains(IDEMPOTENCY_KEY))
        } finally {
            System.setOut(originalOut)
            System.setErr(originalErr)
            stream.close()
        }
        val output = captured.toString(Charsets.UTF_8.name())
        assertFalse(output.contains(SESSION_ID))
        assertFalse(output.contains(IDEMPOTENCY_KEY))
        assertFalse(output.contains("ACCESS_TOKEN_SENTINEL"))
        assertFalse(output.contains("PRIVATE_MEMORY_SENTINEL"))
    }

    companion object {
        const val SESSION_ID = "sess_01JFP1Y8Z7Q8N5T6V4M3K2A1B0"
        const val IDEMPOTENCY_KEY = "0123456789abcdef0123456789abcdef"
        const val REQUESTED_AT = "2026-12-25T09:00:00Z"

        fun validReceipt(sessionId: String): DeletionReceiptDto = DeletionReceiptDto(
            deletion_id = "del_01JFP5C22B7X9M4R6T1K3N8Q0P",
            resource_type = "session_scope",
            resource_id = sessionId,
            status = "pending_cleanup",
            logically_deleted = true,
            accepted_at = "2026-12-25T09:05:00Z",
            purge_deadline = "2026-12-26T09:05:00Z",
            cleared_categories = listOf("sessions", "trips", "memories", "caches"),
        )
    }
}
