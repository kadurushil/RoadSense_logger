package com.bajajauto.roadsense.recording

import android.os.Process
import android.util.Log
import com.bajajauto.roadsense.DebugToggles
import com.bajajauto.roadsense.logging.AppLogger
import com.bajajauto.roadsense.gnss.GnssFix
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.io.BufferedWriter
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.OutputStreamWriter
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.TimeUnit

/**
 * Autonomous recorder for GNSS location fixes.
 * Writes high-precision coordinates, velocity, accuracy, and monotonic timestamps
 * to "gnss/gnss_fixes.csv" within the active session folder.
 * Operates completely decoupled from radar recording.
 */
class GnssSessionRecorder(
    private val sessionManager: SessionManager? = null
) {

    companion object {
        private const val TAG = "GnssSessionRecorder"
        private const val BUFFER_SIZE = 16 * 1024 // 16 KB buffer
        private const val PERIODIC_FLUSH_MS = 2_000L // Background-only periodic flush for crash durability
        private const val STOP_DRAIN_TIMEOUT_MS = 2_000L
        const val GNSS_DIR_NAME = "gnss"
        const val GNSS_CSV_NAME = "gnss_fixes.csv"
        const val GNSS_NMEA_NAME = "gnss_raw.nmea"
    }

    private val executor: ExecutorService = Executors.newSingleThreadExecutor { runnable ->
        Thread({
            Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)
            if (DebugToggles.isDiskWriterPriorityLogsActive) {
                val tid = Process.myTid()
                val osPriority = Process.getThreadPriority(tid)
                AppLogger.i(TAG, "GnssSessionRecorder-Worker started (TID=$tid, OS=$osPriority, Target=${Process.THREAD_PRIORITY_BACKGROUND}, Java=${Thread.currentThread().priority})")
            }
            runnable.run()
        }, "GnssSessionRecorder-Worker").apply {
            priority = Thread.NORM_PRIORITY
        }
    }

    private val _isRecording = MutableStateFlow(false)
    val isRecording: StateFlow<Boolean> = _isRecording.asStateFlow()

    private val _fixesRecorded = MutableStateFlow(0L)
    val fixesRecorded: StateFlow<Long> = _fixesRecorded.asStateFlow()

    @Volatile
    private var isRecordingActive = false

    private var activeSession: SessionInfo? = null
    private var csvFos: FileOutputStream? = null
    private var csvWriter: BufferedWriter? = null
    private var nmeaFos: FileOutputStream? = null
    private var nmeaWriter: BufferedWriter? = null
    private var gnssFile: File? = null

    @Volatile
    var onWriteError: ((sensor: String, message: String) -> Unit)? = null

    @Volatile
    private var writeErrorReported: Boolean = false

    private var lastFlushElapsedMs: Long = 0L

    /**
     * Starts GNSS recording within the provided session folder.
     * Creates the `gnss/` subfolder if it does not already exist and writes the CSV header.
     */
    fun startRecording(sessionInfo: SessionInfo) {
        if (isRecordingActive) {
            Log.w(TAG, "GNSS recording already active in session: ${activeSession?.sessionId}")
            return
        }

        try {
            val gnssDir = File(sessionInfo.sessionDir, GNSS_DIR_NAME).apply { mkdirs() }
            val file = File(gnssDir, GNSS_CSV_NAME)
            val cFos = FileOutputStream(file, true)
            val writer = BufferedWriter(OutputStreamWriter(cFos, Charsets.UTF_8), BUFFER_SIZE)

            // Write CSV header if file is newly created or empty
            if (file.length() == 0L) {
                writer.write(GnssFix.CSV_HEADER)
                writer.flush()
            }

            val nmeaFile = File(gnssDir, GNSS_NMEA_NAME)
            val nFos = FileOutputStream(nmeaFile, true)
            val nWriter = BufferedWriter(OutputStreamWriter(nFos, Charsets.UTF_8), BUFFER_SIZE)

            activeSession = sessionInfo
            csvFos = cFos
            csvWriter = writer
            nmeaFos = nFos
            nmeaWriter = nWriter
            gnssFile = file
            _fixesRecorded.value = 0L
            lastFlushElapsedMs = android.os.SystemClock.elapsedRealtime()
            writeErrorReported = false
            isRecordingActive = true
            _isRecording.value = true

            Log.i(TAG, "Started GNSS recording to ${file.absolutePath} (raw NMEA: ${nmeaFile.name})")
        } catch (e: Exception) {
            AppLogger.e(TAG, "Failed to start GNSS recording", e)
            if (!writeErrorReported) {
                writeErrorReported = true
                onWriteError?.invoke("GNSS", "Failed to open GNSS CSV: ${e.message ?: "Exception"}")
            }
        }
    }

    /**
     * Appends a GNSS fix to the CSV file.
     * Non-blocking: processed on a dedicated background I/O thread.
     */
    fun recordFix(fix: GnssFix) {
        if (!isRecordingActive) return

        try {
            executor.execute {
                try {
                    csvWriter?.let { writer ->
                        writer.write(fix.toCsvRow())
                        val count = _fixesRecorded.value + 1
                        _fixesRecorded.value = count
                        activeSession?.totalGnssFixes = count

                        val nowMs = android.os.SystemClock.elapsedRealtime()
                        if (nowMs - lastFlushElapsedMs >= PERIODIC_FLUSH_MS) {
                            writer.flush()
                            nmeaWriter?.flush()
                            lastFlushElapsedMs = nowMs
                        }

                        sessionManager?.recordTimelineEvent(
                            elapsedRealtimeNs = fix.elapsedRealtimeNs,
                            sensor = "GNSS",
                            event = "FIX",
                            sequenceId = count,
                            relativePath = "gnss/$GNSS_CSV_NAME",
                            summary = "lat=%.6f;lon=%.6f;speed=%.1f;acc=%.1fm;sats=%d/%d".format(
                                Locale.US,
                                fix.latitude,
                                fix.longitude,
                                fix.speedKmh,
                                fix.accuracyMeters,
                                fix.satellitesUsed,
                                fix.satellitesInView
                            )
                        )
                    }
                } catch (e: IOException) {
                    AppLogger.e(TAG, "Error writing GNSS fix to CSV: ${e.message}", e)
                    if (!writeErrorReported) {
                        writeErrorReported = true
                        onWriteError?.invoke("GNSS", "GNSS disk write error: ${e.message ?: "IOException"}")
                    }
                }
            }
        } catch (_: RejectedExecutionException) {
            AppLogger.w(TAG, "GNSS fix dropped because executor is already shut down")
        }
    }

    /**
     * Appends a raw NMEA sentence directly to "gnss/gnss_raw.nmea".
     * Non-blocking: processed on a dedicated background I/O thread.
     */
    fun recordNmea(sentence: String, timestamp: Long) {
        if (!isRecordingActive) return

        try {
            executor.execute {
                try {
                    nmeaWriter?.let { writer ->
                        writer.write(sentence)
                        if (!sentence.endsWith("\n")) {
                            writer.newLine()
                        }
                    }
                } catch (e: IOException) {
                    AppLogger.e(TAG, "Error writing raw NMEA sentence: ${e.message}", e)
                    if (!writeErrorReported) {
                        writeErrorReported = true
                        onWriteError?.invoke("GNSS", "GNSS NMEA write error: ${e.message ?: "IOException"}")
                    }
                }
            }
        } catch (_: RejectedExecutionException) {
            AppLogger.w(TAG, "GNSS NMEA dropped because executor is already shut down")
        }
    }

    /**
     * Stops GNSS recording, flushes buffered data to disk, and closes the writer.
     */
    fun stopRecording(): Long {
        if (!isRecordingActive) return 0L

        isRecordingActive = false
        _isRecording.value = false
        val latch = CountDownLatch(1)

        try {
            executor.execute {
                try {
                    csvWriter?.flush()
                    try {
                        csvFos?.fd?.sync()
                    } catch (_: IOException) {
                    }
                    csvWriter?.close()
                    csvFos?.close()

                    nmeaWriter?.flush()
                    try {
                        nmeaFos?.fd?.sync()
                    } catch (_: IOException) {
                    }
                    nmeaWriter?.close()
                    nmeaFos?.close()
                    Log.i(TAG, "Stopped GNSS recording. Total fixes written: ${_fixesRecorded.value}")
                } catch (e: IOException) {
                    AppLogger.e(TAG, "Error closing GNSS writers", e)
                } finally {
                    csvWriter = null
                    csvFos = null
                    nmeaWriter = null
                    nmeaFos = null
                    activeSession = null
                    gnssFile = null
                    latch.countDown()
                }
            }
            if (!latch.await(STOP_DRAIN_TIMEOUT_MS, TimeUnit.MILLISECONDS)) {
                AppLogger.w(TAG, "Timed out waiting for GNSS writer drain after ${STOP_DRAIN_TIMEOUT_MS}ms")
            }
        } catch (_: RejectedExecutionException) {
            AppLogger.w(TAG, "GNSS writer executor already shut down during stopRecording()")
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
        }

        return _fixesRecorded.value
    }

    fun release() {
        if (isRecordingActive) {
            stopRecording()
        }
        executor.shutdown()
    }
}
