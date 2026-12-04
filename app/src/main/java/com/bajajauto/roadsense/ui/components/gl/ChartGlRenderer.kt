package com.bajajauto.roadsense.ui.components.gl

import android.opengl.GLES30
import android.opengl.GLSurfaceView
import android.util.Log
import com.bajajauto.roadsense.chart.ChartGlGeometryBuilder
import com.bajajauto.roadsense.chart.ChartGlTripleBuffer
import com.bajajauto.roadsense.logging.AppLogger
import java.nio.FloatBuffer
import java.util.Arrays
import java.util.Locale
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10

/**
 * Hardware-accelerated OpenGL ES 3.0 renderer for the live 20 Hz multi-signal oscilloscope.
 *
 * Receives pre-decimated, pre-built direct `FloatBuffer` frames from the background worker via
 * [tripleBuffer] (0 UI-thread work, 0 ring-buffer lock contention on `GLThread`, and 0 per-frame
 * heap/GC allocations). Uses `GL_R8` [BevGlyphAtlasUploader] for zero-HarfBuzz axis & legend text.
 */
class ChartGlRenderer(
    private val tripleBuffer: ChartGlTripleBuffer,
    private val onAtlasReady: (BevGlyphAtlasMetrics) -> Unit,
    private val onViewportChanged: (Int, Int) -> Unit,
    private val onGlInitError: () -> Unit
) : GLSurfaceView.Renderer {

    companion object {
        private const val TAG = "ChartGl"
        private const val PERF_WINDOW_NS = 5_000_000_000L
        private const val MAX_PERF_SAMPLES = 512
    }

    @Volatile
    var enablePerfWindowLog: Boolean = false

    private var viewportW = 0
    private var viewportH = 0
    private var isReady = false

    private var solidProgram = 0
    private var traceProgram = 0
    private var textProgram = 0

    private var uSolidViewport = -1
    private var uTraceViewport = -1
    private var uTextViewport = -1
    private var uTextAtlas = -1

    private var vaoSolid = 0
    private var vaoLine = 0
    private var vaoTrace = 0
    private var vaoText = 0

    private var vboSolid = 0
    private var vboLine = 0
    private var vboTrace = 0
    private var vboText = 0

    private var vboSolidCapBytes = 0
    private var vboLineCapBytes = 0
    private var vboTraceCapBytes = 0
    private var vboTextCapBytes = 0

    private var atlasTextureId = 0

    // 5-second GL performance window
    private var perfWindowStartNs = 0L
    private var perfCount = 0
    private val perfSamplesMs = FloatArray(MAX_PERF_SAMPLES)

    override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
        GLES30.glClearColor(0x08 / 255f, 0x0B / 255f, 0x10 / 255f, 1.0f)
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glEnable(GLES30.GL_BLEND)
        GLES30.glBlendFunc(GLES30.GL_SRC_ALPHA, GLES30.GL_ONE_MINUS_SRC_ALPHA)
        GLES30.glLineWidth(1.5f)

        solidProgram = BevGlShaders.compileProgram(
            "CHART_SOLID",
            ChartGlShaders.SOLID_VERTEX_SHADER,
            ChartGlShaders.SOLID_FRAGMENT_SHADER
        )
        traceProgram = BevGlShaders.compileProgram(
            "CHART_TRACE",
            ChartGlShaders.TRACE_VERTEX_SHADER,
            ChartGlShaders.TRACE_FRAGMENT_SHADER
        )
        textProgram = BevGlShaders.compileProgram(
            "CHART_TEXT",
            ChartGlShaders.TEXT_2D_VERTEX_SHADER,
            BevGlShaders.TEXT_FRAGMENT_SHADER
        )

        if (solidProgram == 0 || traceProgram == 0 || textProgram == 0) {
            AppLogger.e(TAG, "Chart GLES30 shader compilation failed; falling back to Skia Canvas")
            isReady = false
            onGlInitError()
            return
        }

        uSolidViewport = GLES30.glGetUniformLocation(solidProgram, "uViewport")
        uTraceViewport = GLES30.glGetUniformLocation(traceProgram, "uViewport")
        uTextViewport = GLES30.glGetUniformLocation(textProgram, "uViewport")
        uTextAtlas = GLES30.glGetUniformLocation(textProgram, "uAtlas")

        val uploaded = BevGlyphAtlasUploader.createAndUpload()
        atlasTextureId = uploaded.textureId
        onAtlasReady(uploaded.metrics)

        val vaos = IntArray(4)
        GLES30.glGenVertexArrays(4, vaos, 0)
        vaoSolid = vaos[0]
        vaoLine = vaos[1]
        vaoTrace = vaos[2]
        vaoText = vaos[3]

        val vbos = IntArray(4)
        GLES30.glGenBuffers(4, vbos, 0)
        vboSolid = vbos[0]
        vboLine = vbos[1]
        vboTrace = vbos[2]
        vboText = vbos[3]

        configurePosColorVao(vaoSolid, vboSolid, ChartGlGeometryBuilder.SOLID_FLOATS)
        configurePosColorVao(vaoLine, vboLine, ChartGlGeometryBuilder.LINE_FLOATS)
        configureTraceVao(vaoTrace, vboTrace)
        configureTextVao(vaoText, vboText)

        isReady = true
    }

    override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
        viewportW = width.coerceAtLeast(1)
        viewportH = height.coerceAtLeast(1)
        GLES30.glViewport(0, 0, viewportW, viewportH)
        onViewportChanged(viewportW, viewportH)
    }

    override fun onDrawFrame(gl: GL10?) {
        val t0Ns = System.nanoTime()
        GLES30.glDisable(GLES30.GL_SCISSOR_TEST)
        GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT)
        if (!isReady || viewportW <= 0 || viewportH <= 0) return

        val (frame, swapped) = tripleBuffer.acquireRenderBuffer()
        if (swapped) {
            if (frame.solidVertexCount > 0) {
                vboSolidCapBytes = uploadPool(
                    vboSolid, vboSolidCapBytes,
                    frame.solidPool.floatBuffer, frame.solidPool.floatCount * 4
                )
            }
            if (frame.lineVertexCount > 0) {
                vboLineCapBytes = uploadPool(
                    vboLine, vboLineCapBytes,
                    frame.linePool.floatBuffer, frame.linePool.floatCount * 4
                )
            }
            if (frame.traceVertexCount > 0) {
                vboTraceCapBytes = uploadPool(
                    vboTrace, vboTraceCapBytes,
                    frame.tracePool.floatBuffer, frame.tracePool.floatCount * 4
                )
            }
            if (frame.textVertexCount > 0) {
                vboTextCapBytes = uploadPool(
                    vboText, vboTextCapBytes,
                    frame.textPool.floatBuffer, frame.textPool.floatCount * 4
                )
            }
        }

        val vw = if (frame.viewportW > 0) frame.viewportW.toFloat() else viewportW.toFloat()
        val vh = if (frame.viewportH > 0) frame.viewportH.toFloat() else viewportH.toFloat()

        // Pass 1: Legend header bars, signal legend discs, cursor pill & sample dots
        if (frame.solidVertexCount > 0 || frame.lineVertexCount > 0) {
            GLES30.glUseProgram(solidProgram)
            GLES30.glUniform2f(uSolidViewport, vw, vh)
            if (frame.solidVertexCount > 0) {
                GLES30.glBindVertexArray(vaoSolid)
                GLES30.glDrawArrays(GLES30.GL_TRIANGLES, 0, frame.solidVertexCount)
            }
            if (frame.lineVertexCount > 0) {
                GLES30.glBindVertexArray(vaoLine)
                GLES30.glDrawArrays(GLES30.GL_LINES, 0, frame.lineVertexCount)
            }
        }

        // Pass 2: Scissor-clipped analytical-AA waveforms across all lanes
        if (frame.traceVertexCount > 0 && frame.laneSliceCount > 0) {
            GLES30.glUseProgram(traceProgram)
            GLES30.glUniform2f(uTraceViewport, vw, vh)
            GLES30.glBindVertexArray(vaoTrace)
            GLES30.glEnable(GLES30.GL_SCISSOR_TEST)
            for (i in 0 until frame.laneSliceCount) {
                val slice = frame.laneSlices[i]
                if (slice.vertexCount <= 0 || slice.scissorW <= 0 || slice.scissorH <= 0) continue
                GLES30.glScissor(slice.scissorX, slice.scissorYBottomUp, slice.scissorW, slice.scissorH)
                GLES30.glDrawArrays(GLES30.GL_TRIANGLES, slice.firstVertex, slice.vertexCount)
            }
            GLES30.glDisable(GLES30.GL_SCISSOR_TEST)
        }

        // Pass 3: Monospace GPU Glyph Atlas text (unit badges, Y ticks, X ticks, legends, min/max, cursor pill)
        if (frame.textVertexCount > 0 && atlasTextureId != 0) {
            GLES30.glUseProgram(textProgram)
            GLES30.glUniform2f(uTextViewport, vw, vh)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, atlasTextureId)
            GLES30.glUniform1i(uTextAtlas, 0)
            GLES30.glBindVertexArray(vaoText)
            GLES30.glDrawArrays(GLES30.GL_TRIANGLES, 0, frame.textVertexCount)
        }

        GLES30.glBindVertexArray(0)
        recordPerfSample((System.nanoTime() - t0Ns) / 1_000_000f, frame.traceVertexCount / 3)
    }

    private fun configurePosColorVao(vao: Int, vbo: Int, strideFloats: Int) {
        val strideBytes = strideFloats * 4
        GLES30.glBindVertexArray(vao)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, vbo)
        GLES30.glEnableVertexAttribArray(0)
        GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, strideBytes, 0)
        GLES30.glEnableVertexAttribArray(1)
        GLES30.glVertexAttribPointer(1, 4, GLES30.GL_FLOAT, false, strideBytes, 8)
        GLES30.glBindVertexArray(0)
    }

    private fun configureTraceVao(vao: Int, vbo: Int) {
        val strideBytes = ChartGlGeometryBuilder.TRACE_FLOATS * 4
        GLES30.glBindVertexArray(vao)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, vbo)
        GLES30.glEnableVertexAttribArray(0)
        GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, strideBytes, 0)
        GLES30.glEnableVertexAttribArray(1)
        GLES30.glVertexAttribPointer(1, 4, GLES30.GL_FLOAT, false, strideBytes, 8)
        GLES30.glEnableVertexAttribArray(2)
        GLES30.glVertexAttribPointer(2, 1, GLES30.GL_FLOAT, false, strideBytes, 24)
        GLES30.glBindVertexArray(0)
    }

    private fun configureTextVao(vao: Int, vbo: Int) {
        val strideBytes = ChartGlGeometryBuilder.TEXT_FLOATS * 4
        GLES30.glBindVertexArray(vao)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, vbo)
        GLES30.glEnableVertexAttribArray(0)
        GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, strideBytes, 0)
        GLES30.glEnableVertexAttribArray(1)
        GLES30.glVertexAttribPointer(1, 2, GLES30.GL_FLOAT, false, strideBytes, 8)
        GLES30.glEnableVertexAttribArray(2)
        GLES30.glVertexAttribPointer(2, 4, GLES30.GL_FLOAT, false, strideBytes, 16)
        GLES30.glBindVertexArray(0)
    }

    private fun uploadPool(
        vbo: Int,
        currentCapBytes: Int,
        buffer: FloatBuffer,
        neededBytes: Int
    ): Int {
        if (neededBytes <= 0) return currentCapBytes
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, vbo)
        return if (neededBytes > currentCapBytes) {
            val allocBytes = maxOf(neededBytes, (currentCapBytes * 3) / 2)
            GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, allocBytes, null, GLES30.GL_DYNAMIC_DRAW)
            GLES30.glBufferSubData(GLES30.GL_ARRAY_BUFFER, 0, neededBytes, buffer)
            allocBytes
        } else {
            GLES30.glBufferSubData(GLES30.GL_ARRAY_BUFFER, 0, neededBytes, buffer)
            currentCapBytes
        }
    }

    private fun recordPerfSample(drawMs: Float, tris: Int) {
        val nowNs = System.nanoTime()
        if (perfWindowStartNs == 0L) perfWindowStartNs = nowNs
        if (perfCount < MAX_PERF_SAMPLES) {
            perfSamplesMs[perfCount] = drawMs
        }
        perfCount++
        val elapsedNs = nowNs - perfWindowStartNs
        if (elapsedNs >= PERF_WINDOW_NS && perfCount > 0) {
            val len = perfCount.coerceAtMost(MAX_PERF_SAMPLES)
            Arrays.sort(perfSamplesMs, 0, len)
            val p50 = perfSamplesMs[(len * 0.50).toInt().coerceIn(0, len - 1)]
            val p95 = perfSamplesMs[(len * 0.95).toInt().coerceIn(0, len - 1)]
            val fps = perfCount / (elapsedNs / 1_000_000_000.0)
            val msg = String.format(
                Locale.US,
                "[CHART_GL_5S] frames=%d (%.1f FPS) | glDrawP50=%.2fms | glDrawP95=%.2fms | traceTris=%d",
                perfCount, fps, p50, p95, tris
            )
            Log.i(TAG, msg)
            if (enablePerfWindowLog) {
                AppLogger.d(TAG, msg)
            }
            perfCount = 0
            perfWindowStartNs = nowNs
        }
    }
}
