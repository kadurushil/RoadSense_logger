package com.bajajauto.roadsense.ui.custom.panels

import android.Manifest
import android.content.Context
import android.view.WindowManager
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.VideocamOff
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.bajajauto.roadsense.DebugToggles
import com.bajajauto.roadsense.chart.ChartYScaleMode
import com.bajajauto.roadsense.chart.SignalChartSnapshot
import com.bajajauto.roadsense.gnss.GnssState
import com.bajajauto.roadsense.ui.RadarViewModel
import com.bajajauto.roadsense.ui.components.IsolatedVisionDetectionOverlay
import com.bajajauto.roadsense.ui.components.RadarBevPlot
import com.bajajauto.roadsense.ui.components.SignalChartCanvas
import com.bajajauto.roadsense.ui.components.ViewfinderRadarOverlay
import com.bajajauto.roadsense.ui.components.bindPersistentCameraViewport
import com.bajajauto.roadsense.ui.components.gl.ChartGlView
import com.bajajauto.roadsense.ui.components.gl.isOpenGlEs3Supported
import com.bajajauto.roadsense.ui.custom.CustomPanelType
import java.util.Locale

private val PANEL_BG = Color(0xFF080B10)
private val CARD_BG = Color(0xFF0D1117)
private val ACCENT_CYAN = Color(0xFF00E5FF)
private val ACCENT_GREEN = Color(0xFF69F0AE)
private val ACCENT_AMBER = Color(0xFFFFD54F)
private val ACCENT_RED = Color(0xFFFF5252)
private val TEXT_MUTED = Color(0xFF90A4AE)

/**
 * Zero-chrome embeddable panel router for the Custom Cockpit Card (Plan #138).
 *
 * Every panel mirrors the live configuration from its corresponding main tab
 * (`RadarViewModel` + `DebugToggles`), keeping drive mode ultra-clean with only a
 * compact corner status pill per panel.
 */
@Composable
fun CustomPanelHost(
    panelType: CustomPanelType,
    viewModel: RadarViewModel,
    isLandscape: Boolean,
    isFullscreen: Boolean,
    isTabActive: Boolean,
    onEmptySlotTap: () -> Unit,
    modifier: Modifier = Modifier
) {
    when (panelType) {
        CustomPanelType.EMPTY -> EmptyPanelSlot(
            onClick = onEmptySlotTap,
            modifier = modifier
        )
        CustomPanelType.RADAR_BEV -> CompactRadarBevPanel(
            viewModel = viewModel,
            isLandscape = isLandscape,
            modifier = modifier
        )
        CustomPanelType.SIGNAL_CHART -> CompactChartPanel(
            viewModel = viewModel,
            modifier = modifier
        )
        CustomPanelType.CAMERA_HUD -> CompactCameraHudPanel(
            viewModel = viewModel,
            isFullscreen = isFullscreen,
            isTabActive = isTabActive,
            modifier = modifier
        )
        CustomPanelType.TELEMETRY_SUMMARY -> CompactTelemetryPanel(
            viewModel = viewModel,
            modifier = modifier
        )
        CustomPanelType.IMU_MINI -> CompactImuPanel(
            viewModel = viewModel,
            modifier = modifier
        )
        CustomPanelType.GNSS_MINI -> CompactGnssPanel(
            viewModel = viewModel,
            modifier = modifier
        )
        CustomPanelType.CAN_MINI -> CompactCanPanel(
            viewModel = viewModel,
            modifier = modifier
        )
    }
}

@Composable
private fun EmptyPanelSlot(
    onClick: () -> Unit,
    modifier: Modifier = Modifier
) {
    val dashEffect = remember { PathEffect.dashPathEffect(floatArrayOf(14f, 10f), 0f) }
    Box(
        contentAlignment = Alignment.Center,
        modifier = modifier
            .fillMaxSize()
            .background(PANEL_BG)
            .padding(6.dp)
            .drawBehind {
                drawRoundRect(
                    color = Color(0xFF2B3A4D),
                    cornerRadius = CornerRadius(10.dp.toPx(), 10.dp.toPx()),
                    style = Stroke(width = 1.5.dp.toPx(), pathEffect = dashEffect)
                )
            }
            .clickable(onClick = onClick)
    ) {
        Surface(
            color = Color(0xFF121A24),
            shape = RoundedCornerShape(16.dp),
            border = BorderStroke(1.dp, Color(0xFF2F455C))
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(4.dp),
                modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp)
            ) {
                Icon(
                    imageVector = Icons.Default.Add,
                    contentDescription = "Add Panel",
                    tint = ACCENT_CYAN,
                    modifier = Modifier.size(16.dp)
                )
                Text(
                    text = "Add Panel",
                    color = Color(0xFFE0F7FA),
                    fontSize = 11.sp,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    softWrap = false
                )
            }
        }
    }
}

@Composable
private fun PanelCornerBadge(
    text: String,
    accent: Color = ACCENT_CYAN,
    modifier: Modifier = Modifier
) {
    Surface(
        color = Color.Black.copy(alpha = 0.58f),
        shape = RoundedCornerShape(4.dp),
        modifier = modifier
            .padding(5.dp)
            .clearAndSetSemantics {}
    ) {
        Text(
            text = text,
            color = accent,
            fontSize = 8.5.sp,
            fontWeight = FontWeight.Bold,
            fontFamily = FontFamily.Monospace,
            maxLines = 1,
            softWrap = false,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(horizontal = 5.dp, vertical = 1.5.dp)
        )
    }
}

@Composable
private fun CompactRadarBevPanel(
    viewModel: RadarViewModel,
    isLandscape: Boolean,
    modifier: Modifier = Modifier
) {
    val maxRange by viewModel.radarMaxRange.collectAsState()
    val debugState by DebugToggles.state.collectAsState()
    val modeLabel = if (debugState.useGlBevRenderer && debugState.bev3dMode) {
        if (debugState.bevArMode) "AR" else "3D"
    } else if (debugState.useGlBevRenderer) {
        "2D"
    } else {
        "Skia"
    }
    val srcLabel = debugState.bevTrackerSourceMode.shortLabel

    Box(
        modifier = modifier
            .fillMaxSize()
            .background(PANEL_BG)
    ) {
        RadarBevPlot(
            viewModel = viewModel,
            isLandscape = isLandscape,
            showChrome = false,
            showLegend = false,
            modifier = Modifier.fillMaxSize()
        )
        PanelCornerBadge(
            text = "RAD $modeLabel • ${maxRange.toInt()}m • $srcLabel",
            accent = if (debugState.bevTrackerSourceMode.needsCustomEngine) ACCENT_CYAN else ACCENT_GREEN,
            modifier = Modifier.align(Alignment.BottomStart)
        )
    }
}

@Composable
private fun CompactChartPanel(
    viewModel: RadarViewModel,
    modifier: Modifier = Modifier
) {
    val context = LocalContext.current
    val selectedSignals by viewModel.chartSelectedSignals.collectAsState()
    val layoutMode by viewModel.chartLayoutMode.collectAsState()
    val timeWindowSec by viewModel.chartTimeWindowSec.collectAsState()
    val yScaleMode by viewModel.chartYScaleMode.collectAsState()

    var glInitFailed by remember { mutableStateOf(false) }
    val useGlChart = remember(context, glInitFailed) {
        !glInitFailed && isOpenGlEs3Supported(context)
    }

    var isPaused by remember { mutableStateOf(false) }
    var pausedSnapshot by remember { mutableStateOf<SignalChartSnapshot?>(null) }
    val pausedSnapshotRef = remember { arrayOfNulls<SignalChartSnapshot>(1) }
    var panOffsetSec by remember { mutableDoubleStateOf(0.0) }
    var yZoomFactor by remember { mutableFloatStateOf(1f) }
    var cursorFrac by remember { mutableStateOf<Float?>(null) }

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
            .background(PANEL_BG)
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
                onTimeWindowChanged = { viewModel.setChartTimeWindowSec(it) },
                onYZoomChanged = handleYZoom,
                onPanDeltaSec = handlePanDelta,
                onCursorTapped = { cursorFrac = it },
                onDoubleTapReset = resetView,
                onGlInitError = { glInitFailed = true },
                modifier = Modifier.fillMaxSize()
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
                onTimeWindowChanged = { viewModel.setChartTimeWindowSec(it) },
                onYZoomChanged = handleYZoom,
                onPanDeltaSec = handlePanDelta,
                onCursorTapped = { cursorFrac = it },
                onDoubleTapReset = resetView,
                modifier = Modifier.fillMaxSize()
            )
        }

        val pauseTag = if (isPaused) " • HOLD" else ""
        PanelCornerBadge(
            text = "CHART • ${selectedSignals.size}sig • ${timeWindowSec.toInt()}s$pauseTag",
            accent = if (isPaused) ACCENT_AMBER else Color(0xFF80D8FF),
            modifier = Modifier.align(Alignment.BottomStart)
        )
    }
}

@Suppress("DEPRECATION")
@Composable
private fun CompactCameraHudPanel(
    viewModel: RadarViewModel,
    isFullscreen: Boolean,
    isTabActive: Boolean,
    modifier: Modifier = Modifier
) {
    val context = LocalContext.current
    val isPreviewMutedByUser by viewModel.isCameraPreviewMuted.collectAsState()
    val calibrationParams by viewModel.calibrationParams.collectAsState()
    val activeIntrinsics by viewModel.activeIntrinsics.collectAsState()
    val isRadarOverlayEnabled by viewModel.isRadarOverlayEnabled.collectAsState()
    val isRadarArcsEnabled by viewModel.isRadarArcsEnabled.collectAsState()
    val debugState by DebugToggles.state.collectAsState()
    val hasCameraPermission = remember(context, isTabActive) {
        viewModel.hasCameraPermission()
    }
    val windowManager = remember(context) {
        context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    }
    val displayRotation = windowManager.defaultDisplay.rotation

    var previewWidth by remember { mutableIntStateOf(1280) }
    var previewHeight by remember { mutableIntStateOf(720) }

    val shouldRenderPreview = isTabActive && hasCameraPermission && !isPreviewMutedByUser
    val slotId = if (isFullscreen) "FullscreenCustomCam" else "CustomCam"

    // IMPORTANT: Keep root Box strictly Transparent so MainActivity's persistent AutoFitSurfaceView shows through.
    Box(
        contentAlignment = Alignment.Center,
        modifier = modifier
            .fillMaxSize()
            .then(
                if (shouldRenderPreview) {
                    Modifier.bindPersistentCameraViewport(
                        slotId = slotId,
                        active = true,
                        displayRotation = displayRotation,
                        onViewportSized = { w, h ->
                            if (previewWidth != w || previewHeight != h) {
                                previewWidth = w
                                previewHeight = h
                            }
                        }
                    )
                } else {
                    Modifier
                }
            )
    ) {
        if (shouldRenderPreview) {
            Spacer(modifier = Modifier.fillMaxSize())

            IsolatedVisionDetectionOverlay(
                viewModel = viewModel,
                showHudPill = true,
                compactHud = true,
                modifier = Modifier.fillMaxSize()
            )

            if (isRadarOverlayEnabled) {
                val radarFrameState = viewModel.latestFrame.collectAsState()
                val customSnapState = viewModel.latestCustomPerception.collectAsState()
                ViewfinderRadarOverlay(
                    radarFrameProducer = { radarFrameState.value },
                    customPerceptionProducer = { customSnapState.value },
                    fusedSceneProducer = { viewModel.latestFusedScene.value },
                    calibrationParams = calibrationParams,
                    intrinsics = activeIntrinsics,
                    viewWidth = previewWidth,
                    viewHeight = previewHeight,
                    showRangeArcs = isRadarArcsEnabled,
                    modifier = Modifier.fillMaxSize()
                )
            }

            val badgeText = if (isRadarOverlayEnabled) {
                "CAM • ${debugState.cameraTrackerSourceMode.shortLabel}"
            } else {
                "CAM • Clean"
            }
            PanelCornerBadge(
                text = badgeText,
                accent = if (debugState.cameraTrackerSourceMode.needsCustomEngine) ACCENT_CYAN else ACCENT_AMBER,
                modifier = Modifier.align(Alignment.BottomStart)
            )
        } else {
            Box(
                contentAlignment = Alignment.Center,
                modifier = Modifier
                    .fillMaxSize()
                    .background(PANEL_BG)
            ) {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    Icon(
                        imageVector = Icons.Default.VideocamOff,
                        contentDescription = "Camera Unavailable",
                        tint = TEXT_MUTED,
                        modifier = Modifier.size(20.dp)
                    )
                    Text(
                        text = if (!hasCameraPermission) "Camera permission needed" else "Camera paused",
                        color = TEXT_MUTED,
                        fontSize = 10.sp,
                        maxLines = 1,
                        softWrap = false
                    )
                }
            }
        }
    }
}

@Composable
private fun CompactTelemetryPanel(
    viewModel: RadarViewModel,
    modifier: Modifier = Modifier
) {
    val metrics by viewModel.liveMetricsSnapshot.collectAsState()
    val customSnap by viewModel.latestCustomPerception.collectAsState()
    val frame by viewModel.latestFrame.collectAsState()

    val fcw = frame?.canOutputs?.fcw
    val acc = frame?.canOutputs?.acc
    val fcwText = when (fcw?.stage ?: 0) {
        2 -> "FCW CRIT"
        1 -> "FCW WARN"
        else -> "FCW OK"
    }
    val fcwColor = when (fcw?.stage ?: 0) {
        2 -> ACCENT_RED
        1 -> ACCENT_AMBER
        else -> ACCENT_GREEN
    }

    val items = buildList {
        add(MiniStatItem("RADAR", String.format(Locale.US, "%.1f Hz • %d pts", metrics.radarHz, frame?.points?.size ?: 0)))
        add(MiniStatItem("TLV TRK", "${frame?.tracks?.size ?: 0} active"))
        customSnap?.let { cs ->
            add(
                MiniStatItem(
                    "CUST C++",
                    String.format(Locale.US, "%d trk • %.1fms", cs.tracks.size, cs.procTimeUs / 1000f),
                    ACCENT_CYAN
                )
            )
            add(
                MiniStatItem(
                    "EGO ${cs.sourceTierLabel}",
                    String.format(Locale.US, "%.1f m/s • %.2f r/s", cs.egoVyMps, cs.egoYawRateRadps)
                )
            )
        }
        acc?.takeIf { it.poiId > 0 || it.targetY > 0.5f }?.let {
            add(MiniStatItem("ACC TGT", String.format(Locale.US, "%.1fm • %.1fm/s", it.targetY, it.targetVy), ACCENT_AMBER))
        }
        add(MiniStatItem("CPU", String.format(Locale.US, "%d%% (%.1f/%dc)", metrics.cpuUsagePct, metrics.cpuActiveCores, metrics.cpuTotalCores)))
        add(MiniStatItem("SYNC", String.format(Locale.US, "%s %.1fms", metrics.syncGrade, metrics.syncDeltaMs)))
    }

    MiniTelemetryCard(title = "TELEM", badge = fcwText, badgeColor = fcwColor, items = items, modifier = modifier)
}

@Composable
private fun CompactImuPanel(
    viewModel: RadarViewModel,
    modifier: Modifier = Modifier
) {
    val imu by viewModel.imuTelemetry.collectAsState()
    val metrics by viewModel.liveMetricsSnapshot.collectAsState()
    val badgeColor = if (imu.isMonitoring) ACCENT_GREEN else ACCENT_AMBER

    val items = buildList {
        add(MiniStatItem("PITCH", String.format(Locale.US, "%+.1f°", imu.pitchDeg), ACCENT_CYAN))
        add(MiniStatItem("ROLL", String.format(Locale.US, "%+.1f°", imu.rollDeg), ACCENT_CYAN))
        add(MiniStatItem("YAW", String.format(Locale.US, "%+.1f°", imu.yawDeg)))
        if (imu.gyroRates.size >= 3) {
            add(
                MiniStatItem(
                    "GYRO",
                    String.format(Locale.US, "%.1f/%.1f/%.1f", imu.gyroRates[0], imu.gyroRates[1], imu.gyroRates[2])
                )
            )
        }
        if (imu.rawAccel.size >= 3) {
            add(
                MiniStatItem(
                    "ACCEL",
                    String.format(Locale.US, "%.1f/%.1f/%.1f", imu.rawAccel[0], imu.rawAccel[1], imu.rawAccel[2])
                )
            )
        }
    }

    MiniTelemetryCard(
        title = "IMU",
        badge = if (imu.isMonitoring) String.format(Locale.US, "%.0f Hz", metrics.imuHz) else "OFF",
        badgeColor = badgeColor,
        items = items,
        modifier = modifier
    )
}

@Composable
private fun CompactGnssPanel(
    viewModel: RadarViewModel,
    modifier: Modifier = Modifier
) {
    val gnssState by viewModel.gnssState.collectAsState()
    val metrics by viewModel.liveMetricsSnapshot.collectAsState()
    val fix = (gnssState as? GnssState.Active)?.fix
    val statusText = when (gnssState) {
        is GnssState.Active -> "FIX"
        is GnssState.Searching -> "SRCH"
        is GnssState.Error -> "ERR"
        GnssState.Disabled -> "OFF"
    }
    val statusColor = when (gnssState) {
        is GnssState.Active -> ACCENT_GREEN
        is GnssState.Searching -> ACCENT_AMBER
        else -> ACCENT_RED
    }

    val items = buildList {
        add(MiniStatItem("SPEED", String.format(Locale.US, "%.1f km/h", fix?.speedKmh ?: 0f), ACCENT_CYAN))
        add(MiniStatItem("SVs", "${metrics.satellitesUsed}/${metrics.satellitesInView}"))
        add(MiniStatItem("ACC", String.format(Locale.US, "±%.1f m", fix?.accuracyMeters ?: 0f)))
        add(MiniStatItem("RATE", String.format(Locale.US, "%.1f Hz", metrics.gnssHz)))
        fix?.let {
            add(MiniStatItem("LAT", String.format(Locale.US, "%.5f", it.latitude)))
            add(MiniStatItem("LON", String.format(Locale.US, "%.5f", it.longitude)))
        }
    }

    MiniTelemetryCard(title = "GNSS", badge = statusText, badgeColor = statusColor, items = items, modifier = modifier)
}

@Composable
private fun CompactCanPanel(
    viewModel: RadarViewModel,
    modifier: Modifier = Modifier
) {
    val frame by viewModel.latestFrame.collectAsState()
    val canStats by viewModel.canedgeSyncStats.collectAsState()
    val can = frame?.canInputs
    val vcuValid = can?.isVcuCanValid == true

    val items = buildList {
        add(MiniStatItem("SPEED", String.format(Locale.US, "%.1f km/h", can?.speedKmph ?: 0f), ACCENT_CYAN))
        add(MiniStatItem("YAW", String.format(Locale.US, "%+.3f r/s", can?.yawRateRadps ?: 0f)))
        add(MiniStatItem("GEAR/BRK", "G${can?.gear ?: 0}/B${can?.brakeStatus ?: 0}"))
        add(MiniStatItem("PEDAL", "${can?.accelPedalPct ?: 0}%"))
        add(MiniStatItem("CANEDGE", canStats.hudPhase.name, if (canStats.isSyncing) ACCENT_CYAN else TEXT_MUTED))
        add(MiniStatItem("POOL", "${canStats.poolFilesCount} MF4"))
    }

    MiniTelemetryCard(
        title = "CAN",
        badge = if (vcuValid) "VCU OK" else "NO VCU",
        badgeColor = if (vcuValid) ACCENT_GREEN else ACCENT_AMBER,
        items = items,
        modifier = modifier
    )
}

private data class MiniStatItem(
    val label: String,
    val value: String,
    val valueColor: Color = Color(0xFFECEFF1)
)

@Composable
private fun MiniTelemetryCard(
    title: String,
    badge: String,
    badgeColor: Color,
    items: List<MiniStatItem>,
    modifier: Modifier = Modifier
) {
    Column(
        verticalArrangement = Arrangement.spacedBy(3.dp),
        modifier = modifier
            .fillMaxSize()
            .background(CARD_BG)
            .padding(horizontal = 8.dp, vertical = 6.dp)
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Text(
                text = title,
                color = Color(0xFFCFD8DC),
                fontSize = 10.sp,
                fontWeight = FontWeight.Bold,
                maxLines = 1,
                softWrap = false,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f)
            )
            Surface(
                color = badgeColor.copy(alpha = 0.16f),
                shape = RoundedCornerShape(4.dp)
            ) {
                Text(
                    text = badge,
                    color = badgeColor,
                    fontSize = 8.5.sp,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    softWrap = false,
                    modifier = Modifier.padding(horizontal = 5.dp, vertical = 1.dp)
                )
            }
        }
        Spacer(modifier = Modifier.size(1.dp))
        BoxWithConstraints(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
        ) {
            val columns = when {
                maxWidth >= 360.dp -> 3
                maxWidth >= 180.dp -> 2
                else -> 1
            }
            Column(
                verticalArrangement = Arrangement.spacedBy(3.dp),
                modifier = Modifier
                    .fillMaxSize()
                    .verticalScroll(rememberScrollState())
            ) {
                for (rowItems in items.chunked(columns)) {
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        for (item in rowItems) {
                            MiniStatRow(
                                label = item.label,
                                value = item.value,
                                valueColor = item.valueColor,
                                modifier = Modifier.weight(1f)
                            )
                        }
                        if (rowItems.size < columns) {
                            repeat(columns - rowItems.size) {
                                Spacer(modifier = Modifier.weight(1f))
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun MiniStatRow(
    label: String,
    value: String,
    valueColor: Color = Color(0xFFECEFF1),
    modifier: Modifier = Modifier
) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = modifier
    ) {
        Text(
            text = label,
            color = TEXT_MUTED,
            fontSize = 9.sp,
            fontWeight = FontWeight.Medium,
            maxLines = 1,
            softWrap = false,
            modifier = Modifier.padding(end = 6.dp)
        )
        Text(
            text = value,
            color = valueColor,
            fontSize = 9.5.sp,
            fontWeight = FontWeight.Bold,
            fontFamily = FontFamily.Monospace,
            maxLines = 1,
            softWrap = false,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.weight(1f)
        )
    }
}
