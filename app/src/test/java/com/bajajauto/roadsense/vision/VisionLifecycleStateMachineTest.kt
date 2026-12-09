package com.bajajauto.roadsense.vision

import com.bajajauto.roadsense.diagnostics.ThermalSeverity
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class VisionLifecycleStateMachineTest {

    @Test
    fun `cold start state defaults to OFF with YOLOv8n FP16 GPU v2 at 0_40`() {
        val state = VisionUiState()

        assertFalse("Vision must boot OFF by default on cold start", state.isEnabled)
        assertFalse(state.isRecordingLocked)
        assertFalse(state.isSoftPaused)
        assertNull(state.softPauseReason)
        assertEquals(VisionModelSpec.YOLOV8N_FP16, state.selectedModel)
        assertEquals(VisionDelegateMode.GPU_DELEGATE_V2, state.selectedDelegate)
        assertEquals(0.40f, state.confidenceThreshold, 1e-6f)
        assertEquals(VisionModelSpec.YOLOV8N_FP16, DEFAULT_VISION_MODEL)
        assertEquals(VisionDelegateMode.GPU_DELEGATE_V2, DEFAULT_VISION_DELEGATE)
        assertEquals(0.40f, DEFAULT_VISION_CONF_THRESHOLD, 1e-6f)
    }

    @Test
    fun `recording lock ALWAYS pauses regardless of viewport or suite`() {
        val reasonActive = VisionPauseEvaluator.evaluatePauseReason(
            isEnabled = true,
            isRecordingLocked = true,
            thermalMode = VisionThermalMode.NOMINAL_10HZ,
            inputSource = VisionInputSource.LIVE_CAMERA,
            isCameraViewportVisible = true,
            isVisionTabVisible = true,
            isSuiteRunning = true
        )
        assertEquals("Disabled during recording", reasonActive)

        val reasonWhenDisabled = VisionPauseEvaluator.evaluatePauseReason(
            isEnabled = false,
            isRecordingLocked = true,
            thermalMode = VisionThermalMode.NOMINAL_10HZ,
            inputSource = VisionInputSource.REPLAY_MP4,
            isCameraViewportVisible = false,
            isVisionTabVisible = false,
            isSuiteRunning = false
        )
        assertEquals("Disabled during recording", reasonWhenDisabled)
    }

    @Test
    fun `non-recording off-camera tab soft-pauses LIVE_CAMERA and resumes when visible`() {
        val paused = VisionPauseEvaluator.evaluatePauseReason(
            isEnabled = true,
            isRecordingLocked = false,
            thermalMode = VisionThermalMode.NOMINAL_10HZ,
            inputSource = VisionInputSource.LIVE_CAMERA,
            isCameraViewportVisible = false,
            isVisionTabVisible = false,
            isSuiteRunning = false
        )
        assertNotNull(paused)
        assertEquals("Off-camera tab", paused)

        val resumed = VisionPauseEvaluator.evaluatePauseReason(
            isEnabled = true,
            isRecordingLocked = false,
            thermalMode = VisionThermalMode.NOMINAL_10HZ,
            inputSource = VisionInputSource.LIVE_CAMERA,
            isCameraViewportVisible = true,
            isVisionTabVisible = false, // e.g., SBS or Camera tab
            isSuiteRunning = false
        )
        assertNull("Returning to SBS/Camera must resume live Vision", resumed)
    }

    @Test
    fun `replay MP4 pauses off Vision tab unless benchmark suite is active`() {
        val pausedOnSbs = VisionPauseEvaluator.evaluatePauseReason(
            isEnabled = true,
            isRecordingLocked = false,
            thermalMode = VisionThermalMode.NOMINAL_10HZ,
            inputSource = VisionInputSource.REPLAY_MP4,
            isCameraViewportVisible = true,
            isVisionTabVisible = false,
            isSuiteRunning = false
        )
        assertEquals("Off Vision tab", pausedOnSbs)

        val activeOnVisionTab = VisionPauseEvaluator.evaluatePauseReason(
            isEnabled = true,
            isRecordingLocked = false,
            thermalMode = VisionThermalMode.NOMINAL_10HZ,
            inputSource = VisionInputSource.REPLAY_MP4,
            isCameraViewportVisible = false,
            isVisionTabVisible = true,
            isSuiteRunning = false
        )
        assertNull(activeOnVisionTab)

        val activeDuringSuite = VisionPauseEvaluator.evaluatePauseReason(
            isEnabled = true,
            isRecordingLocked = false,
            thermalMode = VisionThermalMode.NOMINAL_10HZ,
            inputSource = VisionInputSource.REPLAY_MP4,
            isCameraViewportVisible = false,
            isVisionTabVisible = false,
            isSuiteRunning = true
        )
        assertNull("Running suite must continue even off-tab", activeDuringSuite)
    }

    @Test
    fun `thermal hot state overrides active preview and pauses cleanly`() {
        val thermalMode = VisionThermalGuard.evaluate(ThermalSeverity.MODERATE, 43.2f)
        assertEquals(VisionThermalMode.PAUSED_HOT, thermalMode)

        val reason = VisionPauseEvaluator.evaluatePauseReason(
            isEnabled = true,
            isRecordingLocked = false,
            thermalMode = thermalMode,
            inputSource = VisionInputSource.LIVE_CAMERA,
            isCameraViewportVisible = true,
            isVisionTabVisible = true,
            isSuiteRunning = false
        )
        assertEquals("Thermal >= 43°C", reason)
    }

    @Test
    fun `disabled state incurs no soft-pause banner when not recording`() {
        val reason = VisionPauseEvaluator.evaluatePauseReason(
            isEnabled = false,
            isRecordingLocked = false,
            thermalMode = VisionThermalMode.NOMINAL_10HZ,
            inputSource = VisionInputSource.LIVE_CAMERA,
            isCameraViewportVisible = false,
            isVisionTabVisible = false,
            isSuiteRunning = false
        )
        assertNull(reason)
    }

    @Test
    fun `model delegate and confidence bounds stay valid`() {
        assertTrue(VisionModelSpec.entries.contains(DEFAULT_VISION_MODEL))
        assertTrue(VisionDelegateMode.entries.contains(DEFAULT_VISION_DELEGATE))
        assertTrue(DEFAULT_VISION_CONF_THRESHOLD in MIN_VISION_CONF_THRESHOLD..MAX_VISION_CONF_THRESHOLD)
        assertEquals(VisionModelSpec.YOLOV8N_FP16, VisionModelSpec.valueOf(DEFAULT_VISION_MODEL.name))
        assertEquals(VisionDelegateMode.GPU_DELEGATE_V2, VisionDelegateMode.valueOf(DEFAULT_VISION_DELEGATE.name))
    }
}
