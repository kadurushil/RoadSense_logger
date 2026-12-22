package com.bajajauto.roadsense.ui.components.gl

import android.annotation.SuppressLint
import android.content.Context
import android.opengl.GLSurfaceView
import android.os.SystemClock
import android.view.MotionEvent
import android.view.ViewConfiguration
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.bajajauto.roadsense.DebugToggles
import com.bajajauto.roadsense.chart.ChartGlConfig
import com.bajajauto.roadsense.chart.ChartGlGeometryBuilder
import com.bajajauto.roadsense.chart.ChartGlTripleBuffer
import com.bajajauto.roadsense.chart.ChartLayoutMode
import com.bajajauto.roadsense.chart.ChartSignal
import com.bajajauto.roadsense.chart.ChartYScaleMode
import com.bajajauto.roadsense.chart.SignalChartSnapshot
import com.bajajauto.roadsense.ui.RadarViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.withContext
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.abs
import kotlin.math.hypot

/**
 * Interactive OpenGL ES 3.0 `GLSurfaceView` handling 1-finger pan scrub, 2-finger pinch X/Y zoom,
 * tap crosshair cursor, and double-tap reset directly on the View layer.
 */
@SuppressLint("ViewConstructor")
private class InteractiveChartGlSurfaceView(
    context: Context,
    private val density: Float
) : GLSurfaceView(context) {

    @Volatile var currentWindowSec: Float = 15f
    @Volatile var currentYZoom: Float = 1f
    @Volatile var onWindowChanged: (Float) -> Unit = {}
    @Volatile var onYZoomChanged: (Float) -> Unit = {}
    @Volatile var onPanDeltaSec: (Double) -> Unit = {}
    @Volatile var onCursorTapped: (Float?) -> Unit = {}
    @Volatile var onDoubleTapReset: () -> Unit = {}

    private val touchSlop = ViewConfiguration.get(context).scaledTouchSlop.toFloat()
    private val leftGutterPx = 46f * density
    private val rightPadPx = 8f * density

    private var downX = 0f
    private var downY = 0f
    private var downTimeMs = 0L
    private var lastTapTimeMs = 0L
    private var prevSingleX = 0f
    private var movedBeyondSlop = false
    private var wasMultiTouch = false
    private var prevSpanX = 0f
    private var prevSpanY = 0f

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(event: MotionEvent): Boolean {
        val ptrCount = event.pointerCount
        val plotWidth = (width - leftGutterPx - rightPadPx).coerceAtLeast(1f)

        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                parent?.requestDisallowInterceptTouchEvent(true)
                downX = event.x
                downY = event.y
                prevSingleX = downX
                downTimeMs = System.currentTimeMillis()
                movedBeyondSlop = false
                wasMultiTouch = false
            }

            MotionEvent.ACTION_POINTER_DOWN -> {
                if (ptrCount >= 2) {
                    wasMultiTouch = true
                    movedBeyondSlop = true
                    prevSpanX = abs(event.getX(1) - event.getX(0))
                    prevSpanY = abs(event.getY(1) - event.getY(0))
                }
            }

            MotionEvent.ACTION_MOVE -> {
                if (ptrCount >= 2) {
                    val spanX = abs(event.getX(1) - event.getX(0))
                    val spanY = abs(event.getY(1) - event.getY(0))
                    if (!wasMultiTouch) {
                        wasMultiTouch = true
                        movedBeyondSlop = true
                        prevSpanX = spanX
                        prevSpanY = spanY
                    } else {
                        if (prevSpanX > 24f && spanX > 24f && spanX >= spanY * 0.55f) {
                            val nextWin = (currentWindowSec * (prevSpanX / spanX)).coerceIn(2f, 120f)
                            if (abs(nextWin - currentWindowSec) > 0.05f) {
                                onWindowChanged(nextWin)
                            }
                            prevSpanX = spanX
                        }
                        if (prevSpanY > 24f && spanY > 24f && spanY > spanX * 0.75f) {
                            val nextZoom = (currentYZoom * (prevSpanY / spanY)).coerceIn(0.15f, 8f)
                            if (abs(nextZoom - currentYZoom) > 0.01f) {
                                onYZoomChanged(nextZoom)
                            }
                            prevSpanY = spanY
                        }
                    }
                } else if (!wasMultiTouch) {
                    val x = event.x
                    val y = event.y
                    if (!movedBeyondSlop && hypot((x - downX).toDouble(), (y - downY).toDouble()) > touchSlop) {
                        movedBeyondSlop = true
                    }
                    if (movedBeyondSlop) {
                        val dx = x - prevSingleX
                        if (abs(dx) > 0.5f) {
                            val deltaSec = (dx / plotWidth) * currentWindowSec.toDouble()
                            onPanDeltaSec(deltaSec)
                        }
                    }
                    prevSingleX = x
                }
            }

            MotionEvent.ACTION_UP -> {
                parent?.requestDisallowInterceptTouchEvent(false)
                if (!movedBeyondSlop && !wasMultiTouch) {
                    val nowMs = System.currentTimeMillis()
                    if (nowMs - downTimeMs < 350L) {
                        if (nowMs - lastTapTimeMs < 300L) {
                            lastTapTimeMs = 0L
                            onDoubleTapReset()
                        } else {
                            lastTapTimeMs = nowMs
                            if (downX >= leftGutterPx && downX <= width - rightPadPx) {
                                val frac = ((downX - leftGutterPx) / plotWidth).coerceIn(0f, 1f)
                                onCursorTapped(frac)
                            } else {
                                onCursorTapped(null)
                            }
                        }
                    }
                }
            }

            MotionEvent.ACTION_CANCEL -> {
                parent?.requestDisallowInterceptTouchEvent(false)
            }
        }
        return true
    }
}

/**
 * Foxglove-inspired hardware-isolated OpenGL ES 3.0 signal oscilloscope host:
 * - Decouples 20 Hz sampling, bounds hysteresis, min-max decimation, and vertex packing onto a
 *   `Dispatchers.Default` background worker (zero Main UI Thread compute).
 * - Renders waveforms, gridlines, and GPU glyph-atlas labels onto an isolated `GLSurfaceView` HWC
 *   plane under `RENDERMODE_WHEN_DIRTY`, eliminating 20 Hz full-window Compose/Skia redraws.
 */
@Composable
fun ChartGlView(
    viewModel: RadarViewModel,
    selectedSignals: List<ChartSignal>,
    layoutMode: ChartLayoutMode,
    yScaleMode: ChartYScaleMode,
    timeWindowSec: Float,
    isPaused: Boolean,
    pausedSnapshot: SignalChartSnapshot?,
    panOffsetSec: Double,
    yZoomFactor: Float,
    cursorFrac: Float?,
    onTimeWindowChanged: (Float) -> Unit,
    onYZoomChanged: (Float) -> Unit,
    onPanDeltaSec: (Double) -> Unit,
    onCursorTapped: (Float?) -> Unit,
    onDoubleTapReset: () -> Unit,
    onGlInitError: () -> Unit,
    modifier: Modifier = Modifier
) {
    val lifecycleOwner = LocalLifecycleOwner.current
    val densityObj = LocalDensity.current
    val density = densityObj.density
    val scaledDensity = densityObj.fontScale * density

    val tripleBuffer = remember { ChartGlTripleBuffer() }
    val geometryBuilder = remember(viewModel.signalChartBuffer) {
        ChartGlGeometryBuilder(
            ringCapacity = viewModel.signalChartBuffer.capacity,
            channelCount = viewModel.signalChartBuffer.channelCount
        )
    }
    val glViewRef = remember { AtomicReference<InteractiveChartGlSurfaceView?>(null) }
    val atlasRef = remember { AtomicReference(BevGlyphAtlasMetrics.defaultForTests()) }
    val viewportRef = remember { AtomicReference(0 to 0) }
    val configRef = remember { AtomicReference(ChartGlConfig()) }
    val rebuildTrigger = remember { Channel<Unit>(Channel.CONFLATED) }
    val isLifecycleResumed = remember { AtomicBoolean(true) }
    val lastSampleElapsedMs = remember { AtomicLong(0L) }

    val debugSnapshot by DebugToggles.state.collectAsState()
    val perfLogEnabled = debugSnapshot.uiPerfProfilingLogs || debugSnapshot.masterDebugEnabled

    val onWindowCb by rememberUpdatedState(onTimeWindowChanged)
    val onYZoomCb by rememberUpdatedState(onYZoomChanged)
    val onPanCb by rememberUpdatedState(onPanDeltaSec)
    val onCursorCb by rememberUpdatedState(onCursorTapped)
    val onDoubleTapCb by rememberUpdatedState(onDoubleTapReset)

    val renderer = remember(tripleBuffer) {
        ChartGlRenderer(
            tripleBuffer = tripleBuffer,
            onAtlasReady = { metrics ->
                atlasRef.set(metrics)
                rebuildTrigger.trySend(Unit)
            },
            onViewportChanged = { w, h ->
                viewportRef.set(w to h)
                rebuildTrigger.trySend(Unit)
            },
            onGlInitError = onGlInitError
        )
    }

    // Publish latest UI configuration lock-free and trigger an immediate worker rebuild
    val currentConfig = ChartGlConfig(
        widthPx = 0,
        heightPx = 0,
        density = density,
        scaledDensity = scaledDensity,
        selectedSignals = selectedSignals,
        layoutMode = layoutMode,
        yScaleMode = yScaleMode,
        timeWindowSec = timeWindowSec,
        isPaused = isPaused,
        pausedSnapshot = pausedSnapshot,
        panOffsetSec = panOffsetSec,
        yZoomFactor = yZoomFactor,
        cursorFrac = cursorFrac
    )

    SideEffect {
        configRef.set(currentConfig)
        renderer.enablePerfWindowLog = perfLogEnabled
        glViewRef.get()?.let { view ->
            view.currentWindowSec = timeWindowSec
            view.currentYZoom = yZoomFactor
            view.onWindowChanged = onWindowCb
            view.onYZoomChanged = onYZoomCb
            view.onPanDeltaSec = onPanCb
            view.onCursorTapped = onCursorCb
            view.onDoubleTapReset = onDoubleTapCb
        }
        rebuildTrigger.trySend(Unit)
    }

    // 60 Hz VSync-locked smooth scrolling while live (0 Compose recompositions; capped at ~60 Hz on 120 Hz screens).
    // Pauses automatically when lifecycle is paused, buffer is empty, or telemetry feed is stale (>200 ms).
    LaunchedEffect(isPaused, panOffsetSec) {
        if (!isPaused && panOffsetSec <= 0.001) {
            var lastTriggerNs = 0L
            while (true) {
                withFrameNanos { frameNs ->
                    if (frameNs - lastTriggerNs >= 15_500_000L &&
                        isLifecycleResumed.get() &&
                        viewModel.signalChartBuffer.size > 0 &&
                        (SystemClock.elapsedRealtime() - lastSampleElapsedMs.get()) <= 200L
                    ) {
                        lastTriggerNs = frameNs
                        rebuildTrigger.trySend(Unit)
                    }
                }
            }
        }
    }

    // Subscribe to 20 Hz telemetry ticks off-thread (zero Compose recompositions)
    LaunchedEffect(viewModel, isPaused) {
        viewModel.chartSampleTick.collectLatest {
            lastSampleElapsedMs.set(SystemClock.elapsedRealtime())
            if (!isPaused) {
                rebuildTrigger.trySend(Unit)
            }
        }
    }

    // Dedicated Foxglove-style background geometry worker on Dispatchers.Default
    LaunchedEffect(viewModel.signalChartBuffer, geometryBuilder, tripleBuffer) {
        withContext(Dispatchers.Default) {
            for (@Suppress("UNUSED_VARIABLE") ignored in rebuildTrigger) {
                val (vw, vh) = viewportRef.get()
                if (vw <= 8 || vh <= 8) continue
                val cfg = configRef.get().copy(widthPx = vw, heightPx = vh)
                val atlas = atlasRef.get()
                val targetBuf = tripleBuffer.acquireWorkerBuffer()
                val liveClockSec = if (!cfg.isPaused) {
                    SystemClock.elapsedRealtimeNanos() / 1_000_000_000.0
                } else {
                    Double.NaN
                }
                geometryBuilder.buildFrame(
                    out = targetBuf,
                    ringBuffer = viewModel.signalChartBuffer,
                    config = cfg,
                    atlas = atlas,
                    liveClockSec = liveClockSec
                )
                tripleBuffer.publishWorkerBuffer()
                glViewRef.get()?.requestRender()
            }
        }
    }

    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            val view = glViewRef.get() ?: return@LifecycleEventObserver
            when (event) {
                Lifecycle.Event.ON_RESUME -> {
                    isLifecycleResumed.set(true)
                    view.onResume()
                    rebuildTrigger.trySend(Unit)
                }
                Lifecycle.Event.ON_PAUSE -> {
                    isLifecycleResumed.set(false)
                    view.onPause()
                }
                else -> Unit
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose {
            lifecycleOwner.lifecycle.removeObserver(observer)
            val view = glViewRef.getAndSet(null)
            try {
                view?.onPause()
            } catch (_: Throwable) {}
        }
    }

    AndroidView(
        factory = { ctx ->
            InteractiveChartGlSurfaceView(ctx, density).apply {
                setEGLContextClientVersion(3)
                setEGLConfigChooser(8, 8, 8, 8, 0, 0)
                preserveEGLContextOnPause = true
                setZOrderMediaOverlay(true)
                setRenderer(renderer)
                renderMode = GLSurfaceView.RENDERMODE_WHEN_DIRTY
                currentWindowSec = timeWindowSec
                currentYZoom = yZoomFactor
                this.onWindowChanged = onWindowCb
                this.onYZoomChanged = onYZoomCb
                this.onPanDeltaSec = onPanCb
                this.onCursorTapped = onCursorCb
                this.onDoubleTapReset = onDoubleTapCb
                glViewRef.set(this)
                rebuildTrigger.trySend(Unit)
            }
        },
        update = { view ->
            glViewRef.set(view)
            view.currentWindowSec = timeWindowSec
            view.currentYZoom = yZoomFactor
            rebuildTrigger.trySend(Unit)
        },
        onRelease = { view ->
            glViewRef.compareAndSet(view, null)
            try {
                view.onPause()
            } catch (_: Throwable) {}
        },
        modifier = modifier
    )
}
