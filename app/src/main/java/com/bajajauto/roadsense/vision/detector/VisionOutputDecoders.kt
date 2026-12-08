package com.bajajauto.roadsense.vision.detector

import com.bajajauto.roadsense.vision.VisionDetection
import com.bajajauto.roadsense.vision.preprocess.LetterboxTransform
import kotlin.math.max
import kotlin.math.min

/**
 * Standard 0-based COCO road class IDs used by YOLO & EfficientDet-Lite0 / TFLite Task models.
 * Note: Classic TF Zoo SSD-MobileNet v1/v3 sometimes uses 1-based 90-class COCO IDs where
 * 0=person, 1=bicycle, 2=car, 3=motorcycle, 5=bus, 7=truck in 0-based, OR 1..8 in 1-based.
 * [CocoRoadClassMap] handles both cleanly without duplicate allocations.
 */
object CocoRoadClassMap {
    val ZERO_BASED_ROAD_LABELS = mapOf(
        0 to "person",
        1 to "bicycle",
        2 to "car",
        3 to "motorcycle",
        5 to "bus",
        7 to "truck"
    )

    // TF Detection Model Zoo 90-class labelmap (0-indexed into labelmap.txt where index 0 is person,
    // or 1-indexed when ??? is at index 0 -> person=1, bicycle=2, car=3, motorcycle=4, bus=6, truck=8)
    val ONE_BASED_ROAD_LABELS = mapOf(
        1 to "person",
        2 to "bicycle",
        3 to "car",
        4 to "motorcycle",
        6 to "bus",
        8 to "truck"
    )

    fun labelFor(classId: Int, oneBasedOffset: Boolean): String? {
        return if (oneBasedOffset) {
            ONE_BASED_ROAD_LABELS[classId]
        } else {
            ZERO_BASED_ROAD_LABELS[classId]
        }
    }
}

/**
 * Pure-Kotlin decoder for 4-tensor TFLite_Detection_PostProcess SSD / EfficientDet outputs:
 * - boxes:   [1, N, 4] in [ymin, xmin, ymax, xmax] normalized [0..1]
 * - classes: [1, N]
 * - scores:  [1, N]
 * - count:   [1]
 */
object SsdOutputDecoder {

    fun decode(
        boxes: Array<FloatArray>,
        classes: FloatArray,
        scores: FloatArray,
        count: Int,
        confidenceThreshold: Float,
        transform: LetterboxTransform,
        oneBasedClassOffset: Boolean = false
    ): List<VisionDetection> {
        val n = min(count.coerceAtLeast(0), min(boxes.size, min(classes.size, scores.size)))
        if (n <= 0) return emptyList()

        val detections = ArrayList<VisionDetection>(min(n, 16))
        for (i in 0 until n) {
            val score = scores[i]
            if (score < confidenceThreshold) continue
            val classId = classes[i].toInt()
            val label = CocoRoadClassMap.labelFor(classId, oneBasedClassOffset) ?: continue
            val b = boxes[i]
            if (b.size < 4) continue

            val top = transform.unletterboxY(b[0])
            val left = transform.unletterboxX(b[1])
            val bottom = transform.unletterboxY(b[2])
            val right = transform.unletterboxX(b[3])

            if (right <= left || bottom <= top) continue
            detections.add(
                VisionDetection(
                    classId = classId,
                    label = label,
                    confidence = score,
                    left = left,
                    top = top,
                    right = right,
                    bottom = bottom
                )
            )
        }
        return detections
    }
}

/**
 * Pure-Kotlin decoder for Ultralytics YOLO TFLite models:
 * 1) End-to-End NMS-free `[1, 300, 6]` (YOLO26n): `[x1, y1, x2, y2, score, class_id]`
 * 2) Raw head `[1, 84, N]` (YOLOv8n/YOLO11n fallback): `[cx, cy, w, h, 80 class probs]` + greedy NMS.
 */
class YoloOutputDecoder(
    private val iouThreshold: Float = 0.45f,
    private val maxDetections: Int = 32
) {
    private val candidateBuffer = ArrayList<VisionDetection>(64)

    fun decodeEndToEnd(
        rows: Array<FloatArray>,
        confidenceThreshold: Float,
        transform: LetterboxTransform
    ): List<VisionDetection> {
        val detections = ArrayList<VisionDetection>(16)
        val inputSizeF = transform.inputSize.toFloat().coerceAtLeast(1f)

        for (i in rows.indices) {
            val r = rows[i]
            if (r.size < 6) continue
            val score = r[4]
            if (score < confidenceThreshold) continue

            val classId = r[5].toInt()
            val label = CocoRoadClassMap.ZERO_BASED_ROAD_LABELS[classId] ?: continue

            var x1 = r[0]
            var y1 = r[1]
            var x2 = r[2]
            var y2 = r[3]

            // Handle either normalized [0..1] or pixel [0..inputSize] boxes cleanly
            if (x2 > 2.0f || y2 > 2.0f || x1 > 2.0f || y1 > 2.0f) {
                x1 /= inputSizeF
                y1 /= inputSizeF
                x2 /= inputSizeF
                y2 /= inputSizeF
            }

            val left = transform.unletterboxX(min(x1, x2))
            val top = transform.unletterboxY(min(y1, y2))
            val right = transform.unletterboxX(max(x1, x2))
            val bottom = transform.unletterboxY(max(y1, y2))
            if (right <= left || bottom <= top) continue

            detections.add(
                VisionDetection(
                    classId = classId,
                    label = label,
                    confidence = score,
                    left = left,
                    top = top,
                    right = right,
                    bottom = bottom
                )
            )
            if (detections.size >= maxDetections) break
        }
        return detections
    }

    /**
     * Decodes `[channels, numBoxes]` (e.g. `[84, 2100]`) raw YOLO output + class-aware greedy NMS.
     */
    fun decodeRaw84xN(
        channelsByBoxes: Array<FloatArray>,
        confidenceThreshold: Float,
        transform: LetterboxTransform
    ): List<VisionDetection> {
        if (channelsByBoxes.size < 8) return emptyList()
        val numCols = channelsByBoxes[0].size
        if (numCols <= 0) return emptyList()

        candidateBuffer.clear()
        val inputSizeF = transform.inputSize.toFloat().coerceAtLeast(1f)
        val targetClassIds = CocoRoadClassMap.ZERO_BASED_ROAD_LABELS.keys

        for (col in 0 until numCols) {
            var bestCls = -1
            var bestScore = confidenceThreshold
            for (clsId in targetClassIds) {
                val rowIdx = 4 + clsId
                if (rowIdx >= channelsByBoxes.size) continue
                val s = channelsByBoxes[rowIdx][col]
                if (s >= bestScore) {
                    bestScore = s
                    bestCls = clsId
                }
            }
            if (bestCls < 0) continue

            var cx = channelsByBoxes[0][col]
            var cy = channelsByBoxes[1][col]
            var w = channelsByBoxes[2][col]
            var h = channelsByBoxes[3][col]
            if (cx > 2.0f || cy > 2.0f || w > 2.0f || h > 2.0f) {
                cx /= inputSizeF
                cy /= inputSizeF
                w /= inputSizeF
                h /= inputSizeF
            }

            val left = transform.unletterboxX(cx - w * 0.5f)
            val top = transform.unletterboxY(cy - h * 0.5f)
            val right = transform.unletterboxX(cx + w * 0.5f)
            val bottom = transform.unletterboxY(cy + h * 0.5f)
            if (right <= left || bottom <= top) continue

            val label = CocoRoadClassMap.ZERO_BASED_ROAD_LABELS[bestCls] ?: continue
            candidateBuffer.add(
                VisionDetection(
                    classId = bestCls,
                    label = label,
                    confidence = bestScore,
                    left = left,
                    top = top,
                    right = right,
                    bottom = bottom
                )
            )
        }

        if (candidateBuffer.isEmpty()) return emptyList()
        candidateBuffer.sortByDescending { it.confidence }

        val kept = ArrayList<VisionDetection>(min(candidateBuffer.size, maxDetections))
        for (i in candidateBuffer.indices) {
            val cand = candidateBuffer[i]
            var suppressed = false
            for (j in kept.indices) {
                val prev = kept[j]
                if (prev.classId == cand.classId && iou(prev, cand) > iouThreshold) {
                    suppressed = true
                    break
                }
            }
            if (!suppressed) {
                kept.add(cand)
                if (kept.size >= maxDetections) break
            }
        }
        return kept
    }

    private fun iou(a: VisionDetection, b: VisionDetection): Float {
        val interLeft = max(a.left, b.left)
        val interTop = max(a.top, b.top)
        val interRight = min(a.right, b.right)
        val interBottom = min(a.bottom, b.bottom)
        val interW = (interRight - interLeft).coerceAtLeast(0f)
        val interH = (interBottom - interTop).coerceAtLeast(0f)
        val interArea = interW * interH
        if (interArea <= 0f) return 0f
        val areaA = (a.right - a.left).coerceAtLeast(0f) * (a.bottom - a.top).coerceAtLeast(0f)
        val areaB = (b.right - b.left).coerceAtLeast(0f) * (b.bottom - b.top).coerceAtLeast(0f)
        val union = areaA + areaB - interArea
        return if (union > 0f) interArea / union else 0f
    }
}
