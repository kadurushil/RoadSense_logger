package com.bajajauto.roadsense.imu

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.hardware.display.DisplayManager
import android.os.Handler
import android.os.HandlerThread
import android.os.Process
import android.os.SystemClock
import android.os.Trace
import android.util.Log
import android.view.Display
import android.view.Surface
import android.view.WindowManager
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlin.math.*

/**
 * Autonomous high-rate IMU & motion sensor acquisition manager.
 *
 * Runs all hardware sensor listener callbacks on a dedicated background [HandlerThread]
 * with [Process.THREAD_PRIORITY_URGENT_DISPLAY] to eliminate any UI stutter or frame drops.
 *
 * Features:
 * 1. Automatic audit and enumeration of all device sensors.
 * 2. High-precision empirical sampling rate benchmarking and timing jitter analysis.
 * 3. Low-overhead multi-sensor live telemetry conflated at 25 Hz for Compose UI.
 */
class ImuManager(private val context: Context) {

    companion object {
        private const val TAG = "ImuManager"
        private const val JITTER_WINDOW_SIZE = 128
        private const val UI_UPDATE_INTERVAL_NS = 33_333_333L // 33.3 ms = 30 Hz ceiling for UI telemetry
        private const val STATS_UPDATE_INTERVAL_NS = 200_000_000L // 200 ms = 5 Hz
        const val DEFAULT_SAMPLING_DELAY_US =
            SensorManager.SENSOR_DELAY_FASTEST // 0 µs: Hardware FIFO fastest raw rate without HAL decimation filter

        /**
         * Compute empirical Hz from the primary IMU driver stream (`TYPE_ACCELEROMETER`)
         * rather than averaging heterogeneous sensors (200 Hz accel/gyro vs 100 Hz HAL fusion).
         */
        fun computePrimaryImuRateHz(primaryEventCount: Long, durationNs: Long): Float {
            if (primaryEventCount <= 0L || durationNs <= 0L) return 0f
            return (primaryEventCount * 1_000_000_000f) / durationNs.toFloat()
        }
    }

    private val sensorManager = context.getSystemService(Context.SENSOR_SERVICE) as SensorManager

    // Dedicated high-priority background worker thread
    private val handlerThread = HandlerThread("RoadSense-ImuThread", Process.THREAD_PRIORITY_URGENT_DISPLAY).apply {
        start()
    }
    private val backgroundHandler = Handler(handlerThread.looper)

    // Discovered capabilities
    private val _capabilities = MutableStateFlow<List<ImuSensorCapability>>(emptyList())
    val capabilities: StateFlow<List<ImuSensorCapability>> = _capabilities.asStateFlow()

    // Benchmark state
    private val _benchmarkStats = MutableStateFlow(ImuSamplingBenchmark())
    val benchmarkStats: StateFlow<ImuSamplingBenchmark> = _benchmarkStats.asStateFlow()

    // Live telemetry state for UI
    private val _telemetryState = MutableStateFlow(ImuTelemetryState())
    val telemetryState: StateFlow<ImuTelemetryState> = _telemetryState.asStateFlow()

    // Overall live IMU frequency for top metrics bar
    private val _imuHz = MutableStateFlow(0f)
    val imuHz: StateFlow<Float> = _imuHz.asStateFlow()

    @Volatile
    private var isBenchmarking = false

    @Volatile
    private var isMonitoring = false

    @Volatile
    private var currentSamplingDelayUs: Int = DEFAULT_SAMPLING_DELAY_US

    // Benchmark tracking variables (accessed on ImuThread)
    private var benchmarkSensorType: Int = 0
    private var benchmarkTargetPreset: ImuRatePreset = ImuRatePreset.RATE_100HZ
    private var benchmarkStartMonoNs: Long = 0L
    private var benchmarkTotalSamples: Long = 0L
    private var benchmarkLastTimestampNs: Long = 0L
    private var benchmarkLastStatsEmitNs: Long = 0L

    // Circular ring buffer for inter-arrival times (in ms)
    private val intervalBuffer = FloatArray(JITTER_WINDOW_SIZE)
    private var intervalHead = 0
    private var intervalCount = 0

    // Telemetry tracking variables (accessed on ImuThread)
    private val currentRawAccel = FloatArray(4)
    private val currentLinearAccel = FloatArray(4)
    private val currentGyroRates = FloatArray(3) // deg/s for UI
    private val currentGyroRad = FloatArray(3) // rad/s for MCAP
    private val currentEulerAngles = FloatArray(3)
    private val currentQuat = floatArrayOf(0f, 0f, 0f, 1f) // qx, qy, qz, qw (identity default)
    private val rotationMatrix = FloatArray(9)
    private val remappedMatrix = FloatArray(9)
    private val currentWorldMatrix = FloatArray(9) { if (it % 4 == 0) 1f else 0f }
    private val orientationAngles = FloatArray(3)
    private var lastUiEmitMonoNs: Long = 0L

    // High-rate synchronized frame listener for active session recording
    @Volatile
    private var onFrameListener: ((ImuFrame) -> Unit)? = null

    // High-performance zero-allocation session recorder instance
    @Volatile
    private var activeRecorder: com.bajajauto.roadsense.recording.ImuSessionRecorder? = null

    @Volatile
    private var cachedDisplayRotation: Int = Surface.ROTATION_90
    private var lastRotationCheckMonoNs: Long = 0L

    fun updateDisplayRotation(rotation: Int) {
        cachedDisplayRotation = rotation
        val nowNs = SystemClock.elapsedRealtimeNanos()
        lastRotationCheckMonoNs = nowNs
        lastVisionRotCheckMonoNs = nowNs
    }

    // Frequency counter for LiveMetricsBar (tracks the primary CSV/MCAP frame driver)
    private var hzCounterStartMonoNs: Long = 0L
    private var hzCounterPrimaryEvents: Long = 0L
    @Volatile
    private var hasAccelDriver: Boolean = true

    // Lightweight attitude-only Vision handheld tracking (zero StateFlow churn)
    data class VisionAttitudeSnapshot(
        val valid: Boolean,
        val pitchDeg: Float,
        val rollDeg: Float
    )

    @Volatile
    var liveVisionPitchDeg: Float = 0f
        private set
    @Volatile
    var liveVisionRollDeg: Float = 0f
        private set
    @Volatile
    var hasValidVisionAttitude: Boolean = false
        private set
    @Volatile
    private var isVisionAttitudeActive: Boolean = false
    @Volatile
    private var isArBevAttitudeActive: Boolean = false
    private var registeredAttitudeDelay: Int = -1
    private val visionAttitudeQuat = floatArrayOf(0f, 0f, 0f, 1f)
    private val visionAttitudeMat = FloatArray(9)
    private val latestWorldMatLock = Any()
    private val latestWorldRotMat9 = FloatArray(9) { if (it % 4 == 0) 1f else 0f }
    private var lastVisionRotCheckMonoNs: Long = 0L

    private fun getDisplayRotation(): Int {
        return try {
            // Use DisplayManager rather than context.display: Application contexts throw
            // UnsupportedOperationException on context.display on Android 11+ (API 30+).
            val dm = context.getSystemService(Context.DISPLAY_SERVICE) as? DisplayManager
            val dmRotation = dm?.getDisplay(Display.DEFAULT_DISPLAY)?.rotation
            if (dmRotation != null) {
                dmRotation
            } else {
                val wm = context.getSystemService(Context.WINDOW_SERVICE) as? WindowManager
                @Suppress("DEPRECATION")
                wm?.defaultDisplay?.rotation ?: Surface.ROTATION_90
            }
        } catch (e: Exception) {
            cachedDisplayRotation
        }
    }

    /**
     * Converts a 3x3 rotation matrix (row-major) to a normalized quaternion [qx, qy, qz, qw].
     */
    private fun rotationMatrixToQuaternion(r: FloatArray, outQuat: FloatArray) {
        val trace = r[0] + r[4] + r[8]
        if (trace > 0f) {
            val s = 0.5f / sqrt(trace + 1.0f)
            outQuat[3] = 0.25f / s // qw
            outQuat[0] = (r[7] - r[5]) * s // qx
            outQuat[1] = (r[2] - r[6]) * s // qy
            outQuat[2] = (r[3] - r[1]) * s // qz
        } else {
            if (r[0] > r[4] && r[0] > r[8]) {
                val s = 2.0f * sqrt(1.0f + r[0] - r[4] - r[8])
                outQuat[3] = (r[7] - r[5]) / s
                outQuat[0] = 0.25f * s
                outQuat[1] = (r[1] + r[3]) / s
                outQuat[2] = (r[2] + r[6]) / s
            } else if (r[4] > r[8]) {
                val s = 2.0f * sqrt(1.0f + r[4] - r[0] - r[8])
                outQuat[3] = (r[2] - r[6]) / s
                outQuat[0] = (r[1] + r[3]) / s
                outQuat[1] = 0.25f * s
                outQuat[2] = (r[5] + r[7]) / s
            } else {
                val s = 2.0f * sqrt(1.0f + r[8] - r[0] - r[4])
                outQuat[3] = (r[3] - r[1]) / s
                outQuat[0] = (r[2] + r[6]) / s
                outQuat[1] = (r[5] + r[7]) / s
                outQuat[2] = 0.25f * s
            }
        }
    }

    init {
        auditSensors()
    }

    /**
     * Audits and enumerates all physical and synthetic sensors present on the hardware.
     */
    fun auditSensors() {
        val allSensors = sensorManager.getSensorList(Sensor.TYPE_ALL)
        val caps = allSensors.map { ImuSensorCapability.fromSensor(it) }
            .sortedWith(compareBy({ it.category.ordinal }, { it.name }))
        _capabilities.value = caps
        Log.i(TAG, "Discovered ${caps.size} sensors on device")
    }

    // ==========================================
    // 1. Empirical Sampling Rate Benchmark Engine
    // ==========================================

    private val benchmarkListener = object : SensorEventListener {
        override fun onSensorChanged(event: SensorEvent) {
            if (!isBenchmarking) return
            val nowNs = event.timestamp
            benchmarkTotalSamples++

            if (benchmarkLastTimestampNs > 0L) {
                val deltaNs = nowNs - benchmarkLastTimestampNs
                val deltaMs = deltaNs / 1_000_000f

                // Store in circular buffer
                intervalBuffer[intervalHead] = deltaMs
                intervalHead = (intervalHead + 1) % JITTER_WINDOW_SIZE
                if (intervalCount < JITTER_WINDOW_SIZE) intervalCount++
            }
            benchmarkLastTimestampNs = nowNs

            // Emit stats every 200 ms to avoid flooding StateFlow
            val monoRealtimeNs = SystemClock.elapsedRealtimeNanos()
            if (monoRealtimeNs - benchmarkLastStatsEmitNs >= STATS_UPDATE_INTERVAL_NS && intervalCount > 5) {
                benchmarkLastStatsEmitNs = monoRealtimeNs
                val durationMs = (monoRealtimeNs - benchmarkStartMonoNs) / 1_000_000L

                // Compute statistics over buffer
                var sum = 0f
                var min = Float.MAX_VALUE
                var max = Float.MIN_VALUE
                for (i in 0 until intervalCount) {
                    val dt = intervalBuffer[i]
                    sum += dt
                    if (dt < min) min = dt
                    if (dt > max) max = dt
                }
                val mean = sum / intervalCount
                val measuredHz = if (mean > 0f) 1000f / mean else 0f

                var varianceSum = 0f
                for (i in 0 until intervalCount) {
                    val diff = intervalBuffer[i] - mean
                    varianceSum += diff * diff
                }
                val stdDev = sqrt(varianceSum / intervalCount)

                _benchmarkStats.value = ImuSamplingBenchmark(
                    sensorName = event.sensor.name,
                    sensorType = event.sensor.type,
                    preset = benchmarkTargetPreset,
                    measuredHz = measuredHz,
                    totalSamples = benchmarkTotalSamples,
                    durationMs = durationMs,
                    meanIntervalMs = mean,
                    minIntervalMs = min,
                    maxIntervalMs = max,
                    jitterStdDevMs = stdDev,
                    isRunning = true
                )
            }
        }

        override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}
    }

    /**
     * Starts an empirical sampling rate benchmark on a specific sensor.
     */
    fun startBenchmark(sensorType: Int, preset: ImuRatePreset): Boolean {
        if (isBenchmarking) stopBenchmark()

        val sensor = sensorManager.getDefaultSensor(sensorType) ?: run {
            Log.w(TAG, "Sensor type $sensorType not available for benchmark")
            return false
        }

        benchmarkSensorType = sensorType
        benchmarkTargetPreset = preset
        benchmarkTotalSamples = 0L
        benchmarkLastTimestampNs = 0L
        intervalHead = 0
        intervalCount = 0
        benchmarkStartMonoNs = SystemClock.elapsedRealtimeNanos()
        benchmarkLastStatsEmitNs = benchmarkStartMonoNs

        _benchmarkStats.value = ImuSamplingBenchmark(
            sensorName = sensor.name,
            sensorType = sensorType,
            preset = preset,
            isRunning = true
        )

        isBenchmarking = true
        val registered = sensorManager.registerListener(
            benchmarkListener,
            sensor,
            preset.delayUs,
            backgroundHandler
        )
        if (!registered) {
            Log.e(TAG, "Failed to register benchmark listener for ${sensor.name}")
            isBenchmarking = false
            _benchmarkStats.value = ImuSamplingBenchmark(isRunning = false)
            return false
        }
        Log.i(TAG, "Started benchmark on ${sensor.name} with preset ${preset.label}")
        return true
    }

    /**
     * Stops the active empirical benchmark.
     */
    fun stopBenchmark() {
        if (!isBenchmarking) return
        isBenchmarking = false
        sensorManager.unregisterListener(benchmarkListener)
        _benchmarkStats.value = _benchmarkStats.value.copy(isRunning = false)
        Log.i(TAG, "Stopped benchmark")
    }

    // ==========================================
    // 2. Live Telemetry & Monitoring Engine
    // ==========================================

    private val liveTelemetryListener = object : SensorEventListener {
        override fun onSensorChanged(event: SensorEvent) {
            if (!isMonitoring) return
            Trace.beginSection("RoadSense:onSensorChanged")
            try {
                val nowNs = event.timestamp
                val deliveryNs = SystemClock.elapsedRealtimeNanos()

                when (event.sensor.type) {
                    Sensor.TYPE_ACCELEROMETER -> {
                        hzCounterPrimaryEvents++
                        currentRawAccel[0] = event.values[0]
                        currentRawAccel[1] = event.values[1]
                        currentRawAccel[2] = event.values[2]
                        currentRawAccel[3] =
                            sqrt(event.values[0] * event.values[0] + event.values[1] * event.values[1] + event.values[2] * event.values[2])

                        // Zero-allocation direct ring buffer recording on dedicated worker thread
                        val recorder = activeRecorder
                        if (recorder != null) {
                            recorder.recordFrame(
                                elapsedRealtimeNs = event.timestamp,
                                deliveryNs = deliveryNs,
                                wallTimeMs = System.currentTimeMillis(),
                                ax = currentRawAccel[0],
                                ay = currentRawAccel[1],
                                az = currentRawAccel[2],
                                gx = currentGyroRad[0],
                                gy = currentGyroRad[1],
                                gz = currentGyroRad[2],
                                qx = currentQuat[0],
                                qy = currentQuat[1],
                                qz = currentQuat[2],
                                qw = currentQuat[3],
                                linAx = currentLinearAccel[0],
                                linAy = currentLinearAccel[1],
                                linAz = currentLinearAccel[2]
                            )
                        } else {
                            // Emit synchronized ImuFrame to external listener if registered
                            onFrameListener?.let { listener ->
                                val frame = ImuFrame(
                                    elapsedRealtimeNs = event.timestamp,
                                    wallTimeMs = System.currentTimeMillis(),
                                    ax = currentRawAccel[0],
                                    ay = currentRawAccel[1],
                                    az = currentRawAccel[2],
                                    gx = currentGyroRad[0],
                                    gy = currentGyroRad[1],
                                    gz = currentGyroRad[2],
                                    qx = currentQuat[0],
                                    qy = currentQuat[1],
                                    qz = currentQuat[2],
                                    qw = currentQuat[3],
                                    linAx = currentLinearAccel[0],
                                    linAy = currentLinearAccel[1],
                                    linAz = currentLinearAccel[2],
                                    deliveryNs = deliveryNs
                                )
                                listener.invoke(frame)
                            }
                        }
                    }

                    Sensor.TYPE_LINEAR_ACCELERATION -> {
                        currentLinearAccel[0] = event.values[0]
                        currentLinearAccel[1] = event.values[1]
                        currentLinearAccel[2] = event.values[2]
                        currentLinearAccel[3] =
                            sqrt(event.values[0] * event.values[0] + event.values[1] * event.values[1] + event.values[2] * event.values[2])
                    }

                    Sensor.TYPE_GYROSCOPE -> {
                        if (!hasAccelDriver) {
                            hzCounterPrimaryEvents++
                        }
                        // Raw rad/s for MCAP / ROS sensor_msgs/msg/Imu
                        currentGyroRad[0] = event.values[0]
                        currentGyroRad[1] = event.values[1]
                        currentGyroRad[2] = event.values[2]
                        // Convert rad/s to deg/s for UI dashboard gauges
                        currentGyroRates[0] = Math.toDegrees(event.values[0].toDouble()).toFloat()
                        currentGyroRates[1] = Math.toDegrees(event.values[1].toDouble()).toFloat()
                        currentGyroRates[2] = Math.toDegrees(event.values[2].toDouble()).toFloat()
                    }

                    Sensor.TYPE_GAME_ROTATION_VECTOR -> {
                        // Direct extraction of orientation quaternion [qx, qy, qz, qw] from event.values
                        // Avoids heavy 3x3 rotation matrix conversion and IPC binder calls on the fast 104 Hz path
                        val qx = event.values[0]
                        val qy = event.values[1]
                        val qz = event.values[2]
                        val qw = if (event.values.size >= 4 && event.values[3] != 0f) {
                            event.values[3]
                        } else {
                            val sumSq = qx * qx + qy * qy + qz * qz
                            if (sumSq < 1f) sqrt(1f - sumSq) else 0f
                        }
                        currentQuat[0] = qx
                        currentQuat[1] = qy
                        currentQuat[2] = qz
                        currentQuat[3] = qw
                    }
                }

                // Rolling Hz calculation every 500 ms (matches true primary CSV/MCAP recording rate)
                val hzDurationNs = deliveryNs - hzCounterStartMonoNs
                if (hzDurationNs >= 500_000_000L) {
                    _imuHz.value = computePrimaryImuRateHz(hzCounterPrimaryEvents, hzDurationNs)
                    hzCounterStartMonoNs = deliveryNs
                    hzCounterPrimaryEvents = 0L
                }

                // Throttle UI emit to ~25 Hz (every 40 ms)
                // When recording is active, freeze detailed UI telemetry emission (0 Hz) to eliminate
                // Compose StateFlow invalidation, array clones, and matrix math overhead on the UI thread,
                // while keeping _imuHz (top bar indicator) and CSV disk recording at full 100 Hz.
                if (activeRecorder == null && (deliveryNs - lastUiEmitMonoNs >= UI_UPDATE_INTERVAL_NS)) {
                    lastUiEmitMonoNs = deliveryNs

                    // Rate-limit display rotation query to once every 2 seconds to eliminate 25 Hz Binder IPC lock contention
                    if (deliveryNs - lastRotationCheckMonoNs >= 2_000_000_000L) {
                        lastRotationCheckMonoNs = deliveryNs
                        cachedDisplayRotation = getDisplayRotation()
                    }

                    // Compute Euler angles for UI dashboard gauges and horizon follow from current quaternion
                    try {
                        SensorManager.getRotationMatrixFromVector(rotationMatrix, currentQuat)
                        val R = rotationMatrix
                        System.arraycopy(R, 0, currentWorldMatrix, 0, 9)
                        synchronized(latestWorldMatLock) {
                            System.arraycopy(R, 0, latestWorldRotMat9, 0, 9)
                        }

                        val cameraPitchRad = asin(R[8].coerceIn(-1f, 1f))
                        val cameraPitchDeg = Math.toDegrees(cameraPitchRad.toDouble()).toFloat()

                        val lateralRollRad = when (cachedDisplayRotation) {
                            Surface.ROTATION_270 -> asin(R[7].coerceIn(-1f, 1f))
                            Surface.ROTATION_90 -> -asin(R[7].coerceIn(-1f, 1f))
                            Surface.ROTATION_180 -> -asin(R[6].coerceIn(-1f, 1f))
                            else -> asin(R[6].coerceIn(-1f, 1f))
                        }
                        val lateralRollDeg = Math.toDegrees(lateralRollRad.toDouble()).toFloat()

                        val yawDeg = if (abs(R[8]) > 0.7f) {
                            SensorManager.getOrientation(R, orientationAngles)
                            Math.toDegrees(orientationAngles[0].toDouble()).toFloat()
                        } else {
                            Math.toDegrees(atan2(-R[2].toDouble(), -R[5].toDouble())).toFloat()
                        }

                        currentEulerAngles[0] = cameraPitchDeg
                        currentEulerAngles[1] = lateralRollDeg
                        currentEulerAngles[2] = yawDeg
                        liveVisionPitchDeg = cameraPitchDeg
                        liveVisionRollDeg = lateralRollDeg
                        hasValidVisionAttitude = true
                    } catch (_: Exception) {
                    }

                    _telemetryState.value = ImuTelemetryState(
                        rawAccel = currentRawAccel.clone(),
                        linearAccel = currentLinearAccel.clone(),
                        gyroRates = currentGyroRates.clone(),
                        pitchDeg = currentEulerAngles[0],
                        rollDeg = currentEulerAngles[1],
                        yawDeg = currentEulerAngles[2],
                        rotationMatrix = currentWorldMatrix.clone(),
                        quat = currentQuat.clone(),
                        isMonitoring = true,
                        lastUpdateMonoNs = nowNs
                    )
                }
            } finally {
                Trace.endSection()
            }
        }

        override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}
    }

    /**
     * Starts live monitoring of primary vehicle motion sensors (Accel, Linear Accel, Gyro, Game Rotation Vector).
     */
    fun startLiveMonitoring(delayUs: Int = DEFAULT_SAMPLING_DELAY_US): Boolean {
        if (isMonitoring && currentSamplingDelayUs == delayUs) return true
        if (isMonitoring) {
            sensorManager.unregisterListener(liveTelemetryListener)
        }

        val accel = sensorManager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
        val linearAccel = sensorManager.getDefaultSensor(Sensor.TYPE_LINEAR_ACCELERATION)
        val gyro = sensorManager.getDefaultSensor(Sensor.TYPE_GYROSCOPE)
        val gameRot = sensorManager.getDefaultSensor(Sensor.TYPE_GAME_ROTATION_VECTOR)

        if (accel == null && gyro == null) {
            Log.w(TAG, "Neither Accelerometer nor Gyroscope available for live monitoring")
            return false
        }

        currentSamplingDelayUs = delayUs
        hasAccelDriver = (accel != null)
        hzCounterStartMonoNs = SystemClock.elapsedRealtimeNanos()
        hzCounterPrimaryEvents = 0L
        lastUiEmitMonoNs = 0L
        lastRotationCheckMonoNs = hzCounterStartMonoNs
        cachedDisplayRotation = getDisplayRotation()
        isMonitoring = true

        accel?.let { sensorManager.registerListener(liveTelemetryListener, it, delayUs, backgroundHandler) }
        linearAccel?.let { sensorManager.registerListener(liveTelemetryListener, it, delayUs, backgroundHandler) }
        gyro?.let { sensorManager.registerListener(liveTelemetryListener, it, delayUs, backgroundHandler) }
        gameRot?.let { sensorManager.registerListener(liveTelemetryListener, it, delayUs, backgroundHandler) }

        _telemetryState.value = _telemetryState.value.copy(isMonitoring = true)
        Log.i(TAG, "Started live IMU monitoring at $delayUs µs (target native 104 Hz)")
        return true
    }

    /**
     * Stops live monitoring of motion sensors.
     */
    fun stopLiveMonitoring() {
        if (!isMonitoring) return
        isMonitoring = false
        sensorManager.unregisterListener(liveTelemetryListener)
        _telemetryState.value = _telemetryState.value.copy(isMonitoring = false)
        _imuHz.value = 0f
        Log.i(TAG, "Stopped live IMU monitoring")
    }

    /**
     * Sets or clears the high-rate synchronized [ImuFrame] listener.
     */
    fun setOnFrameListener(listener: ((ImuFrame) -> Unit)?) {
        this.onFrameListener = listener
    }

    private val visionAttitudeListener = object : SensorEventListener {
        override fun onSensorChanged(event: SensorEvent) {
            if ((!isVisionAttitudeActive && !isArBevAttitudeActive) || event.sensor.type != Sensor.TYPE_GAME_ROTATION_VECTOR) return
            if (isMonitoring) return // Live telemetry listener already updates pitch/roll
            val deliveryNs = SystemClock.elapsedRealtimeNanos()
            if (deliveryNs - lastVisionRotCheckMonoNs >= 2_000_000_000L) {
                lastVisionRotCheckMonoNs = deliveryNs
                cachedDisplayRotation = getDisplayRotation()
            }
            val qx = event.values[0]
            val qy = event.values[1]
            val qz = event.values[2]
            val qw = if (event.values.size >= 4 && event.values[3] != 0f) {
                event.values[3]
            } else {
                val sumSq = qx * qx + qy * qy + qz * qz
                if (sumSq < 1f) sqrt(1f - sumSq) else 0f
            }
            visionAttitudeQuat[0] = qx
            visionAttitudeQuat[1] = qy
            visionAttitudeQuat[2] = qz
            visionAttitudeQuat[3] = qw
            try {
                SensorManager.getRotationMatrixFromVector(visionAttitudeMat, visionAttitudeQuat)
                synchronized(latestWorldMatLock) {
                    System.arraycopy(visionAttitudeMat, 0, latestWorldRotMat9, 0, 9)
                }
                val pitchRad = asin(visionAttitudeMat[8].coerceIn(-1f, 1f))
                val rollRad = when (cachedDisplayRotation) {
                    Surface.ROTATION_270 -> asin(visionAttitudeMat[7].coerceIn(-1f, 1f))
                    Surface.ROTATION_90 -> -asin(visionAttitudeMat[7].coerceIn(-1f, 1f))
                    Surface.ROTATION_180 -> -asin(visionAttitudeMat[6].coerceIn(-1f, 1f))
                    else -> asin(visionAttitudeMat[6].coerceIn(-1f, 1f))
                }
                liveVisionPitchDeg = Math.toDegrees(pitchRad.toDouble()).toFloat()
                liveVisionRollDeg = Math.toDegrees(rollRad.toDouble()).toFloat()
                hasValidVisionAttitude = true
            } catch (_: Exception) {
            }
        }

        override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}
    }

    /**
     * Starts lightweight gravity-referenced pitch/roll tracking (`~15–20 Hz`) for handheld Vision IPM.
     * Incurs zero Compose StateFlow emissions and leaves 104 Hz recording paths untouched.
     */
    fun startVisionAttitudeTracking(): Boolean {
        isVisionAttitudeActive = true
        return syncAttitudeSensorRegistration()
    }

    fun stopVisionAttitudeTracking() {
        if (!isVisionAttitudeActive) return
        isVisionAttitudeActive = false
        syncAttitudeSensorRegistration()
    }

    /**
     * Enables or disables ~50 Hz attitude streaming for AR-linked 3D BEV camera stabilization.
     * Independent of Vision IPM tracking so toggling one never disrupts the other.
     */
    fun setBevArAttitudeTracking(enabled: Boolean): Boolean {
        if (isArBevAttitudeActive == enabled) return true
        isArBevAttitudeActive = enabled
        return syncAttitudeSensorRegistration()
    }

    private fun syncAttitudeSensorRegistration(): Boolean {
        val wantActive = isVisionAttitudeActive || isArBevAttitudeActive
        if (!wantActive) {
            if (registeredAttitudeDelay >= 0) {
                sensorManager.unregisterListener(visionAttitudeListener)
                registeredAttitudeDelay = -1
                if (!isMonitoring) {
                    hasValidVisionAttitude = false
                }
                Log.i(TAG, "Stopped lightweight attitude tracking")
            }
            return true
        }
        val gameRot = sensorManager.getDefaultSensor(Sensor.TYPE_GAME_ROTATION_VECTOR)
        if (gameRot == null) {
            Log.w(TAG, "TYPE_GAME_ROTATION_VECTOR unavailable for attitude tracking")
            return false
        }
        val targetDelay = if (isArBevAttitudeActive) {
            SensorManager.SENSOR_DELAY_GAME
        } else {
            SensorManager.SENSOR_DELAY_UI
        }
        if (registeredAttitudeDelay != targetDelay) {
            if (registeredAttitudeDelay >= 0) {
                sensorManager.unregisterListener(visionAttitudeListener)
            }
            cachedDisplayRotation = getDisplayRotation()
            lastVisionRotCheckMonoNs = SystemClock.elapsedRealtimeNanos()
            sensorManager.registerListener(
                visionAttitudeListener,
                gameRot,
                targetDelay,
                backgroundHandler
            )
            registeredAttitudeDelay = targetDelay
            Log.i(TAG, "Started attitude tracking (delay=$targetDelay, ar=$isArBevAttitudeActive, vision=$isVisionAttitudeActive)")
        }
        return true
    }

    fun readVisionAttitudeSnapshot(): VisionAttitudeSnapshot =
        VisionAttitudeSnapshot(hasValidVisionAttitude, liveVisionPitchDeg, liveVisionRollDeg)

    /**
     * Copies the latest 3x3 row-major device-to-world rotation matrix into [outMat9] (zero allocations)
     * and returns the active `Surface.ROTATION_*` display orientation, or `-1` if attitude isn't ready yet.
     */
    fun readLatestWorldRotationMatrix(outMat9: FloatArray): Int {
        if (outMat9.size < 9 || (!hasValidVisionAttitude && !isMonitoring)) return -1
        synchronized(latestWorldMatLock) {
            System.arraycopy(latestWorldRotMat9, 0, outMat9, 0, 9)
        }
        return cachedDisplayRotation
    }

    /**
     * Connects an active recording session and ensures native 104 Hz sensor acquisition is running.
     * Direct zero-allocation ring buffer integration.
     */
    fun startSessionRecording(recorder: com.bajajauto.roadsense.recording.ImuSessionRecorder) {
        stopVisionAttitudeTracking()
        this.activeRecorder = recorder
        if (!isMonitoring || currentSamplingDelayUs != DEFAULT_SAMPLING_DELAY_US) {
            startLiveMonitoring(delayUs = DEFAULT_SAMPLING_DELAY_US)
        }
    }

    /**
     * Detaches the session recorder when recording completes.
     */
    fun stopSessionRecording() {
        this.activeRecorder = null
        setOnFrameListener(null)
    }

    /**
     * Cleans up background threads and active listeners.
     */
    fun release() {
        stopBenchmark()
        isVisionAttitudeActive = false
        isArBevAttitudeActive = false
        syncAttitudeSensorRegistration()
        stopLiveMonitoring()
        setOnFrameListener(null)
        handlerThread.quitSafely()
    }
}
