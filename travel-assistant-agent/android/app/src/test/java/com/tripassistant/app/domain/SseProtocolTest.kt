package com.tripassistant.app.domain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SseProtocolTest {
    @Test
    fun `parser handles id event retry multiline data and comments`() {
        val frame = """
            : keep-alive
            id: 7
            event: node.finished
            retry: 1500
            data: {"task_id":"task_1","seq":7,"event":"node.finished",
            data: "node":"plan","ts":"2026-12-25T10:00:00Z","payload":{"message":"完成"}}
        """.trimIndent()
        val raw = SseParser.parseFrame(frame)
        assertNotNull(raw)
        assertEquals("7", raw!!.id)
        assertEquals("node.finished", raw.event)
        assertEquals(1500L, raw.retryMs)
        val event = SseParser.toTaskEvent(raw)
        assertEquals(7, event?.seq)
        assertEquals("plan", event?.node)
        assertEquals("完成", event?.message)
    }

    @Test
    fun `duplicate and replayed events are removed and resume header advances`() {
        val accumulator = SseEventAccumulator()
        val result = accumulator.acceptAll(
            listOf(frame(1), frame(2), frame(2), frame(1), frame(3)),
        )
        assertEquals(listOf(1, 2, 3), result.events.map { it.seq })
        assertEquals(2, result.duplicates)
        assertEquals(3, result.lastEventId)
        assertEquals("3", accumulator.resumeHeader())
        assertTrue(accumulator.acceptMany(frame(3)).isEmpty())
    }

    @Test
    fun `sequence gap is buffered until missing event arrives`() {
        val accumulator = SseEventAccumulator(initialLastEventId = 4)
        val afterFirst = accumulator.acceptMany(frame(6))
        assertTrue(afterFirst.isEmpty())
        assertEquals(4, accumulator.lastEventId)
        assertEquals("4", accumulator.resumeHeader())
        val recovered = accumulator.acceptMany(frame(5))
        assertEquals(listOf(5, 6), recovered.map { it.seq })
        assertEquals(6, accumulator.lastEventId)
    }

    @Test
    fun `malformed frame without usable seq is rejected`() {
        val raw = SseParser.parseFrame("event: message\ndata: not-json")!!
        assertNull(SseParser.toTaskEvent(raw))
    }

    private fun frame(seq: Int) = RawSseFrame(
        id = seq.toString(),
        event = "node.started",
        data = """{"task_id":"task_1","seq":$seq,"event":"node.started","node":"plan","ts":"2026-12-25T10:00:00Z","payload":{"message":"step $seq"}}""",
        retryMs = null,
    )
}
