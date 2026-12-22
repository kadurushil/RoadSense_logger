package com.bajajauto.roadsense.ui.components

import android.content.Context
import com.bajajauto.roadsense.logging.AppLogger
import android.graphics.SurfaceTexture
import android.view.TextureView
import android.view.WindowManager
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AllInclusive
import androidx.compose.material.icons.filled.CenterFocusStrong
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import com.bajajauto.roadsense.ui.components.bindPersistentCameraViewport
import com.bajajauto.roadsense.camera.CameraEngineState
import com.bajajauto.roadsense.camera.RoadAeMode
import com.bajajauto.roadsense.camera.RoadAeState
import com.bajajauto.roadsense.fusion.engine.CameraIntrinsics
import com.bajajauto.roadsense.fusion.model.CalibrationParameters
import com.bajajauto.roadsense.recording.SessionRecordingState
import com.bajajauto.roadsense.ui.RadarViewModel
import com.bajajauto.roadsense.ui.screens.TapFocusReticleOverlay
import com.bajajauto.roadsense.vision.VisionThermalMode
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import java.util.Locale

/**
 * Immersive edge-to-edge Fullscreen Camera Preview HUD:
 * - Edge-to-edge Camera2 AutoFitSurfaceView with proper aspect ratio and display rotation transforms.
 * - Tap-to-focus (AF/AE) with floating reticle overlay.
 * - Live Radar HUD overlay (points, tracks, range arcs at 10m/30m/60m/120m).
 * - Floating top action pill: Exit button, resolution/fps badge, HUD toggle, Range Arcs toggle, Nudge toggle, and Record/Stop timer button.
 * - Translucent bottom micro-nudge bar for on-the-fly Pitch/Yaw calibration.
 */
@Composable
fun FullscreenCameraPreview(
    viewModel: RadarViewModel,
    onExit: () -> Unit,
    modifier: Modifier = Modifier
) {
    BackHandler(onBack = onExit)

    val calibrationParams by viewModel.calibrationParams.collectAsState()
    val activeIntrinsics by viewModel.activeIntrinsics.collectAsState()
    val isRadarOverlayEnabled by viewModel.isRadarOverlayEnabled.collectAsState()
    val isRadarArcsEnabled by viewModel.isRadarArcsEnabled.collectAsState()
    val selectedRes by viewModel.selectedResolution.collectAsState()
    val selectedFps by viewModel.selectedFps.collectAsState()
    val isInfinityLocked by viewModel.isInfinityFocusLocked.collectAsState()
    val isAfAeLocked by viewModel.cameraEngine.isAfAeLocked.collectAsState()
    val tapPoint by viewModel.tapFocusPoint.collectAsState()
    val roadAeMode by viewModel.cameraEngine.roadAeMode.collectAsState()
    val visionChipState by remember(viewModel) {
        viewModel.visionUiState
            .map { Triple(it.isEnabled, it.isRecordingLocked, it.thermalMode) }
            .distinctUntilChanged()
    }.collectAsState(initial = Triple(false, false, VisionThermalMode.NOMINAL_10HZ))
    val isVisionEnabled = visionChipState.first
    val isVisionRecordingLocked = visionChipState.second

    val context = LocalContext.current
    val displayRotation = remember {
        val wm = context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
        @Suppress("DEPRECATION")
        wm.defaultDisplay.rotation
    }

    var previewWidth by remember { mutableIntStateOf(1920) }
    var previewHeight by remember { mutableIntStateOf(1080) }
    var showNudgeBar by remember { mutableStateOf(true) }

    val isLandscape = displayRotation == android.view.Surface.ROTATION_90 || displayRotation == android.view.Surface.ROTATION_270
    val cameraAspect = if (isLandscape) {
        selectedRes.width.toFloat() / selectedRes.height.toFloat()
    } else {
        selectedRes.height.toFloat() / selectedRes.width.toFloat()
    }

    Box(
        modifier = modifier.fillMaxSize(),
        contentAlignment = Alignment.Center
    ) {
        // 1. Aspect-matched transparent viewport slot bound to persistent SurfaceView host
        Box(
            modifier = Modifier
                .aspectRatio(cameraAspect)
                .bindPersistentCameraViewport(
                    slotId = "FullscreenCamera",
                    active = true,
                    displayRotation = displayRotation,
                    onViewportSized = { w, h ->
                        if (previewWidth != w || previewHeight != h) {
                            previewWidth = w
                            previewHeight = h
                        }
                    }
                )
        )

        // 2. Tap-to-Focus Layer
        Box(
            modifier = Modifier
                .aspectRatio(cameraAspect)
                .pointerInput(Unit) {
                    detectTapGestures { offset ->
                        val normX = (offset.x / size.width.toFloat()).coerceIn(0f, 1f)
                        val normY = (offset.y / size.height.toFloat()).coerceIn(0f, 1f)
                        viewModel.triggerCameraAf(normX, normY)
                    }
                }
        )

        // 3. AF/AE Focus Lock Reticle
        if (isAfAeLocked) {
            Box(modifier = Modifier.aspectRatio(cameraAspect)) {
                TapFocusReticleOverlay(tapPoint = tapPoint)
            }
        }

        // 4. AI Vision Detection Overlay (drawn strictly behind Radar HUD lollipops; 0 wakeups when OFF/recording)
        IsolatedVisionDetectionOverlay(
            viewModel = viewModel,
            showHudPill = true,
            compactHud = true,
            modifier = Modifier.aspectRatio(cameraAspect)
        )

        // 5. Radar HUD Overlay (Point Cloud, Tracks, Range Arcs - Isolated 20 Hz draw scope)
        if (isRadarOverlayEnabled) {
            FullscreenRadarOverlay(
                viewModel = viewModel,
                calibrationParams = calibrationParams,
                activeIntrinsics = activeIntrinsics,
                previewWidth = previewWidth,
                previewHeight = previewHeight,
                isRadarArcsEnabled = isRadarArcsEnabled,
                modifier = Modifier.aspectRatio(cameraAspect)
            )
        }

        // 5. Slim Top Action Pill
        Surface(
            color = Color.Black.copy(alpha = 0.65f),
            shape = RoundedCornerShape(22.dp),
            modifier = Modifier
                .padding(horizontal = 12.dp, vertical = 8.dp)
                .align(Alignment.TopCenter)
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 10.dp, vertical = 4.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                // Left: Exit Button + Info Badges
                Row(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    IconButton(
                        onClick = onExit,
                        modifier = Modifier.size(30.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Default.Close,
                            contentDescription = "Exit Fullscreen",
                            tint = Color.White,
                            modifier = Modifier.size(18.dp)
                        )
                    }

                    Text(
                        text = "CAMERA HUD",
                        fontWeight = FontWeight.Bold,
                        fontSize = 12.sp,
                        color = Color.White
                    )

                    Surface(
                        color = Color.White.copy(alpha = 0.15f),
                        shape = RoundedCornerShape(4.dp)
                    ) {
                        Text(
                            text = "${selectedRes.name.removePrefix("RES_")} • ${selectedFps.name.removePrefix("FPS_")}fps",
                            fontSize = 10.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = Color(0xFFCFD8DC),
                            modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp)
                        )
                    }

                    if (isInfinityLocked) {
                        Surface(
                            color = Color(0xFF1976D2).copy(alpha = 0.4f),
                            shape = RoundedCornerShape(4.dp)
                        ) {
                            Text(
                                text = "∞ LOCK",
                                fontSize = 9.sp,
                                fontWeight = FontWeight.Bold,
                                color = Color(0xFF90CAF9),
                                modifier = Modifier.padding(horizontal = 5.dp, vertical = 2.dp)
                            )
                        }
                    }

                    FullscreenRoadAeBadge(
                        viewModel = viewModel,
                        roadAeMode = roadAeMode
                    )
                }

                // Right: Focus, HUD, Range Arcs, Nudge, and Record Buttons
                Row(
                    modifier = Modifier
                        .weight(1f, fill = false)
                        .padding(start = 8.dp)
                        .horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    // Infinity Focus Lock Toggle Chip
                    FilterChip(
                        selected = isInfinityLocked,
                        onClick = { viewModel.toggleInfinityFocus() },
                        leadingIcon = {
                            Icon(
                                imageVector = Icons.Default.AllInclusive,
                                contentDescription = if (isInfinityLocked) "Infinity Focus Locked" else "Lock Focus to Infinity",
                                modifier = Modifier.size(13.dp)
                            )
                        },
                        label = { Text(if (isInfinityLocked) "∞ Locked" else "∞ Lock", fontSize = 10.sp) },
                        modifier = Modifier.height(28.dp),
                        colors = FilterChipDefaults.filterChipColors(
                            selectedContainerColor = Color(0xFF1976D2).copy(alpha = 0.5f),
                            selectedLabelColor = Color(0xFF90CAF9),
                            selectedLeadingIconColor = Color(0xFF90CAF9)
                        )
                    )

                    // Re-Focus / Reset AF Lock Chip
                    FilterChip(
                        selected = isAfAeLocked,
                        onClick = { viewModel.triggerCameraAf() },
                        leadingIcon = {
                            Icon(
                                imageVector = Icons.Default.CenterFocusStrong,
                                contentDescription = if (isAfAeLocked) "Reset Focus Lock" else "Auto-Focus Sweep",
                                modifier = Modifier.size(13.dp)
                            )
                        },
                        label = { Text(if (isAfAeLocked) "AF Lock" else "AF", fontSize = 10.sp) },
                        modifier = Modifier.height(28.dp),
                        colors = FilterChipDefaults.filterChipColors(
                            selectedContainerColor = Color(0xFFE65100).copy(alpha = 0.5f),
                            selectedLabelColor = Color(0xFFFFB74D),
                            selectedLeadingIconColor = Color(0xFFFFB74D)
                        )
                    )

                    FilterChip(
                        selected = isRadarOverlayEnabled,
                        onClick = { viewModel.toggleRadarOverlay() },
                        label = { Text("HUD", fontSize = 10.sp, maxLines = 1, softWrap = false) },
                        modifier = Modifier.height(28.dp),
                        colors = FilterChipDefaults.filterChipColors(
                            selectedContainerColor = Color(0xFF4CAF50).copy(alpha = 0.35f),
                            selectedLabelColor = Color(0xFF81C784)
                        )
                    )

                    FilterChip(
                        selected = isVisionEnabled && !isVisionRecordingLocked,
                        enabled = !isVisionRecordingLocked,
                        onClick = { viewModel.toggleVisionEnabled() },
                        label = {
                            Text(
                                text = if (isVisionRecordingLocked) "AI REC" else "AI",
                                fontSize = 10.sp,
                                maxLines = 1,
                                softWrap = false
                            )
                        },
                        modifier = Modifier.height(28.dp),
                        colors = FilterChipDefaults.filterChipColors(
                            selectedContainerColor = Color(0xFF00BCD4).copy(alpha = 0.35f),
                            selectedLabelColor = Color(0xFF67E8F9)
                        )
                    )

                    if (isRadarOverlayEnabled) {
                        val fsDebugState by com.bajajauto.roadsense.DebugToggles.state.collectAsState()
                        FilterChip(
                            selected = true,
                            onClick = { viewModel.cycleHudOverlayMode() },
                            label = { Text(fsDebugState.hudOverlayMode.label, fontSize = 10.sp, maxLines = 1, softWrap = false) },
                            modifier = Modifier.height(28.dp),
                            colors = FilterChipDefaults.filterChipColors(
                                selectedContainerColor = Color(0xFF006064).copy(alpha = 0.5f),
                                selectedLabelColor = Color(0xFF80DEEA)
                            )
                        )
                        val camTrkMode = fsDebugState.cameraTrackerSourceMode
                        FilterChip(
                            selected = camTrkMode.needsCustomEngine,
                            onClick = { viewModel.cycleCameraTrackerSourceMode() },
                            label = { Text("Src:${camTrkMode.shortLabel}", fontSize = 10.sp, maxLines = 1, softWrap = false) },
                            modifier = Modifier.height(28.dp),
                            colors = FilterChipDefaults.filterChipColors(
                                selectedContainerColor = if (camTrkMode == com.bajajauto.roadsense.perception.TrackerSourceMode.DUAL) {
                                    Color(0xFF4A148C).copy(alpha = 0.55f)
                                } else {
                                    Color(0xFF006064).copy(alpha = 0.65f)
                                },
                                selectedLabelColor = if (camTrkMode == com.bajajauto.roadsense.perception.TrackerSourceMode.DUAL) {
                                    Color(0xFFCE93D8)
                                } else {
                                    Color(0xFF00E5FF)
                                }
                            )
                        )
                        FilterChip(
                            selected = isRadarArcsEnabled,
                            onClick = { viewModel.setRadarArcsEnabled(!isRadarArcsEnabled) },
                            label = { Text("Arcs", fontSize = 10.sp) },
                            modifier = Modifier.height(28.dp),
                            colors = FilterChipDefaults.filterChipColors(
                                selectedContainerColor = Color(0xFF00E5FF).copy(alpha = 0.25f),
                                selectedLabelColor = Color(0xFF80D8FF)
                            )
                        )
                    }

                    FilterChip(
                        selected = showNudgeBar,
                        onClick = { showNudgeBar = !showNudgeBar },
                        label = { Text("Nudge", fontSize = 10.sp) },
                        modifier = Modifier.height(28.dp),
                        colors = FilterChipDefaults.filterChipColors(
                            selectedContainerColor = MaterialTheme.colorScheme.primaryContainer,
                            selectedLabelColor = MaterialTheme.colorScheme.onPrimaryContainer
                        )
                    )

                    // Live Session Recording Button (Isolated 1 Hz timer recomposition)
                    FullscreenRecordButton(viewModel = viewModel)
                }
            }
        }

        // 6. Translucent Bottom Micro-Nudge Bar
        if (showNudgeBar) {
            QuickNudgeBar(
                calibrationParams = calibrationParams,
                onNudgePitch = { viewModel.nudgePitch(it) },
                onNudgeYaw = { viewModel.nudgeYaw(it) },
                onRevert = { viewModel.revertNudges() },
                onSave = { viewModel.saveBaselineCalibration() },
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .padding(bottom = 8.dp)
            )
        }

        // 7. Floating Event Bookmark Button (Left Edge Thumb Zone — mirrors right-edge focus dock)
        FullscreenCameraBookmarkDock(
            viewModel = viewModel,
            modifier = Modifier
                .align(Alignment.CenterStart)
                .padding(start = 16.dp)
        )

        // 8. Floating Focus Controls (Right Edge Thumb Zone)
        Surface(
            color = Color.Black.copy(alpha = 0.70f),
            shape = RoundedCornerShape(16.dp),
            border = BorderStroke(1.dp, Color.White.copy(alpha = 0.20f)),
            modifier = Modifier
                .align(Alignment.CenterEnd)
                .padding(end = 12.dp)
        ) {
            Column(
                modifier = Modifier.padding(horizontal = 6.dp, vertical = 8.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                // Button 1: Infinity Focus Lock
                FilledTonalIconButton(
                    onClick = { viewModel.toggleInfinityFocus() },
                    colors = IconButtonDefaults.filledTonalIconButtonColors(
                        containerColor = if (isInfinityLocked) Color(0xFF1976D2) else Color.White.copy(alpha = 0.12f),
                        contentColor = if (isInfinityLocked) Color.White else Color(0xFFCFD8DC)
                    ),
                    modifier = Modifier.size(42.dp)
                ) {
                    Icon(
                        imageVector = Icons.Default.AllInclusive,
                        contentDescription = if (isInfinityLocked) "Infinity Focus Locked" else "Lock Focus to Infinity",
                        modifier = Modifier.size(22.dp)
                    )
                }
                Text(
                    text = if (isInfinityLocked) "∞ LOCKED" else "∞ LOCK",
                    fontSize = 8.sp,
                    fontWeight = FontWeight.Bold,
                    color = if (isInfinityLocked) Color(0xFF90CAF9) else Color(0xFFB0BEC5)
                )

                Spacer(modifier = Modifier.height(2.dp))
                HorizontalDivider(
                    modifier = Modifier.width(28.dp),
                    color = Color.White.copy(alpha = 0.2f)
                )
                Spacer(modifier = Modifier.height(2.dp))

                // Button 2: Re-Focus (Centered AF Sweep) / Reset Lock
                FilledTonalIconButton(
                    onClick = { viewModel.triggerCameraAf() },
                    colors = IconButtonDefaults.filledTonalIconButtonColors(
                        containerColor = if (isAfAeLocked) Color(0xFFE65100) else Color.White.copy(alpha = 0.12f),
                        contentColor = if (isAfAeLocked) Color.White else Color(0xFFCFD8DC)
                    ),
                    modifier = Modifier.size(42.dp)
                ) {
                    Icon(
                        imageVector = Icons.Default.CenterFocusStrong,
                        contentDescription = if (isAfAeLocked) "Reset Focus Lock" else "Auto-Focus Sweep",
                        modifier = Modifier.size(22.dp)
                    )
                }
                Text(
                    text = if (isAfAeLocked) "RESET AF" else "RE-FOCUS",
                    fontSize = 8.sp,
                    fontWeight = FontWeight.Bold,
                    color = if (isAfAeLocked) Color(0xFFFFB74D) else Color(0xFFB0BEC5)
                )
            }
        }
    }
}

/**
 * Isolated Radar HUD overlay composable to encapsulate high-frequency (20 Hz) radar frame updates
 * without triggering recomposition of the parent FullscreenCameraPreview layout.
 */
@Composable
private fun FullscreenRadarOverlay(
    viewModel: RadarViewModel,
    calibrationParams: CalibrationParameters,
    activeIntrinsics: CameraIntrinsics?,
    previewWidth: Int,
    previewHeight: Int,
    isRadarArcsEnabled: Boolean,
    modifier: Modifier = Modifier
) {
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
        modifier = modifier
    )
}

/**
 * Isolated Road AE badge that consumes dynamic RoadAeState (up to 30 Hz)
 * without recomposing the Fullscreen top action pill.
 */
@Composable
private fun FullscreenRoadAeBadge(
    viewModel: RadarViewModel,
    roadAeMode: RoadAeMode
) {
    if (roadAeMode != RoadAeMode.AUTO_ROAD) return
    val roadAeState by viewModel.roadAeState.collectAsState()

    if (roadAeState != RoadAeState.BALANCED && roadAeState != RoadAeState.TAP_LOCKED) {
        Surface(
            color = Color(0xFFF57C00).copy(alpha = 0.35f),
            shape = RoundedCornerShape(4.dp)
        ) {
            val txt = if (roadAeState == RoadAeState.SKY_BLOOM) "ROAD AE ☀️" else "ROAD AE 🌙"
            Text(
                text = txt,
                fontSize = 9.sp,
                fontWeight = FontWeight.Bold,
                color = Color(0xFFFFB74D),
                modifier = Modifier.padding(horizontal = 5.dp, vertical = 2.dp)
            )
        }
    }
}

@Composable
private fun FullscreenCameraBookmarkDock(
    viewModel: RadarViewModel,
    modifier: Modifier = Modifier
) {
    val isRecording by remember(viewModel) {
        viewModel.sessionRecordingState
            .map { it is SessionRecordingState.Recording }
            .distinctUntilChanged()
    }.collectAsState(
        initial = viewModel.sessionRecordingState.value is SessionRecordingState.Recording
    )
    val bookmarkCount by viewModel.sessionBookmarkCount.collectAsState()
    val hapticsEnabled by viewModel.bookmarkHapticsEnabled.collectAsState()

    EventBookmarkButton(
        isRecording = isRecording,
        bookmarkCount = bookmarkCount,
        hapticsEnabled = hapticsEnabled,
        style = EventBookmarkButtonStyle.LARGE_DOCK,
        onMarkEvent = { type -> viewModel.markEvent(type) },
        modifier = modifier
    )
}

private enum class FullscreenRecordPhase {
    IDLE, WARMING, RECORDING, FINALIZING
}

private fun SessionRecordingState.toRecordPhase(): FullscreenRecordPhase = when (this) {
    is SessionRecordingState.WarmingUp -> FullscreenRecordPhase.WARMING
    is SessionRecordingState.Finalizing -> FullscreenRecordPhase.FINALIZING
    is SessionRecordingState.Recording -> FullscreenRecordPhase.RECORDING
    else -> FullscreenRecordPhase.IDLE
}

/**
 * Isolated record button that only recomposes the button chrome on phase transitions,
 * delegating 1 Hz duration updates to [FullscreenRecordTimerText] with monospace digits
 * so the parent top action pill never re-measures or redraws every second.
 */
@Composable
internal fun FullscreenRecordButton(
    viewModel: RadarViewModel
) {
    val sessionPhase by remember(viewModel) {
        viewModel.sessionRecordingState
            .map { it.toRecordPhase() }
            .distinctUntilChanged()
    }.collectAsState(
        initial = viewModel.sessionRecordingState.value.toRecordPhase()
    )
    val isCameraRecording by remember(viewModel) {
        viewModel.cameraEngineState
            .map { it is CameraEngineState.Recording }
            .distinctUntilChanged()
    }.collectAsState(
        initial = viewModel.cameraEngineState.value is CameraEngineState.Recording
    )

    val effectivePhase = when {
        sessionPhase == FullscreenRecordPhase.FINALIZING -> FullscreenRecordPhase.FINALIZING
        sessionPhase == FullscreenRecordPhase.WARMING -> FullscreenRecordPhase.WARMING
        sessionPhase == FullscreenRecordPhase.RECORDING || isCameraRecording -> FullscreenRecordPhase.RECORDING
        else -> FullscreenRecordPhase.IDLE
    }

    when (effectivePhase) {
        FullscreenRecordPhase.FINALIZING -> {
            Button(
                onClick = {},
                enabled = false,
                shape = RoundedCornerShape(8.dp),
                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                modifier = Modifier.height(28.dp)
            ) {
                Text(
                    text = "SAVING…",
                    fontSize = 10.sp,
                    fontWeight = FontWeight.Bold,
                    color = Color.White,
                    maxLines = 1,
                    softWrap = false
                )
            }
        }
        FullscreenRecordPhase.WARMING -> {
            Button(
                onClick = { viewModel.cancelWarmup() },
                colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFB45309)),
                shape = RoundedCornerShape(8.dp),
                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                modifier = Modifier.height(28.dp)
            ) {
                Text(
                    text = "WARM…",
                    fontSize = 10.sp,
                    fontWeight = FontWeight.Bold,
                    color = Color.White,
                    maxLines = 1,
                    softWrap = false
                )
            }
        }
        FullscreenRecordPhase.RECORDING -> {
            Button(
                onClick = { viewModel.stopSessionRecording() },
                colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                shape = RoundedCornerShape(8.dp),
                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                modifier = Modifier.height(28.dp)
            ) {
                Box(
                    modifier = Modifier
                        .size(8.dp)
                        .background(Color.White, CircleShape)
                )
                Spacer(modifier = Modifier.width(4.dp))
                FullscreenRecordTimerText(viewModel = viewModel)
            }
        }
        FullscreenRecordPhase.IDLE -> {
            Button(
                onClick = { viewModel.startSessionRecording() },
                colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFD32F2F)),
                shape = RoundedCornerShape(8.dp),
                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                modifier = Modifier.height(28.dp)
            ) {
                Box(
                    modifier = Modifier
                        .size(8.dp)
                        .background(Color.White, CircleShape)
                )
                Spacer(modifier = Modifier.width(4.dp))
                Text(
                    text = "REC",
                    fontSize = 10.sp,
                    fontWeight = FontWeight.Bold,
                    color = Color.White,
                    maxLines = 1,
                    softWrap = false
                )
            }
        }
    }
}

@Composable
private fun FullscreenRecordTimerText(
    viewModel: RadarViewModel
) {
    val durationSec by remember(viewModel) {
        viewModel.sessionRecordingState
            .map { (it as? SessionRecordingState.Recording)?.durationMs?.div(1000) ?: 0L }
            .distinctUntilChanged()
    }.collectAsState(
        initial = (viewModel.sessionRecordingState.value as? SessionRecordingState.Recording)?.durationMs?.div(1000) ?: 0L
    )
    val mins = durationSec / 60
    val secs = durationSec % 60
    Text(
        text = "STOP ${String.format(Locale.US, "%02d:%02d", mins, secs)}",
        fontSize = 10.sp,
        fontFamily = FontFamily.Monospace,
        fontWeight = FontWeight.Bold,
        color = Color.White,
        maxLines = 1,
        softWrap = false
    )
}
