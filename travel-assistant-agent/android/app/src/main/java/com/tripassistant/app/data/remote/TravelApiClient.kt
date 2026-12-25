package com.tripassistant.app.data.remote

import android.util.Log
import com.tripassistant.app.domain.model.TravelBrief
import com.tripassistant.app.domain.model.MemoryDraft
import com.tripassistant.app.domain.model.RagHit
import com.tripassistant.app.domain.model.RagStatus
import com.tripassistant.app.data.repository.SessionDeletionService
import com.tripassistant.app.ui.ContractLabels
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import java.time.Duration
import java.util.UUID

class ApiException(
    val code: String,
    override val message: String,
    val httpStatus: Int,
    val retryable: Boolean = false,
    val traceId: String = "",
    val fieldErrors: List<FieldErrorDto> = emptyList(),
    val details: JsonObject = JsonObject(emptyMap()),
) : Exception(message)

data class AuthSessionResult(
    val accessToken: String,
    val deviceCredential: String,
    val expiresAt: String,
    val sessionId: String,
    val deviceScopeId: String,
    val consent: MemoryConsentDto,
)

data class MemoryApiResult(
    val memories: List<RemoteMemoryDto>,
    val consent: MemoryConsentDto,
)

class TravelApiClient(
    baseUrl: String,
    private val applicationVersion: String = "1.0.0",
    private val buildNumber: Int = 1,
) : SessionDeletionService {
    private val normalizedBase = normalizeBaseUrl(baseUrl)
    private val json = Json {
        ignoreUnknownKeys = true
        encodeDefaults = true
        explicitNulls = false
        isLenient = false
    }
    private val mediaType = "application/json; charset=utf-8".toMediaType()
    private val client = OkHttpClient.Builder()
        .connectTimeout(Duration.ofSeconds(8))
        .readTimeout(Duration.ofSeconds(20))
        .writeTimeout(Duration.ofSeconds(15))
        .callTimeout(Duration.ofSeconds(35))
        .retryOnConnectionFailure(true)
        .build()
    private val sseClient = client.newBuilder()
        .readTimeout(Duration.ZERO)
        .callTimeout(Duration.ZERO)
        .build()

    @Volatile
    private var bearerToken: String? = null

    @Volatile
    private var deviceCredential: String? = null

    fun setCredentials(accessToken: String?, credential: String?) {
        bearerToken = accessToken
        deviceCredential = credential
    }

    fun hasCredentials(): Boolean = !bearerToken.isNullOrBlank()

    suspend fun health(): HealthResponseDto = request(
        method = "GET",
        path = "/health",
        authenticated = false,
    )

    suspend fun bootstrapAnonymous(installationId: String, credential: String? = null): AuthSessionResult {
        val payload = AnonymousAuthRequestDto(
            installation_id = installationId,
            client = ClientInfoDto(
                app_version = applicationVersion,
                build_number = buildNumber,
            ),
        )
        val response: AnonymousAuthResponseDto = request(
            method = "POST",
            path = "/auth/anonymous",
            body = json.encodeToString(payload),
            authenticated = false,
            extraHeaders = buildMap {
                if (!credential.isNullOrBlank()) put("X-Device-Credential", credential)
                put("Idempotency-Key", idempotencyKey())
            },
        )
        setCredentials(response.access_token, response.device_credential)
        return AuthSessionResult(
            accessToken = response.access_token,
            deviceCredential = response.device_credential,
            expiresAt = response.expires_at,
            sessionId = response.session.session_id,
            deviceScopeId = response.session.device_scope_id,
            consent = response.memory_consent,
        )
    }

    suspend fun createTripPlan(
        brief: TravelBrief,
        retryOfTaskId: String? = null,
        tripId: String? = null,
        idempotencyKey: String = idempotencyKey(),
    ): TaskAcceptedDto {
        val inputMode = when {
            brief.naturalLanguage.isNotBlank() && brief.destination.isNotBlank() -> "hybrid"
            brief.naturalLanguage.isNotBlank() -> "natural_language"
            else -> "form"
        }
        val payload = TripPlanCreateRequestDto(
            input_mode = inputMode,
            raw_text = brief.naturalLanguage.takeIf { it.isNotBlank() },
            brief = BriefContractMapper.toDto(brief),
            retry_of_task_id = retryOfTaskId,
            trip_id = tripId,
        )
        return request(
            method = "POST",
            path = "/trips/plan",
            body = json.encodeToString(payload),
            extraHeaders = mapOf("Idempotency-Key" to idempotencyKey),
        )
    }

    suspend fun getTask(taskId: String): TaskSnapshotDto =
        request(method = "GET", path = "/tasks/${taskId.pathPart()}")

    suspend fun clarify(
        taskId: String,
        interruptId: String,
        answers: Map<String, String>,
    ): TaskSnapshotDto {
        val payload = ClarificationSubmitRequestDto(
            interrupt_id = interruptId,
            answer_id = UUID.randomUUID().toString(),
            answers = answers.entries.map { (questionId, answer) ->
                ClarificationAnswerDto(question_id = questionId, text = answer)
            },
        )
        return request(
            method = "POST",
            path = "/tasks/${taskId.pathPart()}/clarify",
            body = json.encodeToString(payload),
            extraHeaders = mapOf("Idempotency-Key" to idempotencyKey()),
        )
    }

    suspend fun cancelTask(taskId: String): CancelTaskResponseDto =
        request(
            method = "POST",
            path = "/tasks/${taskId.pathPart()}/cancel",
            body = "{}",
            extraHeaders = mapOf("Idempotency-Key" to idempotencyKey()),
        )

    suspend fun streamTaskEvents(
        taskId: String,
        lastEventId: Int?,
        onFrame: suspend (String) -> Unit,
    ) = withContext(Dispatchers.IO) {
        val startedAt = System.currentTimeMillis()
        val request = Request.Builder()
            .url("$normalizedBase/tasks/${taskId.pathPart()}/events")
            .header("Accept", "text/event-stream")
            .applyAuth()
            .apply {
                if (lastEventId != null && lastEventId > 0) {
                    header("Last-Event-ID", lastEventId.toString())
                }
            }
            .build()
        sseClient.newCall(request).execute().use { response ->
            logRequest("GET", "/tasks/{task_id}/events", response.code, System.currentTimeMillis() - startedAt)
            if (!response.isSuccessful) throw response.toApiException()
            val reader = response.body.byteStream().bufferedReader(Charsets.UTF_8)
            val frame = StringBuilder()
            while (true) {
                val line = reader.readLine() ?: break
                if (line.isBlank()) {
                    if (frame.isNotBlank()) {
                        onFrame(frame.toString())
                        frame.clear()
                    }
                } else {
                    if (frame.isNotEmpty()) frame.append('\n')
                    frame.append(line)
                }
            }
            if (frame.isNotBlank()) onFrame(frame.toString())
        }
    }

    suspend fun getTrip(tripId: String, version: Int? = null): TripSnapshotDto {
        val query = version?.let { "?version=$it" }.orEmpty()
        return request(method = "GET", path = "/trips/${tripId.pathPart()}$query")
    }

    suspend fun getVersions(tripId: String): VersionListDto =
        request(method = "GET", path = "/trips/${tripId.pathPart()}/versions")

    suspend fun createEditProposal(tripId: String, baseVersion: Int, instruction: String): TaskAcceptedDto {
        val payload = EditProposalCreateRequestDto(
            base_version = baseVersion,
            instruction = instruction,
        )
        return request(
            method = "POST",
            path = "/trips/${tripId.pathPart()}/edit-proposals",
            body = json.encodeToString(payload),
            extraHeaders = mapOf("Idempotency-Key" to idempotencyKey()),
        )
    }

    suspend fun getEditProposal(tripId: String, proposalId: String): EditProposalDto =
        request(
            method = "GET",
            path = "/trips/${tripId.pathPart()}/edit-proposals/${proposalId.pathPart()}",
        )

    suspend fun confirmProposal(
        tripId: String,
        proposalId: String,
        baseVersion: Int,
    ): ProposalCommitResultDto {
        val payload = ConfirmProposalRequestDto(expected_current_plan_version = baseVersion)
        return request(
            method = "POST",
            path = "/trips/${tripId.pathPart()}/edit-proposals/${proposalId.pathPart()}/confirm",
            body = json.encodeToString(payload),
            extraHeaders = mapOf(
                "Idempotency-Key" to idempotencyKey(),
                "If-Match" to "\"plan-$baseVersion\"",
            ),
        )
    }

    suspend fun rejectProposal(tripId: String, proposalId: String, reason: String?): EditProposalDto {
        val payload = RejectProposalRequestDto(reason = reason)
        return request(
            method = "POST",
            path = "/trips/${tripId.pathPart()}/edit-proposals/${proposalId.pathPart()}/reject",
            body = json.encodeToString(payload),
            extraHeaders = mapOf("Idempotency-Key" to idempotencyKey()),
        )
    }

    suspend fun restoreVersion(
        tripId: String,
        version: Int,
        expectedCurrentVersion: Int,
        reason: String,
    ): RestoreVersionResultDto {
        val payload = RestoreVersionRequestDto(
            expected_current_plan_version = expectedCurrentVersion,
            reason = reason,
        )
        return request(
            method = "POST",
            path = "/trips/${tripId.pathPart()}/versions/$version/restore",
            body = json.encodeToString(payload),
            extraHeaders = mapOf(
                "Idempotency-Key" to idempotencyKey(),
                "If-Match" to "\"plan-$expectedCurrentVersion\"",
            ),
        )
    }

    suspend fun getMemoryConsent(): MemoryConsentDto =
        request(method = "GET", path = "/memories/consent")

    suspend fun updateMemoryConsent(granted: Boolean, policyVersion: String): MemoryConsentDto {
        val payload = MemoryConsentUpdateRequestDto(
            policy_version = policyVersion.ifBlank { "memory-policy-v1" },
            categories = MemoryCategoryConsentDto(
                episodic = granted,
                semantic = granted,
                preference = granted,
            ),
        )
        return request(
            method = "PUT",
            path = "/memories/consent",
            body = json.encodeToString(payload),
            extraHeaders = mapOf("Idempotency-Key" to idempotencyKey()),
        )
    }

    suspend fun listMemories(): MemoryApiResult {
        val result: MemoryListDto = request(method = "GET", path = "/memories")
        return MemoryApiResult(result.items, result.consent)
    }

    suspend fun createMemory(draft: MemoryDraft): RemoteMemoryDto {
        val key = slug(draft.title)
        val payload = MemoryCreateRequestDto(
            kind = draft.kind,
            namespace = "travel.${draft.kind}",
            key = key,
            value = buildJsonObject { put("text", draft.content) },
            summary = draft.title,
            importance = draft.confidence,
        )
        return request(
            method = "POST",
            path = "/memories",
            body = json.encodeToString(payload),
            extraHeaders = mapOf("Idempotency-Key" to idempotencyKey()),
        )
    }

    suspend fun patchMemory(id: String, draft: MemoryDraft, revision: Int): RemoteMemoryDto {
        val payload = MemoryPatchRequestDto(
            value = buildJsonObject { put("text", draft.content) },
            summary = draft.title,
            importance = draft.confidence,
        )
        return request(
            method = "PATCH",
            path = "/memories/${id.pathPart()}",
            body = json.encodeToString(payload),
            extraHeaders = mapOf(
                "Idempotency-Key" to idempotencyKey(),
                "If-Match" to "\"mem-$revision\"",
            ),
        )
    }

    suspend fun deleteMemory(id: String): DeletionReceiptDto? {
        val response = execute(
            method = "DELETE",
            path = "/memories/${id.pathPart()}",
            extraHeaders = mapOf("Idempotency-Key" to idempotencyKey()),
        )
        return runCatching { json.decodeFromString<DeletionReceiptDto>(response) }.getOrNull()
    }

    suspend fun clearMemories(): DeletionReceiptDto = request(
        method = "DELETE",
        path = "/memories?confirm=true",
        extraHeaders = mapOf("Idempotency-Key" to idempotencyKey()),
    )

    override suspend fun deleteSession(sessionId: String, idempotencyKey: String): DeletionReceiptDto = request(
        method = "DELETE",
        path = "/sessions/${sessionId.pathPart()}",
        extraHeaders = mapOf("Idempotency-Key" to idempotencyKey),
    )

    suspend fun getRagStatus(): RagStatus {
        val response: ReadyResponseDto = request(
            method = "GET",
            path = "/ready",
            authenticated = false,
        )
        return RagContractMapper.fromReady(response)
    }

    suspend fun searchRag(query: String): Pair<List<RagHit>, List<String>> {
        val response: RagSearchResponseDto = request(
            method = "POST",
            path = "/rag/search",
            body = json.encodeToString(RagSearchRequestDto(query = query)),
        )
        val warnings = buildList {
            if (response.coverage_note.isNotBlank()) add(response.coverage_note)
            if (response.degraded) add("知识服务处于降级检索模式")
        }
        val hits = response.results.map {
            RagHit(
                chunkId = it.chunk_id,
                documentId = it.document_id,
                title = it.title,
                snippet = it.snippet.ifBlank { it.text },
                source = "${ContractLabels.sourceClass(it.source_class)} · ${ContractLabels.provider(response.provider)}",
                score = it.score,
                provider = response.provider,
                isDemoSeed = it.source_class == "seed_demo",
            )
        }
        return hits to warnings
    }

    private suspend inline fun <reified T> request(
        method: String,
        path: String,
        body: String? = null,
        authenticated: Boolean = true,
        extraHeaders: Map<String, String> = emptyMap(),
    ): T = withContext(Dispatchers.IO) {
        val raw = execute(method, path, body, authenticated, extraHeaders)
        if (raw.isBlank()) throw ApiException("EMPTY_RESPONSE", "服务返回了空响应", 200)
        try {
            json.decodeFromString<T>(raw)
        } catch (error: Exception) {
            throw ApiException(
                code = "RESPONSE_SCHEMA_MISMATCH",
                message = "后端响应与 v1 契约不一致，已保留本地数据",
                httpStatus = 200,
                retryable = false,
            )
        }
    }

    private fun execute(
        method: String,
        path: String,
        body: String? = null,
        authenticated: Boolean = true,
        extraHeaders: Map<String, String> = emptyMap(),
    ): String {
        val startedAt = System.currentTimeMillis()
        val requestBuilder = Request.Builder()
            .url("$normalizedBase${path.ensureLeadingSlash()}")
            .header("Accept", "application/json")
        if (authenticated) requestBuilder.applyAuth()
        extraHeaders.forEach { (key, value) -> requestBuilder.header(key, value) }
        val requestBody = when {
            body != null -> body.toRequestBody(mediaType)
            method in setOf("POST", "PUT", "PATCH") -> "{}".toRequestBody(mediaType)
            else -> null
        }
        requestBuilder.method(method, requestBody)
        client.newCall(requestBuilder.build()).execute().use { response ->
            logRequest(method, sanitizeRequestPath(path), response.code, System.currentTimeMillis() - startedAt)
            if (!response.isSuccessful) throw response.toApiException()
            return response.body.string()
        }
    }

    private fun Request.Builder.applyAuth(): Request.Builder = apply {
        bearerToken?.takeIf { it.isNotBlank() }?.let { header("Authorization", "Bearer $it") }
    }

    private fun Response.toApiException(): ApiException {
        val raw = body.string()
        val parsed = runCatching {
            json.decodeFromString<ErrorEnvelopeDto>(raw).error
        }.getOrNull()
        return ApiException(
            code = parsed?.code ?: "HTTP_${code}",
            message = localizedMessage(parsed?.code, parsed?.message ?: "服务请求失败"),
            httpStatus = code,
            retryable = parsed?.retryable ?: (code >= 500 || code == 429),
            traceId = parsed?.trace_id.orEmpty(),
            fieldErrors = parsed?.field_errors.orEmpty(),
            details = parsed?.details ?: JsonObject(emptyMap()),
        )
    }

    private fun slug(value: String): String {
        val ascii = value.lowercase().replace(Regex("[^a-z0-9]+"), "_").trim('_')
        return ascii.ifBlank { "memory_${UUID.randomUUID().toString().take(8).replace("-", "")}" }
            .take(64)
            .let { if (it.firstOrNull()?.isLetter() == true) it else "m_$it" }
    }

    private fun String.pathPart(): String = java.net.URLEncoder.encode(this, Charsets.UTF_8.name())
    private fun String.ensureLeadingSlash(): String = if (startsWith("/")) this else "/$this"
    private fun idempotencyKey(): String = UUID.randomUUID().toString().replace("-", "")

    /**
     * Safe request log: method, route template, status and latency only.
     * Bodies, query values, bearer tokens, device credentials and memory/trip text are never logged.
     */
    private fun logRequest(method: String, routeTemplate: String, status: Int, elapsedMs: Long) {
        runCatching { Log.i(LOG_TAG, "$method $routeTemplate -> $status (${elapsedMs}ms)") }
    }

    companion object {
        private const val DEFAULT_API_PATH = "/api/v1"
        private const val LOG_TAG = "TravelApi"

        internal fun sanitizeRequestPath(path: String): String {
            val withoutQuery = path.substringBefore('?').substringBefore('#')
            return Regex("/((?:task|trip|sess|mem|prop|ret|intr)_[A-Za-z0-9_-]+)")
                .replace(withoutQuery, "/{id}")
        }

        fun normalizeBaseUrl(raw: String): String {
            val trimmed = raw.trim().trimEnd('/')
            val parsed = trimmed.toHttpUrlOrNull()
                ?: throw IllegalArgumentException("请输入有效的 http(s) 后端地址")
            require(parsed.scheme == "https" || parsed.scheme == "http") {
                "后端地址仅支持 http 或 https"
            }
            val normalized = if (parsed.encodedPath.trimEnd('/').endsWith(DEFAULT_API_PATH)) {
                trimmed
            } else {
                "${parsed.scheme}://${parsed.host}${if (parsed.port != 80 && parsed.port != 443) ":${parsed.port}" else ""}$DEFAULT_API_PATH"
            }
            return normalized.trimEnd('/')
        }

        fun localizedMessage(code: String?, fallback: String): String = when (code) {
            "PLAN_VERSION_CONFLICT" -> "行程已被其他操作更新，请同步最新版本后重试"
            "PROPOSAL_NOT_READY", "PROPOSAL_STATE_CONFLICT" -> "该调整提案已失效或已处理"
            "MEMORY_VERSION_CONFLICT" -> "这条记忆已被更新，请刷新后再编辑"
            "MEMORY_CONSENT_REQUIRED" -> "请先开启长期记忆授权"
            "RATE_LIMITED" -> "请求过于频繁，请稍后重试"
            "PROVIDER_UNAVAILABLE", "DEPENDENCY_NOT_READY" -> "后端依赖暂不可用，可重试或切换演示模式"
            "AUTH_REQUIRED", "TOKEN_EXPIRED", "UNAUTHORIZED" -> "匿名会话已失效，请重新连接"
            else -> ContractLabels.errorKey(fallback)
                ?: fallback.takeIf { it.isNotBlank() && !it.startsWith("error.") }
                ?: "请求未能完成，请重试"
        }
    }
}
