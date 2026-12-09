package com.bajajauto.roadsense.ui.components.gl

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

class BevCameraControllerTest {

    @Test
    fun orbitPitchClampsSafelyAndYawWrapsAcrossPlusMinus180() {
        val ctrl = BevCameraController(BevCameraState(is3D = true))
        assertFalse(ctrl.state.isModifiedFromDefault)

        // Drag vertically to extreme upward & downward limits
        ctrl.onSingleFingerDrag(0f, 1000f, 1200f, 800f, 100f)
        assertEquals(BevCameraState.MAX_PITCH_3D_DEG, ctrl.state.pitch3DDeg, 1e-4f)
        assertTrue(ctrl.state.isModifiedFromDefault)

        ctrl.onSingleFingerDrag(0f, -2000f, 1200f, 800f, 100f)
        assertEquals(BevCameraState.MIN_PITCH_3D_DEG, ctrl.state.pitch3DDeg, 1e-4f)

        // Drag horizontally past +180° -> wraps into [-180, 180]
        ctrl.onSingleFingerDrag(1000f, 0f, 1200f, 800f, 100f)
        assertTrue(ctrl.state.yaw3DDeg in -180f..180f)

        // Reset restores canonical pose while staying in 3D mode
        val reset = ctrl.resetView()
        assertTrue(reset.is3D)
        assertFalse(reset.isModifiedFromDefault)
        assertEquals(BevCameraState.DEFAULT_YAW_3D_DEG, reset.yaw3DDeg, 1e-4f)
        assertEquals(BevCameraState.DEFAULT_PITCH_3D_DEG, reset.pitch3DDeg, 1e-4f)
    }

    @Test
    fun pinchZoomAndTwoFingerPanRespectBoundsIn2DAnd3D() {
        val ctrl = BevCameraController(BevCameraState(is3D = false))
        repeat(20) { ctrl.onPinchZoom(1.3f) }
        assertEquals(BevCameraState.MAX_ZOOM_2D, ctrl.state.zoom2D, 1e-4f)
        assertTrue(ctrl.state.isModifiedFromDefault)

        ctrl.set3DMode(true)
        assertTrue(ctrl.state.is3D)
        val initialDist = ctrl.state.orbitDistScale
        ctrl.onPinchZoom(1.25f) // Zoom in -> smaller orbit distance
        assertTrue(ctrl.state.orbitDistScale < initialDist)

        ctrl.onTwoFingerPan(120f, -80f, 1200f, 800f, 100f)
        assertTrue(ctrl.state.targetX3DMeters != 0f || ctrl.state.targetY3DOffsetMeters != 0f)

        ctrl.resetView()
        assertFalse(ctrl.state.isModifiedFromDefault)
    }

    @Test
    fun perspectiveMvpProjectsForwardTargetToCenterRightPositiveXAndUpPositiveZ() {
        val mvp = FloatArray(16)
        val state = BevCameraState(is3D = true)
        val w = 1200f
        val h = 800f
        val maxRange = 100f
        BevCameraController.buildPerspectiveMvpMatrix(state, w, h, maxRange, mvp)

        val out = FloatArray(2)
        val targetY = maxRange * BevCameraState.DEFAULT_TARGET_Y_FRACTION

        // Look-at target (0, targetY, 0) must project to exact screen center
        assertTrue(BevCameraController.projectWorldToScreen(0f, targetY, 0f, mvp, w, h, out))
        assertEquals(w * 0.5f, out[0], 1.0f)
        assertEquals(h * 0.5f, out[1], 1.0f)

        // +X (right in radar ISO frame) must project to the right of center (screenX > w/2)
        assertTrue(BevCameraController.projectWorldToScreen(5f, targetY, 0f, mvp, w, h, out))
        assertTrue("Expected +X to project right of center, got x=${out[0]}", out[0] > w * 0.5f + 10f)

        // +Z (up in radar ISO frame) must project above center (screenY < h/2 in top-left Y-down coords)
        assertTrue(BevCameraController.projectWorldToScreen(0f, targetY, 3f, mvp, w, h, out))
        assertTrue("Expected +Z to project above center, got y=${out[1]}", out[1] < h * 0.5f - 10f)

        // Point far behind camera eye must return false
        assertFalse(BevCameraController.projectWorldToScreen(0f, -120f, 0f, mvp, w, h, out))
    }

    @Test
    fun apply2DCameraIsIdentityAtDefaultAndScalesWhenZoomed() {
        val base = BevProjectionMath.computeMetrics(1200f, 800f, 100f)
        val identity = BevCameraController.apply2DCamera(base, BevCameraState(is3D = false))
        assertEquals(base, identity)

        val zoomed = BevCameraController.apply2DCamera(base, BevCameraState(is3D = false, zoom2D = 2.0f))
        assertEquals(base.scalePxPerMeter * 2.0f, zoomed.scalePxPerMeter, 1e-4f)
    }

    @Test
    fun cameraPresetsSwitchTo3DWithExpectedPitchAzimuthAndDistance() {
        val ctrl = BevCameraController(BevCameraState(is3D = false))
        val top = ctrl.applyPreset(BevCameraPreset.TOP)
        assertTrue(top.is3D)
        assertEquals(80f, top.pitch3DDeg, 1e-4f)
        assertEquals(0f, top.yaw3DDeg, 1e-4f)

        val iso = ctrl.applyPreset(BevCameraPreset.ISO)
        assertTrue(iso.is3D)
        assertEquals(-38f, iso.yaw3DDeg, 1e-4f)
        assertEquals(38f, iso.pitch3DDeg, 1e-4f)

        val chase = ctrl.applyPreset(BevCameraPreset.CHASE)
        assertEquals(20f, chase.pitch3DDeg, 1e-4f)
        assertFalse("Chase preset matches default 3D pose", chase.isModifiedFromDefault)
    }

    /**
     * Builds row-major R_dev_to_world matching Android SensorManager for an upright Portrait phone
     * facing world azimuth `azDeg` (CCW from North/+Y), pitched down toward ground `downDeg`, and
     * rolled clockwise `cwRollDeg` (right edge down).
     */
    private fun makePortraitWorldMatrix(
        azDeg: Float = 0f,
        downDeg: Float = 0f,
        cwRollDeg: Float = 0f
    ): FloatArray {
        // Device axes when Portrait phone faces North (az=0, down=0, roll=0):
        // x_dev = East (+1,0,0), y_dev = Up (0,0,1), z_dev = South (0,-1,0) so -z_dev looks North (0,1,0)
        // Step 1: Roll CW in device plane around fwd (-z_dev): x_dev rotates down, y_dev rotates right
        val cr = cos(cwRollDeg * PI / 180.0).toFloat()
        val sr = sin(cwRollDeg * PI / 180.0).toFloat()
        // Step 2: Pitch down around East: y_dev tilts back (+South), -z_dev tilts down (-Z)
        val cp = cos(downDeg * PI / 180.0).toFloat()
        val sp = sin(downDeg * PI / 180.0).toFloat()
        // Base portrait vectors after roll around z_dev, then pitch around horizontal X:
        // x1 = (cr, -sr, 0)_portrait; y1 = (sr, cr, 0)_portrait -> into world (east, north, up) before az:
        fun portToWorldBeforeAz(px: Float, py: Float, pz: Float): FloatArray {
            val north = -pz * cp + py * sp
            val up = py * cp + pz * sp
            val east = px
            return floatArrayOf(east, north, up)
        }
        val rx = portToWorldBeforeAz(cr, -sr, 0f)
        val ry = portToWorldBeforeAz(sr, cr, 0f)
        val rz = portToWorldBeforeAz(0f, 0f, 1f)

        val ca = cos(azDeg * PI / 180.0).toFloat()
        val sa = sin(azDeg * PI / 180.0).toFloat()
        fun rotAz(v: FloatArray): FloatArray = floatArrayOf(
            v[0] * ca - v[1] * sa,
            v[0] * sa + v[1] * ca,
            v[2]
        )
        val cx = rotAz(rx)
        val cy = rotAz(ry)
        val cz = rotAz(rz)
        return floatArrayOf(
            cx[0], cy[0], cz[0],
            cx[1], cy[1], cz[1],
            cx[2], cy[2], cz[2]
        )
    }

    @Test
    fun arPerspectiveMvpStabilizesGroundHorizonAndTracksYawPitchRoll() {
        val mvp = FloatArray(16)
        val outBase = FloatArray(2)
        val outMoved = FloatArray(2)
        val state = BevCameraState(is3D = true)
        val anchor = ArHeadingAnchor()
        val w = 1000f
        val h = 800f

        // 1. Neutral Portrait pose facing straight ahead: target at (0, 15, 0) must center horizontally
        val rNeutral = makePortraitWorldMatrix(azDeg = 0f, downDeg = 0f, cwRollDeg = 0f)
        BevCameraController.buildArPerspectiveMvpMatrix(state, rNeutral, 0, anchor, w, h, 100f, mvp)
        assertTrue(BevCameraController.projectWorldToScreen(0f, 15f, 0f, mvp, w, h, outBase))
        assertEquals(w * 0.5f, outBase[0], 1.5f)

        // 2. Turn phone 20 deg LEFT (+azDeg): stationary target straight ahead shifts RIGHT on screen
        val rLeft = makePortraitWorldMatrix(azDeg = 20f, downDeg = 0f, cwRollDeg = 0f)
        BevCameraController.buildArPerspectiveMvpMatrix(state, rLeft, 0, anchor, w, h, 100f, mvp)
        assertTrue(BevCameraController.projectWorldToScreen(0f, 15f, 0f, mvp, w, h, outMoved))
        assertTrue("Turning phone left should shift centered target right: ${outMoved[0]} vs ${outBase[0]}", outMoved[0] > outBase[0] + 50f)

        // 3. Tilt phone 15 deg DOWN: stationary ground target shifts UP on screen (smaller screenY)
        val rDown = makePortraitWorldMatrix(azDeg = 0f, downDeg = 15f, cwRollDeg = 0f)
        BevCameraController.buildArPerspectiveMvpMatrix(state, rDown, 0, anchor, w, h, 100f, mvp)
        assertTrue(BevCameraController.projectWorldToScreen(0f, 15f, 0f, mvp, w, h, outMoved))
        assertTrue("Tilting phone down should shift target up on screen: ${outMoved[1]} vs ${outBase[1]}", outMoved[1] < outBase[1] - 50f)

        // 4. Roll phone 20 deg CLOCKWISE (right edge down): world-level right ground point moves UP (smaller Y)
        // on screen to counteract phone roll, keeping virtual floor level with physical ground
        val rRollCw = makePortraitWorldMatrix(azDeg = 0f, downDeg = 0f, cwRollDeg = 20f)
        val leftPt = FloatArray(2)
        val rightPt = FloatArray(2)
        BevCameraController.buildArPerspectiveMvpMatrix(state, rRollCw, 0, anchor, w, h, 100f, mvp)
        assertTrue(BevCameraController.projectWorldToScreen(-4f, 15f, 0f, mvp, w, h, leftPt))
        assertTrue(BevCameraController.projectWorldToScreen(4f, 15f, 0f, mvp, w, h, rightPt))
        assertTrue("CW roll should raise right-side ground point relative to left: rightY=${rightPt[1]} vs leftY=${leftPt[1]}", rightPt[1] < leftPt[1] - 20f)

        // 5. Turning 90 deg RIGHT (-90 deg az): anchor.relCamSin == +1, relCamCos == 0 so camera-ahead vision tracks
        // transform into +X East world sector cleanly while ground remains stabilized
        val rRight90 = makePortraitWorldMatrix(azDeg = -90f, downDeg = 0f, cwRollDeg = 0f)
        BevCameraController.buildArPerspectiveMvpMatrix(state, rRight90, 0, anchor, w, h, 100f, mvp)
        assertEquals(1f, anchor.relCamSin, 0.02f)
        assertEquals(0f, anchor.relCamCos, 0.02f)

        // 6. Swipe-to-pan in AR mode: dragging finger RIGHT moves target RIGHT, dragging DOWN moves target DOWN
        val ctrl = BevCameraController(BevCameraState(is3D = true))
        val swipeAnchor = ArHeadingAnchor()
        BevCameraController.buildArPerspectiveMvpMatrix(ctrl.state, rNeutral, 0, swipeAnchor, w, h, 100f, mvp)
        assertTrue(BevCameraController.projectWorldToScreen(0f, 15f, 0f, mvp, w, h, outBase))

        val swiped = ctrl.onSingleFingerDrag(60f, 50f, w, h, 100f)
        BevCameraController.buildArPerspectiveMvpMatrix(swiped, rNeutral, 0, swipeAnchor, w, h, 100f, mvp)
        assertTrue(BevCameraController.projectWorldToScreen(0f, 15f, 0f, mvp, w, h, outMoved))
        assertTrue("Swiping right should move target right: ${outMoved[0]} vs ${outBase[0]}", outMoved[0] > outBase[0] + 20f)
        assertTrue("Swiping down should move target down: ${outMoved[1]} vs ${outBase[1]}", outMoved[1] > outBase[1] + 20f)
    }
}
