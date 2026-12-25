package com.tripassistant.app.ui

import android.app.Application
import com.tripassistant.app.data.demo.DemoFixtures
import com.tripassistant.app.data.local.StateFileStore
import com.tripassistant.app.data.local.StateKeyProvider
import com.tripassistant.app.data.local.StateLoadResult
import com.tripassistant.app.data.local.StatePayloadCipher
import com.tripassistant.app.data.network.NetworkRecoveryMonitor
import com.tripassistant.app.data.remote.ApiException
import com.tripassistant.app.data.remote.DeletionReceiptDto
import com.tripassistant.app.data.repository.SessionDeletionService
import com.tripassistant.app.domain.model.AnonymousIdentity
import com.tripassistant.app.domain.model.AppMode
import com.tripassistant.app.domain.model.AppState
import com.tripassistant.app.domain.model.ConnectionStatus
import com.tripassistant.app.domain.model.MemoryItem
import com.tripassistant.app.domain.model.PendingDelete
import com.tripassistant.app.domain.model.SessionDeletionState
import com.tripassistant.app.domain.model.TravelBrief
import com.tripassistant.app.security.CredentialVault
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

class AppViewModelPendingDeleteTest {
    @get:Rule
    val temporaryFolder = TemporaryFolder()

    @Before
    fun setUpMain() {
        Dispatchers.setMain(Dispatchers.Unconfined)
    }

    @After
    fun tearDownMain() {
        Dispatchers.resetMain()
    }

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

    private class RecordingVault(initial: Map<String, String> = emptyMap()) : CredentialVault {
        val values = initial.toMutableMap()
        var clearCount = 0

        override fun save(name: String, plaintext: String) {
            values[name] = plaintext
        }

        override fun read(name: String): String? = values[name]

        override fun clear() {
            clearCount++
            values.clear()
        }
    }

    private class FakeNetworkMonitor : NetworkRecoveryMonitor {
        private var callback: (() -> Unit)? = null
        var started = false

        override fun start(onAvailable: () -> Unit) {
            started = true
            callback = onAvailable
        }

        override fun stop() {
            callback = null
        }

        fun emitAvailable() {
            callback?.invoke()
        }
    }

    private class DeleteService(var failures: Int = 0) : SessionDeletionService {
        val calls = mutableListOf<Pair<String, String>>()

        override suspend fun deleteSession(sessionId: String, idempotencyKey: String): DeletionReceiptDto {
            calls += sessionId to idempotencyKey
            if (failures > 0) {
                failures--
                throw IOException("offline")
            }
            return receipt(sessionId)
        }
    }

    @Test
    fun `first failure persists encrypted intent blocks ordinary actions and same key retry destroys old state`() = runBlocking {
        val directory = temporaryFolder.newFolder("viewmodel-first-failure")
        val provider = TestKeyProvider()
        val store = StateFileStore(directory, provider)
        val vault = RecordingVault(
            mapOf(
                "anonymous_access_token" to ACCESS_TOKEN,
                "device_credential" to DEVICE_CREDENTIAL,
                "demo_access_token" to "demo_atk_old",
            ),
        )
        val monitor = FakeNetworkMonitor()
        val service = DeleteService(failures = 1)
        val initial = liveState()
        store.save(initial)
        val originalCiphertext = File(directory, StateFileStore.ENCRYPTED_FILE).readBytes()

        val viewModel = AppViewModel(Application(), store, vault, monitor, service)
        awaitUntil { viewModel.state.value.initialized }
        viewModel.clearAndResetIdentity()
        awaitUntil {
            viewModel.state.value.pendingDelete?.attempts == 1 &&
                !viewModel.deleteInFlight.value
        }

        val blocked = viewModel.state.value
        assertEquals(SessionDeletionState.PENDING_DELETE, blocked.sessionDeletionState)
        assertEquals(AppMode.LIVE, blocked.mode)
        assertEquals(1, service.calls.size)
        val persistedPending = (StateFileStore(directory, provider).load() as StateLoadResult.Loaded).state
        assertEquals(SESSION_ID, persistedPending.pendingDelete?.sessionId)
        val firstKey = persistedPending.pendingDelete?.idempotencyKey.orEmpty()
        assertTrue(firstKey.matches(Regex("^[0-9a-f]{32}$")))
        val onDisk = File(directory, StateFileStore.ENCRYPTED_FILE).readBytes().toString(Charsets.ISO_8859_1)
        assertFalse(onDisk.contains(SESSION_ID))
        assertFalse(onDisk.contains(firstKey))
        assertFalse(onDisk.contains(MEMORY_SECRET))
        assertFalse(onDisk.contains(ACCESS_TOKEN))

        // Every ordinary action is rejected before any state or network mutation.
        assertFalse(viewModel.updateBaseUrl("https://example.invalid"))
        viewModel.switchMode(AppMode.DEMO)
        viewModel.updateBrief(TravelBrief(destination = "成都"))
        viewModel.submitPlan()
        viewModel.setMemoryConsent(false)
        viewModel.addMemory(com.tripassistant.app.domain.model.MemoryDraft(title = "blocked", content = "blocked"))
        viewModel.searchMemories("private")
        viewModel.searchRag("西湖")
        viewModel.submitEditInstruction("改下午")
        viewModel.restoreVersion(1)
        assertEquals(blocked.baseUrl, viewModel.state.value.baseUrl)
        assertEquals(blocked.brief, viewModel.state.value.brief)
        assertEquals(blocked.memories, viewModel.state.value.memories)
        assertEquals(blocked.ragSearch, viewModel.state.value.ragSearch)
        assertEquals(blocked.activeTask, viewModel.state.value.activeTask)
        assertEquals(blocked.proposals, viewModel.state.value.proposals)
        assertEquals(AppMode.LIVE, viewModel.state.value.mode)
        assertEquals(1, service.calls.size)

        viewModel.retryPendingDelete()
        awaitUntil {
            viewModel.state.value.sessionDeletionState == SessionDeletionState.ACTIVE &&
                !viewModel.deleteInFlight.value
        }

        assertEquals(2, service.calls.size)
        assertEquals(SESSION_ID, service.calls[0].first)
        assertEquals(service.calls[0], service.calls[1])
        assertEquals(firstKey, service.calls[1].second)
        assertTrue(vault.clearCount >= 1)
        assertNull(viewModel.state.value.pendingDelete)
        assertFalse(viewModel.state.value.memories.any { it.content == MEMORY_SECRET })
        assertNotEquals(SESSION_ID, viewModel.state.value.identity.sessionId)
        assertTrue(viewModel.state.value.identity.sessionId.startsWith("sess_demo_"))
        assertTrue(runCatching { StatePayloadCipher(provider).decrypt(originalCiphertext) }.isFailure)

        val restarted = StateFileStore(directory, provider).load() as StateLoadResult.Loaded
        assertNull(restarted.state.pendingDelete)
        assertFalse(restarted.state.memories.any { it.content == MEMORY_SECRET })
        assertTrue(runCatching { StatePayloadCipher(provider).decrypt(originalCiphertext) }.isFailure)
    }

    @Test
    fun `cold start restores pending delete then network recovery retries original key without exposing data`() = runBlocking {
        val directory = temporaryFolder.newFolder("viewmodel-cold-start")
        val provider = TestKeyProvider()
        val store = StateFileStore(directory, provider)
        val vault = RecordingVault(
            mapOf(
                "anonymous_access_token" to ACCESS_TOKEN,
                "device_credential" to DEVICE_CREDENTIAL,
            ),
        )
        val monitor = FakeNetworkMonitor()
        val service = DeleteService(failures = 1)
        val pending = liveState().copy(
            pendingDelete = PendingDelete(
                sessionId = SESSION_ID,
                idempotencyKey = IDEMPOTENCY_KEY,
                requestedAt = "2026-12-25T09:00:00Z",
                attempts = 1,
                lastAttemptAt = "2026-12-25T09:00:01Z",
            ),
        )
        store.save(pending)
        val oldCiphertext = File(directory, StateFileStore.ENCRYPTED_FILE).readBytes()

        val viewModel = AppViewModel(Application(), store, vault, monitor, service)
        awaitUntil {
            viewModel.state.value.initialized &&
                viewModel.state.value.pendingDelete?.attempts == 2 &&
                !viewModel.deleteInFlight.value
        }

        assertTrue(monitor.started)
        assertEquals(1, service.calls.size)
        assertEquals(IDEMPOTENCY_KEY, service.calls.single().second)
        val afterColdRestart = viewModel.state.value
        assertEquals(SessionDeletionState.PENDING_DELETE, afterColdRestart.sessionDeletionState)
        assertEquals("DELETE_NETWORK_UNAVAILABLE", afterColdRestart.pendingDelete?.lastErrorCode)
        assertTrue(afterColdRestart.isDeleteBlocked)
        val diskAfterFailure = (StateFileStore(directory, provider).load() as StateLoadResult.Loaded).state
        assertEquals(2, diskAfterFailure.pendingDelete?.attempts)
        assertEquals(IDEMPOTENCY_KEY, diskAfterFailure.pendingDelete?.idempotencyKey)

        viewModel.switchMode(AppMode.DEMO)
        assertFalse(viewModel.updateBaseUrl("https://example.invalid"))
        viewModel.searchRag("不应发送")
        assertEquals(SessionDeletionState.PENDING_DELETE, viewModel.state.value.sessionDeletionState)
        assertEquals(1, service.calls.size)
        assertEquals(afterColdRestart.ragSearch, viewModel.state.value.ragSearch)

        monitor.emitAvailable()
        awaitUntil {
            viewModel.state.value.sessionDeletionState == SessionDeletionState.ACTIVE &&
                !viewModel.deleteInFlight.value
        }

        assertEquals(2, service.calls.size)
        assertEquals(service.calls[0], service.calls[1])
        assertEquals(IDEMPOTENCY_KEY, service.calls[1].second)
        assertTrue(vault.clearCount >= 1)
        assertNull(viewModel.state.value.pendingDelete)
        assertFalse(viewModel.state.value.memories.any { it.content == MEMORY_SECRET })
        assertTrue(runCatching { StatePayloadCipher(provider).decrypt(oldCiphertext) }.isFailure)
        val diskAfterSuccess = (StateFileStore(directory, provider).load() as StateLoadResult.Loaded).state
        assertNull(diskAfterSuccess.pendingDelete)
        assertFalse(diskAfterSuccess.memories.any { it.content == MEMORY_SECRET })
    }

    private fun liveState(): AppState = DemoFixtures.initialState().copy(
        mode = AppMode.DEMO,
        connection = ConnectionStatus.OFFLINE,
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
                content = MEMORY_SECRET,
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

    private suspend fun awaitUntil(
        timeoutMs: Long = 8_000,
        condition: () -> Boolean,
    ) {
        val deadline = System.nanoTime() + timeoutMs * 1_000_000
        while (!condition()) {
            check(System.nanoTime() < deadline) { "Timed out waiting for ViewModel state" }
            delay(10)
        }
    }

    companion object {
        const val SESSION_ID = "sess_01JFP1Y8Z7Q8N5T6V4M3K2A1B0"
        const val IDEMPOTENCY_KEY = "0123456789abcdef0123456789abcdef"
        const val ACCESS_TOKEN = "ATK_PRIVATE_ACCESS_TOKEN_SENTINEL"
        const val DEVICE_CREDENTIAL = "DVC_PRIVATE_DEVICE_CREDENTIAL_SENTINEL"
        const val MEMORY_SECRET = "PRIVATE_MEMORY_SENTINEL"

        fun receipt(sessionId: String): DeletionReceiptDto = DeletionReceiptDto(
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
