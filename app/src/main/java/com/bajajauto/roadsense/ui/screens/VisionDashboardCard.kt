package com.bajajauto.roadsense.ui.screens

import android.Manifest
import android.content.Context
import android.content.res.Configuration
import android.view.WindowManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.bajajauto.roadsense.DebugToggles
import com.bajajauto.roadsense.fusion.model.FusedSceneSnapshot
import com.bajajauto.roadsense.fusion.model.FusionDisplayMode
import com.bajajauto.roadsense.ui.RadarViewModel
import com.bajajauto.roadsense.ui.components.IsolatedVisionDetectionOverlay
import com.bajajauto.roadsense.ui.components.ReplayVideoCanvas
import com.bajajauto.roadsense.ui.components.bindPersistentCameraViewport
import com.bajajauto.roadsense.vision.VisionBenchmarkResult
import com.bajajauto.roadsense.vision.HandheldHeightPreset
import com.bajajauto.roadsense.vision.VisionDelegateMode
import com.bajajauto.roadsense.vision.VisionExtrinsicsMode
import com.bajajauto.roadsense.vision.VisionInputSource
import com.bajajauto.roadsense.vision.VisionModelSpec
import com.bajajauto.roadsense.vision.VisionThermalMode
import com.bajajauto.roadsense.vision.VisionUiState
import java.util.Locale

@Composable
fun VisionDashboardCard(
    viewModel: RadarViewModel,
    isCurrentTab: Boolean = true,
    isCurrentTabProvider: () -> Boolean = { isCurrentTab },
    modifier: Modifier = Modifier
) {
    val context = LocalContext.current
    val configuration = LocalConfiguration.current
    val isLandscape = configuration.orientation == Configuration.ORIENTATION_LANDSCAPE

    val visionState by viewModel.visionUiState.collectAsState()
    val selectedRes by viewModel.selectedResolution.collectAsState()
    val isPreviewMutedByUser by viewModel.isCameraPreviewMuted.collectAsState()
    val isCameraFullScreen by viewModel.isCameraFullScreen.collectAsState()
    val isCalibrationFullScreen by viewModel.isCalibrationFullScreen.collectAsState()

    val isReplayMode = visionState.inputSource == VisionInputSource.REPLAY_MP4

    androidx.compose.runtime.LaunchedEffect(Unit) {
        viewModel.refreshVisionReplayAvailability()
    }

    var hasCameraPermission by remember { mutableStateOf(viewModel.hasCameraPermission()) }
    val permissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        hasCameraPermission = granted
    }

    val windowManager = remember { context.getSystemService(Context.WINDOW_SERVICE) as WindowManager }
    @Suppress("DEPRECATION")
    val displayRotation = windowManager.defaultDisplay.rotation

    val shouldRenderPreview by remember(
        isReplayMode,
        isCameraFullScreen,
        isCalibrationFullScreen,
        isPreviewMutedByUser,
        hasCameraPermission,
        isCurrentTabProvider
    ) {
        derivedStateOf {
            !isReplayMode && !isCameraFullScreen && !isCalibrationFullScreen && !isPreviewMutedByUser && hasCameraPermission && isCurrentTabProvider()
        }
    }

    if (isLandscape) {
        Row(
            modifier = modifier
                .fillMaxSize()
                .padding(8.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Box(
                modifier = Modifier
                    .weight(0.55f)
                    .fillMaxHeight()
                    .background(if (shouldRenderPreview) Color.Transparent else Color.Black),
                contentAlignment = Alignment.Center
            ) {
                if (isReplayMode) {
                    Box(
                        modifier = Modifier
                            .aspectRatio(16f / 9f)
                    ) {
                        IsolatedReplayVideoCanvas(
                            viewModel = viewModel,
                            modifier = Modifier.fillMaxSize()
                        )
                        IsolatedVisionDetectionOverlay(
                            viewModel = viewModel,
                            showHudPill = true,
                            compactHud = false,
                            liveCameraOnly = false,
                            modifier = Modifier.fillMaxSize()
                        )
                    }
                } else if (shouldRenderPreview) {
                    val cameraAspect = selectedRes.width.toFloat() / selectedRes.height.toFloat()
                    Box(
                        modifier = Modifier
                            .aspectRatio(cameraAspect)
                            .bindPersistentCameraViewport(
                                slotId = "VisionLandscape",
                                active = shouldRenderPreview,
                                displayRotation = displayRotation
                            )
                    ) {
                        Spacer(modifier = Modifier.fillMaxSize())
                        IsolatedVisionDetectionOverlay(
                            viewModel = viewModel,
                            showHudPill = true,
                            compactHud = false,
                            liveCameraOnly = false,
                            modifier = Modifier.fillMaxSize()
                        )
                    }
                } else {
                    VisionPreviewPlaceholder(
                        hasPermission = hasCameraPermission,
                        isMuted = isPreviewMutedByUser,
                        onGrantPermission = { permissionLauncher.launch(Manifest.permission.CAMERA) },
                        onResume = { viewModel.setCameraPreviewMuted(false) }
                    )
                }
            }

            Column(
                modifier = Modifier
                    .weight(0.45f)
                    .fillMaxHeight()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                VisionControlsColumn(
                    viewModel = viewModel,
                    visionState = visionState,
                    hasCameraPermission = hasCameraPermission,
                    onGrantPermission = { permissionLauncher.launch(Manifest.permission.CAMERA) }
                )
            }
        }
    } else {
        Column(
            modifier = modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Card(
                shape = RoundedCornerShape(12.dp),
                colors = CardDefaults.cardColors(
                    containerColor = if (shouldRenderPreview) Color.Transparent else Color.Black
                ),
                modifier = Modifier.fillMaxWidth()
            ) {
                Box(
                    modifier = if (isReplayMode) {
                        Modifier
                            .fillMaxWidth()
                            .aspectRatio(16f / 9f)
                    } else {
                        Modifier
                            .height(340.dp)
                            .aspectRatio(selectedRes.height.toFloat() / selectedRes.width.toFloat())
                            .align(Alignment.CenterHorizontally)
                            .bindPersistentCameraViewport(
                                slotId = "VisionPortrait",
                                active = shouldRenderPreview,
                                displayRotation = displayRotation
                            )
                    },
                    contentAlignment = Alignment.Center
                ) {
                    if (isReplayMode) {
                        IsolatedReplayVideoCanvas(
                            viewModel = viewModel,
                            modifier = Modifier.fillMaxSize()
                        )
                        IsolatedVisionDetectionOverlay(
                            viewModel = viewModel,
                            showHudPill = true,
                            compactHud = false,
                            liveCameraOnly = false,
                            modifier = Modifier.fillMaxSize()
                        )
                    } else if (shouldRenderPreview) {
                        Spacer(modifier = Modifier.fillMaxSize())
                        IsolatedVisionDetectionOverlay(
                            viewModel = viewModel,
                            showHudPill = true,
                            compactHud = false,
                            liveCameraOnly = false,
                            modifier = Modifier.fillMaxSize()
                        )
                    } else {
                        VisionPreviewPlaceholder(
                            hasPermission = hasCameraPermission,
                            isMuted = isPreviewMutedByUser,
                            onGrantPermission = { permissionLauncher.launch(Manifest.permission.CAMERA) },
                            onResume = { viewModel.setCameraPreviewMuted(false) }
                        )
                    }
                }
            }

            VisionControlsColumn(
                viewModel = viewModel,
                visionState = visionState,
                hasCameraPermission = hasCameraPermission,
                onGrantPermission = { permissionLauncher.launch(Manifest.permission.CAMERA) }
            )
        }
    }
}

@Composable
private fun VisionControlsColumn(
    viewModel: RadarViewModel,
    visionState: VisionUiState,
    hasCameraPermission: Boolean,
    onGrantPermission: () -> Unit
) {
    val bench = visionState.benchmarkSnapshot
    val isLocked = visionState.isRecordingLocked

    // Strict recording exclusion banner
    if (isLocked) {
        Surface(
            color = MaterialTheme.colorScheme.errorContainer,
            shape = RoundedCornerShape(8.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Text(
                text = "RECORDING LOCK: AI Vision is disabled during active recording to protect 30 FPS MP4 & sensor streams.",
                color = MaterialTheme.colorScheme.onErrorContainer,
                fontSize = 11.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp)
            )
        }
    }

    // 1. Header & Master Toggle
    Card(
        colors = CardDefaults.cardColors(
            containerColor = when {
                isLocked -> MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.65f)
                visionState.thermalMode == VisionThermalMode.PAUSED_HOT -> MaterialTheme.colorScheme.errorContainer
                visionState.isEnabled -> MaterialTheme.colorScheme.primaryContainer
                else -> MaterialTheme.colorScheme.surfaceVariant
            }
        ),
        modifier = Modifier
            .fillMaxWidth()
            .alpha(if (isLocked) 0.55f else 1f)
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 12.dp, vertical = 10.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = "AI Vision Detector (YOLOv8n)",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
                val statusSubtitle = when {
                    isLocked -> "Disabled during recording"
                    visionState.isSuiteRunning -> visionState.suiteStatusText ?: "Suite Running..."
                    !hasCameraPermission && visionState.inputSource == VisionInputSource.LIVE_CAMERA -> "Camera permission required"
                    visionState.isLoadingModel -> "Loading ${visionState.selectedModel.shortLabel}..."
                    visionState.isSoftPaused -> "Soft-Paused (${visionState.softPauseReason ?: "Idle"})"
                    visionState.thermalMode == VisionThermalMode.PAUSED_HOT -> "Paused: Thermal >= 43°C"
                    bench.isRunning -> "Bench ${bench.elapsedSec}/${bench.durationSec}s (${bench.measuredFrames}f)"
                    visionState.isEnabled -> "${visionState.inputSource.shortLabel} • ${visionState.activeDelegateLabel}"
                    else -> visionState.suiteStatusText ?: "OFF • 0% Camera/CPU Overhead"
                }
                Text(
                    text = statusSubtitle,
                    style = MaterialTheme.typography.bodySmall,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }

            if (!hasCameraPermission) {
                Button(
                    onClick = onGrantPermission,
                    enabled = !isLocked,
                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp)
                ) {
                    Text("Grant", maxLines = 1, softWrap = false, fontSize = 11.sp)
                }
            } else {
                Switch(
                    checked = visionState.isEnabled && !isLocked,
                    enabled = !isLocked,
                    onCheckedChange = { viewModel.setVisionEnabled(it) }
                )
            }
        }
    }

    visionState.errorMessage?.let { err ->
        Surface(
            color = MaterialTheme.colorScheme.errorContainer,
            shape = RoundedCornerShape(8.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Text(
                text = err,
                color = MaterialTheme.colorScheme.onErrorContainer,
                fontSize = 11.sp,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp)
            )
        }
    }

    // 2. Model & Delegate Selector
    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant),
        modifier = Modifier
            .fillMaxWidth()
            .alpha(if (isLocked) 0.45f else 1f)
    ) {
        Column(
            modifier = Modifier.padding(10.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Text(
                text = "INPUT SOURCE",
                style = MaterialTheme.typography.labelSmall,
                color = Color.Gray,
                fontWeight = FontWeight.Bold
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                VisionInputSource.entries.forEach { src ->
                    val selected = visionState.inputSource == src
                    val enabled = !isLocked && !bench.isRunning && !visionState.isSuiteRunning &&
                        (src != VisionInputSource.REPLAY_MP4 || visionState.replayVideoAvailable)
                    if (selected) {
                        Button(
                            onClick = {},
                            enabled = enabled,
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                            modifier = Modifier.weight(1f)
                        ) {
                            Text(src.shortLabel, fontSize = 11.sp, maxLines = 1, softWrap = false)
                        }
                    } else {
                        OutlinedButton(
                            onClick = { viewModel.selectVisionInputSource(src) },
                            enabled = enabled,
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                            modifier = Modifier.weight(1f)
                        ) {
                            val lbl = if (src == VisionInputSource.REPLAY_MP4 && !visionState.replayVideoAvailable) {
                                "No MP4"
                            } else {
                                src.shortLabel
                            }
                            Text(lbl, fontSize = 11.sp, maxLines = 1, softWrap = false)
                        }
                    }
                }
            }

            Text(
                text = "MODEL (300/320 INT8/FP16)",
                style = MaterialTheme.typography.labelSmall,
                color = Color.Gray,
                fontWeight = FontWeight.Bold
            )
            Column(
                modifier = Modifier.fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                VisionModelSpec.entries.chunked(2).forEach { rowSpecs ->
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        rowSpecs.forEach { spec ->
                            val selected = visionState.selectedModel == spec
                            if (selected) {
                                Button(
                                    onClick = {},
                                    enabled = !isLocked && !bench.isRunning,
                                    contentPadding = PaddingValues(horizontal = 6.dp, vertical = 6.dp),
                                    modifier = Modifier.weight(1f)
                                ) {
                                    Text(spec.shortLabel, fontSize = 11.sp, maxLines = 1, softWrap = false)
                                }
                            } else {
                                OutlinedButton(
                                    onClick = { viewModel.selectVisionModel(spec) },
                                    enabled = !isLocked && !bench.isRunning,
                                    contentPadding = PaddingValues(horizontal = 6.dp, vertical = 6.dp),
                                    modifier = Modifier.weight(1f)
                                ) {
                                    Text(spec.shortLabel, fontSize = 11.sp, maxLines = 1, softWrap = false)
                                }
                            }
                        }
                        if (rowSpecs.size == 1) {
                            Spacer(modifier = Modifier.weight(1f))
                        }
                    }
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "DELEGATE",
                    style = MaterialTheme.typography.labelSmall,
                    color = Color.Gray,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                Surface(
                    color = MaterialTheme.colorScheme.surface,
                    shape = RoundedCornerShape(4.dp)
                ) {
                    Text(
                        text = visionState.activeDelegateLabel,
                        fontSize = 10.sp,
                        fontFamily = FontFamily.Monospace,
                        maxLines = 1,
                        softWrap = false,
                        modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp)
                    )
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                VisionDelegateMode.entries.forEach { mode ->
                    val selected = visionState.selectedDelegate == mode
                    if (selected) {
                        Button(
                            onClick = {},
                            enabled = !isLocked && !bench.isRunning,
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                            modifier = Modifier.weight(1f)
                        ) {
                            Text(mode.shortLabel, fontSize = 11.sp, maxLines = 1, softWrap = false)
                        }
                    } else {
                        OutlinedButton(
                            onClick = { viewModel.selectVisionDelegate(mode) },
                            enabled = !isLocked && !bench.isRunning,
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                            modifier = Modifier.weight(1f)
                        ) {
                            Text(mode.shortLabel, fontSize = 11.sp, maxLines = 1, softWrap = false)
                        }
                    }
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Text(
                    text = String.format(Locale.US, "Conf: %.2f", visionState.confidenceThreshold),
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    maxLines = 1,
                    softWrap = false
                )
                Slider(
                    value = visionState.confidenceThreshold,
                    onValueChange = { viewModel.setVisionConfidenceThreshold(it) },
                    enabled = !isLocked,
                    valueRange = 0.20f..0.60f,
                    modifier = Modifier.weight(1f)
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "EXTRINSICS MODE",
                    style = MaterialTheme.typography.labelSmall,
                    color = Color.Gray,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                if (visionState.extrinsicsMode == VisionExtrinsicsMode.HANDHELD_DYNAMIC) {
                    VisionHandheldStatusBadge(
                        viewModel = viewModel,
                        fallbackHeightM = visionState.estimatedHeightM,
                        fallbackPitchDeg = visionState.livePitchDeg,
                        isVisionEnabled = visionState.isEnabled
                    )
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                VisionExtrinsicsMode.entries.forEach { mode ->
                    val selected = visionState.extrinsicsMode == mode
                    if (selected) {
                        Button(
                            onClick = {},
                            enabled = !isLocked,
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                            modifier = Modifier.weight(1f)
                        ) {
                            Text(mode.shortLabel, fontSize = 11.sp, maxLines = 1, softWrap = false)
                        }
                    } else {
                        OutlinedButton(
                            onClick = { viewModel.selectVisionExtrinsicsMode(mode) },
                            enabled = !isLocked,
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                            modifier = Modifier.weight(1f)
                        ) {
                            Text(mode.shortLabel, fontSize = 11.sp, maxLines = 1, softWrap = false)
                        }
                    }
                }
            }

            if (visionState.extrinsicsMode == VisionExtrinsicsMode.HANDHELD_DYNAMIC) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    HandheldHeightPreset.entries.forEach { preset ->
                        val selected = visionState.handheldHeightPreset == preset
                        if (selected) {
                            Button(
                                onClick = {},
                                enabled = !isLocked,
                                contentPadding = PaddingValues(horizontal = 4.dp, vertical = 4.dp),
                                modifier = Modifier.weight(1f)
                            ) {
                                Text(preset.shortLabel, fontSize = 10.sp, maxLines = 1, softWrap = false)
                            }
                        } else {
                            OutlinedButton(
                                onClick = { viewModel.selectVisionHandheldHeightPreset(preset) },
                                enabled = !isLocked,
                                contentPadding = PaddingValues(horizontal = 4.dp, vertical = 4.dp),
                                modifier = Modifier.weight(1f)
                            ) {
                                Text(preset.shortLabel, fontSize = 10.sp, maxLines = 1, softWrap = false)
                            }
                        }
                    }
                }
            }

            // Radar–Camera Sensor Fusion Mode & Live Status
            VisionFusionControlSection(
                viewModel = viewModel,
                isLocked = isLocked,
                isVisionEnabled = visionState.isEnabled,
                extrinsicsMode = visionState.extrinsicsMode
            )
        }
    }

    // 3. Live Latency & Thermal Strip
    VisionLiveTelemetryCard(viewModel = viewModel, visionState = visionState)

    // 4. Phase 0 Benchmark Runner & Results Table
    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant),
        modifier = Modifier
            .fillMaxWidth()
            .alpha(if (isLocked) 0.45f else 1f)
    ) {
        Column(
            modifier = Modifier.padding(10.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "BENCHMARK GATE (<=30ms, <+2°C)",
                    style = MaterialTheme.typography.labelSmall,
                    color = Color.Gray,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                Text(
                    text = if (visionState.bypassThermalGuard) "THRM BYPASS" else visionState.thermalMode.label,
                    fontSize = 10.sp,
                    fontWeight = FontWeight.Bold,
                    color = when {
                        visionState.bypassThermalGuard -> Color(0xFF38BDF8)
                        visionState.thermalMode == VisionThermalMode.NOMINAL_10HZ -> Color(0xFF22C55E)
                        else -> Color(0xFFF59E0B)
                    },
                    maxLines = 1,
                    softWrap = false
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "Bypass >43°C Thermal Pause (Bench)",
                    fontSize = 11.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                Switch(
                    checked = visionState.bypassThermalGuard,
                    enabled = !isLocked,
                    onCheckedChange = { viewModel.setVisionBypassThermalGuard(it) }
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "Debug Frame Trace Logs (VisionTrace)",
                    fontSize = 11.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                Switch(
                    checked = visionState.debugLogsEnabled,
                    enabled = !isLocked,
                    onCheckedChange = { viewModel.setVisionDebugLogsEnabled(it) }
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                val canStart = !isLocked &&
                    (hasCameraPermission || visionState.inputSource == VisionInputSource.REPLAY_MP4) &&
                    !bench.isRunning && !visionState.isSuiteRunning && !visionState.isLoadingModel
                Button(
                    onClick = { viewModel.startVisionBenchmark(60) },
                    enabled = canStart,
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                    modifier = Modifier.weight(1f)
                ) {
                    Text("60s Quick", fontSize = 11.sp, maxLines = 1, softWrap = false)
                }
                Button(
                    onClick = { viewModel.startVisionBenchmark(300) },
                    enabled = canStart,
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                    modifier = Modifier.weight(1f)
                ) {
                    Text("5m Gate", fontSize = 11.sp, maxLines = 1, softWrap = false)
                }
                OutlinedButton(
                    onClick = {
                        if (visionState.isSuiteRunning) viewModel.stopVisionSuite() else viewModel.stopVisionBenchmark()
                    },
                    enabled = bench.isRunning || visionState.isSuiteRunning,
                    border = BorderStroke(1.dp, if (bench.isRunning || visionState.isSuiteRunning) MaterialTheme.colorScheme.error else Color.Gray),
                    colors = ButtonDefaults.outlinedButtonColors(
                        contentColor = if (bench.isRunning || visionState.isSuiteRunning) MaterialTheme.colorScheme.error else Color.Gray
                    ),
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                    modifier = Modifier.weight(0.8f)
                ) {
                    Text("Stop", fontSize = 11.sp, maxLines = 1, softWrap = false)
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                val canSuite = !isLocked && visionState.replayVideoAvailable &&
                    !bench.isRunning && !visionState.isSuiteRunning && !visionState.isLoadingModel
                OutlinedButton(
                    onClick = { viewModel.startVisionTop3Suite(durationSec = 60, cooldownSec = 15, useMp4 = true) },
                    enabled = canSuite,
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                    modifier = Modifier.weight(1f)
                ) {
                    Text("Suite 3×60s", fontSize = 11.sp, maxLines = 1, softWrap = false)
                }
                Button(
                    onClick = { viewModel.startVisionTop3Suite(durationSec = 300, cooldownSec = 30, useMp4 = true) },
                    enabled = canSuite,
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                    modifier = Modifier.weight(1f)
                ) {
                    Text("Suite 3×5m", fontSize = 11.sp, maxLines = 1, softWrap = false)
                }
            }

            if (bench.isRunning) {
                val progress = (bench.elapsedSec.toFloat() / bench.durationSec.coerceAtLeast(1)).coerceIn(0f, 1f)
                LinearProgressIndicator(
                    progress = { progress },
                    modifier = Modifier.fillMaxWidth()
                )
                val statusMsg = if (bench.warmupFramesRemaining > 0) {
                    "Warming up (${bench.warmupFramesRemaining} frames left)..."
                } else {
                    String.format(
                        Locale.US,
                        "Mean %.1fms | P95 %.1fms | %.1f FPS | ΔT %+.2f°C",
                        bench.meanTotalMs,
                        bench.p95TotalMs,
                        bench.effectiveFps,
                        bench.deltaTempC
                    )
                }
                Text(
                    text = statusMsg,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }

            if (visionState.completedRuns.isNotEmpty()) {
                Text(
                    text = "COMPLETED RUNS",
                    style = MaterialTheme.typography.labelSmall,
                    color = Color.Gray,
                    fontWeight = FontWeight.Bold
                )
                visionState.completedRuns.forEach { run ->
                    BenchmarkRunRow(run = run)
                }
            }
        }
    }
}

@Composable
private fun VisionLiveTelemetryCard(
    viewModel: RadarViewModel,
    visionState: VisionUiState
) {
    // Throttle Compose text recomposition to ~2 Hz while Direct-Canvas overlay renders at full rate
    var latest by remember { mutableStateOf<com.bajajauto.roadsense.vision.VisionFrameResult?>(null) }
    androidx.compose.runtime.LaunchedEffect(viewModel, visionState.isEnabled) {
        if (!visionState.isEnabled) {
            latest = null
            return@LaunchedEffect
        }
        var lastEmitMs = 0L
        viewModel.latestVisionResult.collect { frame ->
            val nowMs = android.os.SystemClock.elapsedRealtime()
            if (frame == null || (nowMs - lastEmitMs) >= 500L) {
                lastEmitMs = nowMs
                latest = frame
            }
        }
    }
    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(
            modifier = Modifier.padding(10.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp)
        ) {
            val totalMs = latest?.totalMs ?: 0f
            val totalColor = when {
                latest == null -> Color.Gray
                totalMs <= 30f -> Color(0xFF22C55E)
                totalMs <= 40f -> Color(0xFFF59E0B)
                else -> Color(0xFFEF4444)
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = if (latest == null) {
                        "Pre -- | Infer -- | Post --"
                    } else {
                        String.format(
                            Locale.US,
                            "Pre %.1f | Inf %.1f | Post %.1f ms",
                            latest!!.preprocessMs,
                            latest!!.inferMs,
                            latest!!.postprocessMs
                        )
                    },
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                Text(
                    text = if (latest == null) "-- ms" else String.format(Locale.US, "%.1f ms", totalMs),
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Bold,
                    fontFamily = FontFamily.Monospace,
                    color = totalColor,
                    maxLines = 1,
                    softWrap = false
                )
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = String.format(
                        Locale.US,
                        "FPS: %.1f | Drop: %d | Obj: %d",
                        latest?.effectiveFps ?: 0f,
                        latest?.droppedBusyFrames ?: 0L,
                        latest?.detections?.size ?: 0
                    ),
                    fontSize = 10.sp,
                    fontFamily = FontFamily.Monospace,
                    color = Color.LightGray,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                Text(
                    text = String.format(Locale.US, "Bat: %.1f°C", visionState.batteryTempC),
                    fontSize = 10.sp,
                    fontFamily = FontFamily.Monospace,
                    color = Color.LightGray,
                    maxLines = 1,
                    softWrap = false
                )
            }
        }
    }
}

@Composable
private fun BenchmarkRunRow(run: VisionBenchmarkResult) {
    Surface(
        color = MaterialTheme.colorScheme.surface,
        shape = RoundedCornerShape(6.dp),
        modifier = Modifier.fillMaxWidth()
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 8.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = "${run.modelSpec.shortLabel} • ${run.activeDelegateLabel}",
                    fontSize = 11.sp,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
                Text(
                    text = String.format(
                        Locale.US,
                        "Mean %.1fms | P95 %.1fms | %.1f FPS | ΔT %+.2f°C (%ds)",
                        run.meanTotalMs,
                        run.p95TotalMs,
                        run.effectiveFps,
                        run.deltaTempC,
                        run.durationSec
                    ),
                    fontSize = 10.sp,
                    fontFamily = FontFamily.Monospace,
                    color = Color.Gray,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }
            Surface(
                color = if (run.passedAll) Color(0xFF14532D) else Color(0xFF7F1D1D),
                shape = RoundedCornerShape(4.dp)
            ) {
                Text(
                    text = if (run.passedAll) "PASS" else "FAIL",
                    fontSize = 10.sp,
                    fontWeight = FontWeight.Bold,
                    color = Color.White,
                    maxLines = 1,
                    softWrap = false,
                    modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp)
                )
            }
        }
    }
}

@Composable
private fun VisionPreviewPlaceholder(
    hasPermission: Boolean,
    isMuted: Boolean,
    onGrantPermission: () -> Unit,
    onResume: () -> Unit
) {
    Column(
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(8.dp),
        modifier = Modifier.padding(16.dp)
    ) {
        Text(
            text = when {
                !hasPermission -> "Camera Permission Required"
                isMuted -> "Camera Preview Muted"
                else -> "Camera Standby"
            },
            color = Color.White,
            fontSize = 13.sp,
            fontWeight = FontWeight.SemiBold,
            maxLines = 1,
            softWrap = false
        )
        if (!hasPermission) {
            Button(onClick = onGrantPermission) {
                Text("Grant Camera", maxLines = 1, softWrap = false)
            }
        } else if (isMuted) {
            OutlinedButton(onClick = onResume) {
                Text("Resume Preview", maxLines = 1, softWrap = false)
            }
        }
    }
}

@Composable
private fun IsolatedReplayVideoCanvas(
    viewModel: RadarViewModel,
    modifier: Modifier = Modifier
) {
    val replayBitmapState = viewModel.visionReplayBitmap.collectAsState()
    ReplayVideoCanvas(
        bitmapState = replayBitmapState,
        modifier = modifier
    )
}

@Composable
private fun VisionHandheldStatusBadge(
    viewModel: RadarViewModel,
    fallbackHeightM: Float,
    fallbackPitchDeg: Float,
    isVisionEnabled: Boolean
) {
    // Isolate live Handheld H/P readout to a 2 Hz leaf composable so 10 Hz inference frames
    // never force VisionControlsColumn or VisionDashboardCard recomposition.
    var latest by remember { mutableStateOf<com.bajajauto.roadsense.vision.VisionFrameResult?>(null) }
    androidx.compose.runtime.LaunchedEffect(viewModel, isVisionEnabled) {
        if (!isVisionEnabled) {
            latest = null
            return@LaunchedEffect
        }
        var lastEmitMs = 0L
        viewModel.latestVisionResult.collect { frame ->
            val nowMs = android.os.SystemClock.elapsedRealtime()
            if (frame == null || (nowMs - lastEmitMs) >= 500L) {
                lastEmitMs = nowMs
                latest = frame
            }
        }
    }
    val heightM = latest?.estimatedHeightM?.takeIf { it > 0f } ?: fallbackHeightM
    val pitchDeg = latest?.livePitchDeg ?: fallbackPitchDeg
    Text(
        text = String.format(
            Locale.US,
            "H≈%.2fm • P %+.1f°",
            heightM,
            pitchDeg
        ),
        fontSize = 10.sp,
        fontFamily = FontFamily.Monospace,
        maxLines = 1,
        softWrap = false
    )
}

@Composable
private fun VisionFusionControlSection(
    viewModel: RadarViewModel,
    isLocked: Boolean,
    isVisionEnabled: Boolean,
    extrinsicsMode: VisionExtrinsicsMode
) {
    val debugState by DebugToggles.state.collectAsState()
    val fusionMode = debugState.fusionDisplayMode

    // Isolated 2 Hz leaf listener so 20 Hz fusion updates never recompose parent VisionDashboardCard
    var snap by remember { mutableStateOf<FusedSceneSnapshot?>(null) }
    androidx.compose.runtime.LaunchedEffect(viewModel, isVisionEnabled) {
        if (!isVisionEnabled) {
            snap = null
            return@LaunchedEffect
        }
        var lastEmitMs = 0L
        viewModel.latestFusedScene.collect { latest ->
            val nowMs = android.os.SystemClock.elapsedRealtime()
            if (latest == null || (nowMs - lastEmitMs) >= 500L) {
                lastEmitMs = nowMs
                snap = latest
            }
        }
    }

    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(
            text = "RADAR–CAMERA FUSION",
            style = MaterialTheme.typography.labelSmall,
            color = Color.Gray,
            fontWeight = FontWeight.Bold,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.weight(1f)
        )
        val statusText = when {
            !isVisionEnabled -> "Idle"
            snap == null -> "Waiting Radar"
            !snap!!.isVisionLinked -> snap!!.inactiveReason ?: "Passive"
            extrinsicsMode == VisionExtrinsicsMode.HANDHELD_DYNAMIC -> String.format(
                Locale.US,
                "HH • F:%d • V:%d • %.0fms",
                snap!!.confirmedFusedCount,
                snap!!.visionOnlyCount,
                snap!!.timeDeltaMs
            )
            else -> String.format(
                Locale.US,
                "F:%d • Clut:%d • V:%d • %.0fms",
                snap!!.confirmedFusedCount,
                snap!!.clutterSuppressedCount,
                snap!!.visionOnlyCount,
                snap!!.timeDeltaMs
            )
        }
        Text(
            text = statusText,
            fontSize = 10.sp,
            fontFamily = FontFamily.Monospace,
            color = if (snap?.isVisionLinked == true && fusionMode.isFusionActive) Color(0xFF00E676) else Color.Gray,
            maxLines = 1,
            softWrap = false
        )
    }

    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(6.dp)
    ) {
        FusionDisplayMode.entries.forEach { mode ->
            val selected = fusionMode == mode
            if (selected) {
                Button(
                    onClick = {},
                    enabled = !isLocked,
                    contentPadding = PaddingValues(horizontal = 6.dp, vertical = 6.dp),
                    modifier = Modifier.weight(1f)
                ) {
                    Text(mode.shortLabel, fontSize = 11.sp, maxLines = 1, softWrap = false)
                }
            } else {
                OutlinedButton(
                    onClick = { viewModel.setFusionDisplayMode(mode) },
                    enabled = !isLocked,
                    contentPadding = PaddingValues(horizontal = 6.dp, vertical = 6.dp),
                    modifier = Modifier.weight(1f)
                ) {
                    Text(mode.shortLabel, fontSize = 11.sp, maxLines = 1, softWrap = false)
                }
            }
        }
    }
}
