package com.bajajauto.roadsense.ui.screens

import android.content.res.Configuration
import android.graphics.Paint
import android.graphics.Typeface
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.DeleteSweep
import androidx.compose.material.icons.filled.ExpandLess
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.FitScreen
import androidx.compose.material.icons.filled.Fullscreen
import androidx.compose.material.icons.filled.FullscreenExit
import androidx.compose.material.icons.filled.Menu
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.bajajauto.roadsense.chart.ChartLayoutMode
import com.bajajauto.roadsense.chart.ChartPreset
import com.bajajauto.roadsense.chart.ChartSignal
import com.bajajauto.roadsense.chart.ChartSignalCategory
import com.bajajauto.roadsense.chart.ChartYScaleMode
import com.bajajauto.roadsense.chart.SignalChartSnapshot
import com.bajajauto.roadsense.ui.RadarViewModel
import com.bajajauto.roadsense.ui.components.SignalChartCanvas
import com.bajajauto.roadsense.ui.components.formatSignalValue
import com.bajajauto.roadsense.ui.components.gl.ChartGlView
import com.bajajauto.roadsense.ui.components.gl.isOpenGlEs3Supported
import java.util.Locale
import kotlin.math.abs

private val TIME_WINDOW_PRESETS = floatArrayOf(5f, 15f, 30f, 60f, 120f)

/**
 * Live 20 Hz Multi-Signal Chart Card (`CHART` tab):
 * Vector vSignalyzer-inspired real-time oscilloscope for ADAS radar, ego CAN, IMU, and GNSS signals.
 *
 * - Default layout mode: [ChartLayoutMode.GROUPED_BY_UNIT] (`UNIT`), with 1-tap switching to `STACK` and `OVER`.
 * - Collapsible left signal sidebar (docked in Landscape, dismissible overlay drawer in Portrait).
 * - Zero-allocation direct-Canvas plot reading 20 Hz ring-buffer updates strictly inside DrawScope.
 */
@Composable
fun ChartDashboardCard(
    viewModel: RadarViewModel,
    modifier: Modifier = Modifier,
    isFullscreen: Boolean = false,
    onToggleFullscreen: (() -> Unit)? = null
) {
    if (isFullscreen && onToggleFullscreen != null) {
        BackHandler(onBack = onToggleFullscreen)
    }

    val configuration = LocalConfiguration.current
    val context = LocalContext.current
    val isLandscape = configuration.orientation == Configuration.ORIENTATION_LANDSCAPE

    val selectedSignals by viewModel.chartSelectedSignals.collectAsState()
    val layoutMode by viewModel.chartLayoutMode.collectAsState()
    val timeWindowSec by viewModel.chartTimeWindowSec.collectAsState()
    val yScaleMode by viewModel.chartYScaleMode.collectAsState()
    var glInitFailed by remember { mutableStateOf(false) }
    val useGlChart = remember(context, glInitFailed) {
        !glInitFailed && isOpenGlEs3Supported(context)
    }

    var isSidebarOpen by rememberSaveable(isLandscape, isFullscreen) {
        mutableStateOf(isLandscape && !isFullscreen)
    }
    var isPaused by remember { mutableStateOf(false) }
    var pausedSnapshot by remember { mutableStateOf<SignalChartSnapshot?>(null) }
    val pausedSnapshotRef = remember { arrayOfNulls<SignalChartSnapshot>(1) }
    var panOffsetSec by remember { mutableDoubleStateOf(0.0) }
    var yZoomFactor by remember { mutableFloatStateOf(1f) }
    var cursorFrac by remember { mutableStateOf<Float?>(null) }

    val togglePause: () -> Unit = {
        if (isPaused) {
            isPaused = false
            pausedSnapshot = null
            pausedSnapshotRef[0] = null
            panOffsetSec = 0.0
        } else {
            val snap = viewModel.signalChartBuffer.freezeSnapshot()
            pausedSnapshotRef[0] = snap
            pausedSnapshot = snap
            isPaused = true
        }
    }

    val resetView: () -> Unit = {
        isPaused = false
        pausedSnapshot = null
        pausedSnapshotRef[0] = null
        panOffsetSec = 0.0
        yZoomFactor = 1f
        cursorFrac = null
        if (yScaleMode == ChartYScaleMode.MANUAL) {
            viewModel.setChartYScaleMode(ChartYScaleMode.AUTO)
        }
    }

    val handlePanDelta: (Double) -> Unit = { deltaSec ->
        if (pausedSnapshotRef[0] == null) {
            val snap = viewModel.signalChartBuffer.freezeSnapshot()
            pausedSnapshotRef[0] = snap
            pausedSnapshot = snap
            isPaused = true
        }
        val snap = pausedSnapshotRef[0]
        val maxPan = if (snap != null && snap.count > 1) {
            (snap.latestTimestampSec - snap.oldestTimestampSec - timeWindowSec * 0.1).coerceAtLeast(0.0)
        } else {
            120.0
        }
        panOffsetSec = (panOffsetSec + deltaSec).coerceIn(0.0, maxPan)
    }

    val handleYZoom: (Float) -> Unit = { nextFactor ->
        yZoomFactor = nextFactor
        if (yScaleMode != ChartYScaleMode.MANUAL) {
            viewModel.setChartYScaleMode(ChartYScaleMode.MANUAL)
        }
    }

    Box(
        modifier = modifier
            .fillMaxSize()
            .background(Color(0xFF080B10))
    ) {
        if (isLandscape) {
            Row(modifier = Modifier.fillMaxSize()) {
                if (isSidebarOpen) {
                    ChartSignalSidebar(
                        viewModel = viewModel,
                        selectedSignals = selectedSignals,
                        onCollapse = { isSidebarOpen = false },
                        modifier = Modifier
                            .width(204.dp)
                            .fillMaxHeight()
                    )
                    Box(
                        modifier = Modifier
                            .width(1.dp)
                            .fillMaxHeight()
                            .background(Color(0xFF1F2A38))
                    )
                }

                Column(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxHeight()
                ) {
                    ChartToolbar(
                        selectedCount = selectedSignals.size,
                        isSidebarOpen = isSidebarOpen,
                        onToggleSidebar = { isSidebarOpen = !isSidebarOpen },
                        layoutMode = layoutMode,
                        onSelectLayout = { viewModel.setChartLayoutMode(it) },
                        timeWindowSec = timeWindowSec,
                        onSelectTimeWindow = { viewModel.setChartTimeWindowSec(it) },
                        yScaleMode = yScaleMode,
                        onCycleYScale = {
                            val next = when (yScaleMode) {
                                ChartYScaleMode.AUTO -> ChartYScaleMode.FIXED
                                ChartYScaleMode.FIXED -> ChartYScaleMode.AUTO
                                ChartYScaleMode.MANUAL -> ChartYScaleMode.AUTO
                            }
                            yZoomFactor = 1f
                            viewModel.setChartYScaleMode(next)
                        },
                        isPaused = isPaused,
                        onTogglePause = togglePause,
                        onFitReset = resetView,
                        onClearBuffer = {
                            viewModel.clearChartBuffer()
                            if (isPaused) {
                                pausedSnapshot = viewModel.signalChartBuffer.freezeSnapshot()
                                panOffsetSec = 0.0
                            }
                        },
                        isFullscreen = isFullscreen,
                        onToggleFullscreen = onToggleFullscreen
                    )

                    ChartPlotHost(
                        viewModel = viewModel,
                        useGlChart = useGlChart,
                        selectedSignals = selectedSignals,
                        layoutMode = layoutMode,
                        yScaleMode = yScaleMode,
                        timeWindowSec = timeWindowSec,
                        isPaused = isPaused,
                        pausedSnapshot = pausedSnapshot,
                        panOffsetSec = panOffsetSec,
                        yZoomFactor = yZoomFactor,
                        cursorFrac = cursorFrac,
                        onTimeWindowChanged = { viewModel.setChartTimeWindowSec(it) },
                        onYZoomChanged = handleYZoom,
                        onPanDeltaSec = handlePanDelta,
                        onCursorTapped = { cursorFrac = it },
                        onDoubleTapReset = resetView,
                        onGlInitError = { glInitFailed = true },
                        modifier = Modifier
                            .fillMaxWidth()
                            .weight(1f)
                    )

                    ChartFooterStatusStrip(
                        isPaused = isPaused,
                        panOffsetSec = panOffsetSec,
                        cursorActive = cursorFrac != null,
                        onClearCursor = { cursorFrac = null }
                    )
                }
            }
        } else {
            // Portrait: Full-width chart + dismissible left overlay drawer for signal picking
            Column(modifier = Modifier.fillMaxSize()) {
                ChartToolbar(
                    selectedCount = selectedSignals.size,
                    isSidebarOpen = isSidebarOpen,
                    onToggleSidebar = { isSidebarOpen = !isSidebarOpen },
                    layoutMode = layoutMode,
                    onSelectLayout = { viewModel.setChartLayoutMode(it) },
                    timeWindowSec = timeWindowSec,
                    onSelectTimeWindow = { viewModel.setChartTimeWindowSec(it) },
                    yScaleMode = yScaleMode,
                    onCycleYScale = {
                        val next = when (yScaleMode) {
                            ChartYScaleMode.AUTO -> ChartYScaleMode.FIXED
                            ChartYScaleMode.FIXED -> ChartYScaleMode.AUTO
                            ChartYScaleMode.MANUAL -> ChartYScaleMode.AUTO
                        }
                        yZoomFactor = 1f
                        viewModel.setChartYScaleMode(next)
                    },
                    isPaused = isPaused,
                    onTogglePause = togglePause,
                    onFitReset = resetView,
                    onClearBuffer = {
                        viewModel.clearChartBuffer()
                        if (isPaused) {
                            pausedSnapshot = viewModel.signalChartBuffer.freezeSnapshot()
                            panOffsetSec = 0.0
                        }
                    },
                    isFullscreen = isFullscreen,
                    onToggleFullscreen = onToggleFullscreen
                )

                ChartPlotHost(
                    viewModel = viewModel,
                    useGlChart = useGlChart,
                    selectedSignals = selectedSignals,
                    layoutMode = layoutMode,
                    yScaleMode = yScaleMode,
                    timeWindowSec = timeWindowSec,
                    isPaused = isPaused,
                    pausedSnapshot = pausedSnapshot,
                    panOffsetSec = panOffsetSec,
                    yZoomFactor = yZoomFactor,
                    cursorFrac = cursorFrac,
                    onTimeWindowChanged = { viewModel.setChartTimeWindowSec(it) },
                    onYZoomChanged = handleYZoom,
                    onPanDeltaSec = handlePanDelta,
                    onCursorTapped = { cursorFrac = it },
                    onDoubleTapReset = resetView,
                    onGlInitError = { glInitFailed = true },
                    modifier = Modifier
                        .fillMaxWidth()
                        .weight(1f)
                )

                ChartFooterStatusStrip(
                    isPaused = isPaused,
                    panOffsetSec = panOffsetSec,
                    cursorActive = cursorFrac != null,
                    onClearCursor = { cursorFrac = null }
                )
            }

            if (isSidebarOpen) {
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .background(Color.Black.copy(alpha = 0.50f))
                        .clickable { isSidebarOpen = false }
                )
                ChartSignalSidebar(
                    viewModel = viewModel,
                    selectedSignals = selectedSignals,
                    onCollapse = { isSidebarOpen = false },
                    modifier = Modifier
                        .align(Alignment.CenterStart)
                        .width(244.dp)
                        .fillMaxHeight()
                )
            }
        }
    }
}

@Composable
private fun ChartPlotHost(
    viewModel: RadarViewModel,
    useGlChart: Boolean,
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
    if (useGlChart) {
        ChartGlView(
            viewModel = viewModel,
            selectedSignals = selectedSignals,
            layoutMode = layoutMode,
            yScaleMode = yScaleMode,
            timeWindowSec = timeWindowSec,
            isPaused = isPaused,
            pausedSnapshot = pausedSnapshot,
            panOffsetSec = panOffsetSec,
            yZoomFactor = yZoomFactor,
            cursorFrac = cursorFrac,
            onTimeWindowChanged = onTimeWindowChanged,
            onYZoomChanged = onYZoomChanged,
            onPanDeltaSec = onPanDeltaSec,
            onCursorTapped = onCursorTapped,
            onDoubleTapReset = onDoubleTapReset,
            onGlInitError = onGlInitError,
            modifier = modifier.background(Color.Transparent)
        )
    } else {
        val sampleTickState = viewModel.chartSampleTick.collectAsState()
        SignalChartCanvas(
            ringBuffer = viewModel.signalChartBuffer,
            sampleTickState = sampleTickState,
            selectedSignals = selectedSignals,
            layoutMode = layoutMode,
            yScaleMode = yScaleMode,
            timeWindowSec = timeWindowSec,
            isPaused = isPaused,
            pausedSnapshot = pausedSnapshot,
            panOffsetSec = panOffsetSec,
            yZoomFactor = yZoomFactor,
            cursorFrac = cursorFrac,
            onTimeWindowChanged = onTimeWindowChanged,
            onYZoomChanged = onYZoomChanged,
            onPanDeltaSec = onPanDeltaSec,
            onCursorTapped = onCursorTapped,
            onDoubleTapReset = onDoubleTapReset,
            modifier = modifier
        )
    }
}

@Composable
private fun ChartToolbar(
    selectedCount: Int,
    isSidebarOpen: Boolean,
    onToggleSidebar: () -> Unit,
    layoutMode: ChartLayoutMode,
    onSelectLayout: (ChartLayoutMode) -> Unit,
    timeWindowSec: Float,
    onSelectTimeWindow: (Float) -> Unit,
    yScaleMode: ChartYScaleMode,
    onCycleYScale: () -> Unit,
    isPaused: Boolean,
    onTogglePause: () -> Unit,
    onFitReset: () -> Unit,
    onClearBuffer: () -> Unit,
    isFullscreen: Boolean,
    onToggleFullscreen: (() -> Unit)?
) {
    Surface(
        color = Color(0xFF0E141D),
        modifier = Modifier
            .fillMaxWidth()
            .height(34.dp)
    ) {
        Row(
            modifier = Modifier
                .fillMaxSize()
                .horizontalScroll(rememberScrollState())
                .padding(horizontal = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(5.dp)
        ) {
            // Sidebar toggle button
            ChartToolbarChip(
                label = "$selectedCount",
                selected = isSidebarOpen,
                selectedBg = Color(0xFF1E3A5F),
                selectedFg = Color(0xFF80D8FF),
                leadingIcon = {
                    Icon(
                        imageVector = Icons.Default.Menu,
                        contentDescription = "Signals",
                        tint = if (isSidebarOpen) Color(0xFF80D8FF) else Color(0xFFB0BEC5),
                        modifier = Modifier.size(13.dp)
                    )
                },
                onClick = onToggleSidebar
            )

            if (onToggleFullscreen != null) {
                ChartToolbarChip(
                    label = if (isFullscreen) "Exit" else "Full",
                    selected = isFullscreen,
                    selectedBg = Color(0xFF37474F),
                    selectedFg = Color(0xFFFFD54F),
                    leadingIcon = {
                        Icon(
                            imageVector = if (isFullscreen) Icons.Default.FullscreenExit else Icons.Default.Fullscreen,
                            contentDescription = if (isFullscreen) "Exit Fullscreen Chart" else "Fullscreen Chart",
                            tint = if (isFullscreen) Color(0xFFFFD54F) else Color(0xFF80D8FF),
                            modifier = Modifier.size(14.dp)
                        )
                    },
                    onClick = onToggleFullscreen
                )
            }

            ToolbarDivider()

            // Layout mode chips: UNIT (default) | STACK | OVER
            ChartLayoutMode.entries.forEach { mode ->
                ChartToolbarChip(
                    label = mode.label,
                    selected = layoutMode == mode,
                    selectedBg = Color(0xFF006064),
                    selectedFg = Color(0xFF80DEEA),
                    onClick = { onSelectLayout(mode) }
                )
            }

            ToolbarDivider()

            // Time window chips (5s / 15s / 30s / 60s / 120s)
            val isCustomZoom = TIME_WINDOW_PRESETS.none { abs(it - timeWindowSec) < 0.6f }
            if (isCustomZoom) {
                ChartToolbarChip(
                    label = String.format(Locale.US, "%.1fs", timeWindowSec),
                    selected = true,
                    selectedBg = Color(0xFF37474F),
                    selectedFg = Color(0xFFFFD54F),
                    onClick = { onSelectTimeWindow(15f) }
                )
            }
            TIME_WINDOW_PRESETS.forEach { sec ->
                val isSelected = abs(timeWindowSec - sec) < 0.6f
                ChartToolbarChip(
                    label = "${sec.toInt()}s",
                    selected = isSelected,
                    selectedBg = Color(0xFF1B5E20),
                    selectedFg = Color(0xFFA5D6A7),
                    onClick = { onSelectTimeWindow(sec) }
                )
            }

            ToolbarDivider()

            // Y-Scale mode toggle (AUTO / FIX / MAN)
            ChartToolbarChip(
                label = "Y:${yScaleMode.label}",
                selected = yScaleMode != ChartYScaleMode.FIXED,
                selectedBg = if (yScaleMode == ChartYScaleMode.MANUAL) Color(0xFF4E342E) else Color(0xFF283593),
                selectedFg = if (yScaleMode == ChartYScaleMode.MANUAL) Color(0xFFFFCC80) else Color(0xFFC5CAE9),
                onClick = onCycleYScale
            )

            // LIVE / PAUSE transport button
            ChartToolbarChip(
                label = if (isPaused) "PAUSED" else "LIVE",
                selected = true,
                selectedBg = if (isPaused) Color(0xFF795548) else Color(0xFF1B5E20),
                selectedFg = if (isPaused) Color(0xFFFFE082) else Color(0xFF69F0AE),
                leadingIcon = {
                    Icon(
                        imageVector = if (isPaused) Icons.Default.PlayArrow else Icons.Default.Pause,
                        contentDescription = if (isPaused) "Resume Live" else "Pause Chart",
                        tint = if (isPaused) Color(0xFFFFE082) else Color(0xFF69F0AE),
                        modifier = Modifier.size(13.dp)
                    )
                },
                onClick = onTogglePause
            )

            // FIT / RESET button
            ChartToolbarChip(
                label = "FIT",
                selected = false,
                selectedBg = Color(0xFF263238),
                selectedFg = Color.White,
                leadingIcon = {
                    Icon(
                        imageVector = Icons.Default.FitScreen,
                        contentDescription = "Fit and Reset",
                        tint = Color(0xFFB0BEC5),
                        modifier = Modifier.size(13.dp)
                    )
                },
                onClick = onFitReset
            )

            // Clear ring buffer button
            ChartToolbarChip(
                label = "CLR",
                selected = false,
                selectedBg = Color(0xFF3E2723),
                selectedFg = Color(0xFFFFAB91),
                leadingIcon = {
                    Icon(
                        imageVector = Icons.Default.DeleteSweep,
                        contentDescription = "Clear Buffer",
                        tint = Color(0xFF90A4AE),
                        modifier = Modifier.size(13.dp)
                    )
                },
                onClick = onClearBuffer
            )
        }
    }
    HorizontalDivider(color = Color(0xFF1F2A38), thickness = 1.dp)
}

@Composable
private fun ToolbarDivider() {
    Box(
        modifier = Modifier
            .width(1.dp)
            .height(16.dp)
            .background(Color(0xFF263238))
    )
}

@Composable
private fun ChartToolbarChip(
    label: String,
    selected: Boolean,
    selectedBg: Color,
    selectedFg: Color,
    leadingIcon: (@Composable () -> Unit)? = null,
    onClick: () -> Unit
) {
    Surface(
        selected = selected,
        onClick = onClick,
        shape = RoundedCornerShape(6.dp),
        color = if (selected) selectedBg else Color(0xFF161E29),
        border = BorderStroke(
            width = 1.dp,
            color = if (selected) selectedFg.copy(alpha = 0.55f) else Color(0xFF2A3646)
        ),
        modifier = Modifier.height(24.dp)
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 7.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(3.dp)
        ) {
            leadingIcon?.invoke()
            Text(
                text = label,
                fontSize = 10.sp,
                fontFamily = FontFamily.Monospace,
                fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                color = if (selected) selectedFg else Color(0xFFB0BEC5),
                maxLines = 1,
                softWrap = false
            )
        }
    }
}

@Composable
private fun ChartFooterStatusStrip(
    isPaused: Boolean,
    panOffsetSec: Double,
    cursorActive: Boolean,
    onClearCursor: () -> Unit
) {
    Surface(
        color = Color(0xFF0C1118),
        modifier = Modifier
            .fillMaxWidth()
            .height(18.dp)
    ) {
        Row(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            val statusText = when {
                isPaused && panOffsetSec > 0.05 ->
                    String.format(Locale.US, "PAUSED · History -%.1fs (Drag to scrub · Double-tap = Live)", panOffsetSec)
                isPaused ->
                    "PAUSED · Drag to pan · Pinch X/Y to zoom · Tap for cursor"
                cursorActive ->
                    "CURSOR ACTIVE · Tap to move · Double-tap to clear"
                else ->
                    "20 Hz LIVE · Pinch X/Y = Zoom · Drag = Scrub History · Tap = Cursor"
            }
            Text(
                text = statusText,
                fontSize = 9.sp,
                fontFamily = FontFamily.Monospace,
                color = if (isPaused) Color(0xFFFFD54F) else Color(0xFF607D8B),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f)
            )
            if (cursorActive) {
                Text(
                    text = "Clear Cursor",
                    fontSize = 9.sp,
                    fontWeight = FontWeight.Bold,
                    color = Color(0xFFFFCA28),
                    maxLines = 1,
                    softWrap = false,
                    modifier = Modifier
                        .padding(start = 8.dp)
                        .clickable(onClick = onClearCursor)
                )
            }
        }
    }
}

/**
 * Collapsible vSignalyzer Signal Explorer sidebar with 1-tap presets, category accordions,
 * color swatches, and 4 Hz live numeric readouts.
 */
@Composable
private fun ChartSignalSidebar(
    viewModel: RadarViewModel,
    selectedSignals: List<ChartSignal>,
    onCollapse: () -> Unit,
    modifier: Modifier = Modifier
) {
    val selectedSet = remember(selectedSignals) { selectedSignals.toSet() }
    val latestValuesState = viewModel.chartLatestValues.collectAsState()
    val expandedCategories = remember {
        mutableStateMapOf(
            ChartSignalCategory.ADAS_LEAD to true,
            ChartSignalCategory.EGO_CAN to true,
            ChartSignalCategory.TRACKER_DSP to false,
            ChartSignalCategory.PHONE_IMU to false,
            ChartSignalCategory.GNSS to false
        )
    }

    val density = LocalDensity.current.density
    val scaledDensity = LocalDensity.current.fontScale * density
    val sharedValPaint = remember(scaledDensity) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 9.0f * scaledDensity
            typeface = Typeface.MONOSPACE
            textAlign = Paint.Align.RIGHT
        }
    }
    val sharedBaselineOffset = remember(sharedValPaint) {
        -((sharedValPaint.ascent() + sharedValPaint.descent()) * 0.5f)
    }
    val sharedCharBuf = remember { CharArray(24) }
    val signalsByCategory = remember {
        ChartSignalCategory.entries.associateWith { cat ->
            ChartSignal.ALL.filter { it.category == cat }
        }
    }

    Surface(
        color = Color(0xFF0D131C),
        modifier = modifier
    ) {
        Column(modifier = Modifier.fillMaxSize()) {
            // Sidebar Header
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(34.dp)
                    .padding(horizontal = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text(
                    text = "SIGNALS (${selectedSignals.size})",
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    fontWeight = FontWeight.Bold,
                    color = Color(0xFFCFD8DC),
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                Surface(
                    onClick = onCollapse,
                    shape = RoundedCornerShape(4.dp),
                    color = Color(0xFF1C2633),
                    modifier = Modifier.size(22.dp)
                ) {
                    Box(contentAlignment = Alignment.Center) {
                        Icon(
                            imageVector = Icons.Default.Close,
                            contentDescription = "Collapse Signal Sidebar",
                            tint = Color(0xFFB0BEC5),
                            modifier = Modifier.size(14.dp)
                        )
                    }
                }
            }
            HorizontalDivider(color = Color(0xFF1F2A38), thickness = 1.dp)

            // 1-Tap Preset Strip
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .horizontalScroll(rememberScrollState())
                    .padding(horizontal = 6.dp, vertical = 5.dp),
                horizontalArrangement = Arrangement.spacedBy(4.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                ChartPreset.entries.forEach { preset ->
                    val isPresetActive = selectedSignals == preset.signals
                    ChartToolbarChip(
                        label = preset.label,
                        selected = isPresetActive,
                        selectedBg = Color(0xFF1E3A5F),
                        selectedFg = Color(0xFF80D8FF),
                        onClick = { viewModel.applyChartPreset(preset) }
                    )
                }
                ChartToolbarChip(
                    label = "None",
                    selected = selectedSignals.isEmpty(),
                    selectedBg = Color(0xFF4E342E),
                    selectedFg = Color(0xFFFFAB91),
                    onClick = { viewModel.clearChartSignals() }
                )
            }
            HorizontalDivider(color = Color(0xFF1F2A38), thickness = 1.dp)

            // Virtualized Categorized Signal List (draws only visible rows, 1 shared RenderNode)
            LazyColumn(
                contentPadding = PaddingValues(vertical = 4.dp),
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f)
                    .graphicsLayer()
            ) {
                ChartSignalCategory.entries.forEach { category ->
                    val catSignals = signalsByCategory[category].orEmpty()
                    val catSelectedCount = catSignals.count { it in selectedSet }
                    val isExpanded = expandedCategories[category] == true

                    item(key = "hdr_${category.name}", contentType = "header") {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable { expandedCategories[category] = !isExpanded }
                                .background(Color(0xFF131B26))
                                .padding(horizontal = 8.dp, vertical = 6.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween
                        ) {
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(4.dp),
                                modifier = Modifier.weight(1f)
                            ) {
                                Icon(
                                    imageVector = if (isExpanded) Icons.Default.ExpandLess else Icons.Default.ExpandMore,
                                    contentDescription = null,
                                    tint = Color(0xFF90A4AE),
                                    modifier = Modifier.size(14.dp)
                                )
                                Text(
                                    text = category.title,
                                    fontSize = 10.sp,
                                    fontWeight = FontWeight.Bold,
                                    color = Color(0xFFB0BEC5),
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                    modifier = Modifier.weight(1f)
                                )
                            }
                            if (catSelectedCount > 0) {
                                Surface(
                                    shape = RoundedCornerShape(8.dp),
                                    color = Color(0xFF006064),
                                    modifier = Modifier.padding(start = 4.dp)
                                ) {
                                    Text(
                                        text = "$catSelectedCount",
                                        fontSize = 9.sp,
                                        fontFamily = FontFamily.Monospace,
                                        fontWeight = FontWeight.Bold,
                                        color = Color(0xFF80DEEA),
                                        maxLines = 1,
                                        softWrap = false,
                                        modifier = Modifier.padding(horizontal = 5.dp, vertical = 1.dp)
                                    )
                                }
                            }
                        }
                    }

                    if (isExpanded) {
                        items(
                            items = catSignals,
                            key = { it.ordinal },
                            contentType = { "signal_row" }
                        ) { signal ->
                            SidebarSignalRow(
                                latestValuesState = latestValuesState,
                                signal = signal,
                                isSelected = signal in selectedSet,
                                valPaint = sharedValPaint,
                                baselineOffset = sharedBaselineOffset,
                                charBuf = sharedCharBuf,
                                onToggle = { viewModel.toggleChartSignal(signal) }
                            )
                        }
                    }
                }
            }
        }
    }
}

/**
 * Zero-recomposition, zero-allocation virtualized sidebar row: formats values directly into a
 * shared `CharArray` using a shared `Paint` and precomputed baseline inside `DrawScope`.
 */
@Composable
private fun SidebarSignalRow(
    latestValuesState: State<FloatArray>,
    signal: ChartSignal,
    isSelected: Boolean,
    valPaint: Paint,
    baselineOffset: Float,
    charBuf: CharArray,
    onToggle: () -> Unit
) {
    val sigColor = Color(signal.colorArgb)

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onToggle)
            .background(if (isSelected) Color(0xFF15202E) else Color.Transparent)
            .padding(horizontal = 8.dp, vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp)
    ) {
        // Color-coded selection box
        Surface(
            shape = RoundedCornerShape(3.dp),
            color = if (isSelected) sigColor else Color.Transparent,
            border = BorderStroke(1.2.dp, sigColor),
            modifier = Modifier.size(13.dp)
        ) {
            if (isSelected) {
                Box(contentAlignment = Alignment.Center) {
                    Icon(
                        imageVector = Icons.Default.Check,
                        contentDescription = null,
                        tint = Color(0xFF080B10),
                        modifier = Modifier.size(10.dp)
                    )
                }
            }
        }

        Text(
            text = signal.displayName,
            fontSize = 10.sp,
            fontWeight = if (isSelected) FontWeight.SemiBold else FontWeight.Normal,
            color = if (isSelected) Color(0xFFECEFF1) else Color(0xFF90A4AE),
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.weight(1f)
        )

        Canvas(
            modifier = Modifier
                .width(68.dp)
                .height(14.dp)
                .clearAndSetSemantics {}
        ) {
            val arr = latestValuesState.value
            val rawVal = if (signal.ordinal < arr.size) arr[signal.ordinal] else Float.NaN
            val len = formatSignalWithUnitIntoChars(rawVal, signal.decimals, signal.unit, charBuf)
            valPaint.color = if (rawVal.isFinite()) signal.colorArgb else 0xFF546E7A.toInt()
            val baseline = (size.height * 0.5f) + baselineOffset
            drawContext.canvas.nativeCanvas.drawText(charBuf, 0, len, size.width, baseline, valPaint)
        }
    }
}

private fun formatSignalWithUnitIntoChars(
    value: Float,
    decimals: Int,
    unit: String,
    out: CharArray
): Int {
    var pos = 0
    if (!value.isFinite()) {
        if (pos + 1 < out.size) {
            out[pos++] = '-'
            out[pos++] = '-'
        }
    } else if (decimals == 0 || abs(value) >= 100_000f) {
        val iv = kotlin.math.round(value).toInt()
        pos = writeIntChars(iv, out, pos)
    } else {
        val scale = if (decimals == 1) 10 else 100
        val scaled = kotlin.math.round(value * scale).toInt()
        val absScaled = abs(scaled)
        if (scaled < 0 && absScaled > 0 && pos < out.size) out[pos++] = '-'
        pos = writeIntChars(absScaled / scale, out, pos)
        if (pos < out.size) out[pos++] = '.'
        val frac = absScaled % scale
        if (decimals == 2 && frac < 10 && pos < out.size) out[pos++] = '0'
        pos = writeIntChars(frac, out, pos)
    }
    val uLen = minOf(unit.length, out.size - pos)
    for (i in 0 until uLen) {
        out[pos++] = unit[i]
    }
    return pos
}

private fun writeIntChars(v: Int, out: CharArray, startPos: Int): Int {
    if (startPos >= out.size) return startPos
    var n = v
    var pos = startPos
    if (n == 0) {
        out[pos++] = '0'
        return pos
    }
    if (n < 0) {
        out[pos++] = '-'
        n = -n
    }
    val digitStart = pos
    while (n > 0 && pos < out.size) {
        out[pos++] = ('0'.code + (n % 10)).toChar()
        n /= 10
    }
    var l = digitStart
    var r = pos - 1
    while (l < r) {
        val tmp = out[l]
        out[l] = out[r]
        out[r] = tmp
        l++
        r--
    }
    return pos
}
