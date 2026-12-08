package com.bajajauto.roadsense.vision

import com.bajajauto.roadsense.vision.benchmark.VisionBenchmarkRunner
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class VisionBenchmarkRunnerTest {

    @Test
    fun `warmup frames are discarded and p50 p95 gates are computed accurately`() {
        val runner = VisionBenchmarkRunner(warmupFrames = 5)
        var tNs = 1_000_000_000L

        runner.start(
            modelSpec = VisionModelSpec.EFFICIENTDET_LITE0,
            delegateMode = VisionDelegateMode.XNNPACK_CPU_4T,
            durationSec = 10,
            startTempC = 34.0f,
            startDroppedBusy = 2L,
            nowMonoNs = tNs
        )

        // 5 slow warmup frames (should be discarded!)
        repeat(5) {
            tNs += 100_000_000L
            runner.recordFrame(5f, 90f, 5f, 100f, 1, "XNNPACK 4T", 34.1f, 2L, tNs)
        }

        // 20 measured frames: 18 at 20 ms, 2 at 28 ms
        repeat(18) {
            tNs += 100_000_000L
            runner.recordFrame(1.5f, 18.0f, 0.5f, 20.0f, 2, "XNNPACK 4T", 34.5f, 2L, tNs)
        }
        repeat(2) {
            tNs += 100_000_000L
            runner.recordFrame(1.5f, 26.0f, 0.5f, 28.0f, 3, "XNNPACK 4T", 35.1f, 3L, tNs)
        }

        val res = runner.finish(tNs, timestampIso = "2026-12-08T11:00:00")
        assertNotNull(res)
        res!!
        assertEquals(20, res.measuredFrames)
        assertEquals(1L, res.droppedBusyFrames)
        assertEquals(20.0f, res.p50TotalMs, 0.01f)
        assertEquals(28.0f, res.p95TotalMs, 0.01f)
        assertEquals(20.8f, res.meanTotalMs, 0.05f)
        assertEquals(1.1f, res.deltaTempC, 0.05f)
        assertTrue(res.passLatency30ms)
        assertTrue(res.passThermal2C)
        assertTrue(res.passedAll)
    }

    @Test
    fun `latency above 30ms or thermal rise at or above 2C fails gate`() {
        val runner = VisionBenchmarkRunner(warmupFrames = 0)
        var tNs = 1_000_000_000L
        runner.start(VisionModelSpec.YOLO26N, VisionDelegateMode.GPU_DELEGATE_V2, 60, 35.0f, 0L, tNs)

        repeat(10) {
            tNs += 100_000_000L
            runner.recordFrame(2f, 31f, 1f, 34f, 1, "GPU v2", 37.2f, 0L, tNs)
        }

        val res = runner.finish(tNs)!!
        assertFalse(res.passLatency30ms)
        assertFalse(res.passThermal2C)
        assertFalse(res.passedAll)
        assertTrue(VisionBenchmarkRunner.toCsvRow(res).contains("yolo26n"))
    }
}
