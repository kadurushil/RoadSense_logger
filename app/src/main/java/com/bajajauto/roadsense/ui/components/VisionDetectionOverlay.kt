package com.bajajauto.roadsense.ui.components

import android.graphics.Bitmap
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.clearAndSetSemantics
import com.bajajauto.roadsense.ui.RadarViewModel
import com.bajajauto.roadsense.vision.VisionFrameResult
import com.bajajauto.roadsense.vision.VisionInputSource
import com.bajajauto.roadsense.vision.VisionThermalMode
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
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
            boxPaint.color = color
            rect.set(l, t, r, b)
            nc.drawRoundRect(rect, 4f * density, 4f * density, boxPaint)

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

        if (showHudPill) {
            // Top-left live inference HUD pill
            val hudStr = when {
                res.thermalMode == VisionThermalMode.PAUSED_HOT ->
                    String.format(Locale.US, "AI PAUSED (%.1f°C)", res.batteryTempC)
                compactHud ->
                    String.format(
                        Locale.US,
                        "AI: %.1f FPS (%.0fms) | %d obj",
                        res.effectiveFps,
                        res.totalMs,
                        res.detections.size
                    )
                else ->
                    String.format(
                        Locale.US,
                        "%s | %.1f FPS | %.1fms (%.1f+%.1f+%.1f) | %d obj",
                        res.modelSpec.shortLabel,
                        res.effectiveFps,
                        res.totalMs,
                        res.preprocessMs,
                        res.inferMs,
                        res.postprocessMs,
                        res.detections.size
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
    VisionDetectionOverlay(
        visionResultState = visionResultState,
        isVisionEnabled = true,
        showHudPill = showHudPill,
        compactHud = compactHud,
        modifier = modifier
    )
}
