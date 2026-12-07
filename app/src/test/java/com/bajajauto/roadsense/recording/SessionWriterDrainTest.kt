package com.bajajauto.roadsense.recording

import android.content.Context
import android.content.ContextWrapper
import com.bajajauto.roadsense.camera.CameraFrameMetadata
import com.bajajauto.roadsense.camera.CameraResolution
import com.bajajauto.roadsense.gnss.GnssFix
import com.bajajauto.roadsense.models.RadarHeader
import com.bajajauto.roadsense.models.RawRadarPacket
import com.bajajauto.roadsense.sync.CrossSensorSyncAssociator
import com.bajajauto.roadsense.sync.SyncKeyframe
import com.bajajauto.roadsense.sync.SyncKeyframeWriter
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

/**
 * Verifies deterministic queued-write drain and synchronous close semantics (Plan 121 P0-4)
 * across all async session disk writers:
 * - [SessionTimelineWriter] & [SessionManager.closeSessionFiles] (`SESSION,STOP` never dropped)
 * - [SyncKeyframeWriter]
 * - [GnssSessionRecorder]
 * - [CameraSessionRecorder] (drains frames BEFORE stopping [SyncKeyframeWriter])
 * - [RadarSessionRecorder] (post-drain totals + `session_metadata.json` + timeline)
 */
class SessionWriterDrainTest {

    @get:Rule
    val tempFolder = TemporaryFolder()

    private fun fakeContext(rootDir: File): Context = object : ContextWrapper(null) {
        override fun getExternalFilesDir(type: String?): File = rootDir
        override fun getFilesDir(): File = rootDir
    }

    private fun buildSessionInfo(baseDir: File, sessionId: String): SessionInfo {
        val sessionDir = File(baseDir, sessionId).apply { mkdirs() }
        val radarDir = File(sessionDir, "radar").apply { mkdirs() }
        val gnssDir = File(sessionDir, "gnss").apply { mkdirs() }
        val cameraDir = File(sessionDir, "camera").apply { mkdirs() }
        val imuDir = File(sessionDir, "imu").apply { mkdirs() }
        val syncDir = File(sessionDir, "sync").apply { mkdirs() }
        val canDir = File(sessionDir, "can").apply { mkdirs() }
        return SessionInfo(
            sessionId = sessionId,
            sessionDir = sessionDir,
            radarDir = radarDir,
            gnssDir = gnssDir,
            cameraDir = cameraDir,
            imuDir = imuDir,
            syncDir = syncDir,
            canDir = canDir,
            startTimeWallMs = 1_788_935_400_000L,
            startTimeMonotonicNs = 1_000_000_000L
        )
    }

    private fun sampleKeyframe(id: Long): SyncKeyframe = SyncKeyframe(
        keyframeId = id,
        wallTimeMs = 1_788_935_400_000L + id,
        syncGrade = "GOLD",
        cameraFrameNumber = id,
        cameraShutterMonoNs = 1_000_000_000L + id * 33_333_333L,
        cameraExposureTimeNs = 2_000_000L,
        cameraIso = 100,
        imuSequenceId = id,
        imuMonoNs = 1_000_000_000L + id * 33_333_333L,
        imuDeliveryNs = 1_000_000_500L + id * 33_333_333L,
        deltaCamImuNs = 0L,
        deltaCamImuMs = 0f,
        accelX = 0f,
        accelY = 0f,
        accelZ = 9.81f,
        linAccelX = 0f,
        linAccelY = 0f,
        linAccelZ = 0f,
        gyroX = 0f,
        gyroY = 0f,
        gyroZ = 0f,
        quatW = 1f,
        quatX = 0f,
        quatY = 0f,
        quatZ = 0f,
        pitchDeg = 0f,
        rollDeg = 0f,
        yawDeg = 0f,
        isRadarActive = true,
        radarFrameNumber = id,
        radarHostMonoNs = 1_000_000_000L + id * 33_333_333L,
        deltaCamRadarNs = 0L,
        deltaCamRadarMs = 0f,
        radarNumDetectedObj = 3,
        radarNumTLVs = 2,
        radarSubFrameNumber = 0,
        hasGnssFix = false,
        gnssUtcTimeMs = 0L,
        gnssLatitude = 0.0,
        gnssLongitude = 0.0,
        gnssAltitudeMeters = 0.0,
        gnssSpeedMps = 0f,
        gnssBearingDegrees = 0f,
        gnssAccuracyMeters = 0f
    )

    private fun sampleGnssFix(seq: Long): GnssFix = GnssFix(
        latitude = 18.52043 + seq * 0.00001,
        longitude = 73.85674 + seq * 0.00001,
        altitudeMeters = 560.0,
        speedMps = 10.0f,
        bearingDegrees = 90.0f,
        accuracyMeters = 2.0f,
        elapsedRealtimeNs = 1_000_000_000L + seq * 1_000_000_000L,
        utcTimeMs = 1_788_935_400_000L + seq * 1_000L,
        provider = "gps",
        satellitesInView = 16,
        satellitesUsed = 12
    )

    @Test
    fun sessionManagerClosePersistsSessionStopAndTrailingTimelineEventsWithoutSleep() {
        val rootDir = tempFolder.newFolder("sm_root")
        val sessionManager = SessionManager(fakeContext(rootDir))
        val session = sessionManager.createSession()

        val queuedCount = 75
        for (i in 1..queuedCount) {
            sessionManager.recordTimelineEvent(
                elapsedRealtimeNs = 2_000_000_000L + i * 1_000_000L,
                sensor = "IMU",
                event = "FRAME",
                sequenceId = i.toLong(),
                relativePath = "imu/imu_frames.csv",
                summary = "seq=$i"
            )
        }

        // Immediately close with zero Thread.sleep: SESSION:STOP and all trailing events must be on disk
        sessionManager.closeSessionFiles(session)

        val timelineFile = File(session.sessionDir, SessionTimelineWriter.TIMELINE_FILE_NAME)
        assertTrue("Timeline CSV should exist immediately after closeSessionFiles", timelineFile.exists())
        val lines = timelineFile.readLines().filter { it.isNotBlank() }
        // Header + SESSION:START + 75 IMU events + SESSION:STOP
        assertEquals(1 + 1 + queuedCount + 1, lines.size)
        assertTrue("First event must be SESSION,START", lines[1].contains(",SESSION,START,"))
        assertTrue("Last event must be SESSION,STOP", lines.last().contains(",SESSION,STOP,"))

        val metadataFile = File(session.sessionDir, SessionManager.METADATA_FILE_NAME)
        val metaJson = JSONObject(metadataFile.readText())
        assertTrue("stopTimeWallMs must be populated", metaJson.has("stopTimeWallMs"))
    }

    @Test
    fun timelineWriterBackToBackRapidSessionsNeverDropOrCrossClose() {
        val writer = SessionTimelineWriter()
        try {
            val sessionDirs = (1..10).map { idx ->
                tempFolder.newFolder("timeline_seq_$idx")
            }

            sessionDirs.forEachIndexed { idx, dir ->
                val expectedEvents = 40 + idx
                writer.start(dir)
                for (e in 1..expectedEvents) {
                    writer.recordEvent(
                        elapsedRealtimeNs = 1_000_000L * e,
                        sensor = "TEST",
                        event = "EVT",
                        sequenceId = e.toLong(),
                        relativePath = "test.bin",
                        summary = "session=$idx;event=$e"
                    )
                }
                val stoppedCount = writer.stop()
                assertEquals("Returned count must match drained count for session $idx", expectedEvents.toLong(), stoppedCount)

                val lines = File(dir, SessionTimelineWriter.TIMELINE_FILE_NAME).readLines().filter { it.isNotBlank() }
                assertEquals("Session $idx line count mismatch", expectedEvents + 1, lines.size)
                assertTrue(lines.last().contains("session=$idx;event=$expectedEvents"))
            }
        } finally {
            writer.release()
        }
    }

    @Test
    fun syncKeyframeWriterDrainsTrailingKeyframesAcrossBackToBackSessions() {
        val writer = SyncKeyframeWriter()
        try {
            val syncDir1 = tempFolder.newFolder("sync_1")
            val syncDir2 = tempFolder.newFolder("sync_2")

            writer.start(syncDir1)
            for (id in 1L..200L) {
                writer.writeKeyframe(sampleKeyframe(id))
            }
            val count1 = writer.stop()
            assertEquals(200L, count1)

            val csv1 = File(syncDir1, SyncKeyframeWriter.KEYFRAMES_CSV_NAME).readLines().filter { it.isNotBlank() }
            assertEquals(201, csv1.size)
            assertTrue(csv1.last().startsWith("200,"))

            // Start session 2 immediately with zero sleep
            writer.start(syncDir2)
            for (id in 1L..50L) {
                writer.writeKeyframe(sampleKeyframe(id))
            }
            val count2 = writer.stop()
            assertEquals(50L, count2)

            val csv2 = File(syncDir2, SyncKeyframeWriter.KEYFRAMES_CSV_NAME).readLines().filter { it.isNotBlank() }
            assertEquals(51, csv2.size)
            assertTrue(csv2.last().startsWith("50,"))
            assertEquals("Session 1 file must remain untouched", 201, File(syncDir1, SyncKeyframeWriter.KEYFRAMES_CSV_NAME).readLines().filter { it.isNotBlank() }.size)
        } finally {
            writer.release()
        }
    }

    @Test
    fun gnssSessionRecorderDrainsFixesAndNmeaAcrossBackToBackSessions() {
        val baseDir = tempFolder.newFolder("gnss_sessions")
        val recorder = GnssSessionRecorder()
        try {
            val session1 = buildSessionInfo(baseDir, "session_gnss_1")
            recorder.startRecording(session1)
            for (i in 1L..100L) {
                recorder.recordFix(sampleGnssFix(i))
                recorder.recordNmea("\$GPGGA,$i,1831.22,N,07351.40,E,1,12,0.8,560.0,M,0.0,M,,*00", i)
            }
            val fixes1 = recorder.stopRecording()
            assertEquals(100L, fixes1)
            assertEquals(100L, session1.totalGnssFixes)

            val csvLines1 = File(session1.gnssDir, GnssSessionRecorder.GNSS_CSV_NAME).readLines().filter { it.isNotBlank() }
            val nmeaLines1 = File(session1.gnssDir, GnssSessionRecorder.GNSS_NMEA_NAME).readLines().filter { it.isNotBlank() }
            assertEquals(101, csvLines1.size)
            assertEquals(100, nmeaLines1.size)

            val session2 = buildSessionInfo(baseDir, "session_gnss_2")
            recorder.startRecording(session2)
            for (i in 1L..25L) {
                recorder.recordFix(sampleGnssFix(i))
                recorder.recordNmea("\$GPRMC,$i,A,1831.22,N,07351.40,E,19.4,90.0,071226,,,A*00", i)
            }
            val fixes2 = recorder.stopRecording()
            assertEquals(25L, fixes2)
            assertEquals(25L, session2.totalGnssFixes)

            val csvLines2 = File(session2.gnssDir, GnssSessionRecorder.GNSS_CSV_NAME).readLines().filter { it.isNotBlank() }
            val nmeaLines2 = File(session2.gnssDir, GnssSessionRecorder.GNSS_NMEA_NAME).readLines().filter { it.isNotBlank() }
            assertEquals(26, csvLines2.size)
            assertEquals(25, nmeaLines2.size)
        } finally {
            recorder.release()
        }
    }

    @Test
    fun cameraSessionRecorderDrainsQueuedFramesBeforeClosingKeyframes() {
        val rootDir = tempFolder.newFolder("cam_root")
        val sessionManager = SessionManager(fakeContext(rootDir))
        val session = sessionManager.createSession()
        val syncAssociator = CrossSensorSyncAssociator()
        val cameraRecorder = CameraSessionRecorder(
            sessionManager = sessionManager,
            syncAssociator = syncAssociator
        )

        try {
            cameraRecorder.startRecording(session, CameraResolution.RES_720P)
            val totalFrames = 60L
            for (f in 1L..totalFrames) {
                cameraRecorder.recordFrame(
                    CameraFrameMetadata(
                        frameNumber = f,
                        shutterTimestampNs = 1_000_000_000L + f * 33_333_333L,
                        exposureTimeNs = 2_000_000L,
                        iso = 100,
                        utcTimestampMs = 1_788_935_400_000L + f * 33L,
                        isRecording = true
                    )
                )
            }

            // Immediately stop without sleep: CameraSessionRecorder MUST drain its own executor
            // before stopping SyncKeyframeWriter, otherwise trailing keyframes would be dropped.
            val returnedFrames = cameraRecorder.stopRecording()
            assertEquals(totalFrames, returnedFrames)
            assertEquals(totalFrames, session.totalCameraFrames)

            val keyframesFile = File(session.syncDir, SyncKeyframeWriter.KEYFRAMES_CSV_NAME)
            assertTrue("sync_keyframes.csv must exist", keyframesFile.exists())
            val keyframeLines = keyframesFile.readLines().filter { it.isNotBlank() }
            assertEquals("All 60 frames must produce keyframe rows", totalFrames.toInt() + 1, keyframeLines.size)

            sessionManager.closeSessionFiles(session)
            val timelineLines = File(session.sessionDir, SessionTimelineWriter.TIMELINE_FILE_NAME).readLines().filter { it.isNotBlank() }
            val cameraFrameEvents = timelineLines.count { it.contains(",CAMERA,FRAME,") }
            val cameraStartEvents = timelineLines.count { it.contains(",CAMERA,VIDEO_START,") }
            assertEquals(1, cameraStartEvents)
            assertEquals(totalFrames.toInt(), cameraFrameEvents)
            assertTrue(timelineLines.last().contains(",SESSION,STOP,"))
        } finally {
            cameraRecorder.release()
        }
    }

    @Test
    fun radarSessionRecorderDrainsPacketsRawBytesAndMetadataBeforeStopReturns() {
        val rootDir = tempFolder.newFolder("radar_root")
        val context = fakeContext(rootDir)
        val sessionManager = SessionManager(context)
        val recorder = RadarSessionRecorder(context = context, sessionManager = sessionManager)

        try {
            val session1 = recorder.startSession()
            assertNotNull("Session 1 must start", session1)
            session1!!

            val chunk = ByteArray(128) { idx -> (idx and 0xFF).toByte() }
            val packetPayload = ByteArray(64) { 0x5A.toByte() }
            val packetCount = 50
            val chunkCount = 100

            for (i in 1..chunkCount) {
                recorder.writeRawBytes(chunk)
            }
            for (f in 1..packetCount) {
                val packet = RawRadarPacket(
                    header = RadarHeader(
                        version = 0x03050004L,
                        totalPacketLen = packetPayload.size,
                        platform = 0xA1843L,
                        frameNumber = f.toLong(),
                        timeCpuCycles = f.toLong() * 1000L,
                        numDetectedObj = 4,
                        numTLVs = 2,
                        subFrameNumber = 0
                    ),
                    payload = packetPayload,
                    rawHostTimestampNs = 1_000_000_000L + f * 50_000_000L,
                    fullPacketBytes = packetPayload
                )
                recorder.writeFrame(
                    packet = packet,
                    hostMonoNs = 1_000_000_000L + f * 50_000_000L,
                    hostWallMs = 1_788_935_400_000L + f * 50L
                )
            }

            // Immediately call stopSession with zero sleep
            val stopped = recorder.stopSession(deferAudit = true)
            assertNotNull(stopped)
            assertEquals(packetCount.toLong(), stopped!!.totalRadarFrames)
            assertEquals((chunkCount * chunk.size).toLong(), stopped.totalRadarBytes)

            val rawFile = File(session1.radarDir, "radar_raw_stream.bin")
            val framesFile = File(session1.radarDir, "radar_frames.bin")
            assertEquals((chunkCount * chunk.size).toLong(), rawFile.length())
            assertEquals(
                (packetCount * (RadarSessionRecorder.HEADER_SIZE + packetPayload.size)).toLong(),
                framesFile.length()
            )

            val timelineLines = File(session1.sessionDir, SessionTimelineWriter.TIMELINE_FILE_NAME).readLines().filter { it.isNotBlank() }
            assertEquals(packetCount, timelineLines.count { it.contains(",RADAR,FRAME,") })
            assertTrue("SESSION,STOP must be persisted", timelineLines.last().contains(",SESSION,STOP,"))

            val metaJson = JSONObject(File(session1.sessionDir, SessionManager.METADATA_FILE_NAME).readText())
            assertTrue("stopTimeWallMs must be flushed before stopSession returns", metaJson.has("stopTimeWallMs"))

            // Back-to-back session 2 with explicit distinct folder (avoids 1s timestamp collision in createSession)
            val session2Info = buildSessionInfo(File(rootDir, "sessions"), "session_radar_2")
            val started2 = recorder.startSession(session2Info)
            assertNotNull(started2)
            for (i in 1..10) {
                recorder.writeRawBytes(chunk)
            }
            val stopped2 = recorder.stopSession(deferAudit = true)
            assertNotNull(stopped2)
            assertEquals((10 * chunk.size).toLong(), File(session2Info.radarDir, "radar_raw_stream.bin").length())
        } finally {
            recorder.release()
        }
    }
}
