package com.bajajauto.roadsense.recording

import java.io.OutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.locks.LockSupport

/**
 * High-performance, lock-free, zero-allocation Single-Producer Single-Consumer (SPSC)
 * ring buffer specifically engineered for high-rate (100–104 Hz) real-time IMU frame recording.
 *
 * Pre-allocates all memory slots at initialization to eliminate runtime Garbage Collector
 * allocations on the sensor capture thread.
 *
 * Capacity is fixed to 4,096 slots (~40 seconds of continuous buffering at 104 Hz), ensuring
 * zero frame drops even during prolonged Android I/O stalls or heavy system load.
 */
class ImuRingBuffer(
    val capacity: Int = 4096
) {
    companion object {
        const val HEADER_MAGIC_0: Byte = 'R'.code.toByte()
        const val HEADER_MAGIC_1: Byte = 'I'.code.toByte()
        const val HEADER_MAGIC_2: Byte = 'M'.code.toByte()
        const val HEADER_MAGIC_3: Byte = 'M'.code.toByte()
        const val FORMAT_VERSION: Short = 1
        const val HEADER_SIZE_BYTES: Int = 16
        const val RECORD_SIZE_BYTES: Int = 68

        /**
         * Writes the 16-byte little-endian `RIMM` v1 file header:
         * magic `"RIMM"` (4B) + version (uint16) + recordSize (uint16) + flags (uint32) + reserved (uint32).
         */
        fun writeHeader(output: OutputStream) {
            val header = ByteBuffer.allocate(HEADER_SIZE_BYTES).order(ByteOrder.LITTLE_ENDIAN)
            header.put(HEADER_MAGIC_0)
            header.put(HEADER_MAGIC_1)
            header.put(HEADER_MAGIC_2)
            header.put(HEADER_MAGIC_3)
            header.putShort(FORMAT_VERSION)
            header.putShort(RECORD_SIZE_BYTES.toShort())
            header.putInt(0) // flags
            header.putInt(0) // reserved
            output.write(header.array(), 0, HEADER_SIZE_BYTES)
        }
    }

    init {
        require(capacity > 0 && (capacity and (capacity - 1)) == 0) {
            "Capacity must be a power of 2, got $capacity"
        }
    }

    private val mask = capacity - 1

    /**
     * Pre-allocated mutable slot representing one IMU sample.
     */
    class Slot {
        var elapsedRealtimeNs: Long = 0L
        var deliveryNs: Long = 0L
        var wallTimeMs: Long = 0L
        var ax: Float = 0f
        var ay: Float = 0f
        var az: Float = 0f
        var gx: Float = 0f
        var gy: Float = 0f
        var gz: Float = 0f
        var qx: Float = 0f
        var qy: Float = 0f
        var qz: Float = 0f
        var qw: Float = 1f
        var linAx: Float = 0f
        var linAy: Float = 0f
        var linAz: Float = 0f

        /**
         * Packs this slot into a 68-byte little-endian ROS2-aligned record (`<qq13f`).
         * Zero heap allocations and zero float-to-ASCII conversion overhead.
         */
        fun writeBinary(buf: ByteBuffer) {
            buf.putLong(elapsedRealtimeNs)
            buf.putLong(wallTimeMs)
            buf.putFloat(ax)
            buf.putFloat(ay)
            buf.putFloat(az)
            buf.putFloat(gx)
            buf.putFloat(gy)
            buf.putFloat(gz)
            buf.putFloat(qx)
            buf.putFloat(qy)
            buf.putFloat(qz)
            buf.putFloat(qw)
            buf.putFloat(linAx)
            buf.putFloat(linAy)
            buf.putFloat(linAz)
        }
    }

    private val slots = Array(capacity) { Slot() }

    @Volatile
    private var head = 0L

    @Volatile
    private var tail = 0L

    @Volatile
    var consumerThread: Thread? = null

    @Volatile
    var droppedFrames = 0L
        private set

    @Volatile
    var peakOccupancy = 0
        private set

    /**
     * Enqueues an IMU sample into the ring buffer without allocating any memory.
     * Called exclusively by the producer (RoadSense-ImuThread).
     */
    fun enqueue(
        elapsedRealtimeNs: Long,
        deliveryNs: Long,
        wallTimeMs: Long,
        ax: Float, ay: Float, az: Float,
        gx: Float, gy: Float, gz: Float,
        qx: Float, qy: Float, qz: Float, qw: Float,
        linAx: Float, linAy: Float, linAz: Float
    ): Boolean {
        val currentHead = head
        val currentTail = tail
        val occupied = (currentHead - currentTail).toInt()
        if (occupied > peakOccupancy) {
            peakOccupancy = occupied
        }
        if (occupied >= capacity) {
            droppedFrames++
            return false
        }

        val slot = slots[(currentHead and mask.toLong()).toInt()]
        slot.elapsedRealtimeNs = elapsedRealtimeNs
        slot.deliveryNs = deliveryNs
        slot.wallTimeMs = wallTimeMs
        slot.ax = ax
        slot.ay = ay
        slot.az = az
        slot.gx = gx
        slot.gy = gy
        slot.gz = gz
        slot.qx = qx
        slot.qy = qy
        slot.qz = qz
        slot.qw = qw
        slot.linAx = linAx
        slot.linAy = linAy
        slot.linAz = linAz

        head = currentHead + 1

        // Wake consumer thread if it is parked
        consumerThread?.let { LockSupport.unpark(it) }
        return true
    }

    /**
     * Returns count of unread frames available for writing.
     */
    fun availableToRead(): Int {
        val diff = (head - tail).toInt()
        return if (diff < 0) 0 else diff
    }

    /**
     * Drains available slots into [output] as packed 68-byte little-endian binary records
     * using caller-owned heap-backed [batchBuf] (zero GC allocations per frame).
     * Called exclusively by the consumer (`ImuSessionRecorder-Worker` thread).
     *
     * @return Number of frames written in this batch
     */
    fun drainBinaryTo(
        output: OutputStream,
        batchBuf: ByteBuffer,
        maxBatch: Int = 128,
        onFrameWritten: (Slot, Long) -> Unit
    ): Int {
        batchBuf.clear()
        val limit = minOf(maxBatch, batchBuf.capacity() / RECORD_SIZE_BYTES)
        var count = 0
        val currentHead = head
        var currentTail = tail

        while (currentTail < currentHead && count < limit) {
            val slot = slots[(currentTail and mask.toLong()).toInt()]
            slot.writeBinary(batchBuf)
            currentTail++
            count++
            onFrameWritten(slot, currentTail)
        }

        if (count > 0) {
            output.write(batchBuf.array(), 0, batchBuf.position())
        }

        tail = currentTail
        return count
    }

    /**
     * Clears buffer state.
     */
    fun reset() {
        head = 0L
        tail = 0L
        droppedFrames = 0L
        peakOccupancy = 0
    }
}
