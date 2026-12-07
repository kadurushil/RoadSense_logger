package com.bajajauto.roadsense.diagnostics

import android.media.AudioManager
import android.media.ToneGenerator
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import com.bajajauto.roadsense.logging.AppLogger
import java.util.concurrent.Executors

/**
 * Non-blocking audible alert helper for mid-drive sensor-stall, thermal, battery, and storage warnings.
 * Uses [AudioManager.STREAM_NOTIFICATION] and requires zero runtime permissions.
 */
class LoggerAlertFeedback(
    private val minCooldownMs: Long = 5_000L
) {
    private val executor = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "RoadSense-AlertTone").apply { isDaemon = true }
    }
    private val mainHandler = Handler(Looper.getMainLooper())

    @Volatile
    private var lastBeepElapsedMs: Long = -minCooldownMs

    @Volatile
    private var isReleased: Boolean = false

    fun playAlertChime(isCritical: Boolean = true, bypassCooldown: Boolean = false) {
        if (isReleased) return
        val now = SystemClock.elapsedRealtime()
        if (!bypassCooldown && (now - lastBeepElapsedMs) < minCooldownMs) return
        lastBeepElapsedMs = now

        executor.execute {
            var toneGen: ToneGenerator? = null
            try {
                val volume = if (isCritical) 90 else 70
                toneGen = ToneGenerator(AudioManager.STREAM_NOTIFICATION, volume)
                val tone = if (isCritical) ToneGenerator.TONE_PROP_BEEP2 else ToneGenerator.TONE_PROP_BEEP
                toneGen.startTone(tone, 260)
                Thread.sleep(320L)
            } catch (e: Exception) {
                AppLogger.d("AlertFeedback", "ToneGenerator skipped: ${e.message}")
            } finally {
                try {
                    toneGen?.release()
                } catch (_: Exception) {}
            }
        }
    }

    fun release() {
        isReleased = true
        mainHandler.removeCallbacksAndMessages(null)
        executor.shutdownNow()
    }
}
