package com.bajajauto.roadsense.ui.screens

import android.Manifest
import android.content.Context
import com.bajajauto.roadsense.logging.AppLogger
import android.content.res.Configuration
import android.graphics.SurfaceTexture
import android.view.TextureView
import android.view.WindowManager
import com.bajajauto.roadsense.ui.components.bindPersistentCameraViewport
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Fullscreen
import androidx.compose.material.icons.filled.Videocam
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material.icons.filled.VisibilityOff
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import com.bajajauto.roadsense.HudOverlayMode
import com.bajajauto.roadsense.camera.CameraEngineState
import com.bajajauto.roadsense.models.RadarFrame
import com.bajajauto.roadsense.perception.TrackerSourceMode
import com.bajajauto.roadsense.ui.RadarViewModel
import com.bajajauto.roadsense.ui.components.IsolatedVisionDetectionOverlay
import com.bajajauto.roadsense.ui.components.RadarBevPlot
import com.bajajauto.roadsense.ui.components.ViewfinderRadarOverlay
import com.bajajauto.roadsense.vision.VisionThermalMode
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map

/**
 * Side-by-Side (SBS) Synchronized Feed Dashboard Card:
 * - Displays the live Camera viewfinder feed and real-time Radar Bird's-Eye View (BEV) plot
 *   simultaneously side-by-side in landscape (or split vertically in portrait).
 * - Retains live FPS, resolution chip, lens name, and recording telemetry.
 */
@Composable
fun SbsDashboardCard(
    viewModel: RadarViewModel,
    isCurrentTab: Boolean = true,
    isCurrentTabProvider: () -> Boolean = { isCurrentTab },
    latestFrame: RadarFrame? = null,
    frameProducer: (() -> RadarFrame?)? = null,
    modifier: Modifier = Modifier
) {
    val configuration = LocalConfiguration.current
    val isLandscape = configuration.orientation == Configuration.ORIENTATION_LANDSCAPE

    if (isLandscape) {
        // --- LANDSCAPE: Side-by-Side Dual Pane (50% Camera / 50% Radar) ---
        Row(
            modifier = modifier
                .fillMaxSize()
                .padding(8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            // Left Pane: Live Camera Feed with telemetry header
            SbsCameraFeedPane(
                viewModel = viewModel,
                isCurrentTabProvider = isCurrentTabProvider,
                frameProducer = frameProducer,
                modifier = Modifier
                    .weight(0.5f)
                    .fillMaxHeight()
            )

            // Right Pane: Live Radar BEV Scope (consumes DisplayPacer directly in GL mode; 0 Compose wakeups)
            RadarBevPlot(
                viewModel = viewModel,
                frame = latestFrame,
                frameProducer = frameProducer,
                modifier = Modifier
                    .weight(0.5f)
                    .fillMaxHeight(),
                isLandscape = true
            )
        }
    } else {
        // --- PORTRAIT: Split Dual View (Top Camera / Bottom Radar) ---
        Column(
            modifier = modifier
                .fillMaxSize()
                .padding(8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            SbsCameraFeedPane(
                viewModel = viewModel,
                isCurrentTabProvider = isCurrentTabProvider,
                frameProducer = frameProducer,
                modifier = Modifier
                    .weight(0.5f)
                    .fillMaxWidth()
            )

            RadarBevPlot(
                viewModel = viewModel,
                frame = latestFrame,
                frameProducer = frameProducer,
                modifier = Modifier
                    .weight(0.5f)
                    .fillMaxWidth(),
                isLandscape = true
            )
        }
    }
}

/**
 * Live Camera Viewfinder pane for SBS view with compact telemetry header and matrix-aligned preview.
 * High-frequency telemetry (`cameraSessionFrames` at 30 Hz and `cameraFps` at 1 Hz) is isolated
 * inside `SbsCameraHudBadges`, and `viewModel.latestFrame` is collected ONLY when `isRadarOverlayEnabled`
 * is active so SBS incurs 0 Compose wakeups at 20–22 Hz when HUD overlay is OFF.
 */
@Composable
private fun SbsCameraFeedPane(
    viewModel: RadarViewModel,
    isCurrentTabProvider: () -> Boolean,
    frameProducer: (() -> RadarFrame?)? = null,
    modifier: Modifier = Modifier
) {
    val context = LocalContext.current
    val engineState by viewModel.cameraEngineState.collectAsState()
    val selectedCamera by viewModel.selectedCamera.collectAsState()
    val selectedRes by viewModel.selectedResolution.collectAsState()
    val isPreviewMutedByUser by viewModel.isCameraPreviewMuted.collectAsState()

    val calibrationParams by viewModel.calibrationParams.collectAsState()
    val activeIntrinsics by viewModel.activeIntrinsics.collectAsState()
    val isRadarOverlayEnabled by viewModel.isRadarOverlayEnabled.collectAsState()
    val isRadarArcsEnabled by viewModel.isRadarArcsEnabled.collectAsState()
    val debugState by viewModel.debugToggleState.collectAsState()
    val visionChipState by remember(viewModel) {
        viewModel.visionUiState
            .map { Triple(it.isEnabled, it.isRecordingLocked, it.thermalMode) }
            .distinctUntilChanged()
    }.collectAsState(initial = Triple(false, false, VisionThermalMode.NOMINAL_10HZ))
    val isVisionEnabled = visionChipState.first
    val isVisionRecordingLocked = visionChipState.second
    val isVisionHotPaused = visionChipState.third == VisionThermalMode.PAUSED_HOT

    var previewWidth by remember { mutableIntStateOf(1920) }
    var previewHeight by remember { mutableIntStateOf(1080) }
    var hasCameraPermission by remember { mutableStateOf(viewModel.hasCameraPermission()) }

    val permissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        hasCameraPermission = granted
    }

    val windowManager = remember { context.getSystemService(Context.WINDOW_SERVICE) as WindowManager }
    val displayRotation = windowManager.defaultDisplay.rotation

    val isCameraFullScreen by viewModel.isCameraFullScreen.collectAsState()
    val isCalibrationFullScreen by viewModel.isCalibrationFullScreen.collectAsState()
    val isSbsFullScreen by viewModel.isSbsFullScreen.collectAsState()

    // Render preview only when this tab is active, not covered by fullscreen, and permitted/unmuted.
    val shouldRenderPreview by remember(
        isCameraFullScreen,
        isCalibrationFullScreen,
        isSbsFullScreen,
        isPreviewMutedByUser,
        hasCameraPermission,
        isCurrentTabProvider
    ) {
        derivedStateOf {
            !isCameraFullScreen && !isCalibrationFullScreen && !isPreviewMutedByUser && hasCameraPermission && isCurrentTabProvider()
            !isCameraFullScreen && !isCalibrationFullScreen && !isSbsFullScreen && !isPreviewMutedByUser && hasCameraPermission && isCurrentTabProvider()
        }
    }

    Card(
        modifier = modifier,
        colors = CardDefaults.cardColors(
            containerColor = if (shouldRenderPreview) Color.Transparent else Color(
                0xFF11141C
            )
        ),
        shape = RoundedCornerShape(12.dp)
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 8.dp, vertical = 6.dp)
        ) {
            // Header Row 1: Title & Critical Camera Telemetry (never wraps vertically)
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Row(
                    modifier = Modifier
                        .weight(1f)
                        .padding(end = 6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(5.dp)
                ) {
                    Icon(
                        imageVector = Icons.Default.Videocam,
                        contentDescription = "Camera",
                        tint = Color(0xFF80D8FF),
                        modifier = Modifier.size(15.dp)
                    )
                    Text(
                        text = "Camera Feed",
                        style = MaterialTheme.typography.labelMedium,
                        color = Color(0xFF80D8FF),
                        fontWeight = FontWeight.Bold,
                        maxLines = 1,
                        softWrap = false,
                        overflow = TextOverflow.Ellipsis
                    )
                }

                Row(
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    // Immersive Fullscreen SBS Toggle
                    IconButton(
                        onClick = { viewModel.setSbsFullScreen(true) },
                        modifier = Modifier.size(22.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Default.Fullscreen,
                            contentDescription = "Immersive SBS Fullscreen",
                            tint = Color(0xFF80D8FF),
                            modifier = Modifier.size(16.dp)
                        )
                    }

                    // Mute / Pause Preview Toggle
                    IconButton(
                        onClick = { viewModel.setCameraPreviewMuted(!isPreviewMutedByUser) },
                        modifier = Modifier.size(22.dp)
                    ) {
                        Icon(
                            imageVector = if (isPreviewMutedByUser) Icons.Default.VisibilityOff else Icons.Default.Visibility,
                            contentDescription = if (isPreviewMutedByUser) "Resume Viewfinder" else "Pause Viewfinder",
                            tint = if (isPreviewMutedByUser) MaterialTheme.colorScheme.error else Color(0xFF80D8FF),
                            modifier = Modifier.size(15.dp)
                        )
                    }

                    // Resolution Badge
                    Surface(
                        color = Color(0xFF1E2530),
                        shape = RoundedCornerShape(4.dp),
                        modifier = Modifier.clearAndSetSemantics {}
                    ) {
                        Text(
                            text = selectedRes.label,
                            color = Color(0xFF90A4AE),
                            fontSize = 10.sp,
                            fontWeight = FontWeight.Medium,
                            maxLines = 1,
                            softWrap = false,
                            modifier = Modifier.padding(horizontal = 5.dp, vertical = 2.dp)
                        )
                    }

                    // Isolated leaf composable for 1 Hz FPS and 30 Hz Recording Frame Counter
                    SbsCameraHudBadges(
                        viewModel = viewModel,
                        isRecording = engineState is CameraEngineState.Recording
                    )
                }
            }

            Spacer(modifier = Modifier.height(3.dp))

            // Header Row 2: Compact HUD & Bench Controls (horizontally scrollable, never compresses preview)
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(4.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                // HUD Overlay Toggle Chip
                Surface(
                    selected = isRadarOverlayEnabled,
                    onClick = { viewModel.toggleRadarOverlay() },
                    shape = RoundedCornerShape(4.dp),
                    color = if (isRadarOverlayEnabled) Color(0xFF1B5E20).copy(alpha = 0.5f) else Color(0xFF1E2530),
                    contentColor = if (isRadarOverlayEnabled) Color(0xFF81C784) else Color(0xFF90A4AE),
                    modifier = Modifier.height(20.dp)
                ) {
                    Box(contentAlignment = Alignment.Center, modifier = Modifier.padding(horizontal = 6.dp)) {
                        Text(
                            text = if (isRadarOverlayEnabled) "HUD ON" else "HUD OFF",
                            fontSize = 9.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            softWrap = false
                        )
                    }
                }

                // HUD Mode Cycling Chip (Tracks <80m -> Boxes <80m -> Raw Points)
                if (isRadarOverlayEnabled) {
                    val (modeBg, modeFg) = when (debugState.hudOverlayMode) {
                        HudOverlayMode.TRACKS_LOLLIPOP_80M -> Color(0xFF006064).copy(alpha = 0.55f) to Color(0xFF80DEEA)
                        HudOverlayMode.SIMPLE_BOXES_80M -> Color(0xFF1B5E20).copy(alpha = 0.55f) to Color(0xFFA5D6A7)
                        HudOverlayMode.RAW_POINTS_LEGACY -> Color(0xFFE65100).copy(alpha = 0.55f) to Color(0xFFFFCC80)
                    }
                    Surface(
                        onClick = { viewModel.cycleHudOverlayMode() },
                        shape = RoundedCornerShape(4.dp),
                        color = modeBg,
                        contentColor = modeFg,
                        modifier = Modifier.height(20.dp)
                    ) {
                        Box(contentAlignment = Alignment.Center, modifier = Modifier.padding(horizontal = 6.dp)) {
                            Text(
                                text = debugState.hudOverlayMode.label,
                                fontSize = 9.sp,
                                fontWeight = FontWeight.SemiBold,
                                maxLines = 1,
                                softWrap = false
                            )
                        }
                    }

                    // Camera Overlay Track Source Cycling Chip (Onb -> Cust -> Dual, independent from BEV)
                    val camTrkMode = debugState.cameraTrackerSourceMode
                    val (srcBg, srcFg) = when (camTrkMode) {
                        TrackerSourceMode.ONBOARD -> Color(0xFF1E2530) to Color(0xFFFFD54F)
                        TrackerSourceMode.CUSTOM -> Color(0xFF006064).copy(alpha = 0.65f) to Color(0xFF00E5FF)
                        TrackerSourceMode.DUAL -> Color(0xFF4A148C).copy(alpha = 0.6f) to Color(0xFFCE93D8)
                    }
                    Surface(
                        onClick = { viewModel.cycleCameraTrackerSourceMode() },
                        shape = RoundedCornerShape(4.dp),
                        color = srcBg,
                        contentColor = srcFg,
                        modifier = Modifier.height(20.dp)
                    ) {
                        Box(contentAlignment = Alignment.Center, modifier = Modifier.padding(horizontal = 6.dp)) {
                            Text(
                                text = "Cam:${camTrkMode.shortLabel}",
                                fontSize = 9.sp,
                                fontWeight = FontWeight.Bold,
                                maxLines = 1,
                                softWrap = false
                            )
                        }
                    }
                }

                // AI Vision Toggle Chip (strictly disabled during active recording)
                Surface(
                    selected = isVisionEnabled && !isVisionRecordingLocked,
                    enabled = !isVisionRecordingLocked,
                    onClick = { viewModel.toggleVisionEnabled() },
                    shape = RoundedCornerShape(4.dp),
                    color = when {
                        isVisionRecordingLocked -> Color(0xFF1A1F28)
                        isVisionHotPaused && isVisionEnabled -> Color(0xFF7F1D1D).copy(alpha = 0.7f)
                        isVisionEnabled -> Color(0xFF0E7490).copy(alpha = 0.75f)
                        else -> Color(0xFF1E2530)
                    },
                    contentColor = when {
                        isVisionRecordingLocked -> Color(0xFF607D8B)
                        isVisionHotPaused && isVisionEnabled -> Color(0xFFFCA5A5)
                        isVisionEnabled -> Color(0xFF67E8F9)
                        else -> Color(0xFF90A4AE)
                    },
                    modifier = Modifier.height(20.dp)
                ) {
                    Box(contentAlignment = Alignment.Center, modifier = Modifier.padding(horizontal = 6.dp)) {
                        Text(
                            text = when {
                                isVisionRecordingLocked -> "AI REC"
                                isVisionHotPaused && isVisionEnabled -> "AI THRM"
                                isVisionEnabled -> "AI ON"
                                else -> "AI OFF"
                            },
                            fontSize = 9.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            softWrap = false
                        )
                    }
                }

                // Bench Timing Log Chip (synchronized with BEV/Overlay [DRAW_*] timing logs)
                if (debugState.masterDebugEnabled) {
                    Surface(
                        selected = debugState.canvasTimingLogs,
                        onClick = { viewModel.setBenchTimingLogging(!debugState.canvasTimingLogs) },
                        shape = RoundedCornerShape(4.dp),
                        color = if (debugState.canvasTimingLogs) Color(0xFF37474F) else Color(0xFF1E2530),
                        contentColor = if (debugState.canvasTimingLogs) Color(0xFFFFD54F) else Color(0xFF78909C),
                        modifier = Modifier.height(20.dp)
                    ) {
                        Box(contentAlignment = Alignment.Center, modifier = Modifier.padding(horizontal = 6.dp)) {
                            Text(
                                text = if (debugState.canvasTimingLogs) "Log ON" else "Log OFF",
                                fontSize = 9.sp,
                                fontWeight = FontWeight.Bold,
                                maxLines = 1,
                                softWrap = false
                            )
                        }
                    }
                }
            }

            Spacer(modifier = Modifier.height(4.dp))

            // Viewfinder Surface Box (transparent hole for persistent SurfaceView)
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f)
                    .background(if (shouldRenderPreview) Color.Transparent else Color(0xFF090B10)),
                contentAlignment = Alignment.Center
            ) {
                if (shouldRenderPreview) {
                    val isLandscape =
                        displayRotation == android.view.Surface.ROTATION_90 || displayRotation == android.view.Surface.ROTATION_270
                    val cameraAspect = if (isLandscape) {
                        selectedRes.width.toFloat() / selectedRes.height.toFloat()
                    } else {
                        selectedRes.height.toFloat() / selectedRes.width.toFloat()
                    }
                    Box(
                        modifier = Modifier
                            .aspectRatio(cameraAspect)
                            .bindPersistentCameraViewport(
                                slotId = "Sbs",
                                active = shouldRenderPreview,
                                displayRotation = displayRotation,
                                onViewportSized = { w, h ->
                                    if (previewWidth != w || previewHeight != h) {
                                        previewWidth = w
                                        previewHeight = h
                                    }
                                }
                            ),
                        contentAlignment = Alignment.Center
                    ) {
                        Spacer(modifier = Modifier.fillMaxSize())

                        // Draw AI Vision bounding boxes behind Radar lollipops
                        IsolatedVisionDetectionOverlay(
                            viewModel = viewModel,
                            showHudPill = true,
                            compactHud = true,
                            modifier = Modifier.fillMaxSize()
                        )

                        if (isRadarOverlayEnabled) {
                            val overlayFrameProducer: () -> RadarFrame? = if (frameProducer != null) {
                                remember(frameProducer) { frameProducer }
                            } else {
                                val radarFrameState = viewModel.latestFrame.collectAsState()
                                remember(radarFrameState) { { radarFrameState.value } }
                            }
                            val customSnapState = viewModel.latestCustomPerception.collectAsState()
                            ViewfinderRadarOverlay(
                                radarFrameProducer = overlayFrameProducer,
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

                        // Overlay Camera Lens Label
                        selectedCamera?.let { cam ->
                            Surface(
                                color = Color.Black.copy(alpha = 0.6f),
                                shape = RoundedCornerShape(4.dp),
                                modifier = Modifier
                                    .align(Alignment.BottomStart)
                                    .padding(6.dp)
                                    .clearAndSetSemantics {}
                            ) {
                                Text(
                                    text = cam.displayName,
                                    color = Color.White,
                                    fontSize = 9.sp,
                                    fontWeight = FontWeight.Medium,
                                    modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp)
                                )
                            }
                        }
                    }
                } else {
                    // Placeholder when camera is unpermitted or paused
                    Column(
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                        modifier = Modifier.padding(16.dp)
                    ) {
                        Text(
                            text = when {
                                !hasCameraPermission -> "Camera Permission Required"
                                isPreviewMutedByUser -> "Viewfinder Paused (Off by Default)"
                                else -> "Viewfinder Inactive"
                            },
                            color = Color(0xFF90A4AE),
                            style = MaterialTheme.typography.bodySmall
                        )
                        if (!hasCameraPermission) {
                            Button(
                                onClick = { permissionLauncher.launch(Manifest.permission.CAMERA) },
                                colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.primary),
                                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
                                modifier = Modifier.height(28.dp)
                            ) {
                                Text("Grant Permission", fontSize = 11.sp)
                            }
                        } else if (isPreviewMutedByUser) {
                            Button(
                                onClick = { viewModel.setCameraPreviewMuted(false) },
                                colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.primary),
                                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
                                modifier = Modifier.height(28.dp)
                            ) {
                                Text("Enable Viewfinder", fontSize = 11.sp)
                            }
                        }
                    }
                }
            }
        }
    }
}

/**
 * Isolated leaf composable for 1 Hz FPS and 30 Hz recording frame counter badges.
 * Prevents `SbsCameraFeedPane` and `AndroidView(TextureView)` from recomposing during active recording.
 */
@Composable
private fun SbsCameraHudBadges(
    viewModel: RadarViewModel,
    isRecording: Boolean
) {
    val cameraFps by viewModel.cameraFps.collectAsState()

    Row(
        horizontalArrangement = Arrangement.spacedBy(4.dp),
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier.clearAndSetSemantics {}
    ) {
        // FPS Badge
        Surface(
            color = Color(0xFF1E2530),
            shape = RoundedCornerShape(4.dp)
        ) {
            Text(
                text = "%.0f FPS".format(cameraFps),
                color = Color(0xFF81C784),
                fontSize = 10.sp,
                fontWeight = FontWeight.Bold,
                fontFamily = FontFamily.Monospace,
                maxLines = 1,
                softWrap = false,
                modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp)
            )
        }

        // REC Pill isolated so 30 Hz frame counter does not recompose sibling FPS badge
        if (isRecording) {
            SbsRecordingFramePill(viewModel = viewModel)
        }
    }
}

@Composable
private fun SbsRecordingFramePill(viewModel: RadarViewModel) {
    val sessionFrames by viewModel.cameraSessionFrames.collectAsState()
    Surface(
        color = MaterialTheme.colorScheme.errorContainer,
        shape = RoundedCornerShape(4.dp)
    ) {
        Text(
            text = "● REC (${sessionFrames}f)",
            color = MaterialTheme.colorScheme.error,
            fontSize = 10.sp,
            fontWeight = FontWeight.Bold,
            fontFamily = FontFamily.Monospace,
            maxLines = 1,
            softWrap = false,
            modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp)
        )
    }
}
