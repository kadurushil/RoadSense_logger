package com.bajajauto.roadsense.recording

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files

class SessionManagerOrphanTest {

    @Test
    fun detectAndMarkOrphanedSessionsFlagsMissingStopTimeAndLeavesCleanSessionsAlone() {
        val baseDir = Files.createTempDirectory("orphan_scan_test_").toFile()
        try {
            val cleanDir = File(baseDir, "session_20261207_100000").apply { mkdirs() }
            File(cleanDir, SessionManager.METADATA_FILE_NAME).writeText(
                JSONObject().apply {
                    put("sessionId", "session_20261207_100000")
                    put("stopTimeWallMs", 1_700_000_010_000L)
                    put("systemHealth", JSONObject().apply { put("terminatedByCrash", false) })
                }.toString(2)
            )

            val orphanDir = File(baseDir, "session_20261207_110000").apply { mkdirs() }
            File(orphanDir, SessionManager.METADATA_FILE_NAME).writeText(
                JSONObject().apply {
                    put("sessionId", "session_20261207_110000")
                    put("startTimeWallMs", 1_700_000_100_000L)
                    put("systemHealth", JSONObject().apply { put("terminatedByCrash", false) })
                }.toString(2)
            )

            val activeDir = File(baseDir, "session_20261207_120000").apply { mkdirs() }
            File(activeDir, SessionManager.METADATA_FILE_NAME).writeText(
                JSONObject().apply {
                    put("sessionId", "session_20261207_120000")
                    put("startTimeWallMs", 1_700_000_200_000L)
                }.toString(2)
            )

            val flagged = SessionManager.detectAndMarkOrphanedSessionsInDir(
                baseDir = baseDir,
                excludeSessionId = "session_20261207_120000",
                maxScan = 5
            )
            assertEquals(listOf("session_20261207_110000"), flagged)

            val orphanMeta = JSONObject(File(orphanDir, SessionManager.METADATA_FILE_NAME).readText())
            val health = orphanMeta.getJSONObject("systemHealth")
            assertTrue(health.getBoolean("terminatedByCrash"))
            assertTrue(health.getBoolean("orphanDetectedOnNextBoot"))
            assertTrue(health.getJSONArray("warnings").length() >= 1)

            val cleanMeta = JSONObject(File(cleanDir, SessionManager.METADATA_FILE_NAME).readText())
            assertFalse(cleanMeta.getJSONObject("systemHealth").getBoolean("terminatedByCrash"))

            // Second run should be idempotent (already flagged -> not flagged again)
            val secondPass = SessionManager.detectAndMarkOrphanedSessionsInDir(
                baseDir = baseDir,
                excludeSessionId = "session_20261207_120000",
                maxScan = 5
            )
            assertTrue(secondPass.isEmpty())
        } finally {
            baseDir.deleteRecursively()
        }
    }
}
