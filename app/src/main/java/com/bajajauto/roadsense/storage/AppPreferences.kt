package com.bajajauto.roadsense.storage

import android.content.Context
import android.content.SharedPreferences
import com.bajajauto.roadsense.HudOverlayMode
import com.bajajauto.roadsense.perception.TrackerSourceMode
import com.bajajauto.roadsense.camera.CameraFrameRate
import com.bajajauto.roadsense.camera.CameraResolution
import com.bajajauto.roadsense.chart.ChartLayoutMode
import com.bajajauto.roadsense.chart.ChartPreset
import com.bajajauto.roadsense.chart.ChartSignal
import com.bajajauto.roadsense.chart.ChartYScaleMode
import com.bajajauto.roadsense.fusion.model.FusionDisplayMode
import com.bajajauto.roadsense.ui.components.gl.BevColorMap
import com.bajajauto.roadsense.ui.components.gl.BevDecayPreset
import com.bajajauto.roadsense.ui.components.gl.BevPointColorMode
import com.bajajauto.roadsense.ui.components.gl.BevPointShape
import com.bajajauto.roadsense.ui.components.gl.BevPointSizePreset
import com.bajajauto.roadsense.ui.components.gl.BevTrackOrientationMode
import com.bajajauto.roadsense.vision.DEFAULT_HANDHELD_HEIGHT_PRESET
import com.bajajauto.roadsense.vision.DEFAULT_VISION_CONF_THRESHOLD
import com.bajajauto.roadsense.vision.DEFAULT_VISION_DELEGATE
import com.bajajauto.roadsense.vision.DEFAULT_VISION_EXTRINSICS_MODE
import com.bajajauto.roadsense.vision.DEFAULT_VISION_MODEL
import com.bajajauto.roadsense.vision.HandheldHeightPreset
import com.bajajauto.roadsense.vision.MAX_VISION_CONF_THRESHOLD
import com.bajajauto.roadsense.vision.MIN_VISION_CONF_THRESHOLD
import com.bajajauto.roadsense.vision.VisionDelegateMode
import com.bajajauto.roadsense.vision.VisionExtrinsicsMode
import com.bajajauto.roadsense.vision.VisionModelSpec

/**
 * Thread-safe persistent preference store for RoadSense UI/card settings.
 * Persists user configurations across card navigation and application restarts.
 */
class AppPreferences(context: Context) {

    private val prefs: SharedPreferences = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    companion object {
        private const val PREFS_NAME = "roadsense_user_settings"

        private const val KEY_RADAR_MAX_RANGE = "radar_max_range"
        private const val KEY_RADAR_DYNAMIC_ONLY = "radar_dynamic_only"
        private const val KEY_RADAR_MIN_SNR = "radar_min_snr"

        private const val KEY_BEV_SHOW_RAW_POINTS = "bev_show_raw_points"
        private const val KEY_BEV_SHOW_TRACKS = "bev_show_tracks"
        private const val KEY_BEV_SHOW_CLUSTERS = "bev_show_clusters_v2"
        private const val KEY_BEV_SHOW_GRID = "bev_show_grid"
        private const val KEY_BEV_POINT_COLOR_MODE = "bev_point_color_mode"
        private const val KEY_BEV_COLOR_MAP = "bev_color_map"
        private const val KEY_BEV_POINT_SHAPE = "bev_point_shape"
        private const val KEY_BEV_POINT_SIZE = "bev_point_size_preset"
        private const val KEY_BEV_DECAY_PRESET = "bev_decay_preset"
        private const val KEY_BEV_STIXELS_ENABLED = "bev_stixels_enabled"
        private const val KEY_BEV_SHOW_ROAD_LANES = "bev_show_road_lanes"
        private const val KEY_BEV_HIDE_OUTLIERS = "bev_hide_outliers"
        private const val KEY_BEV_FLIP_Z = "bev_flip_z"
        private const val KEY_BEV_TRACK_ORIENTATION = "bev_track_orientation_mode"
        private const val KEY_BEV_CONFIRMED_ONLY = "bev_confirmed_tracks_only"
        private const val KEY_FUSION_DISPLAY_MODE = "fusion_display_mode"
        private const val KEY_HUD_OVERLAY_MODE = "hud_overlay_mode"
        private const val KEY_CAMERA_TRACKER_SOURCE_MODE = "camera_tracker_source_mode"

        private const val KEY_CAMERA_RES = "camera_resolution"
        private const val KEY_CAMERA_FPS = "camera_fps"
        private const val KEY_CAMERA_LENS_ID = "camera_lens_id"

        private const val KEY_CANEDGE_LAST_IP = "canedge_last_ip"
        private const val KEY_CANEDGE_DEVICE_ID = "canedge_device_id"
        private const val KEY_CANEDGE_LAST_CLOCK_OFFSET_MS = "canedge_last_clock_offset_ms"
        private const val KEY_CANEDGE_LAST_CLOCK_MEASURED_AT_MS = "canedge_last_clock_measured_at_ms"

        private const val KEY_SESSION_VEHICLE_ID = "session_vehicle_id"
        private const val KEY_SESSION_DSP_FIRMWARE = "session_dsp_firmware"
        private const val KEY_SESSION_MOUNT_TYPE = "session_mount_type"
        private const val KEY_SESSION_LIGHTING = "session_lighting_condition"
        private const val KEY_BOOKMARK_HAPTICS = "bookmark_haptics_enabled"
        private const val KEY_PROMPT_PREFLIGHT = "prompt_preflight_before_rec"

        private const val KEY_CHART_SELECTED_SIGNALS = "chart_selected_signals"
        private const val KEY_CHART_LAYOUT_MODE = "chart_layout_mode"
        private const val KEY_CHART_TIME_WINDOW_SEC = "chart_time_window_sec"
        private const val KEY_CHART_Y_SCALE_MODE = "chart_y_scale_mode"

        private const val KEY_VISION_MODEL = "vision_selected_model"
        private const val KEY_VISION_DELEGATE = "vision_selected_delegate"
        private const val KEY_VISION_CONF_THRESHOLD = "vision_conf_threshold"
        private const val KEY_VISION_EXTRINSICS_MODE = "vision_extrinsics_mode"
        private const val KEY_VISION_HANDHELD_HEIGHT_PRESET = "vision_handheld_height_preset"

        private const val KEY_CUSTOM_LAYOUTS_JSON = "custom_cockpit_layouts_json"
        private const val KEY_ACTIVE_CUSTOM_LAYOUT_ID = "active_custom_layout_id"
    }

    var canedgeLastIp: String
        get() = prefs.getString(KEY_CANEDGE_LAST_IP, "") ?: ""
        set(value) = prefs.edit().putString(KEY_CANEDGE_LAST_IP, value).apply()

    var canedgeDeviceId: String
        get() = prefs.getString(KEY_CANEDGE_DEVICE_ID, "7AC5E17F") ?: "7AC5E17F"
        set(value) = prefs.edit().putString(KEY_CANEDGE_DEVICE_ID, value).apply()

    /**
     * Last measured CANedge2 RTC drift relative to Android wall-clock time:
     * clockOffsetMs = phoneWallMs - canedgeEpochMs.
     * Positive means CANedge RTC lags behind Android wall clock.
     */
    var canedgeLastClockOffsetMs: Long
        get() = prefs.getLong(KEY_CANEDGE_LAST_CLOCK_OFFSET_MS, 0L)
        set(value) = prefs.edit().putLong(KEY_CANEDGE_LAST_CLOCK_OFFSET_MS, value).apply()

    var canedgeLastClockMeasuredAtMs: Long
        get() = prefs.getLong(KEY_CANEDGE_LAST_CLOCK_MEASURED_AT_MS, 0L)
        set(value) = prefs.edit().putLong(KEY_CANEDGE_LAST_CLOCK_MEASURED_AT_MS, value).apply()

    var radarMaxRange: Float
        get() = prefs.getFloat(KEY_RADAR_MAX_RANGE, 30f).let { if (it == 130f) 150f else it }
        set(value) = prefs.edit().putFloat(KEY_RADAR_MAX_RANGE, value).apply()

    var radarDynamicOnly: Boolean
        get() = prefs.getBoolean(KEY_RADAR_DYNAMIC_ONLY, false)
        set(value) = prefs.edit().putBoolean(KEY_RADAR_DYNAMIC_ONLY, value).apply()

    var radarMinSnrFilter: Boolean
        get() = prefs.getBoolean(KEY_RADAR_MIN_SNR, false)
        set(value) = prefs.edit().putBoolean(KEY_RADAR_MIN_SNR, value).apply()

    var bevShowRawPoints: Boolean
        get() = prefs.getBoolean(KEY_BEV_SHOW_RAW_POINTS, true)
        set(value) = prefs.edit().putBoolean(KEY_BEV_SHOW_RAW_POINTS, value).apply()

    var bevShowTracks: Boolean
        get() = prefs.getBoolean(KEY_BEV_SHOW_TRACKS, true)
        set(value) = prefs.edit().putBoolean(KEY_BEV_SHOW_TRACKS, value).apply()

    var bevShowClusters: Boolean
        get() = prefs.getBoolean(KEY_BEV_SHOW_CLUSTERS, false)
        set(value) = prefs.edit().putBoolean(KEY_BEV_SHOW_CLUSTERS, value).apply()

    var bevShowGrid: Boolean
        get() = prefs.getBoolean(KEY_BEV_SHOW_GRID, true)
        set(value) = prefs.edit().putBoolean(KEY_BEV_SHOW_GRID, value).apply()

    var hudOverlayMode: HudOverlayMode
        get() {
            val name = prefs.getString(KEY_HUD_OVERLAY_MODE, HudOverlayMode.TRACKS_LOLLIPOP_80M.name)
            return try {
                HudOverlayMode.valueOf(name ?: HudOverlayMode.TRACKS_LOLLIPOP_80M.name)
            } catch (_: Exception) {
                HudOverlayMode.TRACKS_LOLLIPOP_80M
            }
        }
        set(value) = prefs.edit().putString(KEY_HUD_OVERLAY_MODE, value.name).apply()

    var cameraTrackerSourceMode: TrackerSourceMode
        get() {
            val name = prefs.getString(KEY_CAMERA_TRACKER_SOURCE_MODE, TrackerSourceMode.ONBOARD.name)
            return try {
                TrackerSourceMode.valueOf(name ?: TrackerSourceMode.ONBOARD.name)
            } catch (_: Exception) {
                TrackerSourceMode.ONBOARD
            }
        }
        set(value) = prefs.edit().putString(KEY_CAMERA_TRACKER_SOURCE_MODE, value.name).apply()

    var bevPointColorMode: BevPointColorMode
        get() {
            val name = prefs.getString(KEY_BEV_POINT_COLOR_MODE, BevPointColorMode.AUTO.name)
            return try {
                BevPointColorMode.valueOf(name ?: BevPointColorMode.AUTO.name)
            } catch (_: Exception) {
                BevPointColorMode.AUTO
            }
        }
        set(value) = prefs.edit().putString(KEY_BEV_POINT_COLOR_MODE, value.name).apply()

    var bevColorMap: BevColorMap
        get() {
            val name = prefs.getString(KEY_BEV_COLOR_MAP, BevColorMap.TURBO.name)
            return try {
                BevColorMap.valueOf(name ?: BevColorMap.TURBO.name)
            } catch (_: Exception) {
                BevColorMap.TURBO
            }
        }
        set(value) = prefs.edit().putString(KEY_BEV_COLOR_MAP, value.name).apply()

    var bevPointShape: BevPointShape
        get() {
            val name = prefs.getString(KEY_BEV_POINT_SHAPE, BevPointShape.CIRCLE.name)
            return try {
                BevPointShape.valueOf(name ?: BevPointShape.CIRCLE.name)
            } catch (_: Exception) {
                BevPointShape.CIRCLE
            }
        }
        set(value) = prefs.edit().putString(KEY_BEV_POINT_SHAPE, value.name).apply()

    var bevPointSizePreset: BevPointSizePreset
        get() {
            val name = prefs.getString(KEY_BEV_POINT_SIZE, BevPointSizePreset.MEDIUM.name)
            return try {
                BevPointSizePreset.valueOf(name ?: BevPointSizePreset.MEDIUM.name)
            } catch (_: Exception) {
                BevPointSizePreset.MEDIUM
            }
        }
        set(value) = prefs.edit().putString(KEY_BEV_POINT_SIZE, value.name).apply()

    var bevDecayPreset: BevDecayPreset
        get() {
            val name = prefs.getString(KEY_BEV_DECAY_PRESET, BevDecayPreset.OFF.name)
            return try {
                BevDecayPreset.valueOf(name ?: BevDecayPreset.OFF.name)
            } catch (_: Exception) {
                BevDecayPreset.OFF
            }
        }
        set(value) = prefs.edit().putString(KEY_BEV_DECAY_PRESET, value.name).apply()

    var bevStixelsEnabled: Boolean
        get() = prefs.getBoolean(KEY_BEV_STIXELS_ENABLED, true)
        set(value) = prefs.edit().putBoolean(KEY_BEV_STIXELS_ENABLED, value).apply()

    var bevShowRoadLanes: Boolean
        get() = prefs.getBoolean(KEY_BEV_SHOW_ROAD_LANES, true)
        set(value) = prefs.edit().putBoolean(KEY_BEV_SHOW_ROAD_LANES, value).apply()

    var bevHideOutliers: Boolean
        get() = prefs.getBoolean(KEY_BEV_HIDE_OUTLIERS, false)
        set(value) = prefs.edit().putBoolean(KEY_BEV_HIDE_OUTLIERS, value).apply()

    var bevFlipZ: Boolean
        get() = prefs.getBoolean(KEY_BEV_FLIP_Z, false)
        set(value) = prefs.edit().putBoolean(KEY_BEV_FLIP_Z, value).apply()

    var bevTrackOrientationMode: BevTrackOrientationMode
        get() {
            val name = prefs.getString(KEY_BEV_TRACK_ORIENTATION, BevTrackOrientationMode.VELOCITY.name)
            return try {
                BevTrackOrientationMode.valueOf(name ?: BevTrackOrientationMode.VELOCITY.name)
            } catch (_: Exception) {
                BevTrackOrientationMode.VELOCITY
            }
        }
        set(value) = prefs.edit().putString(KEY_BEV_TRACK_ORIENTATION, value.name).apply()

    var bevConfirmedTracksOnly: Boolean
        get() = prefs.getBoolean(KEY_BEV_CONFIRMED_ONLY, false)
        set(value) = prefs.edit().putBoolean(KEY_BEV_CONFIRMED_ONLY, value).apply()

    var fusionDisplayMode: FusionDisplayMode
        get() {
            val name = prefs.getString(KEY_FUSION_DISPLAY_MODE, FusionDisplayMode.FUSED_DIAGNOSTIC.name)
            return try {
                FusionDisplayMode.valueOf(name ?: FusionDisplayMode.FUSED_DIAGNOSTIC.name)
            } catch (_: Exception) {
                FusionDisplayMode.FUSED_DIAGNOSTIC
            }
        }
        set(value) = prefs.edit().putString(KEY_FUSION_DISPLAY_MODE, value.name).apply()

    var cameraResolution: CameraResolution
        get() {
            val name = prefs.getString(KEY_CAMERA_RES, CameraResolution.RES_720P.name)
            return try {
                CameraResolution.valueOf(name ?: CameraResolution.RES_720P.name)
            } catch (e: Exception) {
                CameraResolution.RES_720P
            }
        }
        set(value) = prefs.edit().putString(KEY_CAMERA_RES, value.name).apply()

    var cameraFrameRate: CameraFrameRate
        get() {
            val name = prefs.getString(KEY_CAMERA_FPS, CameraFrameRate.FPS_30.name)
            return try {
                CameraFrameRate.valueOf(name ?: CameraFrameRate.FPS_30.name)
            } catch (e: Exception) {
                CameraFrameRate.FPS_30
            }
        }
        set(value) = prefs.edit().putString(KEY_CAMERA_FPS, value.name).apply()

    var cameraLensId: String?
        get() = prefs.getString(KEY_CAMERA_LENS_ID, null)
        set(value) = prefs.edit().putString(KEY_CAMERA_LENS_ID, value).apply()

    var sessionVehicleId: String
        get() = prefs.getString(KEY_SESSION_VEHICLE_ID, "") ?: ""
        set(value) = prefs.edit().putString(KEY_SESSION_VEHICLE_ID, value).apply()

    var sessionDspFirmware: String
        get() = prefs.getString(KEY_SESSION_DSP_FIRMWARE, "") ?: ""
        set(value) = prefs.edit().putString(KEY_SESSION_DSP_FIRMWARE, value).apply()

    var sessionMountType: String
        get() = prefs.getString(KEY_SESSION_MOUNT_TYPE, "Hard Mount") ?: "Hard Mount"
        set(value) = prefs.edit().putString(KEY_SESSION_MOUNT_TYPE, value).apply()

    var sessionLightingCondition: String
        get() = prefs.getString(KEY_SESSION_LIGHTING, "Daylight") ?: "Daylight"
        set(value) = prefs.edit().putString(KEY_SESSION_LIGHTING, value).apply()

    var bookmarkHapticsEnabled: Boolean
        get() = prefs.getBoolean(KEY_BOOKMARK_HAPTICS, true)
        set(value) = prefs.edit().putBoolean(KEY_BOOKMARK_HAPTICS, value).apply()

    var promptPreflightBeforeRec: Boolean
        get() = prefs.getBoolean(KEY_PROMPT_PREFLIGHT, false)
        set(value) = prefs.edit().putBoolean(KEY_PROMPT_PREFLIGHT, value).apply()

    var chartSelectedSignals: List<ChartSignal>
        get() {
            val raw = prefs.getString(KEY_CHART_SELECTED_SIGNALS, null)
                ?: return ChartPreset.ACC.signals
            if (raw.isEmpty()) return emptyList()
            return raw.split(',')
                .mapNotNull { ChartSignal.fromNameOrNull(it.trim()) }
                .distinct()
        }
        set(value) {
            val serialized = value.joinToString(",") { it.name }
            prefs.edit().putString(KEY_CHART_SELECTED_SIGNALS, serialized).apply()
        }

    var chartLayoutMode: ChartLayoutMode
        get() {
            val name = prefs.getString(KEY_CHART_LAYOUT_MODE, ChartLayoutMode.GROUPED_BY_UNIT.name)
            return try {
                ChartLayoutMode.valueOf(name ?: ChartLayoutMode.GROUPED_BY_UNIT.name)
            } catch (_: Exception) {
                ChartLayoutMode.GROUPED_BY_UNIT
            }
        }
        set(value) = prefs.edit().putString(KEY_CHART_LAYOUT_MODE, value.name).apply()

    var chartTimeWindowSec: Float
        get() = prefs.getFloat(KEY_CHART_TIME_WINDOW_SEC, 15f).coerceIn(2f, 120f)
        set(value) = prefs.edit().putFloat(KEY_CHART_TIME_WINDOW_SEC, value.coerceIn(2f, 120f)).apply()

    var chartYScaleMode: ChartYScaleMode
        get() {
            val name = prefs.getString(KEY_CHART_Y_SCALE_MODE, ChartYScaleMode.AUTO.name)
            return try {
                val parsed = ChartYScaleMode.valueOf(name ?: ChartYScaleMode.AUTO.name)
                if (parsed == ChartYScaleMode.MANUAL) ChartYScaleMode.AUTO else parsed
            } catch (_: Exception) {
                ChartYScaleMode.AUTO
            }
        }
        set(value) {
            val persisted = if (value == ChartYScaleMode.MANUAL) ChartYScaleMode.AUTO else value
            prefs.edit().putString(KEY_CHART_Y_SCALE_MODE, persisted.name).apply()
        }

    var visionModelSpec: VisionModelSpec
        get() {
            val name = prefs.getString(KEY_VISION_MODEL, DEFAULT_VISION_MODEL.name)
            return try {
                VisionModelSpec.valueOf(name ?: DEFAULT_VISION_MODEL.name)
            } catch (_: Exception) {
                DEFAULT_VISION_MODEL
            }
        }
        set(value) = prefs.edit().putString(KEY_VISION_MODEL, value.name).apply()

    var visionDelegateMode: VisionDelegateMode
        get() {
            val name = prefs.getString(KEY_VISION_DELEGATE, DEFAULT_VISION_DELEGATE.name)
            return try {
                VisionDelegateMode.valueOf(name ?: DEFAULT_VISION_DELEGATE.name)
            } catch (_: Exception) {
                DEFAULT_VISION_DELEGATE
            }
        }
        set(value) = prefs.edit().putString(KEY_VISION_DELEGATE, value.name).apply()

    var visionConfidenceThreshold: Float
        get() = prefs.getFloat(KEY_VISION_CONF_THRESHOLD, DEFAULT_VISION_CONF_THRESHOLD)
            .coerceIn(MIN_VISION_CONF_THRESHOLD, MAX_VISION_CONF_THRESHOLD)
        set(value) = prefs.edit().putFloat(
            KEY_VISION_CONF_THRESHOLD,
            value.coerceIn(MIN_VISION_CONF_THRESHOLD, MAX_VISION_CONF_THRESHOLD)
        ).apply()

    var visionExtrinsicsMode: VisionExtrinsicsMode
        get() {
            val name = prefs.getString(KEY_VISION_EXTRINSICS_MODE, DEFAULT_VISION_EXTRINSICS_MODE.name)
            return try {
                VisionExtrinsicsMode.valueOf(name ?: DEFAULT_VISION_EXTRINSICS_MODE.name)
            } catch (_: Exception) {
                DEFAULT_VISION_EXTRINSICS_MODE
            }
        }
        set(value) = prefs.edit().putString(KEY_VISION_EXTRINSICS_MODE, value.name).apply()

    var visionHandheldHeightPreset: HandheldHeightPreset
        get() {
            val name = prefs.getString(KEY_VISION_HANDHELD_HEIGHT_PRESET, DEFAULT_HANDHELD_HEIGHT_PRESET.name)
            return try {
                HandheldHeightPreset.valueOf(name ?: DEFAULT_HANDHELD_HEIGHT_PRESET.name)
            } catch (_: Exception) {
                DEFAULT_HANDHELD_HEIGHT_PRESET
            }
        }
        set(value) = prefs.edit().putString(KEY_VISION_HANDHELD_HEIGHT_PRESET, value.name).apply()

    var customLayoutsJson: String?
        get() = prefs.getString(KEY_CUSTOM_LAYOUTS_JSON, null)
        set(value) = prefs.edit().putString(KEY_CUSTOM_LAYOUTS_JSON, value).apply()

    var activeCustomLayoutId: String
        get() = prefs.getString(KEY_ACTIVE_CUSTOM_LAYOUT_ID, "builtin_radar_chart") ?: "builtin_radar_chart"
        set(value) = prefs.edit().putString(KEY_ACTIVE_CUSTOM_LAYOUT_ID, value).apply()
}
