package com.tripassistant.app.data.repository

import com.tripassistant.app.data.remote.ApiException
import com.tripassistant.app.data.remote.DeletionReceiptDto
import com.tripassistant.app.domain.model.AppMode
import com.tripassistant.app.domain.model.AppState
import com.tripassistant.app.domain.model.ConnectionStatus
import com.tripassistant.app.domain.model.PendingDelete
import kotlinx.coroutines.CancellationException
import java.time.Instant
import java.util.UUID

interface SessionDeletionService {
    suspend fun deleteSession(sessionId: String, idempotencyKey: String): DeletionReceiptDto
}

sealed interface SessionDeletionAttempt {
    data class Pending(
        val state: AppState,
        val persisted: Boolean,
        val errorCode: String,
        val message: String,
    ) : SessionDeletionAttempt

    data class Confirmed(
        val receipt: DeletionReceiptDto,
        val confirmedAt: String,
    ) : SessionDeletionAttempt
}

/**
 * Persists the destructive-operation intent before sending DELETE /sessions/{id}.
 * The exact idempotency key is reused on every retry, including after process restart.
 */
class SessionDeletionRepository(
    private val persist: suspend (AppState) -> Unit,
    private val clock: () -> String = { Instant.now().toString() },
    private val keyFactory: () -> String = { UUID.randomUUID().toString().replace("-", "") },
) {
    suspend fun prepare(state: AppState): Result<AppState> {
        state.pendingDelete?.let { return Result.success(state) }
        val sessionId = state.identity.sessionId
        if (!SESSION_ID.matches(sessionId)) {
            return Result.failure(IllegalArgumentException("缺少可清除的匿名会话标识"))
        }
        val idempotencyKey = keyFactory()
        if (!IDEMPOTENCY_KEY.matches(idempotencyKey)) {
            return Result.failure(IllegalStateException("幂等键格式不符合契约"))
        }
        val pending = PendingDelete(
            sessionId = sessionId,
            idempotencyKey = idempotencyKey,
            requestedAt = clock(),
        )
        val next = state.copy(
            mode = AppMode.LIVE,
            connection = ConnectionStatus.CONNECTING,
            pendingDelete = pending,
            showConsentPrompt = false,
            errorBanner = null,
            globalMessage = null,
        )
        return runCatching {
            persist(next)
            next
        }.recoverCatching {
            throw IllegalStateException("无法安全保存待清除记录，尚未发送服务端清除请求", it)
        }
    }

    suspend fun retry(
        state: AppState,
        service: SessionDeletionService,
        onConfirmed: suspend () -> Unit,
    ): SessionDeletionAttempt {
        val pending = state.pendingDelete
            ?: return SessionDeletionAttempt.Pending(
                state = state,
                persisted = true,
                errorCode = "DELETE_NOT_PENDING",
                message = "当前没有待完成的会话清除。",
            )
        if (!SESSION_ID.matches(pending.sessionId) || !IDEMPOTENCY_KEY.matches(pending.idempotencyKey)) {
            return recordFailure(
                state = state,
                pending = pending,
                failure = Failure(
                    code = "PENDING_DELETE_INVALID",
                    message = "待清除记录格式异常，已继续阻断普通请求；请更新应用后再试。",
                ),
            )
        }

        val attemptAt = clock()
        val attempted = pending.copy(
            attempts = pending.attempts + 1,
            lastAttemptAt = attemptAt,
            lastErrorCode = null,
            lastErrorMessage = null,
        )
        val receipt = try {
            service.deleteSession(pending.sessionId, pending.idempotencyKey)
        } catch (error: CancellationException) {
            throw error
        } catch (error: Throwable) {
            return recordFailure(state, attempted, classify(error))
        }
        if (!receipt.confirms(pending.sessionId)) {
            return recordFailure(
                state = state,
                pending = attempted,
                failure = Failure(
                    code = "DELETE_RECEIPT_INVALID",
                    message = "服务端响应未包含有效的会话删除回执；本机数据继续保留并阻断旧会话。",
                ),
            )
        }

        val serverConfirmed = attempted.copy(serverConfirmedAt = attemptAt)
        return try {
            onConfirmed()
            SessionDeletionAttempt.Confirmed(receipt, attemptAt)
        } catch (error: CancellationException) {
            throw error
        } catch (_: Throwable) {
            recordFailure(
                state = state,
                pending = serverConfirmed,
                failure = Failure(
                    code = "LOCAL_CLEANUP_PENDING",
                    message = "服务端已确认清除，但本机密文重建未完成；请重试以继续销毁并初始化新身份。",
                ),
            )
        }
    }

    private suspend fun recordFailure(
        state: AppState,
        pending: PendingDelete,
        failure: Failure,
    ): SessionDeletionAttempt.Pending {
        val nextPending = pending.copy(
            lastErrorCode = failure.code,
            lastErrorMessage = failure.message,
        )
        val next = state.copy(
            mode = AppMode.LIVE,
            connection = ConnectionStatus.OFFLINE,
            pendingDelete = nextPending,
            connectionInfo = state.connectionInfo.copy(
                checkedAt = clock(),
                message = "清除尚未确认；网络恢复后将优先使用原幂等键重试",
            ),
            errorBanner = null,
        )
        val persisted = runCatching { persist(next) }.isSuccess
        return SessionDeletionAttempt.Pending(
            state = next,
            persisted = persisted,
            errorCode = if (persisted) failure.code else "PENDING_DELETE_PERSIST_FAILED",
            message = if (persisted) {
                failure.message
            } else {
                "${failure.message} 同时本地记录保存失败，请保持应用开启并检查存储空间。"
            },
        )
    }

    private fun classify(error: Throwable): Failure = when (error) {
        is ApiException -> {
            val code = error.code.takeIf { SAFE_ERROR_CODE.matches(it) } ?: "DELETE_SESSION_FAILED"
            when {
                code == "SESSION_CLEARED" -> Failure(
                    code = code,
                    message = "服务端已吊销该会话，但本次未取得可核验回执；将继续保留待清除记录并用原幂等键重试。",
                )
                code == "IDEMPOTENCY_IN_PROGRESS" -> Failure(
                    code = code,
                    message = "服务端仍在处理同一次清除请求，请稍后重试；不会生成重复删除。",
                )
                code == "IDEMPOTENCY_KEY_REUSED" -> Failure(
                    code = code,
                    message = "服务端判定幂等键与首次清除请求不一致；请保留现有记录并联系后端核对幂等实现。",
                )
                error.httpStatus == 429 || error.httpStatus >= 500 -> Failure(
                    code = code,
                    message = "服务端暂时不可用或正在限流，清除尚未确认；恢复后会自动优先重试。",
                )
                error.httpStatus == 401 -> Failure(
                    code = code,
                    message = "匿名会话鉴权暂不可用，未取得删除回执；本机数据不会提前清除。",
                )
                else -> Failure(
                    code = code,
                    message = "服务端未确认本次清除（HTTP ${error.httpStatus}，代码 $code）；待清除记录已保留。",
                )
            }
        }
        else -> Failure(
            code = "DELETE_NETWORK_UNAVAILABLE",
            message = "网络不可用或请求超时，清除尚未确认；请检查 Wi-Fi 或移动网络后重试。",
        )
    }

    private fun DeletionReceiptDto.confirms(sessionId: String): Boolean =
        deletion_id.isNotBlank() &&
            accepted_at.isNotBlank() &&
            resource_type == "session_scope" &&
            resource_id == sessionId &&
            status in setOf("completed", "pending_cleanup") &&
            logically_deleted &&
            cleared_categories.isNotEmpty()

    private data class Failure(
        val code: String,
        val message: String,
    )

    private companion object {
        val SESSION_ID = Regex("^sess_[A-Za-z0-9_-]+$")
        val IDEMPOTENCY_KEY = Regex("^[A-Za-z0-9._-]{16,128}$")
        val SAFE_ERROR_CODE = Regex("^[A-Z][A-Z0-9_]{2,63}$")
    }
}
