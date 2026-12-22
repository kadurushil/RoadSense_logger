package com.bajajauto.roadsense.recording

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

class ImuRingBufferTest {

    @Test
    fun testEnqueueAndDrainBinary() {
        val ring = ImuRingBuffer(capacity = 8)
        assertEquals(0, ring.availableToRead())
        assertEquals(0L, ring.droppedFrames)

        // Enqueue 3 items
        assertTrue(ring.enqueue(100L, 105L, 1000L, 0.1f, 0.2f, 9.8f, 0.01f, 0.02f, 0.03f, 0f, 0f, 0f, 1f, 0.05f, -0.05f, 0.01f))
        assertTrue(ring.enqueue(200L, 205L, 1010L, 0.2f, 0.3f, 9.7f, 0.02f, 0.03f, 0.04f, 0f, 0f, 0f, 1f, 0.06f, -0.04f, 0.02f))
        assertTrue(ring.enqueue(300L, 305L, 1020L, 0.3f, 0.4f, 9.6f, 0.03f, 0.04f, 0.05f, 0f, 0f, 0f, 1f, 0.07f, -0.03f, 0.03f))

        assertEquals(3, ring.availableToRead())

        val out = ByteArrayOutputStream()
        val batchBuf = ByteBuffer.allocate(ImuRingBuffer.RECORD_SIZE_BYTES * 10).order(ByteOrder.LITTLE_ENDIAN)

        val writtenStamps = mutableListOf<Long>()
        val drainedCount = ring.drainBinaryTo(out, batchBuf, maxBatch = 10) { slot, _ ->
            writtenStamps.add(slot.elapsedRealtimeNs)
        }

        assertEquals(3, drainedCount)
        assertEquals(0, ring.availableToRead())
        assertEquals(listOf(100L, 200L, 300L), writtenStamps)

        val bytes = out.toByteArray()
        assertEquals(3 * ImuRingBuffer.RECORD_SIZE_BYTES, bytes.size)

        val reader = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        // Record 0
        assertEquals(100L, reader.long)
        assertEquals(1000L, reader.long)
        assertEquals(0.1f, reader.float, 1e-6f)
        assertEquals(0.2f, reader.float, 1e-6f)
        assertEquals(9.8f, reader.float, 1e-6f)
        assertEquals(0.01f, reader.float, 1e-6f)
        assertEquals(0.02f, reader.float, 1e-6f)
        assertEquals(0.03f, reader.float, 1e-6f)
        assertEquals(0f, reader.float, 1e-6f)
        assertEquals(0f, reader.float, 1e-6f)
        assertEquals(0f, reader.float, 1e-6f)
        assertEquals(1f, reader.float, 1e-6f)
        assertEquals(0.05f, reader.float, 1e-6f)
        assertEquals(-0.05f, reader.float, 1e-6f)
        assertEquals(0.01f, reader.float, 1e-6f)

        // Record 1
        assertEquals(200L, reader.long)
        assertEquals(1010L, reader.long)
        assertEquals(0.2f, reader.float, 1e-6f)
        assertEquals(0.3f, reader.float, 1e-6f)
        assertEquals(9.7f, reader.float, 1e-6f)

        // Record 2 starts at offset 2 * 68 = 136
        reader.position(2 * ImuRingBuffer.RECORD_SIZE_BYTES)
        assertEquals(300L, reader.long)
        assertEquals(1020L, reader.long)
        assertEquals(0.3f, reader.float, 1e-6f)
    }

    @Test
    fun testCapacityOverflowAndDropCounting() {
        val ring = ImuRingBuffer(capacity = 4)

        // Fill to capacity
        for (i in 1..4) {
            assertTrue(ring.enqueue(i * 100L, 0L, 0L, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 1f, 0f, 0f, 0f))
        }
        assertEquals(4, ring.availableToRead())
        assertEquals(0L, ring.droppedFrames)

        // 5th enqueue must fail and increment droppedFrames
        assertFalse(ring.enqueue(500L, 0L, 0L, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 1f, 0f, 0f, 0f))
        assertEquals(1L, ring.droppedFrames)
        assertEquals(4, ring.availableToRead())

        // Drain 2 items
        val out = ByteArrayOutputStream()
        val batchBuf = ByteBuffer.allocate(ImuRingBuffer.RECORD_SIZE_BYTES * 4).order(ByteOrder.LITTLE_ENDIAN)
        val drained = ring.drainBinaryTo(out, batchBuf, maxBatch = 2) { _, _ -> }
        assertEquals(2, drained)
        assertEquals(2, ring.availableToRead())
        assertEquals(2 * ImuRingBuffer.RECORD_SIZE_BYTES, out.size())

        // Now enqueue should succeed again
        assertTrue(ring.enqueue(600L, 0L, 0L, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 1f, 0f, 0f, 0f))
        assertEquals(3, ring.availableToRead())
    }

    @Test
    fun testWrapAroundCircularIndexing() {
        val ring = ImuRingBuffer(capacity = 4)
        val out = ByteArrayOutputStream()
        val batchBuf = ByteBuffer.allocate(ImuRingBuffer.RECORD_SIZE_BYTES * 4).order(ByteOrder.LITTLE_ENDIAN)

        // Push and drain multiple cycles to verify head/tail wrap past capacity
        for (cycle in 0 until 50) {
            for (i in 0 until 3) {
                val stamp = (cycle * 3 + i).toLong()
                assertTrue(ring.enqueue(stamp, 0L, 0L, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 1f, 0f, 0f, 0f))
            }
            out.reset()
            val drained = ring.drainBinaryTo(out, batchBuf, maxBatch = 3) { _, _ -> }
            assertEquals(3, drained)
            assertEquals(0, ring.availableToRead())
        }
        assertEquals(0L, ring.droppedFrames)
    }
}
