package com.bajajauto.roadsense.perception

import android.content.Context
import android.os.Process
import android.os.Trace
import com.bajajauto.roadsense.logging.AppLogger
import com.bajajauto.roadsense.models.RadarFrame
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import java.util.concurrent.locks.LockSupport

/**
 * Dedicated, Bug-#29-safe conflated background worker for the shared C++17 perception core (Plan #134).
 *
 * Threading guarantees:
 * - Runs at [Process.THREAD_PRIORITY_DEFAULT], strictly below USB UART `URGENT_AUDIO` and IMU
 *   `URGENT_DISPLAY` so it can NEVER starve serial packet acquisition or `radar_frames.bin` disk writes.
 * - Uses lock-free single-slot conflation (`AtomicReference`): if a new frame arrives while busy,
 *   the latest frame supersedes any stale pending frame with zero backpressure.
 */
class RadarPerceptionWorker(context: Context) : AutoCloseable {

    private data class PendingFrame(
        val frame: RadarFrame,
        val phoneYawRadps: Float,
        val phoneGyroNormRadps: Float,
        val gnssSpeedMps: Float,
        val wantDogmaCells: Boolean
    )

    private val profileFloats = RadarSensorProfileLoader.loadFromAssets(context)
    private val pendingRef = AtomicReference<PendingFrame?>(null)
    private val resetRequested = AtomicBoolean(false)
    private val running = AtomicBoolean(true)

    private val _latestSnapshot = MutableStateFlow<CustomPerceptionSnapshot?>(null)
    val latestSnapshot: StateFlow<CustomPerceptionSnapshot?> = _latestSnapshot.asStateFlow()

    private val listeners = CopyOnWriteArrayList<(CustomPerceptionSnapshot?) -> Unit>()

    @Volatile
    private var workerThread: Thread? = null

    init {
        if (RadarPerceptionNative.isNativeAvailable) {
            workerThread = Thread({ runLoop() }, "RoadSense-PerceptionThread").apply {
                isDaemon = true
                start()
            }
        } else {
            AppLogger.w("RadarPerception", "Native libradar_perception.so unavailable; Custom Tracker disabled.")
        }
    }

    val isAvailable: Boolean
        get() = RadarPerceptionNative.isNativeAvailable

    fun addSnapshotListener(listener: (CustomPerceptionSnapshot?) -> Unit) {
        listeners.addIfAbsent(listener)
    }

    fun removeSnapshotListener(listener: (CustomPerceptionSnapshot?) -> Unit) {
        listeners.remove(listener)
    }

    fun submitFrame(
        frame: RadarFrame,
        phoneYawRadps: Float,
        phoneGyroNormRadps: Float,
        gnssSpeedMps: Float,
        wantDogmaCells: Boolean
    ) {
        val thread = workerThread ?: return
        pendingRef.set(PendingFrame(frame, phoneYawRadps, phoneGyroNormRadps, gnssSpeedMps, wantDogmaCells))
        LockSupport.unpark(thread)
    }

    fun requestReset() {
        resetRequested.set(true)
        _latestSnapshot.value = null
        notifyListeners(null)
        workerThread?.let { LockSupport.unpark(it) }
    }

    private fun notifyListeners(snap: CustomPerceptionSnapshot?) {
        for (i in 0 until listeners.size) {
            try {
                listeners[i](snap)
            } catch (_: IndexOutOfBoundsException) {
                break
            }
        }
    }

    private fun runLoop() {
        try {
            Process.setThreadPriority(Process.THREAD_PRIORITY_DEFAULT)
        } catch (_: Throwable) {
            // Safe on host JVM
        }

        val nativeEngine = RadarPerceptionNative(profileFloats)
        if (!nativeEngine.isReady) {
            AppLogger.e("RadarPerception", "Failed to initialize native RadarPerceptionEngine")
            return
        }

        var prevMonoNs = 0L
        var perfCount = 0
        var perfSumUs = 0.0
        var perfMaxUs = 0f

        try {
            while (running.get()) {
                if (resetRequested.getAndSet(false)) {
                    nativeEngine.reset()
                    prevMonoNs = 0L
                }
                val item = pendingRef.getAndSet(null)
                if (item == null) {
                    LockSupport.parkNanos(50_000_000L)
                    continue
                }

                val monoNs = item.frame.rawPacket.hostTimestampNs
                val dtS = if (prevMonoNs > 0L && monoNs > prevMonoNs) {
                    ((monoNs - prevMonoNs) * 1e-9f).coerceIn(0.01f, 0.25f)
                } else {
                    0.05f
                }
                prevMonoNs = monoNs

                Trace.beginSection("RS_CustomPerception_Native")
                val snap = nativeEngine.processFrame(
                    frame = item.frame,
                    dtS = dtS,
                    phoneYawRadps = item.phoneYawRadps,
                    phoneGyroNormRadps = item.phoneGyroNormRadps,
                    gnssSpeedMps = item.gnssSpeedMps,
                    wantDogmaCells = item.wantDogmaCells
                )
                Trace.endSection()

                if (snap != null) {
                    _latestSnapshot.value = snap
                    notifyListeners(snap)

                    perfCount++
                    perfSumUs += snap.procTimeUs
                    if (snap.procTimeUs > perfMaxUs) perfMaxUs = snap.procTimeUs
                    if (perfCount >= 100) {
                        val avgUs = perfSumUs / perfCount
                        AppLogger.d(
                            "RadarPerception",
                            "Custom C++17 100f perf: avg=${"%.0f".format(avgUs)}us max=${"%.0f".format(perfMaxUs)}us " +
                                "tracks=${snap.tracks.size} cells=${snap.occupiedCellCount} tier=${snap.sourceTierLabel}"
                        )
                        perfCount = 0
                        perfSumUs = 0.0
                        perfMaxUs = 0f
                    }
                }
            }
        } catch (t: Throwable) {
            AppLogger.e("RadarPerception", "Perception worker terminated unexpectedly: ${t.message}")
        } finally {
            nativeEngine.close()
        }
    }

    override fun close() {
        running.set(false)
        workerThread?.let {
            LockSupport.unpark(it)
            try {
                it.join(500L)
            } catch (_: InterruptedException) {
                // Ignore
            }
        }
        workerThread = null
    }
}
