package com.bajajauto.roadsense.ui.components

import android.graphics.Bitmap
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.os.SystemClock
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.clearAndSetSemantics
import com.bajajauto.roadsense.DebugToggles
import com.bajajauto.roadsense.fusion.model.FusedSceneSnapshot
import com.bajajauto.roadsense.fusion.model.FusionDisplayMode
import com.bajajauto.roadsense.fusion.model.FusionTrackStatus
import com.bajajauto.roadsense.ui.RadarViewModel
import com.bajajauto.roadsense.vision.VisionExtrinsicsMode
import com.bajajauto.roadsense.vision.VisionFrameResult
import com.bajajauto.roadsense.vision.VisionInputSource
import com.bajajauto.roadsense.vision.VisionThermalMode
import com.bajajauto.roadsense.vision.tracking.VisionTrackStatus
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.isActive
import java.util.Locale

/**
 * Direct-Canvas video frame renderer for deterministic MP4 replay mode (zero Compose recomposition).
 */
@Composable
fun ReplayVideoCanvas(
    bitmapState: State<Bitmap?>,
    modifier: Modifier = Modifier
) {
    val dstRect = remember { RectF() }
    val bgPaint = remember {
        Paint().apply {
            color = 0xFF0B0E14.toInt()
            style = Paint.Style.FILL
        }
    }
    Canvas(
        modifier = modifier
            .fillMaxSize()
            .clearAndSetSemantics {}
            .graphicsLayer()
    ) {
        val nc = drawContext.canvas.nativeCanvas
        dstRect.set(0f, 0f, size.width, size.height)
        val bmp = bitmapState.value
        if (bmp != null && !bmp.isRecycled) {
            nc.drawBitmap(bmp, null, dstRect, null)
        } else {
            nc.drawRect(dstRect, bgPaint)
        }
    }
}

/**
 * Zero-recomposition Direct Canvas overlay for live vehicle detection boxes & timing HUD.
 * Reads [visionResultState] strictly inside DrawScope on its own RenderNode layer.
 */
@Composable
fun VisionDetectionOverlay(
    visionResultState: State<VisionFrameResult?>,
    isVisionEnabled: Boolean,
    fusedSceneState: State<FusedSceneSnapshot?>? = null,
    fusionDisplayMode: FusionDisplayMode = FusionDisplayMode.RAW_RADAR,
    showHudPill: Boolean = true,
    compactHud: Boolean = false,
    modifier: Modifier = Modifier
) {
    val density = LocalDensity.current.density
    val scaledDensity = LocalDensity.current.fontScale * density

    val boxPaint = remember(density) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 2.2f * density
        }
    }
    val tentativePaint = remember(density) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 1.3f * density
        }
    }
    val coastPaint = remember(density) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 1.6f * density
            pathEffect = DashPathEffect(floatArrayOf(8f * density, 6f * density), 0f)
        }
    }
    val dotPaint = remember {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.FILL
        }
    }
    val pillBgPaint = remember {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.FILL
        }
    }
    val labelPaint = remember(scaledDensity) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 11f * scaledDensity
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            color = 0xFFFFFFFF.toInt()
        }
    }
    val hudTextPaint = remember(scaledDensity) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 10.5f * scaledDensity
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            color = 0xFFFFFFFF.toInt()
        }
    }
    val rect = remember { RectF() }
    val pillRect = remember { RectF() }
    val interpBox = remember { FloatArray(4) }
    val drawClockNs = remember { mutableLongStateOf(0L) }
    val clockAnchor = remember {
        object {
            var lastFrameTsNs = Long.MIN_VALUE
            var lastArriveNs = 0L
        }
    }

    LaunchedEffect(isVisionEnabled) {
        if (!isVisionEnabled) {
            drawClockNs.longValue = 0L
            return@LaunchedEffect
        }
        // Cap box interpolation redraws at ~20 Hz (45 ms) instead of 60 FPS withFrameNanos
        // to eliminate HWUI vs YOLOv8n OpenCL contention on dual-core mobile GPUs (Mali-G52).
        while (isActive) {
            delay(45L)
            val res = visionResultState.value
            val hasMovingTracks = res != null && res.tracks.any { it.status != VisionTrackStatus.TENTATIVE }
            if (hasMovingTracks) {
                drawClockNs.longValue = SystemClock.elapsedRealtimeNanos()
            }
        }
    }

    Canvas(
        modifier = modifier
            .fillMaxSize()
            .clearAndSetSemantics {}
            .graphicsLayer()
    ) {
        if (!isVisionEnabled) return@Canvas
        val res = visionResultState.value ?: return@Canvas
        val nc = drawContext.canvas.nativeCanvas
        val w = size.width
        val h = size.height
        if (w <= 1f || h <= 1f) return@Canvas

        val nowClockNs = drawClockNs.longValue
        if (res.frameTimestampNs != clockAnchor.lastFrameTsNs) {
            clockAnchor.lastFrameTsNs = res.frameTimestampNs
            clockAnchor.lastArriveNs = if (nowClockNs > 0L) nowClockNs else SystemClock.elapsedRealtimeNanos()
        }
        val dtSec = if (nowClockNs > clockAnchor.lastArriveNs && clockAnchor.lastArriveNs > 0L) {
            ((nowClockNs - clockAnchor.lastArriveNs) * 1e-9f).coerceIn(0f, 0.25f)
        } else {
            0f
        }

        val fusedScene = fusedSceneState?.value
        val isFusionLinkedActive = fusionDisplayMode.isFusionActive && fusedScene?.isVisionLinked == true

        val tracks = res.tracks
        if (tracks.isNotEmpty()) {
            for (trk in tracks) {
                val isTentative = trk.status == VisionTrackStatus.TENTATIVE
                val isCoasting = trk.status == VisionTrackStatus.COASTING
                val fusedMatch = if (isFusionLinkedActive && !isTentative) {
                    fusedScene?.visionStatusById?.get(trk.trackId)
                } else {
                    null
                }
                val isConfirmedFused = fusedMatch?.status == FusionTrackStatus.CONFIRMED_FUSED

                if (isTentative) {
                    interpBox[0] = trk.left
                    interpBox[1] = trk.top
                    interpBox[2] = trk.right
                    interpBox[3] = trk.bottom
                } else {
                    trk.extrapolatedBox(dtSec, interpBox)
                }

                val l = (interpBox[0] * w).coerceIn(0f, w)
                val t = (interpBox[1] * h).coerceIn(0f, h)
                val r = (interpBox[2] * w).coerceIn(0f, w)
                val b = (interpBox[3] * h).coerceIn(0f, h)
                if (r <= l + 2f || b <= t + 2f) continue

                val baseColor = when {
                    isConfirmedFused -> 0xFF00E676.toInt() // Vivid fused emerald
                    trk.label == "car" -> 0xFF22C55E.toInt()
                    trk.label == "motorcycle" || trk.label == "bicycle" -> 0xFFF59E0B.toInt()
                    trk.label == "truck" || trk.label == "bus" -> 0xFF38BDF8.toInt()
                    else -> 0xFFE879F9.toInt()
                }
                val effTtc = if (isConfirmedFused) fusedMatch!!.ttcSec else trk.ttcSec
                val isTtcWarn = !isTentative && effTtc < 3.0f
                val strokeColor = if (isTtcWarn) 0xFFFF5252.toInt() else baseColor

                val activePaint = when {
                    isCoasting && !isConfirmedFused -> coastPaint
                    isTentative -> tentativePaint
                    else -> boxPaint
                }
                activePaint.color = if (isCoasting && !isConfirmedFused) {
                    (strokeColor and 0x00FFFFFF) or 0x99000000.toInt()
                } else {
                    strokeColor
                }
                rect.set(l, t, r, b)
                nc.drawRoundRect(rect, 4f * density, 4f * density, activePaint)

                // Confirmed / Coasting ground contact dot
                if (!isTentative && (trk.hasGroundProjection || isConfirmedFused)) {
                    dotPaint.color = strokeColor
                    nc.drawCircle((l + r) * 0.5f, b, 3.2f * density, dotPaint)
                }

                // TENTATIVE: class + %; CONFIRMED_FUSED: Radar-backed class + range + speed; VISION_ONLY: #ID + IPM range
                val tagText = when {
                    isTentative -> String.format(
                        Locale.US,
                        "%s %d%%",
                        trk.label.uppercase(Locale.US),
                        (trk.confidence * 100f).toInt()
                    )
                    isConfirmedFused -> {
                        val fm = fusedMatch!!
                        val radSpeedMps = kotlin.math.hypot(fm.vxMps, fm.vyMps)
                        val kinSuffix = when {
                            fm.ttcSec < 3.0f -> String.format(Locale.US, " TTC %.1fs", fm.ttcSec)
                            radSpeedMps >= 0.6f -> String.format(Locale.US, " %dkm/h", (radSpeedMps * 3.6f).toInt())
                            else -> ""
                        }
                        String.format(
                            Locale.US,
                            "%s %.1fm%s [FUS]",
                            trk.label.uppercase(Locale.US),
                            fm.rangeM,
                            kinSuffix
                        )
                    }
                    else -> {
                        val distPrefix = if (!trk.hasGroundProjection) {
                            ""
                        } else {
                            val approx = if (isFusionLinkedActive || trk.sigmaYM > 3.0f || trk.isBottomClipped) "~" else ""
                            String.format(Locale.US, " %s%.1fm", approx, trk.extrapolatedRangeM(dtSec))
                        }
                        val kinSuffix = when {
                            trk.ttcSec < 3.0f -> String.format(Locale.US, " TTC %.1fs", trk.ttcSec)
                            trk.speedMps >= 0.6f -> String.format(Locale.US, " %dkm/h", (trk.speedMps * 3.6f).toInt())
                            else -> ""
                        }
                        String.format(
                            Locale.US,
                            "#%d %s%s%s",
                            trk.trackId,
                            trk.label.uppercase(Locale.US),
                            distPrefix,
                            kinSuffix
                        )
                    }
                }

                val textW = labelPaint.measureText(tagText)
                val padH = 4f * density
                val pillH = 16f * density
                val pillTop = (t - pillH).coerceAtLeast(0f)
                pillRect.set(l, pillTop, (l + textW + padH * 2f).coerceAtMost(w), pillTop + pillH)
                val bgAlpha = if (isCoasting) 0x88000000.toInt() else 0xCC000000.toInt()
                pillBgPaint.color = (strokeColor and 0x00FFFFFF) or bgAlpha
                nc.drawRoundRect(pillRect, 3f * density, 3f * density, pillBgPaint)

                val baseline = pillTop + (pillH / 2f) - ((labelPaint.descent() + labelPaint.ascent()) / 2f)
                nc.drawText(tagText, l + padH, baseline, labelPaint)
            }
        } else {
            for (det in res.detections) {
                val l = (det.left * w).coerceIn(0f, w)
                val t = (det.top * h).coerceIn(0f, h)
                val r = (det.right * w).coerceIn(0f, w)
                val b = (det.bottom * h).coerceIn(0f, h)
                if (r <= l + 2f || b <= t + 2f) continue

                val color = when (det.label) {
                    "car" -> 0xFF22C55E.toInt()
                    "motorcycle", "bicycle" -> 0xFFF59E0B.toInt()
                    "truck", "bus" -> 0xFF38BDF8.toInt()
                    else -> 0xFFE879F9.toInt()
                }
                tentativePaint.color = color
                rect.set(l, t, r, b)
                nc.drawRoundRect(rect, 4f * density, 4f * density, tentativePaint)

                val tagText = String.format(
                    Locale.US,
                    "%s %d%%",
                    det.label.uppercase(Locale.US),
                    (det.confidence * 100f).toInt()
                )
                val textW = labelPaint.measureText(tagText)
                val padH = 4f * density
                val pillH = 16f * density
                val pillTop = (t - pillH).coerceAtLeast(0f)
                pillRect.set(l, pillTop, (l + textW + padH * 2f).coerceAtMost(w), pillTop + pillH)
                pillBgPaint.color = (color and 0x00FFFFFF) or 0xCC000000.toInt()
                nc.drawRoundRect(pillRect, 3f * density, 3f * density, pillBgPaint)

                val baseline = pillTop + (pillH / 2f) - ((labelPaint.descent() + labelPaint.ascent()) / 2f)
                nc.drawText(tagText, l + padH, baseline, labelPaint)
            }
        }

        if (showHudPill) {
            // Top-left live inference HUD pill
            val statusSuffix = when {
                res.extrinsicsMode == VisionExtrinsicsMode.HANDHELD_DYNAMIC && res.estimatedHeightM > 0f -> {
                    val fusPart = if (isFusionLinkedActive && fusedScene!!.confirmedFusedCount > 0) {
                        String.format(Locale.US, " · %d FUS", fusedScene.confirmedFusedCount)
                    } else ""
                    String.format(Locale.US, " | HH %.2fm%s", res.estimatedHeightM, fusPart)
                }
                isFusionLinkedActive ->
                    String.format(
                        Locale.US,
                        " | %d FUS · %d CLUT",
                        fusedScene!!.confirmedFusedCount,
                        fusedScene.clutterSuppressedCount
                    )
                else -> ""
            }
            val hudStr = when {
                res.thermalMode == VisionThermalMode.PAUSED_HOT ->
                    String.format(Locale.US, "AI PAUSED (%.1f°C)", res.batteryTempC)
                compactHud ->
                    String.format(
                        Locale.US,
                        "AI: %.1f FPS (%.0fms) | %d obj%s",
                        res.effectiveFps,
                        res.totalMs,
                        res.detections.size,
                        statusSuffix
                    )
                else ->
                    String.format(
                        Locale.US,
                        "%s | %.1f FPS | %.1fms (%.1f+%.1f+%.1f) | %d obj%s",
                        res.modelSpec.shortLabel,
                        res.effectiveFps,
                        res.totalMs,
                        res.preprocessMs,
                        res.inferMs,
                        res.postprocessMs,
                        res.detections.size,
                        statusSuffix
                    )
            }
            val hudW = hudTextPaint.measureText(hudStr)
            val margin = 8f * density
            val hudPadX = 7f * density
            val hudH = 20f * density
            pillRect.set(margin, margin, (margin + hudW + hudPadX * 2f).coerceAtMost(w - margin), margin + hudH)
            pillBgPaint.color = when {
                res.thermalMode == VisionThermalMode.PAUSED_HOT -> 0xD9991B1B.toInt()
                res.totalMs <= 100f -> 0xC80F172A.toInt()
                else -> 0xD978350F.toInt()
            }
            nc.drawRoundRect(pillRect, 5f * density, 5f * density, pillBgPaint)
            val hudBaseline = margin + (hudH / 2f) - ((hudTextPaint.descent() + hudTextPaint.ascent()) / 2f)
            nc.drawText(hudStr, margin + hudPadX, hudBaseline, hudTextPaint)
        }
    }
}

/**
 * Isolated Vision detection leaf composable: only subscribes to [RadarViewModel.latestVisionResult]
 * when AI Vision is actively enabled and unlocked, guaranteeing 0 Compose wakeups when OFF or recording.
 */
@Composable
fun IsolatedVisionDetectionOverlay(
    viewModel: RadarViewModel,
    showHudPill: Boolean = true,
    compactHud: Boolean = true,
    liveCameraOnly: Boolean = true,
    modifier: Modifier = Modifier
) {
    val isActive by remember(viewModel, liveCameraOnly) {
        viewModel.visionUiState
            .map { s ->
                s.isEnabled &&
                    !s.isRecordingLocked &&
                    !s.isSoftPaused &&
                    (!liveCameraOnly || s.inputSource == VisionInputSource.LIVE_CAMERA)
            }
            .distinctUntilChanged()
    }.collectAsState(initial = false)

    if (!isActive) return

    val visionResultState = viewModel.latestVisionResult.collectAsState()
    val fusedSceneState = viewModel.latestFusedScene.collectAsState()
    val fusionDisplayMode by remember {
        DebugToggles.state.map { it.fusionDisplayMode }.distinctUntilChanged()
    }.collectAsState(initial = DebugToggles.fusionDisplayMode)
    VisionDetectionOverlay(
        visionResultState = visionResultState,
        isVisionEnabled = true,
        fusedSceneState = fusedSceneState,
        fusionDisplayMode = fusionDisplayMode,
        showHudPill = showHudPill,
        compactHud = compactHud,
        modifier = modifier
    )
}
