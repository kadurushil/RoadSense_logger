package com.bajajauto.roadsense.recording

import com.bajajauto.roadsense.imu.ImuFrame
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder

class ImuSessionRecorderTest {

    @get:Rule
    val tempFolder = TemporaryFolder()

    @Test
    fun testImuSessionRecordingLifecycleAndBinaryOutput() {
        val sessionDir = tempFolder.newFolder("session_test_imu")
        val radarDir = File(sessionDir, "radar").apply { mkdirs() }
        val imuDir = File(sessionDir, "imu").apply { mkdirs() }

        val sessionInfo = SessionInfo(
            sessionId = "session_test_imu",
            sessionDir = sessionDir,
            radarDir = radarDir,
            imuDir = imuDir,
            startTimeWallMs = 1788935400000L,
            startTimeMonotonicNs = 1000000000L
        )

        val recorder = ImuSessionRecorder()
        assertFalse(recorder.isRecording.value)
        assertEquals(0L, recorder.framesRecorded.value)

        recorder.startRecording(sessionInfo)
        assertTrue(recorder.isRecording.value)

        val frame1 = ImuFrame(
            elapsedRealtimeNs = 1000100000L,
            wallTimeMs = 1788935400100L,
            ax = 0.05f,
            ay = -1.25f,
            az = 9.78f,
            gx = 0.001f,
            gy = 0.002f,
            gz = -0.015f,
            qx = 0.0f,
            qy = 0.0f,
            qz = 0.1f,
            qw = 0.995f,
            linAx = 0.04f,
            linAy = -1.20f,
            linAz = 0.02f
        )

        val frame2 = ImuFrame(
            elapsedRealtimeNs = 1000200000L,
            wallTimeMs = 1788935400200L,
            ax = 0.08f,
            ay = -1.30f,
            az = 9.81f,
            gx = 0.002f,
            gy = 0.003f,
            gz = -0.018f,
            qx = 0.0f,
            qy = 0.0f,
            qz = 0.12f,
            qw = 0.993f,
            linAx = 0.07f,
            linAy = -1.25f,
            linAz = 0.05f
        )

        recorder.recordFrame(frame1)
        recorder.recordFrame(frame2)

        val stoppedFrames = recorder.stopRecording()
        assertEquals(2L, stoppedFrames)
        assertEquals(2L, recorder.framesRecorded.value)
        assertFalse(recorder.isRecording.value)

        // Verify binary RIMM v1 file exists with exact header + 2 * 68B records
        val binFile = File(imuDir, ImuSessionRecorder.IMU_BIN_NAME)
        assertTrue("imu_frames.bin should exist", binFile.exists())

        val bytes = binFile.readBytes()
        assertEquals(
            "Should have 16B header + 2 * 68B records",
            ImuRingBuffer.HEADER_SIZE_BYTES + 2 * ImuRingBuffer.RECORD_SIZE_BYTES,
            bytes.size
        )

        val buf = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        assertEquals("RIMM", String(bytes, 0, 4, Charsets.US_ASCII))
        assertEquals(ImuRingBuffer.FORMAT_VERSION, buf.getShort(4))
        assertEquals(ImuRingBuffer.RECORD_SIZE_BYTES.toShort(), buf.getShort(6))
        assertEquals(0, buf.getInt(8))
        assertEquals(0, buf.getInt(12))

        // Verify frame 1 content
        buf.position(ImuRingBuffer.HEADER_SIZE_BYTES)
        assertEquals(frame1.elapsedRealtimeNs, buf.long)
        assertEquals(frame1.wallTimeMs, buf.long)
        assertEquals(frame1.ax, buf.float, 1e-6f)
        assertEquals(frame1.ay, buf.float, 1e-6f)
        assertEquals(frame1.az, buf.float, 1e-6f)
        assertEquals(frame1.gx, buf.float, 1e-6f)
        assertEquals(frame1.gy, buf.float, 1e-6f)
        assertEquals(frame1.gz, buf.float, 1e-6f)
        assertEquals(frame1.qx, buf.float, 1e-6f)
        assertEquals(frame1.qy, buf.float, 1e-6f)
        assertEquals(frame1.qz, buf.float, 1e-6f)
        assertEquals(frame1.qw, buf.float, 1e-6f)
        assertEquals(frame1.linAx, buf.float, 1e-6f)
        assertEquals(frame1.linAy, buf.float, 1e-6f)
        assertEquals(frame1.linAz, buf.float, 1e-6f)

        // Verify frame 2 content
        assertEquals(frame2.elapsedRealtimeNs, buf.long)
        assertEquals(frame2.wallTimeMs, buf.long)
        assertEquals(frame2.ax, buf.float, 1e-6f)
        assertEquals(frame2.ay, buf.float, 1e-6f)
        assertEquals(frame2.az, buf.float, 1e-6f)
    }
}
