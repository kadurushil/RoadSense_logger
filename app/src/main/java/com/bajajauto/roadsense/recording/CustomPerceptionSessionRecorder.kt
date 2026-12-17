package com.bajajauto.roadsense.recording

import android.os.Process
import com.bajajauto.roadsense.logging.AppLogger
import com.bajajauto.roadsense.perception.CustomPerceptionSnapshot
import java.io.BufferedOutputStream
import java.io.DataOutputStream
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Immutable binary sidecar recorder for live on-device C++17 custom tracker outputs (Plan #135).
 *
 * Writes `session_YYYYMMDD_HHMMSS/radar/custom_perception_live.bin` (`RCPC` v1 format, Big-Endian)
 * on a dedicated `THREAD_PRIORITY_BACKGROUND` thread so `RadarSerialService` (`URGENT_AUDIO`) and
 * `RadarSessionRecorder` (`radar_frames.bin`, strictly untouched) are never blocked.
 *
 * If the session records with `Src:Onb` + `DOGMa OFF`, zero frames are written and no empty sidecar
 * file is created (lazy file creation on first snapshot).
 */
class CustomPerceptionSessionRecorder {

    companion object {
        private const val TAG = "CustomPerceptionRec"
        const val RELATIVE_PATH = "radar/custom_perception_live.bin"
        val FILE_MAGIC = byteArrayOf(0x52, 0x43, 0x50, 0x43)  // "RCPC"
        val FRAME_MAGIC = byteArrayOf(0x46, 0x52, 0x41, 0x4D) // "FRAM"
        const val FORMAT_VERSION: Int = 1
        const val ABI_VERSION: Int = 13400
        private const val BUFFER_BYTES = 32 * 1024
        private const val QUEUE_CAPACITY = 256

        /** Writes the 16-byte `RCPC` v1 file header. */
        fun writeFileHeader(dos: DataOutputStream, zSign: Float = -1.0f, reservedFlags: Int = 0) {
            dos.write(FILE_MAGIC)
            dos.writeShort(FORMAT_VERSION)
            dos.writeShort(ABI_VERSION)
            dos.writeFloat(zSign)
            dos.writeInt(reservedFlags)
        }

        /** Writes one `FRAM` record matching the Plan #135 Python `sidecar_reader.py` contract. */
        fun writeFrameRecord(dos: DataOutputStream, snap: CustomPerceptionSnapshot) {
            dos.write(FRAME_MAGIC)
            dos.writeLong(snap.monoNs)
            dos.writeInt(snap.frameSeq.toInt())
            dos.writeFloat(snap.procTimeUs)

            // EgoState (36 bytes)
            dos.writeFloat(snap.egoVxMps)
            dos.writeFloat(snap.egoVyMps)
            dos.writeFloat(snap.egoYawRateRadps)
            dos.writeInt(if (snap.isStandstill) 1 else 0)
            dos.writeInt(snap.sourceTier)
            dos.writeFloat(snap.deltaXM)
            dos.writeFloat(snap.deltaYM)
            dos.writeFloat(snap.deltaYawRad)
            dos.writeFloat(snap.ransacInlierRatio)

            // Corridor summary (8 bytes)
            dos.writeFloat(snap.leftWallMeanOffM)
            dos.writeFloat(snap.rightWallMeanOffM)

            val nTracks = min(snap.tracks.size, 65535)
            val nStructs = min(snap.structureCount, min(snap.structuresFlat.size / 10, 65535))
            dos.writeShort(nTracks)
            dos.writeShort(nStructs)

            // Tracks (nTracks * 48 bytes)
            for (i in 0 until nTracks) {
                val t = snap.tracks[i]
                val clsHint = if (i < snap.trackClassHints.size) {
                    snap.trackClassHints[i]
                } else if (t.isStationary) {
                    3
                } else {
                    1
                }
                dos.writeInt(t.tid)
                dos.writeFloat(t.x)
                dos.writeFloat(t.y)
                dos.writeFloat(t.vx)
                dos.writeFloat(t.vy)
                dos.writeFloat(t.majorSize)
                dos.writeFloat(t.minorSize)
                dos.writeFloat(t.orientationDeg)
                dos.writeInt(t.state)
                dos.writeInt(if (t.isStationary) 1 else 0)
                dos.writeInt(t.confidencePct)
                dos.writeInt(clsHint)
            }

            // Structures (nStructs * 40 bytes)
            for (i in 0 until nStructs) {
                val off = i * 10
                dos.writeInt(snap.structuresFlat[off + 0].roundToInt())
                dos.writeInt(snap.structuresFlat[off + 1].roundToInt())
                dos.writeFloat(snap.structuresFlat[off + 2])
                dos.writeFloat(snap.structuresFlat[off + 3])
                dos.writeFloat(snap.structuresFlat[off + 4])
                dos.writeFloat(snap.structuresFlat[off + 5])
                dos.writeFloat(snap.structuresFlat[off + 6])
                dos.writeFloat(snap.structuresFlat[off + 7])
                dos.writeFloat(snap.structuresFlat[off + 8])
                dos.writeFloat(snap.structuresFlat[off + 9])
            }
        }
    }

    private sealed interface Cmd {
        data class Start(val targetFile: File, val zSign: Float) : Cmd
        data class Frame(val snapshot: CustomPerceptionSnapshot) : Cmd
        data class Stop(val latch: CountDownLatch) : Cmd
        data object Shutdown : Cmd
    }

    private val queue = ArrayBlockingQueue<Cmd>(QUEUE_CAPACITY)
    private val isRecordingFlag = AtomicBoolean(false)
    private val framesWritten = AtomicLong(0L)
    private val framesDropped = AtomicLong(0L)

    @Volatile
    private var writerThread: Thread? = Thread({ writerLoop() }, "CustomPerceptionRecorder-Worker").apply {
        isDaemon = true
        start()
    }

    fun startRecording(session: SessionInfo, zSign: Float = -1.0f) {
        val targetFile = File(session.radarDir, "custom_perception_live.bin")
        framesWritten.set(0L)
        framesDropped.set(0L)
        isRecordingFlag.set(true)
        queue.offer(Cmd.Start(targetFile, zSign))
    }

    fun recordSnapshot(snapshot: CustomPerceptionSnapshot) {
        if (!isRecordingFlag.get()) return
        if (!queue.offer(Cmd.Frame(snapshot))) {
            framesDropped.incrementAndGet()
        }
    }

    fun stopRecording(): Long {
        if (!isRecordingFlag.getAndSet(false)) {
            return framesWritten.get()
        }
        val latch = CountDownLatch(1)
        // Ensure Stop command enters queue even if full
        while (!queue.offer(Cmd.Stop(latch))) {
            queue.poll()
        }
        try {
            latch.await(2_500L, TimeUnit.MILLISECONDS)
        } catch (_: InterruptedException) {
            // Ignore
        }
        return framesWritten.get()
    }

    fun release() {
        stopRecording()
        queue.offer(Cmd.Shutdown)
        writerThread?.let {
            try {
                it.join(500L)
            } catch (_: InterruptedException) {
                // Ignore
            }
        }
        writerThread = null
    }

    private fun writerLoop() {
        try {
            Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)
        } catch (_: Throwable) {
            // Safe on host JVM
        }

        var pendingFile: File? = null
        var pendingZSign = -1.0f
        var fos: FileOutputStream? = null
        var dos: DataOutputStream? = null

        fun closeStream() {
            try {
                dos?.flush()
                dos?.close()
            } catch (_: Throwable) {
            }
            try {
                fos?.close()
            } catch (_: Throwable) {
            }
            dos = null
            fos = null
            pendingFile = null
        }

        try {
            while (true) {
                when (val cmd = queue.take()) {
                    is Cmd.Start -> {
                        closeStream()
                        pendingFile = cmd.targetFile
                        pendingZSign = cmd.zSign
                    }

                    is Cmd.Frame -> {
                        val target = pendingFile ?: continue
                        try {
                            if (dos == null) {
                                target.parentFile?.mkdirs()
                                fos = FileOutputStream(target)
                                dos = DataOutputStream(BufferedOutputStream(fos!!, BUFFER_BYTES))
                                writeFileHeader(dos!!, pendingZSign)
                            }
                            writeFrameRecord(dos!!, cmd.snapshot)
                            framesWritten.incrementAndGet()
                        } catch (t: Throwable) {
                            AppLogger.e(TAG, "Failed writing custom perception sidecar frame: ${t.message}")
                            closeStream()
                        }
                    }

                    is Cmd.Stop -> {
                        val count = framesWritten.get()
                        val dropped = framesDropped.get()
                        val hadFile = dos != null
                        closeStream()
                        if (hadFile) {
                            AppLogger.i(TAG, "Finalized $RELATIVE_PATH: frames=$count dropped=$dropped")
                        }
                        cmd.latch.countDown()
                    }

                    Cmd.Shutdown -> {
                        closeStream()
                        break
                    }
                }
            }
        } catch (_: InterruptedException) {
            closeStream()
        }
    }
}
