package com.bajajauto.roadsense.vision.detector

import com.bajajauto.roadsense.vision.VisionDelegateMode
import com.bajajauto.roadsense.vision.VisionDetection
import com.bajajauto.roadsense.vision.VisionModelSpec
import com.bajajauto.roadsense.vision.preprocess.YuvFrameScratchBuffer

data class DetectorInferenceOutput(
    val detections: List<VisionDetection>,
    val preprocessMs: Float,
    val inferMs: Float,
    val postprocessMs: Float,
    val totalMs: Float,
    val activeDelegateLabel: String
)

interface VisionDetector : AutoCloseable {
    val modelSpec: VisionModelSpec
    val requestedDelegate: VisionDelegateMode
    val activeDelegateLabel: String

    fun load()
    fun detect(scratch: YuvFrameScratchBuffer, confidenceThreshold: Float): DetectorInferenceOutput
    override fun close()
}
