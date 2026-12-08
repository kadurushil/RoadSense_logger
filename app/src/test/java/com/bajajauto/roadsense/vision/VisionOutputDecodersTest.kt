package com.bajajauto.roadsense.vision

import com.bajajauto.roadsense.vision.detector.SsdOutputDecoder
import com.bajajauto.roadsense.vision.detector.YoloOutputDecoder
import com.bajajauto.roadsense.vision.preprocess.LetterboxTransform
import org.junit.Assert.assertEquals
import org.junit.Test

class VisionOutputDecodersTest {

    private val landscapeTransform = LetterboxTransform(
        inputSize = 320,
        rotatedWidth = 640,
        rotatedHeight = 360,
        scaledWidth = 320,
        scaledHeight = 180,
        padX = 0,
        padY = 70
    )

    @Test
    fun `ssd decoder filters road classes and unletterboxes coordinates`() {
        val boxes = arrayOf(
            // Car centered in active 16:9 area: y from 70/320 to 250/320 -> full height [0..1]
            floatArrayOf(70f / 320f, 0.25f, 250f / 320f, 0.75f),
            // Potted plant (COCO class 58) -> should be filtered out
            floatArrayOf(0.3f, 0.3f, 0.6f, 0.6f),
            // Motorcycle (COCO class 3) below confidence threshold -> filtered out
            floatArrayOf(0.4f, 0.4f, 0.6f, 0.5f)
        )
        val classes = floatArrayOf(2f, 58f, 3f)
        val scores = floatArrayOf(0.82f, 0.95f, 0.20f)

        val dets = SsdOutputDecoder.decode(
            boxes = boxes,
            classes = classes,
            scores = scores,
            count = 3,
            confidenceThreshold = 0.30f,
            transform = landscapeTransform
        )

        assertEquals(1, dets.size)
        assertEquals("car", dets[0].label)
        assertEquals(0.82f, dets[0].confidence, 1e-4f)
        assertEquals(0.25f, dets[0].left, 1e-3f)
        assertEquals(0.0f, dets[0].top, 1e-3f)
        assertEquals(0.75f, dets[0].right, 1e-3f)
        assertEquals(1.0f, dets[0].bottom, 1e-3f)
    }

    @Test
    fun `yolo end2end decoder handles pixel boxes and road class filtering`() {
        val decoder = YoloOutputDecoder()
        val rows = arrayOf(
            // Truck (class 7) in pixel coords [80, 115, 240, 205] -> [0.25, 0.25, 0.75, 0.75] unletterboxed
            floatArrayOf(80f, 115f, 240f, 205f, 0.76f, 7f),
            // Traffic light (class 9) -> filtered out
            floatArrayOf(10f, 10f, 30f, 50f, 0.91f, 9f),
            // Motorcycle (class 3) in normalized coords
            floatArrayOf(0.1f, 160f / 320f, 0.2f, 250f / 320f, 0.55f, 3f)
        )

        val dets = decoder.decodeEndToEnd(rows, confidenceThreshold = 0.30f, transform = landscapeTransform)
        assertEquals(2, dets.size)
        assertEquals("truck", dets[0].label)
        assertEquals(0.25f, dets[0].left, 1e-2f)
        assertEquals(0.25f, dets[0].top, 1e-2f)
        assertEquals(0.75f, dets[0].right, 1e-2f)
        assertEquals(0.75f, dets[0].bottom, 1e-2f)
        assertEquals("motorcycle", dets[1].label)
    }

    @Test
    fun `yolo raw 84xN decoder applies greedy class-aware NMS`() {
        val decoder = YoloOutputDecoder(iouThreshold = 0.45f)
        // 84 rows x 2 columns: two overlapping car detections (class 2 -> row 4+2=6)
        val raw = Array(84) { FloatArray(2) }
        // Box 0: high conf car at center (160, 160, w=80, h=60)
        raw[0][0] = 160f; raw[1][0] = 160f; raw[2][0] = 80f; raw[3][0] = 60f; raw[6][0] = 0.85f
        // Box 1: heavily overlapping lower conf car
        raw[0][1] = 162f; raw[1][1] = 162f; raw[2][1] = 78f; raw[3][1] = 58f; raw[6][1] = 0.62f

        val dets = decoder.decodeRaw84xN(raw, confidenceThreshold = 0.30f, transform = landscapeTransform)
        assertEquals(1, dets.size)
        assertEquals("car", dets[0].label)
        assertEquals(0.85f, dets[0].confidence, 1e-4f)
    }
}
