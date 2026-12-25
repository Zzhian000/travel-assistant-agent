package com.tripassistant.app.data.remote

import com.tripassistant.app.domain.model.RagStatus
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/**
 * Maps the frozen Operations /ready contract to the local RAG status model.
 * Contract key rag_local is preferred; legacy/demo key rag is accepted as a read-only alias.
 */
object RagContractMapper {
    fun fromReady(response: ReadyResponseDto): RagStatus {
        val ragCheck = response.checks["rag_local"] ?: response.checks["rag"]
        val configured = ragCheck?.status in setOf("ok", "mock", "seed_demo")
        val activeProvider = response.capabilities.str("rag_provider")
            ?: if (configured) "local" else "unavailable"
        val warnings = buildList {
            if (response.degraded) add("后端处于降级模式，部分事实可能不可用。")
            if (ragCheck?.status == "error" || ragCheck?.status == "skipped") {
                add("受控知识库检查未通过：${ragCheck.code ?: ragCheck.status}")
            }
        }
        return RagStatus(
            activeProvider = activeProvider,
            configuredProvider = response.capabilities.str("configured_rag_provider") ?: activeProvider,
            configured = configured,
            localDocuments = response.capabilities.int("local_documents") ?: -1,
            localChunks = response.capabilities.int("local_chunks") ?: -1,
            warnings = warnings,
            degraded = response.degraded || ragCheck?.status == "degraded",
        )
    }

    private fun JsonObject.str(name: String): String? =
        (this[name] as? JsonPrimitive)?.contentOrNull

    private fun JsonObject.int(name: String): Int? =
        (this[name] as? JsonPrimitive)?.contentOrNull?.toIntOrNull()
}
