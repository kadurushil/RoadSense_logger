package com.bajajauto.roadsense.vision

import com.bajajauto.roadsense.vision.preprocess.TensorInputFormat
import com.bajajauto.roadsense.vision.preprocess.YuvLetterboxPreprocessor
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs

class YuvLetterboxPreprocessorTest {

    @Test
    fun `letterbox transform preserves 16-9 aspect inside 320x320 and unletterboxes accurately`() {
        val prep = YuvLetterboxPreprocessor(320, TensorInputFormat.UINT8)
        val t = prep.computeTransform(srcWidth = 640, srcHeight = 360, rotationDeg = 0)
        assertEquals(640, t.rotatedWidth)
        assertEquals(360, t.rotatedHeight)
        assertEquals(320, t.scaledWidth)
        assertEquals(180, t.scaledHeight)
        assertEquals(0, t.padX)
        assertEquals(70, t.padY)

        // Top of active 16:9 video is at y = 70/320 = 0.21875 -> unletterboxes to 0.0
        assertEquals(0f, t.unletterboxY(70f / 320f), 1e-3f)
        // Bottom of active 16:9 video is at y = 250/320 = 0.78125 -> unletterboxes to 1.0
        assertEquals(1f, t.unletterboxY(250f / 320f), 1e-3f)
        // Center stays at 0.5
        assertEquals(0.5f, t.unletterboxX(0.5f), 1e-3f)
        assertEquals(0.5f, t.unletterboxY(0.5f), 1e-3f)
    }

    @Test
    fun `rotation 90 swaps dimensions and places top-left sensor pixel at top-right portrait`() {
        val w = 64
        val h = 32
        val y = ByteArray(w * h) { 16 } // dark
        val u = ByteArray((w / 2) * (h / 2)) { 128.toByte() }
        val v = ByteArray((w / 2) * (h / 2)) { 128.toByte() }

        // Paint top-left quadrant (sx < 16, sy < 16) bright white (Y=255)
        for (sy in 0 until 16) {
            for (sx in 0 until 16) {
                y[sy * w + sx] = 255.toByte()
            }
        }

        val prep = YuvLetterboxPreprocessor(320, TensorInputFormat.UINT8)
        val t = prep.process(
            yBytes = y,
            uBytes = u,
            vBytes = v,
            srcWidth = w,
            srcHeight = h,
            yRowStride = w,
            uvRowStride = w / 2,
            uvPixelStride = 1,
            rotationDeg = 90
        )

        // Rotated 90 CW from 64x32 -> 32x64 portrait: scaledW=160, scaledH=320, padX=80, padY=0
        assertEquals(32, t.rotatedWidth)
        assertEquals(64, t.rotatedHeight)
        assertEquals(160, t.scaledWidth)
        assertEquals(320, t.scaledHeight)
        assertEquals(80, t.padX)
        assertEquals(0, t.padY)

        val buf = prep.outputBuffer
        assertEquals(320 * 320 * 3, buf.remaining())

        // Check left letterbox pad pixel (dx=10, dy=10) == 114 gray
        val padIdx = (10 * 320 + 10) * 3
        assertEquals(114, buf.get(padIdx).toInt() and 0xFF)

        // Sensor (sx=0..15, sy=0..15) rotated 90 CW lands at top-right of portrait active area (rx=16..31, ry=0..15)
        // i.e. dx near 200 (inside [80+80..240)), dy near 20
        val topRightIdx = (20 * 320 + 210) * 3
        val topLeftIdx = (20 * 320 + 100) * 3
        val brightR = buf.get(topRightIdx).toInt() and 0xFF
        val darkR = buf.get(topLeftIdx).toInt() and 0xFF
        assertTrue("Expected bright top-right R>230, got $brightR", brightR > 230)
        assertTrue("Expected dark top-left R<30, got $darkR", darkR < 30)
    }

    @Test
    fun `int8 quantization lut maps 0 and 255 accurately`() {
        val prep = YuvLetterboxPreprocessor(
            inputSize = 32,
            inputFormat = TensorInputFormat.INT8,
            quantScale = 1f / 255f,
            quantZeroPoint = -128
        )
        val y = ByteArray(32 * 32) { 255.toByte() }
        val u = ByteArray(16 * 16) { 128.toByte() }
        val v = ByteArray(16 * 16) { 128.toByte() }

        prep.process(y, u, v, 32, 32, 32, 16, 1, 0)
        val rByte = prep.outputBuffer.get(0).toInt()
        assertTrue("Expected quantized white near +127, got $rByte", abs(127 - rByte) <= 1)
    }

    @Test
    fun `rotation 180 and float32 300x300 bulk copy produce accurate pixel values`() {
        val w = 64
        val h = 32
        val y = ByteArray(w * h) { 16 }
        val u = ByteArray((w / 2) * (h / 2)) { 128.toByte() }
        val v = ByteArray((w / 2) * (h / 2)) { 128.toByte() }
        // Paint top-left quadrant bright white -> after 180° rotation it lands in bottom-right of active area
        for (sy in 0 until 16) {
            for (sx in 0 until 16) {
                y[sy * w + sx] = 255.toByte()
            }
        }

        val prep = YuvLetterboxPreprocessor(300, TensorInputFormat.FLOAT32)
        val t = prep.process(y, u, v, w, h, w, w / 2, 1, 180)
        assertEquals(64, t.rotatedWidth)
        assertEquals(32, t.rotatedHeight)
        assertEquals(300, t.scaledWidth)
        assertEquals(150, t.scaledHeight)
        assertEquals(75, t.padY)

        val fb = prep.outputBuffer.asFloatBuffer()
        // Top-left active pixel (dx=20, dy=90) should be dark, bottom-right active (dx=260, dy=200) should be bright
        val tlR = fb.get((90 * 300 + 20) * 3)
        val brR = fb.get((200 * 300 + 260) * 3)
        assertTrue("Expected dark top-left after 180 rot, got $tlR", tlR < 0.15f)
        assertTrue("Expected bright bottom-right after 180 rot, got $brR", brR > 0.90f)
    }

    @Test
    fun `float32 1280x720 rot180 matches uint8 output divided by 255`() {
        val w = 1280
        val h = 720
        val y = ByteArray(w * h) { idx -> ((idx * 37) % 256).toByte() }
        val u = ByteArray((w / 2) * (h / 2) * 2) { idx -> ((idx * 19 + 64) % 256).toByte() }
        val v = ByteArray((w / 2) * (h / 2) * 2) { idx -> ((idx * 23 + 96) % 256).toByte() }

        val prepU8 = YuvLetterboxPreprocessor(320, TensorInputFormat.UINT8)
        val prepF32 = YuvLetterboxPreprocessor(320, TensorInputFormat.FLOAT32)

        val tU8 = prepU8.process(y, u, v, w, h, w, w, 2, 180)
        val tF32 = prepF32.process(y, u, v, w, h, w, w, 2, 180)
        assertEquals(tU8, tF32)

        val u8Buf = prepU8.outputBuffer
        val f32Buf = prepF32.outputBuffer.asFloatBuffer()
        assertEquals(320 * 320 * 3, u8Buf.remaining())
        assertEquals(320 * 320 * 3, f32Buf.remaining())

        for (i in 0 until 320 * 320 * 3) {
            val expected = (u8Buf.get(i).toInt() and 0xFF) / 255f
            val actual = f32Buf.get(i)
            assertEquals("Mismatch at float element $i", expected, actual, 1e-6f)
        }
    }

    @Test
    fun `4-3 yuv cropped to 16-9 preview aligns landscape and portrait FOV 1-to-1`() {
        val w = 640
        val h = 480
        val y = ByteArray(w * h) { 16 } // dark
        val u = ByteArray((w / 2) * (h / 2)) { 128.toByte() }
        val v = ByteArray((w / 2) * (h / 2)) { 128.toByte() }
        // Fill exact 16:9 center band (rows 60..419) with bright white (Y=255); top/bottom 60px stay dark
        for (sy in 60 until 420) {
            for (sx in 0 until w) {
                y[sy * w + sx] = 255.toByte()
            }
        }

        val prepLand = YuvLetterboxPreprocessor(640, TensorInputFormat.UINT8)
        val tLand = prepLand.process(y, u, v, w, h, w, w / 2, 1, 0, targetAspectRatio = 16f / 9f)
        assertEquals(640, tLand.rotatedWidth)
        assertEquals(360, tLand.rotatedHeight)
        assertEquals(640, tLand.scaledWidth)
        assertEquals(360, tLand.scaledHeight)
        assertEquals(0, tLand.padX)
        assertEquals(140, tLand.padY)

        // First active row (dy=140 -> sy=60) and last active row (dy=499 -> sy=419) must both be bright
        val landBuf = prepLand.outputBuffer
        val topActiveR = landBuf.get((140 * 640 + 320) * 3).toInt() and 0xFF
        val botActiveR = landBuf.get((499 * 640 + 320) * 3).toInt() and 0xFF
        val topPadR = landBuf.get((139 * 640 + 320) * 3).toInt() and 0xFF
        assertTrue("Expected bright top edge of 16:9 crop, got $topActiveR", topActiveR > 230)
        assertTrue("Expected bright bottom edge of 16:9 crop, got $botActiveR", botActiveR > 230)
        assertEquals(114, topPadR)

        // Portrait (rot=90): rotated to 360x640 centered horizontally (padX=140..500)
        val prepPort = YuvLetterboxPreprocessor(640, TensorInputFormat.UINT8)
        val tPort = prepPort.process(y, u, v, w, h, w, w / 2, 1, 90, targetAspectRatio = 16f / 9f)
        assertEquals(360, tPort.rotatedWidth)
        assertEquals(640, tPort.rotatedHeight)
        assertEquals(140, tPort.padX)
        assertEquals(0, tPort.padY)
    }
}
