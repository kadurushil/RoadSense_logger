package com.bajajauto.roadsense.recording

import com.bajajauto.roadsense.models.RadarTrack
import com.bajajauto.roadsense.perception.CustomPerceptionSnapshot
import org.junit.Assert.assertEquals
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream

class CustomPerceptionSidecarFormatTest {

    @Test
    fun rcpcV1HeaderAndFrameRoundTripExactByteContract() {
        val snap = CustomPerceptionSnapshot(
            frameSeq = 420L,
            monoNs = 123_456_789_000L,
            tracks = listOf(
                RadarTrack(
                    tid = 7,
                    x = -1.25f,
                    y = 18.5f,
                    vx = 0.2f,
                    vy = -4.5f,
                    xSize = 1.8f,
                    ySize = 4.2f,
                    majorSize = 4.2f,
                    minorSize = 1.8f,
                    orientationDeg = 2.5f,
                    state = 3,
                    isStationary = false,
                    confidencePct = 94
                ),
                RadarTrack(
                    tid = 10002,
                    x = 3.1f,
                    y = 12.0f,
                    vx = 0.0f,
                    vy = -8.0f,
                    xSize = 0.8f,
                    ySize = 0.8f,
                    majorSize = 0.8f,
                    minorSize = 0.8f,
                    orientationDeg = 0.0f,
                    state = 3,
                    isStationary = true,
                    confidencePct = 88
                )
            ),
            procTimeUs = 640.5f,
            egoVxMps = 0.05f,
            egoVyMps = 8.0f,
            egoYawRateRadps = -0.02f,
            isStandstill = false,
            sourceTier = 0,
            leftWallMeanOffM = -4.1f,
            rightWallMeanOffM = 4.6f,
            structuresFlat = floatArrayOf(1f, 3f, 4.5f, 15.0f, 14.0f, 1.2f, 0.02f, 16.8f, 11.5f, 4.1f),
            structureCount = 1,
            deltaXM = 0.002f,
            deltaYM = 0.40f,
            deltaYawRad = -0.001f,
            ransacInlierRatio = 0.82f,
            trackClassHints = intArrayOf(1, 3)
        )

        val baos = ByteArrayOutputStream()
        DataOutputStream(baos).use { dos ->
            CustomPerceptionSessionRecorder.writeFileHeader(dos, zSign = -1.0f)
            CustomPerceptionSessionRecorder.writeFrameRecord(dos, snap)
        }

        val bytes = baos.toByteArray()
        // 16B file header + 68B frame header + 2*48B tracks + 1*40B struct = 220 bytes
        assertEquals(16 + 68 + 2 * 48 + 40, bytes.size)

        DataInputStream(ByteArrayInputStream(bytes)).use { dis ->
            val magic = ByteArray(4)
            dis.readFully(magic)
            assertEquals("RCPC", String(magic, Charsets.US_ASCII))
            assertEquals(1, dis.readUnsignedShort())
            assertEquals(13400, dis.readUnsignedShort())
            assertEquals(-1.0f, dis.readFloat(), 1e-5f)
            assertEquals(0, dis.readInt())

            val fMagic = ByteArray(4)
            dis.readFully(fMagic)
            assertEquals("FRAM", String(fMagic, Charsets.US_ASCII))
            assertEquals(123_456_789_000L, dis.readLong())
            assertEquals(420, dis.readInt())
            assertEquals(640.5f, dis.readFloat(), 1e-4f)

            // EgoState
            assertEquals(0.05f, dis.readFloat(), 1e-5f)
            assertEquals(8.0f, dis.readFloat(), 1e-5f)
            assertEquals(-0.02f, dis.readFloat(), 1e-5f)
            assertEquals(0, dis.readInt())
            assertEquals(0, dis.readInt())
            assertEquals(0.002f, dis.readFloat(), 1e-5f)
            assertEquals(0.40f, dis.readFloat(), 1e-5f)
            assertEquals(-0.001f, dis.readFloat(), 1e-5f)
            assertEquals(0.82f, dis.readFloat(), 1e-5f)

            // Corridor + counts
            assertEquals(-4.1f, dis.readFloat(), 1e-5f)
            assertEquals(4.6f, dis.readFloat(), 1e-5f)
            assertEquals(2, dis.readUnsignedShort())
            assertEquals(1, dis.readUnsignedShort())

            // Track 0
            assertEquals(7, dis.readInt())
            assertEquals(-1.25f, dis.readFloat(), 1e-5f)
            assertEquals(18.5f, dis.readFloat(), 1e-5f)
        }
    }
}
